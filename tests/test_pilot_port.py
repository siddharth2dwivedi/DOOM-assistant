"""Unit tests for OpenUltron Pilot patterns ported to DOOM (Apache-2.0 credited)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from doom.agent import AgentLoop, MAX_SCREENSHOTS_PER_RUN
from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.stop_watch import StopWatcher
from doom.universal_tools import _click_with_recovery, _match_element, register_universal_tools


def test_stop_watcher_detects_mouse_move() -> None:
    watcher = StopWatcher(moved_px=40)
    with patch("doom.stop_watch._cursor_pos", return_value=(100, 100)):
        watcher.mark_cursor()
        assert watcher.check_stopped() == ""
    with patch("doom.stop_watch._cursor_pos", return_value=(160, 100)):
        reason = watcher.check_stopped()
        assert "mouse" in reason.lower()
    watcher.close()


def test_fuzzy_element_match_and_click_recovery() -> None:
    class FakeInfo:
        def __init__(self, name: str, auto_id: str = "") -> None:
            self.name = name
            self.automation_id = auto_id

    class FakeElem:
        def __init__(self, name: str, fail_invoke: bool = False) -> None:
            self.element_info = FakeInfo(name)
            self.clicked = False
            self.fail_invoke = fail_invoke

        def scroll_into_view(self) -> None:
            pass

        def invoke(self) -> None:
            if self.fail_invoke:
                raise RuntimeError("invoke unsupported")
            self.clicked = True

        def click_input(self) -> None:
            self.clicked = True

    class FakeWin:
        def __init__(self, elems):
            self._elems = elems

        def descendants(self):
            return self._elems

    target = FakeElem("Equals", fail_invoke=True)
    win = FakeWin([FakeElem("Clear"), target, FakeElem("Plus")])

    found = _match_element(win, "Equal", "")
    assert found is target
    assert _click_with_recovery(found) is True
    assert target.clicked is True


def test_agent_loop_enforces_screenshot_cap(tmp_path: Path) -> None:
    cfg = load_config()
    cfg = type(cfg)(**{**cfg.__dict__, "agent_max_steps": 12, "agent_max_gemini_requests": 12})
    ks = KillSwitch()
    gate = ConfirmationGate()
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)
    register_universal_tools(reg, cfg, gate)
    lat = LatencyLogger(tmp_path / "l.jsonl")

    agent = AgentLoop(cfg, reg, ks, lat, planner_fn=lambda g, h, o: {"tool": "screenshot_observe", "args": {}})
    with patch("doom.universal_tools._get_foreground_title", return_value="Desktop"):
        with patch.object(reg, "dispatch", return_value={"ok": True, "title": "Desktop", "sensitive": False}):
            reply = agent.run("keep taking screenshots")
    assert MAX_SCREENSHOTS_PER_RUN == 8
    assert "screenshot limit" in reply.lower()


def test_type_text_press_enter_gates_chat_send(tmp_path: Path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    gate = ConfirmationGate(confirm_fn=lambda name, args: False)
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)
    register_universal_tools(reg, cfg, gate)

    with patch("doom.universal_tools._get_foreground_title", return_value="WhatsApp"):
        res = reg.dispatch("type_text", {"text": "hi", "press_enter": True})
    assert res["ok"] is False
    assert "cancelled" in res["error"].lower()


def test_agent_loop_3_step_plan_preserves_ui_elements_in_history(tmp_path: Path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    gate = ConfirmationGate()
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)
    register_universal_tools(reg, cfg, gate)
    lat = LatencyLogger(tmp_path / "l.jsonl")

    seen_histories: list[list[dict]] = []

    def fake_dispatch(tool_name, args=None, **kwargs):
        if tool_name == "get_active_window":
            return {"ok": True, "title": "Calculator", "sensitive": False}
        if tool_name == "list_ui_elements":
            return {"ok": True, "elements": [{"name": "Display is 42", "role": "Text", "id": "CalculatorResults"}]}
        return {"ok": True, "message": "Typed '12+30=' into 'Calculator'."}

    def planner(goal, history, obs):
        seen_histories.append(list(history))
        if len(history) == 0:
            return {"tool": "type_text", "args": {"text": "12+30="}}
        if len(history) == 1:
            return {"tool": "list_ui_elements", "args": {"window_title": "Calculator"}}
        return {"done": True, "reply": "The result is 42."}

    agent = AgentLoop(cfg, reg, ks, lat, planner_fn=planner)
    with patch.object(reg, "dispatch", side_effect=fake_dispatch):
        reply = agent.run("open Calculator and compute 12 plus 30")

    assert reply == "The result is 42."
    assert len(seen_histories) == 3
    # Verify step 2's UIA element list reached step 3's planner history (model is not blind)
    assert "Display is 42" in seen_histories[2][-1]["data"]
