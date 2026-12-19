"""Unit tests for M2/M3/M4 modules (no mic, speaker, or display required)."""

from __future__ import annotations

from pathlib import Path

from doom.brain import DoomBrain
from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.ui import theme
from doom.voice.base import VoiceCallbacks
from doom.voice.fallback import FallbackVoiceBackend
from doom.voice.gemini_live import GeminiLiveBackend
from doom.voice.hotkeys import HotkeyManager
from doom.voice.wakeword import WakeWordListener


def test_wake_word_disabled_by_default() -> None:
    cfg = load_config()
    assert cfg.wake_word_enabled is False
    called = False

    def on_wake() -> None:
        nonlocal called
        called = True

    listener = WakeWordListener(enabled=False, on_wake=on_wake)
    assert listener.start() is False
    assert called is False


def test_live_backend_reports_error_when_key_missing(tmp_path: Path) -> None:
    cfg = load_config()
    no_key_cfg = type(cfg)(**{**cfg.__dict__, "api_key": None})
    errors: list[str] = []
    states: list[str] = []
    ks = KillSwitch()
    reg = ToolRegistry(set(), {}, ActionLogger(tmp_path / "a.jsonl"), ConfirmationGate(), ks)
    backend = GeminiLiveBackend(
        no_key_cfg,
        reg,
        ks,
        callbacks=VoiceCallbacks(on_state=states.append, on_error=errors.append),
        latency_logger=LatencyLogger(tmp_path / "l.jsonl"),
    )
    backend.start_listening()
    assert "error" in states
    assert any("GEMINI_API_KEY" in e for e in errors)


def test_fallback_backend_barge_in_stops_speaking(tmp_path: Path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    reg = ToolRegistry(set(), {}, ActionLogger(tmp_path / "a.jsonl"), ConfirmationGate(), ks)
    lat = LatencyLogger(tmp_path / "l.jsonl")
    brain = DoomBrain(cfg, reg, ks, lat)
    backend = FallbackVoiceBackend(cfg, brain, ks, latency_logger=lat)
    backend._speaking = True
    backend.stop_speaking()
    assert backend.is_speaking is False


def test_hotkey_manager_stores_config() -> None:
    hk = HotkeyManager("<ctrl>+<alt>+<space>", "<ctrl>+<alt>+<esc>", lambda: None, lambda: None)
    assert hk.ptt_hotkey == "<ctrl>+<alt>+<space>"
    assert hk.kill_hotkey == "<ctrl>+<alt>+<esc>"


def test_theme_palette_matches_spec() -> None:
    assert theme.VOID == "#070B09"
    assert theme.PANEL == "#111A16"
    assert theme.GUNMETAL == "#1E2A25"
    assert theme.STEEL == "#9AA8A3"
    assert theme.TEXT == "#E6EEEA"
    assert theme.EMERALD == "#19B36B"
    assert theme.GLOW == "#3DFF9A"
    assert theme.GOLD == "#C9A227"
    assert theme.DANGER == "#D64545"
    assert set(["idle", "listening", "thinking", "speaking", "error", "confirm"]).issubset(theme.STATE_COLORS.keys())
