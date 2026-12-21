"""Unit and integration tests for Phase 2: Universal Postcondition Verifier & Standard Failures."""

from __future__ import annotations

import pytest

from doom.agent import AgentLoop
from doom.config import load_config
from doom.failure import make_failure
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.verifier import (
    NON_IDEMPOTENT_TOOLS,
    derive_postconditions,
    is_safe_to_retry,
    verify_action,
)


@pytest.mark.parametrize(
    "tool_name,args,expected_kind",
    [
        ("open_app", {"app_name": "notepad"}, "window_exists"),
        ("focus_window", {"title_query": "notepad"}, "window_focused"),
        ("set_volume", {"level": 40}, "volume_matches"),
        ("browser_navigate", {"url": "https://example.com"}, "url_matches"),
        ("browser_click", {"label": "Submit"}, "ui_changed"),
        ("media_control", {"action": "pause"}, "media_state"),
        ("spotify_play", {"query": "chill"}, "media_state"),
        ("send_message_by_name", {"recipient_name": "Alex", "message": "hi"}, "message_ready"),
    ],
)
def test_derive_postconditions_covers_all_tools(tool_name: str, args: dict, expected_kind: str) -> None:
    checks = derive_postconditions(tool_name, args)
    assert checks
    assert checks[0].kind == expected_kind


def test_verify_action_verified_failed_and_unverified() -> None:
    ok_res = verify_action(
        "set_volume",
        {"level": 40},
        {"ok": True, "verified": True, "verification_evidence": "read back 40%"},
    )
    assert ok_res.verified is True
    assert ok_res.status == "verified"

    fail_res = verify_action(
        "set_volume",
        {"level": 40},
        {"ok": True, "verified": False, "verification_mismatch": "read back 80%"},
    )
    assert fail_res.verified is False
    assert fail_res.status == "failed"
    assert fail_res.recoverable is True

    # Missing evidence MUST NEVER report verified success
    no_ev = verify_action("open_app", {"app_name": "notepad"}, {"ok": True})
    assert no_ev.verified is False
    assert no_ev.status == "unverified"
    assert no_ev.recoverable is False

    # Explicit None (evidence unavailable) -> unverified
    none_ev = verify_action("browser_click", {"label": "Next"}, {"ok": True, "verified": None})
    assert none_ev.verified is False
    assert none_ev.status == "unverified"


def test_verify_action_with_checker_fn() -> None:
    r_ok = verify_action(
        "open_app",
        {"app_name": "calc"},
        {"ok": True},
        checker_fn=lambda c, r: (True, "window visible"),
    )
    assert r_ok.verified is True

    r_fail = verify_action(
        "open_app",
        {"app_name": "calc"},
        {"ok": True},
        checker_fn=lambda c, r: (False, "no window"),
    )
    assert r_fail.verified is False
    assert r_fail.status == "failed"

    r_none = verify_action(
        "open_app",
        {"app_name": "calc"},
        {"ok": True},
        checker_fn=lambda c, r: (None, "UIA unavailable"),
    )
    assert r_none.verified is False
    assert r_none.status == "unverified"


@pytest.mark.parametrize("tool_name", sorted(NON_IDEMPOTENT_TOOLS))
def test_non_idempotent_tools_never_auto_retry(tool_name: str) -> None:
    assert is_safe_to_retry(tool_name) is False


def test_make_failure_standard_schema() -> None:
    f = make_failure("verify_volume", "read back mismatch", "Check audio driver.")
    assert f["ok"] is False
    assert f["step_failed"] == "verify_volume"
    assert f["reason"] == "read back mismatch"
    assert f["suggestion"] == "Check audio driver."
    assert f["data_only"] is True


def test_agent_loop_retries_idempotent_once_on_verification_failure(tmp_path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    reg = ToolRegistry(
        allowlist={"open_app", "get_active_window"},
        permission_map={"open_app": "READ", "get_active_window": "READ"},
        action_logger=ActionLogger(tmp_path / "actions.jsonl"),
        confirmation_gate=ConfirmationGate(lambda *_: False),
        kill_switch=ks,
    )
    calls = 0

    def flaky_open(app_name: str) -> dict:
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"ok": False, "verified": False, **make_failure("verify_launch", "not visible yet")}
        return {"ok": True, "verified": True, "verification_evidence": "window visible", "message": "Opened."}

    reg.register("get_active_window", "win", lambda: {"ok": True, "title": "Desktop"})
    reg.register("open_app", "open", flaky_open)

    decisions = iter(
        [
            {"tool": "open_app", "args": {"app_name": "calc"}},
            {"done": True, "reply": "Opened calculator."},
        ]
    )
    loop = AgentLoop(
        config=cfg,
        registry=reg,
        kill_switch=ks,
        latency_logger=LatencyLogger(tmp_path / "lat.jsonl"),
        planner_fn=lambda g, h, o: next(decisions),
    )
    reply = loop.run("open calc")
    assert reply == "Opened calculator."
    assert calls == 2  # Original + exactly 1 safe recovery retry


def test_agent_loop_never_retries_non_idempotent_tool(tmp_path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    reg = ToolRegistry(
        allowlist={"send_message_by_name", "get_active_window"},
        permission_map={"send_message_by_name": "REVERSIBLE", "get_active_window": "READ"},
        action_logger=ActionLogger(tmp_path / "actions.jsonl"),
        confirmation_gate=ConfirmationGate(lambda *_: False),
        kill_switch=ks,
    )
    calls = 0

    def fail_send(app: str, recipient_name: str, message: str) -> dict:
        nonlocal calls
        calls += 1
        return {"ok": False, "verified": False, **make_failure("header_mismatch", "mismatch")}

    reg.register("get_active_window", "win", lambda: {"ok": True, "title": "Desktop"})
    reg.register("send_message_by_name", "send", fail_send)

    decisions = iter(
        [
            {"tool": "send_message_by_name", "args": {"app": "whatsapp", "recipient_name": "Alex", "message": "hi"}},
            {"done": True, "reply": "Stopped due to mismatch."},
        ]
    )
    loop = AgentLoop(
        config=cfg,
        registry=reg,
        kill_switch=ks,
        latency_logger=LatencyLogger(tmp_path / "lat.jsonl"),
        planner_fn=lambda g, h, o: next(decisions),
    )
    loop.run("message Alex hi")
    assert calls == 1  # NEVER auto-retried!
