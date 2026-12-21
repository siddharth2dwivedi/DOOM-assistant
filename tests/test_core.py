"""M1 unit tests for DOOM core safety, routing, logging, undo, and Gemini guardrails."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from doom.brain import DoomBrain, call_with_429_backoff
from doom.config import load_config
from doom.fast_path import match_fast_path
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate, PermissionLevel, resolve_permission
from doom.registry import ToolRegistry
from doom.tools import register_default_tools
from doom.undo import UndoStack


def _make_stack(tmp_path: Path, *, allow_extra: set[str] | None = None, perms_extra: dict[str, str] | None = None):
    cfg = load_config()
    allowlist = set(cfg.allowlist) | (allow_extra or set())
    perms = dict(cfg.permissions)
    if perms_extra:
        perms.update(perms_extra)

    log_path = tmp_path / "actions.jsonl"
    lat_path = tmp_path / "latency.jsonl"
    undo_file = tmp_path / "undo_state.json"

    logger = ActionLogger(log_path)
    lat_logger = LatencyLogger(lat_path)
    kill_switch = KillSwitch(kill_phrase=cfg.kill_phrase)
    gate = ConfirmationGate(confirm_fn=lambda name, args: False)
    undo_stack = UndoStack()

    registry = ToolRegistry(
        allowlist=allowlist,
        permission_map=perms,
        action_logger=logger,
        confirmation_gate=gate,
        kill_switch=kill_switch,
    )
    register_default_tools(registry, cfg, logger, undo_stack, undo_file=undo_file)
    return cfg, logger, lat_logger, kill_switch, gate, undo_stack, registry, log_path


def test_config_loading_and_tiers() -> None:
    cfg = load_config()
    assert cfg.app_name == "DOOM"
    assert len(cfg.tiers) >= 2
    assert cfg.get_active_gemini_model() is not None
    assert "open_app" in cfg.allowlist
    assert "notepad" in cfg.apps


def test_permission_unknown_defaults_to_irreversible() -> None:
    assert resolve_permission("tell_time", {"tell_time": "READ"}) == PermissionLevel.READ
    assert resolve_permission("set_volume", {"set_volume": "REVERSIBLE"}) == PermissionLevel.REVERSIBLE
    assert resolve_permission("brand_new_tool", {}) == PermissionLevel.IRREVERSIBLE
    assert resolve_permission("weird_tool", {"weird_tool": "SOMETHING_INVALID"}) == PermissionLevel.IRREVERSIBLE


def test_tool_dispatch_and_allowlist_rejection(tmp_path: Path) -> None:
    _, _, _, _, _, _, registry, _ = _make_stack(tmp_path)
    ok_res = registry.dispatch("tell_time")
    assert ok_res["ok"] is True
    assert "It is" in ok_res["message"]

    blocked = registry.dispatch("delete_everything")
    assert blocked["ok"] is False
    assert "allowlist" in blocked["error"].lower()


def test_open_url_https_only(tmp_path: Path) -> None:
    _, _, _, _, _, _, registry, _ = _make_stack(tmp_path)
    bad = registry.dispatch("open_url", {"url": "http://example.com"})
    assert bad["ok"] is False
    assert "https" in bad["error"].lower()

    bad_js = registry.dispatch("open_url", {"url": "javascript:alert(1)"})
    assert bad_js["ok"] is False

    with patch("doom.tools.webbrowser.open") as mock_open:
        good = registry.dispatch("open_url", {"url": "https://example.com"})
        assert good["ok"] is True
        mock_open.assert_called_once_with("https://example.com")


def test_confirmation_gate_with_dummy_destructive_tool(tmp_path: Path) -> None:
    _, _, _, _, gate, _, registry, _ = _make_stack(
        tmp_path,
        allow_extra={"dummy_destroy"},
        perms_extra={"dummy_destroy": "IRREVERSIBLE"},
    )
    called = {"count": 0}

    def dummy_destroy() -> dict:
        called["count"] += 1
        return {"ok": True, "message": "Destroyed."}

    registry.register("dummy_destroy", "Dummy destructive tool", dummy_destroy)

    # Denied
    gate.set_handler(lambda name, args: False)
    denied = registry.dispatch("dummy_destroy")
    assert denied["ok"] is False
    assert called["count"] == 0

    # Approved
    gate.set_handler(lambda name, args: True)
    approved = registry.dispatch("dummy_destroy")
    assert approved["ok"] is True
    assert called["count"] == 1


def test_kill_switch_cancels_running_dummy_tool(tmp_path: Path) -> None:
    _, _, _, kill_switch, _, _, registry, _ = _make_stack(
        tmp_path,
        allow_extra={"slow_tool"},
        perms_extra={"slow_tool": "READ"},
    )
    outcome: dict[str, object] = {}

    def slow_tool() -> dict:
        cancelled = kill_switch.event.wait(timeout=2.0)
        return {"ok": not cancelled, "cancelled": cancelled}

    registry.register("slow_tool", "Waits until killed", slow_tool)

    def run_tool() -> None:
        outcome["res"] = registry.dispatch("slow_tool")

    t = threading.Thread(target=run_tool)
    t.start()
    time.sleep(0.05)
    kill_switch.trigger("test")
    t.join(timeout=2.0)

    assert not t.is_alive()
    assert kill_switch.is_triggered
    assert outcome["res"]["cancelled"] is True  # type: ignore[index]

    # Subsequent calls are immediately blocked while triggered
    blocked = registry.dispatch("tell_time")
    assert blocked["ok"] is False
    assert "kill switch" in blocked["error"].lower()


def test_action_log_redacts_secrets(tmp_path: Path) -> None:
    _, logger, _, _, _, _, registry, log_path = _make_stack(
        tmp_path,
        allow_extra={"echo_tool"},
        perms_extra={"echo_tool": "READ"},
    )
    fake_google_key = "AIzaSyFAKEKEY1234567890abcdefghijklmn"
    registry.register("echo_tool", "Echoes args", lambda **kwargs: {"ok": True, "echo": kwargs})
    registry.dispatch("echo_tool", {"api_key": fake_google_key, "note": f"key={fake_google_key}"})

    raw = log_path.read_text(encoding="utf-8")
    assert fake_google_key not in raw
    assert "[REDACTED]" in raw
    summary = logger.summarize_today()
    assert "echo_tool" in summary


def test_undo_restores_volume(tmp_path: Path) -> None:
    _, _, _, _, _, _, registry, _ = _make_stack(tmp_path)

    class FakeVolume:
        def __init__(self, initial: float) -> None:
            self.level = initial
            self.muted = 0

        def GetMasterVolumeLevelScalar(self) -> float:
            return self.level

        def SetMasterVolumeLevelScalar(self, val: float, ctx: object) -> None:
            self.level = val

        def GetMute(self) -> int:
            return self.muted

        def SetMute(self, val: int, ctx: object) -> None:
            self.muted = val

    fake = FakeVolume(0.65)
    with patch("doom.tools._get_volume_interface", return_value=fake):
        res = registry.dispatch("set_volume", {"level": 30})
        assert res["ok"] is True
        assert round(fake.level * 100) == 30

        undone = registry.dispatch("undo_last")
        assert undone["ok"] is True
        assert round(fake.level * 100) == 65


def test_429_backoff_retries_and_succeeds() -> None:
    attempts = {"n": 0}
    sleeps: list[float] = []

    class RateLimitError(Exception):
        code = 429

    def flaky() -> str:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise RateLimitError("HTTP 429 RESOURCE_EXHAUSTED")
        return "ok"

    result = call_with_429_backoff(flaky, max_retries=3, base_delay=0.5, sleep_fn=sleeps.append)
    assert result == "ok"
    assert attempts["n"] == 3
    assert sleeps == [0.5, 1.0]


def test_missing_key_returns_friendly_message(tmp_path: Path) -> None:
    cfg, _, lat_logger, kill_switch, _, _, registry, _ = _make_stack(tmp_path)
    no_key_cfg = type(cfg)(**{**cfg.__dict__, "api_key": None})
    brain = DoomBrain(no_key_cfg, registry, kill_switch, lat_logger)
    reply = brain.handle_text("tell me a joke about space")
    assert "GEMINI_API_KEY" in reply
    assert "Traceback" not in reply


def test_injection_untrusted_data_cannot_trigger_tool(tmp_path: Path) -> None:
    _, _, _, _, _, _, registry, log_path = _make_stack(tmp_path)
    res = registry.dispatch("open_app", {"app_name": "notepad"}, from_untrusted_data=True)
    assert res["ok"] is False
    assert "untrusted" in res["error"].lower()
    entry = json.loads(log_path.read_text(encoding="utf-8").strip())
    assert entry["tool"] == "open_app"
    assert entry["result"]["ok"] is False


def test_fast_path_matches_offline_commands() -> None:
    apps = {"notepad": ["notepad.exe"], "calc": ["calc.exe"]}
    assert match_fast_path("open notepad", apps) == ("open_app", {"app_name": "notepad"})
    assert match_fast_path("volume 40", apps) == ("set_volume", {"level": 40})
    assert match_fast_path("mute", apps) == ("mute", {"state": True})
    assert match_fast_path("undo", apps) == ("undo_last", {})
    assert match_fast_path("what did you do today", apps) == ("action_summary", {})
    assert match_fast_path("open unknownapp", apps) is None


def test_open_app_unknown_returns_friendly_message(tmp_path: Path) -> None:
    _, _, _, _, _, _, registry, _ = _make_stack(tmp_path)
    res = registry.dispatch("open_app", {"app_name": "fakeapp"})
    assert res["ok"] is False
    assert res["error"] == "I don't know the app 'fakeapp'. Add it in config.yaml."


def test_open_app_uri_scheme_allowlist(tmp_path: Path) -> None:
    cfg, logger, _, kill_switch, gate, undo_stack, _, undo_file = _make_stack(tmp_path)
    custom_apps = dict(cfg.apps)
    custom_apps["spotify"] = ["spotify:"]
    custom_apps["baduri"] = ["evil:"]
    custom_cfg = type(cfg)(**{**cfg.__dict__, "apps": custom_apps, "allowed_uri_schemes": {"spotify"}})
    reg = ToolRegistry(custom_cfg.allowlist, custom_cfg.permissions, logger, gate, kill_switch)
    register_default_tools(reg, custom_cfg, logger, undo_stack, undo_file=undo_file)

    with patch("doom.tools.os.startfile") as mock_start, patch(
        "doom.universal_tools._find_window",
        return_value={"hwnd": 123, "title": "Spotify", "pid": 999},
    ):
        ok = reg.dispatch("open_app", {"app_name": "spotify"})
        assert ok["ok"] is True
        assert ok["verified"] is True
        mock_start.assert_called_once_with("spotify:")

        blocked = reg.dispatch("open_app", {"app_name": "baduri"})
        assert blocked["ok"] is False
        assert "not allowed" in blocked["error"].lower()
