"""Strict push-to-talk hybrid voice backend: STT (Groq / local) -> DoomBrain -> local TTS.

Rules:
- Mic opens ONLY while push-to-talk is toggled ON (no VAD, no auto-restart loop).
- NO spoken status phrases (never says "I am listening" or similar).
- Audio stays strictly in memory (io.BytesIO WAV) and is never written to disk.
"""

from __future__ import annotations

import io
import threading
import time
import wave
from typing import Any

from doom.brain import DoomBrain
from doom.config import DoomConfig
from doom.killswitch import KillSwitch
from doom.logger import LatencyLogger
from doom.voice.base import VoiceBackend, VoiceCallbacks
from doom.voice.fallback import _speak_sapi


def _pcm_to_wav_bytes(pcm_int16: Any, sample_rate: int) -> bytes:
    """Encode 1D int16 PCM numpy array into in-memory WAV bytes (no disk write)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_int16.tobytes())
    return buf.getvalue()


def _friendly_groq_error(exc: Exception) -> str:
    """Turn a Groq API exception into a short one-line user-friendly message."""
    status = getattr(exc, "status_code", None)
    msg = str(exc).lower()
    if status == 401 or "invalid api key" in msg or "authentication" in msg:
        return "Groq API key is invalid. Check GROQ_API_KEY in .env."
    if status == 429 or "rate limit" in msg:
        return "Groq rate limit reached (HTTP 429). Wait a few seconds and try again."
    if status == 404 or "model_not_found" in msg or "does not exist" in msg:
        return "Groq STT model not found. Check groq_whisper_model in config.yaml."
    if any(tok in msg for tok in ("connection", "timeout", "timed out", "network", "dns", "connect")):
        return "Groq network error. Check your internet connection."
    first_line = str(exc).splitlines()[0][:100]
    return f"Groq STT failed: {first_line}"


def trim_silence(audio_float32: Any, threshold: float = 0.01) -> Any:
    """Trim leading and trailing silence in memory to speed up STT upload."""
    import numpy as np

    arr = np.asarray(audio_float32).squeeze()
    if arr.size == 0:
        return arr
    active = np.where(np.abs(arr) >= threshold)[0]
    if active.size == 0:
        return arr[: min(arr.size, 1600)]
    start = max(0, int(active[0]) - 800)
    end = min(arr.size, int(active[-1]) + 1600)
    return arr[start:end]


class HybridVoiceBackend(VoiceBackend):
    """Toggle push-to-talk: press once to record, press again to stop and process."""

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

        self._recording = False
        self._speaking = False
        self._stop_record = threading.Event()
        self._stop_speech = threading.Event()
        self._worker: threading.Thread | None = None
        self._whisper: Any | None = None
        self._groq_client: Any | None = None

        self.kill_switch.register_callback(self.close_session)

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    @property
    def is_recording(self) -> bool:
        return self._recording

    def start_listening(self) -> None:
        """Toggle PTT: stop speaking if speaking; stop recording if recording; else start."""
        if self._speaking:
            self.stop_speaking()
            return

        if self._recording:
            self._stop_record.set()
            return

        if self._worker and self._worker.is_alive():
            return

        self.kill_switch.reset()
        self._stop_record.clear()
        self._stop_speech.clear()
        self._recording = True
        self._worker = threading.Thread(target=self._run_turn, daemon=True)
        self._worker.start()

    def stop_speaking(self) -> None:
        """Interrupt active TTS immediately with no spoken status phrase."""
        self._stop_speech.set()
        self._speaking = False
        self.callbacks.on_state("idle")

    def close_session(self) -> None:
        """Abort recording and speech immediately."""
        self._stop_record.set()
        self._stop_speech.set()
        self._recording = False
        self._speaking = False
        self.callbacks.on_state("idle")

    def _get_groq_client(self) -> Any:
        """Reuse one HTTP keep-alive Groq client across turns to cut TLS handshake lag."""
        if self._groq_client is None:
            from groq import Groq

            self._groq_client = Groq(api_key=self.config.groq_api_key)
        return self._groq_client

    def _transcribe_groq(self, wav_bytes: bytes) -> str:
        """Transcribe in-memory WAV via Groq Whisper API (with 1 automatic retry)."""
        client = self._get_groq_client()
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                result = client.audio.transcriptions.create(
                    file=("audio.wav", wav_bytes, "audio/wav"),
                    model=self.config.groq_whisper_model,
                    response_format="text",
                )
                return str(result).strip()
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(0.2)
        raise last_exc or RuntimeError("Groq transcription failed.")

    def _transcribe_local(self, audio_float32: Any) -> str:
        """Fallback local transcription using lazy-loaded faster-whisper."""
        if self._whisper is None:
            from faster_whisper import WhisperModel

            self._whisper = WhisperModel("base", device="cpu", compute_type="int8")
        segments, _ = self._whisper.transcribe(audio_float32, beam_size=1)
        return " ".join(seg.text.strip() for seg in segments).strip()

    def _transcribe(self, audio_float32: Any, wav_bytes: bytes) -> tuple[str, str]:
        """Try Groq Whisper first; never mention faster-whisper unless stt_provider=='local'."""
        provider = self.config.stt_provider
        if provider == "local":
            return self._transcribe_local(audio_float32), "faster_whisper"
        if not self.config.groq_api_key:
            raise RuntimeError("GROQ_API_KEY is missing in .env.")
        try:
            return self._transcribe_groq(wav_bytes), "groq_whisper"
        except Exception as groq_exc:
            friendly = _friendly_groq_error(groq_exc)
            self.latency_logger.log("groq_stt_error", {}, 0.0)
            raise RuntimeError(friendly) from groq_exc

    def _run_turn(self) -> None:
        import numpy as np
        import sounddevice as sd

        stages: dict[str, float] = {}
        chunks: list[Any] = []
        sample_rate = self.config.sample_rate
        max_sec = float(self.config.max_record_seconds)

        self.callbacks.on_state("listening")
        t_rec = time.perf_counter()

        def _cb(indata: Any, frames: int, time_info: Any, status: Any) -> None:
            if self._stop_record.is_set() or self.kill_switch.is_triggered:
                return
            chunks.append(indata.copy())
            level = float(np.sqrt(np.mean(indata[:, 0] ** 2))) if frames else 0.0
            self.callbacks.on_level(min(1.0, level * 8.0))

        try:
            with sd.InputStream(
                samplerate=sample_rate,
                channels=1,
                dtype="float32",
                blocksize=1024,
                callback=_cb,
            ):
                deadline = time.monotonic() + max_sec
                while not self._stop_record.is_set() and not self.kill_switch.is_triggered:
                    if time.monotonic() >= deadline:
                        break
                    self._stop_record.wait(timeout=0.05)
        except Exception as exc:
            self._recording = False
            self.callbacks.on_state("error")
            self.callbacks.on_error(f"Mic error: {exc}")
            return
        finally:
            self._recording = False
            stages["record"] = (time.perf_counter() - t_rec) * 1000.0

        if self.kill_switch.is_triggered or not chunks:
            self.callbacks.on_state("idle")
            return

        # STT stage (starts total latency timer after user finishes speaking)
        t_after_rec = time.perf_counter()
        audio_f32 = trim_silence(np.concatenate(chunks, axis=0).squeeze())
        pcm_i16 = (np.clip(audio_f32, -1.0, 1.0) * 32767.0).astype(np.int16)
        wav_bytes = _pcm_to_wav_bytes(pcm_i16, sample_rate)

        self.callbacks.on_state("thinking")
        try:
            t_stt = time.perf_counter()
            transcript, stt_name = self._transcribe(audio_f32, wav_bytes)
            stages[f"stt_{stt_name}"] = (time.perf_counter() - t_stt) * 1000.0
        except Exception as exc:
            self.callbacks.on_state("error")
            self.callbacks.on_error(str(exc))
            return

        if not transcript or self.kill_switch.is_triggered:
            self.callbacks.on_state("idle")
            return

        self.callbacks.on_transcript(transcript)

        # Brain stage (fast path -> Gemini text function calling)
        t_brain = time.perf_counter()
        reply = self.brain.handle_text(transcript)
        stages["brain"] = (time.perf_counter() - t_brain) * 1000.0
        self.callbacks.on_reply(reply)

        if self.kill_switch.is_triggered:
            self.callbacks.on_state("idle")
            return

        # Local TTS stage (speak immediately; log time_to_first_audio separately from total playback)
        self._speaking = True
        self._stop_speech.clear()
        self.callbacks.on_state("speaking")
        try:
            t_tts = time.perf_counter()
            import comtypes.client

            voice = comtypes.client.CreateObject("SAPI.SpVoice")
            voice.Speak(reply, 1)  # SVSFlagsAsync
            stages["time_to_first_audio_ms"] = (time.perf_counter() - t_after_rec) * 1000.0
            while not self._stop_speech.is_set():
                if voice.Status.RunningState == 1:
                    break
                time.sleep(0.04)
            if self._stop_speech.is_set():
                voice.Speak("", 2)
            stages["tts_total_ms"] = (time.perf_counter() - t_tts) * 1000.0
        finally:
            self._speaking = False
            total_ms = (time.perf_counter() - t_after_rec) * 1000.0
            self.latency_logger.log("hybrid_voice", stages, total_ms)
            self.callbacks.on_state("idle")
