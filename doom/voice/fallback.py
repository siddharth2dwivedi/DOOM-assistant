"""Fallback voice backend: local faster-whisper (lazy) -> DoomBrain -> Windows SAPI TTS.

Audio is captured in memory only and never written to disk.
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


def _speak_sapi(text: str, stop_event: threading.Event) -> None:
    """Speak text offline using Windows built-in SAPI via comtypes."""
    import comtypes.client

    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    # Flag 1 = SVSFlagsAsync so we can purge immediately on barge-in / kill switch.
    voice.Speak(text, 1)
    while not stop_event.is_set():
        if voice.Status.RunningState == 1:  # SRSEDone
            break
        time.sleep(0.05)
    if stop_event.is_set():
        # Flag 2 = SVSFPurgeBeforeSpeak stops current speech immediately.
        voice.Speak("", 2)


class FallbackVoiceBackend(VoiceBackend):
    """Push-to-talk local STT + DoomBrain + offline Windows SAPI TTS."""

    def __init__(
        self,
        config: DoomConfig,
        brain: DoomBrain,
        kill_switch: KillSwitch,
        callbacks: VoiceCallbacks | None = None,
        latency_logger: LatencyLogger | None = None,
    ) -> None:
        self.config = config
        self.brain = brain
        self.kill_switch = kill_switch
        self.callbacks = callbacks or VoiceCallbacks()
        self.latency_logger = latency_logger or LatencyLogger()
        self._whisper: Any | None = None
        self._speaking = False
        self._stop_speech = threading.Event()
        self._worker: threading.Thread | None = None

        self.kill_switch.register_callback(self.close_session)

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def _get_whisper(self) -> Any:
        """Lazy-load faster-whisper only if fallback mode is actually used."""
        if self._whisper is None:
            from faster_whisper import WhisperModel

            self._whisper = WhisperModel("base", device="cpu", compute_type="int8")
        return self._whisper

    def start_listening(self) -> None:
        """Record one short utterance in memory, transcribe, dispatch, and speak."""
        if self._speaking:
            self.stop_speaking()
        if self._worker and self._worker.is_alive():
            return
        self.kill_switch.reset()
        self._stop_speech.clear()
        self._worker = threading.Thread(target=self._run_once, daemon=True)
        self._worker.start()

    def stop_speaking(self) -> None:
        """Interrupt Windows SAPI TTS immediately."""
        self._stop_speech.set()
        self._speaking = False

    def close_session(self) -> None:
        """Cancel active speech and mark idle."""
        self.stop_speaking()
        self.callbacks.on_state("idle")

    def _run_once(self) -> None:
        import numpy as np
        import sounddevice as sd

        stages: dict[str, float] = {}
        t_total = time.perf_counter()
        self.callbacks.on_state("listening")

        # Record up to 5 seconds strictly in RAM.
        sample_rate = self.config.sample_rate
        duration_s = 5.0
        try:
            t_rec = time.perf_counter()
            audio = sd.rec(int(duration_s * sample_rate), samplerate=sample_rate, channels=1, dtype="float32")
            sd.wait()
            stages["record"] = (time.perf_counter() - t_rec) * 1000.0
        except Exception as exc:
            self.callbacks.on_state("error")
            self.callbacks.on_error(f"Microphone error: {exc}")
            return

        if self.kill_switch.is_triggered:
            self.callbacks.on_state("idle")
            return

        self.callbacks.on_state("thinking")
        try:
            t_stt = time.perf_counter()
            model = self._get_whisper()
            segments, _ = model.transcribe(np.squeeze(audio), beam_size=1)
            transcript = " ".join(seg.text.strip() for seg in segments).strip()
            stages["stt"] = (time.perf_counter() - t_stt) * 1000.0
        except ImportError:
            self.callbacks.on_state("error")
            self.callbacks.on_error("Fallback STT requires faster-whisper (not installed yet).")
            return
        except Exception as exc:
            self.callbacks.on_state("error")
            self.callbacks.on_error(f"Transcription error: {exc}")
            return

        if not transcript:
            self.callbacks.on_state("idle")
            return

        self.callbacks.on_transcript(transcript)
        reply = self.brain.handle_text(transcript)
        self.callbacks.on_reply(reply)

        if self.kill_switch.is_triggered:
            self.callbacks.on_state("idle")
            return

        self._speaking = True
        self._stop_speech.clear()
        self.callbacks.on_state("speaking")
        try:
            t_tts = time.perf_counter()
            _speak_sapi(reply, self._stop_speech)
            stages["tts"] = (time.perf_counter() - t_tts) * 1000.0
        finally:
            self._speaking = False
            self.latency_logger.log("fallback_voice", stages, (time.perf_counter() - t_total) * 1000.0)
            self.callbacks.on_state("idle")
