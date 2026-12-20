"""Unit tests for UI-independent event bus, theme CSS export, and agent HUD events."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from doom.agent import AgentLoop
from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.ui import theme
from doom.ui.events import UIEvent, UIEventBus
from doom.universal_tools import register_universal_tools


def test_event_bus_emits_and_tracks_state() -> None:
    bus = UIEventBus()
    seen: list[UIEvent] = []
    bus.subscribe(seen.append)

    bus.set_state("listening")
    bus.set_level(1.5)  # clamped to 1.0
    bus.set_transcript("open notepad")
    bus.set_step(1, "Step 1: open_app...")
    bus.set_error("sample error")
    bus.set_cursor(120, 240, visible=True)

    assert bus.last_state == "listening"
    assert bus.last_step == "Step 1: open_app..."
    assert [e.kind for e in seen] == ["state", "level", "transcript", "step", "error", "cursor"]
    assert seen[1].data["value"] == 1.0

    bus.unsubscribe(seen.append)
    bus.set_state("idle")
    assert len(seen) == 6


def test_theme_exports_exact_palette_css_vars() -> None:
    css = theme.to_css_vars()
    assert css["--void"] == "#070B09"
    assert css["--panel"] == "#111A16"
    assert css["--gunmetal"] == "#1E2A25"
    assert css["--steel"] == "#9AA8A3"
    assert css["--text"] == "#E6EEEA"
    assert css["--emerald"] == "#19B36B"
    assert css["--glow"] == "#3DFF9A"
    assert css["--gold"] == "#C9A227"
    assert css["--danger"] == "#D64545"


def test_agent_loop_emits_step_events_to_bus(tmp_path: Path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    gate = ConfirmationGate()
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)
    register_universal_tools(reg, cfg, gate)
    lat = LatencyLogger(tmp_path / "l.jsonl")
    bus = UIEventBus()
    events: list[UIEvent] = []
    bus.subscribe(events.append)

    calls = {"n": 0}

    def planner(g, h, o):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"tool": "get_active_window", "args": {}}
        return {"done": True, "reply": "Done."}

    agent = AgentLoop(cfg, reg, ks, lat, planner_fn=planner, event_bus=bus)
    with patch("doom.universal_tools._get_foreground_title", return_value="Desktop"):
        reply = agent.run("check window")

    assert reply == "Done."
    assert any(e.kind == "step" and "Step 1" in e.data.get("text", "") for e in events)
    assert any(e.kind == "state" and e.data.get("value") == "thinking" for e in events)
