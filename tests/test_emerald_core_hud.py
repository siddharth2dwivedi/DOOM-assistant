"""Tests for DOOM Emerald Core 3D WebGL HUD & state machine."""

from __future__ import annotations

from pathlib import Path

from doom.ui import theme
from doom.ui.events import UIEventBus
from doom.ui.hud import DoomHud


def test_theme_exports_emerald_core_tokens_and_labels() -> None:
    css = theme.to_css_vars()
    for key in ("--void", "--panel", "--gunmetal", "--titanium", "--steel", "--emerald", "--glow", "--gold", "--amber", "--danger"):
        assert key in css
    for state, label in (
        ("idle", "STANDBY"),
        ("wake", "DOOM ONLINE"),
        ("listening", "LISTENING..."),
        ("thinking", "PROCESSING..."),
        ("speaking", "SPEAKING..."),
        ("success", "COMPLETE"),
        ("error", "ERROR"),
        ("sleep", "SLEEP"),
        ("confirm", "CONFIRM"),
    ):
        assert theme.STATE_LABELS[state] == label
        assert state in theme.STATE_COLORS


def test_hud_bridge_toggle_listen_and_mute() -> None:
    bus = UIEventBus()
    toggled = []
    muted_events = []
    bus.subscribe(lambda ev: muted_events.append(ev.data.get("value")) if ev.kind == "muted" else None)

    hud = DoomHud(
        bus,
        on_toggle_listen=lambda: toggled.append(True),
        on_toggle_mute=lambda: True,
    )
    hud._handle_toggle_listen()
    assert toggled == [True]
    assert hud._handle_toggle_mute() is True
    assert muted_events == [True]


def test_hud_html_uses_real_offline_webgl_3d_reactor() -> None:
    html = (Path(__file__).resolve().parent.parent / "doom" / "ui" / "hud.html").read_text(encoding="utf-8")
    assert 'getContext("webgl"' in html
    assert "makeTorus" in html
    assert "makeTriangleCore" in html
    assert "makeTriangleFrame" in html
    assert "DOOM ONLINE" in html
    assert "LISTENING..." in html
    assert "PROCESSING..." in html
    assert "SPEAKING..." in html
    # Zero external CDN dependencies (100% offline!)
    assert "https://" not in html
    assert "http://" not in html
