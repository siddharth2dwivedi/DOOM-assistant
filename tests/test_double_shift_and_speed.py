"""Unit tests for Double Shift detector, silence trimming, and Groq STT error/retry paths."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

from doom.brain import DoomBrain
from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.voice.double_shift import DoubleShiftDetector
from doom.voice.hybrid import HybridVoiceBackend, trim_silence


def test_double_shift_clean_double_tap_triggers() -> None:
    d = DoubleShiftDetector(target_key="either", double_tap_ms=350, max_tap_hold_ms=250, cooldown_ms=600)
    d.on_shift_press("left", 1.00)
    assert d.on_shift_release("left", 1.08) is False
    d.on_shift_press("right", 1.25)
    assert d.on_shift_release("right", 1.32) is True


def test_double_shift_ignores_combos_hold_letter_between_repeat_and_cooldown() -> None:
    d = DoubleShiftDetector(target_key="either", double_tap_ms=350, max_tap_hold_ms=250, cooldown_ms=600)

    # Shift+A (combo) does not trigger
    d.on_shift_press("left", 1.00)
    d.on_other_key()
    assert d.on_shift_release("left", 1.10) is False
    d.on_shift_press("left", 1.20)
    assert d.on_shift_release("left", 1.25) is False

    # Held Shift (> 250 ms) does not trigger
    d.on_shift_press("left", 2.00)
    assert d.on_shift_release("left", 2.40) is False
    d.on_shift_press("left", 2.50)
    assert d.on_shift_release("left", 2.55) is False

    # Tap - letter - tap resets count
    d.on_shift_press("left", 3.00)
    assert d.on_shift_release("left", 3.05) is False
    d.on_other_key()
    d.on_shift_press("left", 3.15)
    assert d.on_shift_release("left", 3.20) is False

    # Auto-repeat press while held is ignored
    d.on_shift_press("left", 4.00)
    d.on_shift_press("left", 4.05)
    assert d.on_shift_release("left", 4.10) is False

    # Trigger then cooldown blocks immediate 3rd tap
    d.on_shift_press("left", 5.00)
    assert d.on_shift_release("left", 5.05) is False
    d.on_shift_press("left", 5.15)
    assert d.on_shift_release("left", 5.20) is True
    d.on_shift_press("left", 5.30)
    assert d.on_shift_release("left", 5.35) is False
    d.on_shift_press("left", 5.45)
    assert d.on_shift_release("left", 5.50) is False


def test_trim_silence_shortens_leading_and_trailing_quiet() -> None:
    audio = np.concatenate([
        np.zeros(16000, dtype=np.float32),
        np.full(4000, 0.25, dtype=np.float32),
        np.zeros(16000, dtype=np.float32),
    ])
    trimmed = trim_silence(audio, threshold=0.01)
    assert len(trimmed) < len(audio)
    assert len(trimmed) >= 4000


def test_groq_retries_once_and_never_mentions_faster_whisper(tmp_path: Path) -> None:
    cfg = load_config()
    cfg_key = type(cfg)(**{**cfg.__dict__, "groq_api_key": "fake", "stt_provider": "auto"})
    ks = KillSwitch()
    reg = ToolRegistry(set(), {}, ActionLogger(tmp_path / "a.jsonl"), ConfirmationGate(), ks)
    lat = LatencyLogger(tmp_path / "l.jsonl")
    brain = DoomBrain(cfg_key, reg, ks, lat)
    backend = HybridVoiceBackend(cfg_key, brain, ks, latency_logger=lat)

    fake_client = MagicMock()
    fake_client.audio.transcriptions.create.side_effect = [RuntimeError("timeout"), "open notepad"]
    backend._groq_client = fake_client
    out, name = backend._transcribe(np.zeros(100, dtype=np.float32), b"wav")
    assert out == "open notepad"
    assert name == "groq_whisper"
    assert fake_client.audio.transcriptions.create.call_count == 2

    # Persistent failure raises real reason, never mentions faster-whisper
    fake_client.audio.transcriptions.create.side_effect = RuntimeError("connection reset")
    with pytest.raises(RuntimeError) as exc_info:
        backend._transcribe(np.zeros(100, dtype=np.float32), b"wav")
    assert "network" in str(exc_info.value).lower()
    assert "faster-whisper" not in str(exc_info.value).lower()
