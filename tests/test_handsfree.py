"""Unit tests for hands-free silence endpointing and half-duplex echo protection."""

from __future__ import annotations

import time
from pathlib import Path

from doom.brain import DoomBrain
from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.voice.handsfree import HandsFreeVoiceBackend, SilenceEndpointTracker


def test_silence_endpoint_stops_after_configured_silence() -> None:
    tr = SilenceEndpointTracker(
        energy_threshold=0.02,
        silence_seconds=1.5,
        max_listen_seconds=15.0,
        no_speech_timeout_seconds=5.0,
    )
    tr.reset(0.0)
    # Speech starts
    reason, prog = tr.update(0.08, 0.5)
    assert reason is None and prog == 0.0 and tr.speech_started is True
    # 0.75s quiet -> halfway countdown cue
    reason, prog = tr.update(0.002, 1.25)
    assert reason is None and 0.45 <= prog <= 0.55
    # 1.5s quiet -> silence endpoint fires
    reason, prog = tr.update(0.002, 2.0)
    assert reason == "silence" and prog == 1.0


def test_no_speech_timeout_and_max_listen() -> None:
    tr = SilenceEndpointTracker(energy_threshold=0.02, silence_seconds=1.5, max_listen_seconds=4.0, no_speech_timeout_seconds=2.0)
    tr.reset(0.0)
    assert tr.update(0.001, 1.0)[0] is None
    assert tr.update(0.001, 2.1)[0] == "no_speech"

    tr.reset(10.0)
    tr.update(0.09, 10.2)
    assert tr.update(0.09, 14.1)[0] == "max_listen"


def test_half_duplex_ignores_mic_during_speech_and_cooldown(tmp_path: Path) -> None:
    cfg = load_config()
    assert cfg.voice_backend == "handsfree"
    assert cfg.wake_word_enabled is True

    ks = KillSwitch()
    reg = ToolRegistry(set(), {}, ActionLogger(tmp_path / "a.jsonl"), ConfirmationGate(), ks)
    lat = LatencyLogger(tmp_path / "l.jsonl")
    brain = DoomBrain(cfg, reg, ks, lat)
    backend = HandsFreeVoiceBackend(cfg, brain, ks, latency_logger=lat)

    backend._speaking = True
    assert backend.should_ignore_mic_for_command() is True

    backend.stop_speaking()
    assert backend.is_speaking is False
    # Cooldown window immediately after speech still ignores mic
    assert backend.should_ignore_mic_for_command() is True
    assert backend.should_ignore_mic_for_command(now=time.monotonic() + cfg.post_speech_cooldown_seconds + 0.5) is False
