"""Unit tests for Milestone 1.5a: general agent loop, universal tools, and generic safety."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from doom.agent import AgentLoop
from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate, PermissionLevel, resolve_permission
from doom.registry import ToolRegistry
from doom.safety import (
    has_unsaved_indicator,
    is_sensitive_screen,
    needs_confirmation_for_keys,
    needs_confirmation_for_label,
)
from doom.universal_tools import register_universal_tools


def _make_agent_env(tmp_path: Path, *, max_steps: int = 8, max_reqs: int = 8):
    cfg = load_config()
    cfg = type(cfg)(**{**cfg.__dict__, "agent_max_steps": max_steps, "agent_max_gemini_requests": max_reqs})
    ks = KillSwitch()
    gate = ConfirmationGate(confirm_fn=lambda name, args: False)
    logger = ActionLogger(tmp_path / "actions.jsonl")
    lat = LatencyLogger(tmp_path / "latency.jsonl")
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, logger, gate, ks)
    register_universal_tools(reg, cfg, gate)
    return cfg, ks, gate, logger, lat, reg


def test_sensitive_screen_detection() -> None:
    assert is_sensitive_screen("Bank Login - Chrome")[0] is True
    assert is_sensitive_screen("Enter Password")[0] is True
    assert is_sensitive_screen("Verify OTP - Payment")[0] is True
    assert is_sensitive_screen("Untitled - Notepad")[0] is False


def test_generic_confirmation_rules() -> None:
    assert needs_confirmation_for_label("Send message")[0] is True
    assert needs_confirmation_for_label("Delete file")[0] is True
    assert needs_confirmation_for_label("Pay now")[0] is True
    assert needs_confirmation_for_label("Buy item")[0] is True
    assert needs_confirmation_for_label("Uninstall app")[0] is True
    assert needs_confirmation_for_label("Play")[0] is False

    assert needs_confirmation_for_keys("ctrl+shift+delete", "Chrome")[0] is True
    assert needs_confirmation_for_keys("ctrl+w", "*Untitled - Notepad")[0] is True
    assert needs_confirmation_for_keys("ctrl+w", "YouTube - Chrome")[0] is False
    assert needs_confirmation_for_keys("ctrl+c", "Notepad")[0] is False
    assert has_unsaved_indicator("*Untitled - Notepad") is True


def test_close_app_confirms_only_when_unsaved(tmp_path: Path) -> None:
    import psutil
    cfg, _, gate, _, _, reg = _make_agent_env(tmp_path)
    assert resolve_permission("close_app", cfg.permissions) == PermissionLevel.REVERSIBLE

    class FakeProc:
        info = {"pid": 1234, "name": "notepad.exe"}
        def terminate(self):
            pass

    gate.set_handler(lambda name, args: False)
    with patch.object(psutil, "process_iter", return_value=[FakeProc()]):
        # Unsaved indicator '*' -> MUST ask confirmation (and fail when denied)
        with patch("doom.universal_tools._find_window", return_value={"title": "*Untitled - Notepad", "hwnd": 1, "pid": 1234}):
            denied = reg.dispatch("close_app", {"process_name": "notepad"})
            assert denied["ok"] is False
            assert "cancelled" in denied["error"].lower()

        # Normal window (no unsaved marker) -> closes WITHOUT asking confirmation
        with patch("doom.universal_tools._find_window", return_value={"title": "Spotify Premium", "hwnd": 2, "pid": 1234}):
            ok = reg.dispatch("close_app", {"process_name": "notepad"})
            assert ok["ok"] is True


def test_agent_loop_stops_after_two_identical_failures(tmp_path: Path) -> None:
    cfg, ks, _, _, lat, reg = _make_agent_env(tmp_path)
    reg.register("always_fail", "Fails", lambda: {"ok": False, "error": "boom"})
    reg._allowlist.add("always_fail")
    reg._permission_map["always_fail"] = "READ"

    calls = {"n": 0}

    def planner(goal, history, obs):
        calls["n"] += 1
        return {"tool": "always_fail", "args": {}}

    agent = AgentLoop(cfg, reg, ks, lat, planner_fn=planner)
    with patch.object(reg, "dispatch", wraps=reg.dispatch):
        # Stub get_active_window so observation is non-sensitive.
        with patch("doom.universal_tools._get_foreground_title", return_value="Untitled - Notepad"):
            reply = agent.run("do something impossible")
    assert "2 identical failures" in reply
    assert calls["n"] == 2


def test_agent_loop_hard_stops_on_sensitive_screen(tmp_path: Path) -> None:
    cfg, ks, _, _, lat, reg = _make_agent_env(tmp_path)
    called = {"n": 0}

    def planner(goal, history, obs):
        called["n"] += 1
        return {"tool": "type_text", "args": {"text": "secret"}}

    agent = AgentLoop(cfg, reg, ks, lat, planner_fn=planner)
    with patch("doom.universal_tools._get_foreground_title", return_value="Online Banking - Login"):
        reply = agent.run("type my password")
    assert "sensitive" in reply.lower()
    assert called["n"] == 0


def test_agent_loop_respects_kill_switch_and_request_cap(tmp_path: Path) -> None:
    cfg, ks, _, _, lat, reg = _make_agent_env(tmp_path, max_steps=10, max_reqs=2)

    def planner(goal, history, obs):
        return {"tool": "get_active_window", "args": {}}

    agent = AgentLoop(cfg, reg, ks, lat, planner_fn=planner)
    with patch("doom.universal_tools._get_foreground_title", return_value="Notepad"):
        reply = agent.run("keep checking forever")
    assert "request cap" in reply.lower()

    ks.trigger("test")
    assert agent.run("anything") == "DOOM stopped."


def test_play_song_does_not_substitute_search_web(tmp_path: Path) -> None:
    from doom.tools import register_default_tools
    from doom.undo import UndoStack

    cfg, ks, _, logger, lat, reg = _make_agent_env(tmp_path)
    register_default_tools(reg, cfg, logger, UndoStack(), undo_file=tmp_path / "undo.json")

    # Verify persona and tool descriptions forbid substituting web search for actions.
    assert "only" in cfg.persona.lower() and "search_web" in cfg.persona
    assert "i can't do that yet" in cfg.persona.lower()
    search_spec = next(t for t in reg.list_tools() if t.name == "search_web")
    assert "never substitute" in search_spec.description.lower()

    called_tools: list[str] = []

    def tracking_dispatch(tool_name, args=None, **kwargs):
        called_tools.append(tool_name)
        return {"ok": True, "title": "Desktop", "sensitive": False}

    def honest_planner(goal, history, obs):
        return {"done": True, "reply": "I can't do that yet — I need direct Spotify playback control."}

    agent = AgentLoop(cfg, reg, ks, lat, planner_fn=honest_planner)
    with patch.object(reg, "dispatch", side_effect=tracking_dispatch):
        reply = agent.run("play song sample track alpha on Spotify")
    assert "search_web" not in called_tools
    assert "open_url" not in called_tools
    assert "i can't do that yet" in reply.lower()


def test_browser_tools_https_only(tmp_path: Path) -> None:
    from doom.browser_tools import register_browser_tools

    cfg, _, gate, _, _, reg = _make_agent_env(tmp_path)
    register_browser_tools(reg, cfg, gate)
    bad = reg.dispatch("browser_navigate", {"url": "http://example.com"})
    assert bad["ok"] is False
    assert "https" in bad["error"].lower()
