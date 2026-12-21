"""Hands-free voice backend: local wake word -> silence endpointing -> Groq STT -> brain -> TTS.

Privacy & echo rules:
- Idle: ONLY local openWakeWord runs (audio stays in memory; zero cloud traffic before wake).
- Half-duplex: while DOOM is speaking (+ short cooldown), mic commands are ignored.
  Only wake word or Esc-twice interrupts speech.
- Never enables Gemini Live automatic voice activity detection.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from doom.brain import DoomBrain
from doom.config import DoomConfig
from doom.killswitch import KillSwitch
from doom.logger import LatencyLogger
from doom.voice.base import VoiceBackend, VoiceCallbacks
from doom.voice.hybrid import HybridVoiceBackend, _pcm_to_wav_bytes


class SilenceEndpointTracker:
    """Pure energy-based end-of-speech tracker (easy to unit test with mocked RMS)."""

    def __init__(
        self,
        *,
        energy_threshold: float = 0.015,
        silence_seconds: float = 1.5,
        max_listen_seconds: float = 15.0,
        no_speech_timeout_seconds: float = 5.0,
    ) -> None:
        self.energy_threshold = energy_threshold
        self.silence_seconds = silence_seconds
        self.max_listen_seconds = max_listen_seconds
        self.no_speech_timeout_seconds = no_speech_timeout_seconds

        self.speech_started = False
        self.started_at = 0.0
        self.last_speech_at = 0.0

    def reset(self, now: float) -> None:
        self.speech_started = False
        self.started_at = now
        self.last_speech_at = now

    def update(self, rms: float, now: float) -> tuple[str | None, float]:
        """Feed one chunk RMS energy. Returns (stop_reason_or_None, silence_progress 0..1)."""
        elapsed = now - self.started_at
        if elapsed >= self.max_listen_seconds:
            return "max_listen", 1.0

        if rms >= self.energy_threshold:
            self.speech_started = True
            self.last_speech_at = now
            return None, 0.0

        if not self.speech_started:
            if elapsed >= self.no_speech_timeout_seconds:
                return "no_speech", 1.0
            return None, 0.0

        quiet = now - self.last_speech_at
        progress = min(1.0, quiet / max(0.1, self.silence_seconds))
        if quiet >= self.silence_seconds:
            return "silence", 1.0
        return None, progress


class HandsFreeVoiceBackend(VoiceBackend):
    """Wake-word triggered hands-free backend with half-duplex echo protection."""

    def __init__(
        self,
        config: DoomConfig,
        brain: DoomBrain,
        kill_switch: KillSwitch,
        callbacks: VoiceCallbacks | None = None,
        latency_logger: LatencyLogger | None = None,
        event_bus: Any | None = None,
    ) -> None:
        self.config = config
        self.brain = brain
        self.kill_switch = kill_switch
        self.callbacks = callbacks or VoiceCallbacks()
        self.latency_logger = latency_logger or LatencyLogger()
        self.event_bus = event_bus

        self._hybrid = HybridVoiceBackend(config, brain, kill_switch, callbacks, latency_logger)
        self._listening = False
        self._speaking = False
        self._muted = False
        self._cooldown_until = 0.0
        self._stop_listen = threading.Event()
        self._stop_speech = threading.Event()
        self._worker: threading.Thread | None = None

        self.kill_switch.register_callback(self.close_session)

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    @property
    def is_muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool) -> None:
        """Complete microphone-off mode: stops listening and refuses new recordings."""
        self._muted = bool(muted)
        if self._muted:
            self._stop_listen.set()
            self._listening = False
            self.callbacks.on_state("sleep")
        else:
            self.callbacks.on_state("idle")

    def should_ignore_mic_for_command(self, now: float | None = None) -> bool:
        """Half-duplex echo protection: ignore mic during speech and short cooldown."""
        t = time.monotonic() if now is None else now
        return self._speaking or t < self._cooldown_until

    def start_listening(self) -> None:
        """Triggered by wake word, click, or optional hotkey fallback."""
        if self._muted:
            self.callbacks.on_state("sleep")
            return
        if self._speaking:
            self.stop_speaking()
            return
        if self._listening or (self._worker and self._worker.is_alive()):
            return
        if time.monotonic() < self._cooldown_until:
            return

        self.kill_switch.reset()
        self._stop_listen.clear()
        self._stop_speech.clear()
        self._listening = True
        self._worker = threading.Thread(target=self._run_turn, daemon=True, name="doom-handsfree")
        self._worker.start()

    def stop_speaking(self) -> None:
        self._stop_speech.set()
        self._speaking = False
        self._cooldown_until = time.monotonic() + self.config.post_speech_cooldown_seconds
        self.callbacks.on_state("idle")

    def close_session(self) -> None:
        self._stop_listen.set()
        self._stop_speech.set()
        self._listening = False
        self._speaking = False
        self.callbacks.on_state("idle")

    def _emit_silence(self, progress: float) -> None:
        if self.event_bus is not None and hasattr(self.event_bus, "set_silence_progress"):
            self.event_bus.set_silence_progress(progress)

    def _run_turn(self) -> None:
        import numpy as np
        import sounddevice as sd

        stages: dict[str, float] = {}
        chunks: list[Any] = []
        sr = self.config.sample_rate
        tracker = SilenceEndpointTracker(
            energy_threshold=self.config.energy_threshold,
            silence_seconds=self.config.silence_seconds,
            max_listen_seconds=self.config.max_listen_seconds,
            no_speech_timeout_seconds=self.config.no_speech_timeout_seconds,
        )
        stop_reason = {"why": ""}

        # Brief soft expanding wake glow before active listening waves.
        self.callbacks.on_state("wake")
        time.sleep(0.18)
        self.callbacks.on_state("listening")
        self._emit_silence(0.0)

        t_rec = time.perf_counter()
        tracker.reset(time.monotonic())

        def _cb(indata: Any, frames: int, time_info: Any, status: Any) -> None:
            if self._stop_listen.is_set() or self.kill_switch.is_triggered:
                return
            if self.should_ignore_mic_for_command():
                return
            rms = float(np.sqrt(np.mean(indata[:, 0] ** 2))) if frames else 0.0
            self.callbacks.on_level(min(1.0, rms * 10.0))
            reason, progress = tracker.update(rms, time.monotonic())
            self._emit_silence(progress)
            if tracker.speech_started:
                chunks.append(indata.copy())
            if reason is not None:
                stop_reason["why"] = reason
                self._stop_listen.set()

        try:
            with sd.InputStream(samplerate=sr, channels=1, dtype="float32", blocksize=1024, callback=_cb):
                while not self._stop_listen.is_set() and not self.kill_switch.is_triggered:
                    self._stop_listen.wait(timeout=0.05)
        except Exception as exc:
            self._listening = False
            self.callbacks.on_state("error")
            self.callbacks.on_error(f"Mic error: {exc}")
            return
        finally:
            self._listening = False
            stages["record"] = (time.perf_counter() - t_rec) * 1000.0

        self._emit_silence(0.0)
        if self.kill_switch.is_triggered or stop_reason["why"] == "no_speech" or not chunks:
            self.callbacks.on_state("idle")
            return

        t_after_rec = time.perf_counter()
        audio_f32 = np.concatenate(chunks, axis=0).squeeze()
        pcm_i16 = (np.clip(audio_f32, -1.0, 1.0) * 32767.0).astype(np.int16)
        wav_bytes = _pcm_to_wav_bytes(pcm_i16, sr)

        self.callbacks.on_state("thinking")
        try:
            t_stt = time.perf_counter()
            transcript, stt_name = self._hybrid._transcribe(audio_f32, wav_bytes)
            stages[f"stt_{stt_name}"] = (time.perf_counter() - t_stt) * 1000.0
        except Exception as exc:
            self.callbacks.on_state("error")
            self.callbacks.on_error(str(exc))
            return

        if not transcript or self.kill_switch.is_triggered:
            self.callbacks.on_state("idle")
            return

        self.callbacks.on_transcript(transcript)
        t_brain = time.perf_counter()
        reply = self.brain.handle_text(transcript)
        stages["brain"] = (time.perf_counter() - t_brain) * 1000.0
        self.callbacks.on_reply(reply)

        if self.kill_switch.is_triggered:
            self.callbacks.on_state("idle")
            return

        self._speaking = True
        self._stop_speech.clear()
        self.callbacks.on_state("speaking")
        try:
            t_tts = time.perf_counter()
            import comtypes.client

            voice = comtypes.client.CreateObject("SAPI.SpVoice")
            voice.Speak(reply, 1)
            stages["time_to_first_audio_ms"] = (time.perf_counter() - t_after_rec) * 1000.0
            tick = 0
            while not self._stop_speech.is_set():
                if voice.Status.RunningState == 1:
                    break
                tick += 1
                self.callbacks.on_level(0.35 + 0.5 * abs((tick % 6) - 3) / 3.0)
                time.sleep(0.04)
            if self._stop_speech.is_set():
                voice.Speak("", 2)
            stages["tts_total_ms"] = (time.perf_counter() - t_tts) * 1000.0
        finally:
            self._speaking = False
            self._cooldown_until = time.monotonic() + self.config.post_speech_cooldown_seconds
            self.latency_logger.log("handsfree_voice", stages, (time.perf_counter() - t_after_rec) * 1000.0)
            self.callbacks.on_state("success" if not self.kill_switch.is_triggered else "idle")
