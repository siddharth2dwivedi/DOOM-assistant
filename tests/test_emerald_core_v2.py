"""Tests for MK1 Emerald Core 3D WebGL Reactor, audio-reactive hooks, and WakeWord privacy."""

from __future__ import annotations

from pathlib import Path

from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.ui import theme
from doom.ui.events import UIEventBus
from doom.ui.hud import DoomHud
from doom.voice.handsfree import HandsFreeVoiceBackend
from doom.voice.wakeword import WakeWordListener


def test_mk1_theme_tokens_present() -> None:
    css = theme.to_css_vars()
    for token in ("--copper", "--bronze", "--crystal", "--titanium", "--gunmetal", "--emerald", "--glow"):
        assert token in css


def test_hud_html_has_mk1_3d_geometry_sfx_and_settings() -> None:
    html = (Path(__file__).resolve().parent.parent / "doom" / "ui" / "hud.html").read_text(encoding="utf-8")
    for symbol in (
        'getContext("webgl"',
        "makeCoilBank",
        "makeHexBolts",
        "makeCrystalDome",
        "plasmaOuter",
        "plasmaInner",
        "triFrameOuter",
        "triFrameInner",
        "triCore",
        "AudioContext",
        "settingsPanel",
        "cmdInput",
        "chipWake",
        "chipSfx",
        "chipMotion",
    ):
        assert symbol in html
    # Strictly offline (zero external CDN URLs)
    assert "https://" not in html
    assert "http://" not in html


def test_wake_word_cooldown_mute_and_disabled() -> None:
    fired: list[int] = []
    ww = WakeWordListener(
        enabled=True,
        wake_phrase="Hey DOOM",
        threshold=0.5,
        cooldown_seconds=2.0,
        on_wake=lambda: fired.append(1),
    )
    # Below threshold -> ignored
    assert ww.try_trigger(0.3, now=10.0) is False
    # Above threshold -> fires
    assert ww.try_trigger(0.8, now=10.0) is True
    # Inside cooldown -> blocked
    assert ww.try_trigger(0.9, now=11.0) is False
    # After cooldown -> fires again
    assert ww.try_trigger(0.9, now=12.5) is True
    # Muted -> blocked completely
    ww.set_muted(True)
    assert ww.try_trigger(0.95, now=20.0) is False
    # Disabled -> blocked completely
    ww.set_muted(False)
    ww.enabled = False
    assert ww.try_trigger(0.95, now=25.0) is False
    assert len(fired) == 2


def test_handsfree_mute_blocks_listening_and_sets_sleep() -> None:
    cfg = load_config()
    states: list[str] = []
    from doom.voice.base import VoiceCallbacks

    cb = VoiceCallbacks(on_state=states.append)
    backend = HandsFreeVoiceBackend(cfg, brain=None, kill_switch=KillSwitch(), callbacks=cb)  # type: ignore[arg-type]
    backend.set_muted(True)
    assert backend.is_muted is True
    assert states[-1] == "sleep"
    backend.start_listening()
    assert states[-1] == "sleep"
    backend.set_muted(False)
    assert backend.is_muted is False
    assert states[-1] == "idle"


def test_hud_settings_bridge_callbacks() -> None:
    bus = UIEventBus()
    wake_states: list[bool] = []
    submitted: list[str] = []
    hud = DoomHud(bus)
    hud._on_set_wake_enabled = wake_states.append
    hud._on_submit_text = submitted.append
    hud._handle_set_wake_enabled(False)
    assert wake_states == [False]
    hud._on_submit_text("what time is it")
    assert submitted == ["what time is it"]
