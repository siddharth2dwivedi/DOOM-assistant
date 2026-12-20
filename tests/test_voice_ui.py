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


def test_auto_voice_falls_back_on_live_failure(tmp_path: Path) -> None:
    from doom.__main__ import AutoVoiceBackend
    from doom.voice.base import VoiceBackend

    class DummyBackend(VoiceBackend):
        def __init__(self) -> None:
            self.listened = 0

        def start_listening(self) -> None:
            self.listened += 1

        def stop_speaking(self) -> None:
            pass

        def close_session(self) -> None:
            pass

        @property
        def is_speaking(self) -> bool:
            return False

    live = DummyBackend()
    fallback = DummyBackend()
    actions: list[str] = []
    states: list[str] = []
    lat_path = tmp_path / "latency.jsonl"
    lat = LatencyLogger(lat_path)

    auto = AutoVoiceBackend(
        live,
        fallback,
        callbacks=VoiceCallbacks(on_action=actions.append, on_state=states.append),
        latency_logger=lat,
    )
    assert auto.active_name == "live"
    auto.start_listening()
    assert live.listened == 1

    # Simulate Live failure (e.g. 1011 keepalive ping timeout)
    auto.handle_live_failure("sent 1011 (internal error) keepalive ping timeout")
    assert auto.active_name == "fallback"
    assert any("fallback" in a.lower() for a in actions)
    auto.start_listening()
    assert fallback.listened == 1

    log_text = lat_path.read_text(encoding="utf-8")
    assert "voice_path_live" in log_text
    assert "voice_path_fallback" in log_text


def test_hybrid_backend_default_and_strict_ptt_toggle(tmp_path: Path) -> None:
    from doom.voice.hybrid import HybridVoiceBackend

    cfg = load_config()
    assert cfg.voice_backend == "hybrid"
    assert cfg.groq_whisper_model == "whisper-large-v3-turbo"

    ks = KillSwitch()
    reg = ToolRegistry(set(), {}, ActionLogger(tmp_path / "a.jsonl"), ConfirmationGate(), ks)
    lat = LatencyLogger(tmp_path / "l.jsonl")
    brain = DoomBrain(cfg, reg, ks, lat)
    backend = HybridVoiceBackend(cfg, brain, ks, latency_logger=lat)

    # Pressing hotkey while recording sets stop flag (strict toggle, no VAD loop).
    backend._recording = True
    backend.start_listening()
    assert backend._stop_record.is_set() is True

    # Pressing hotkey while speaking interrupts speech immediately.
    backend._recording = False
    backend._speaking = True
    backend.start_listening()
    assert backend.is_speaking is False


def test_hybrid_reports_real_groq_error_instead_of_faster_whisper(tmp_path: Path) -> None:
    import pytest
    from unittest.mock import patch
    from doom.voice.hybrid import HybridVoiceBackend, _friendly_groq_error

    cfg = load_config()
    cfg_with_key = type(cfg)(**{**cfg.__dict__, "groq_api_key": "fake_key", "stt_provider": "auto"})
    ks = KillSwitch()
    reg = ToolRegistry(set(), {}, ActionLogger(tmp_path / "a.jsonl"), ConfirmationGate(), ks)
    lat = LatencyLogger(tmp_path / "l.jsonl")
    brain = DoomBrain(cfg_with_key, reg, ks, lat)
    backend = HybridVoiceBackend(cfg_with_key, brain, ks, latency_logger=lat)

    class AuthError(Exception):
        status_code = 401

    assert "invalid" in _friendly_groq_error(AuthError("Invalid API key")).lower()

    with patch.object(backend, "_transcribe_groq", side_effect=AuthError("Invalid API key")):
        with patch.object(backend, "_transcribe_local", side_effect=ImportError("No module named faster_whisper")):
            with pytest.raises(RuntimeError) as exc_info:
                backend._transcribe(None, b"wav")
    assert "invalid" in str(exc_info.value).lower()
    assert "faster-whisper" not in str(exc_info.value).lower()
