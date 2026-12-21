"""Local/offline wake-word listener behind config flag (zero cloud streaming before wake).

Privacy guarantees:
- Runs strictly local ONNX inference (openWakeWord) in RAM only.
- Never saves background audio to disk.
- Respects mute/disabled state immediately (stops forwarding audio when muted).
- Enforces configurable cooldown to prevent repeated accidental triggers.
- Reports microphone/permission errors gracefully without crashing.
"""

from __future__ import annotations

import threading
import time
from typing import Callable


class WakeWordListener:
    """Listens locally for the configured wake word only when enabled and unmuted."""

    def __init__(
        self,
        *,
        enabled: bool,
        model_name: str = "hey_jarvis",
        wake_phrase: str = "Hey DOOM",
        threshold: float = 0.5,
        cooldown_seconds: float = 2.0,
        sample_rate: int = 16000,
        on_wake: Callable[[], None],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.model_name = model_name
        self.wake_phrase = wake_phrase
        self.threshold = float(threshold)
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self.sample_rate = int(sample_rate)
        self._on_wake = on_wake
        self._on_error = on_error
        self._muted = False
        self._last_trigger_at = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool) -> None:
        """Disable/re-enable wake-word processing immediately."""
        self._muted = bool(muted)

    def set_enabled(self, enabled: bool) -> bool:
        """Dynamically enable or disable wake-word listening."""
        self.enabled = bool(enabled)
        if not self.enabled:
            self.stop()
            return False
        return self.start()

    def try_trigger(self, score: float, now: float | None = None) -> bool:
        """Check mute, threshold, and cooldown before firing on_wake."""
        if not self.enabled or self._muted:
            return False
        if float(score) < self.threshold:
            return False
        t = time.monotonic() if now is None else now
        if self._last_trigger_at > 0.0 and (t - self._last_trigger_at) < self.cooldown_seconds:
            return False
        self._last_trigger_at = t
        self._on_wake()
        return True

    def start(self) -> bool:
        """Start wake-word thread if enabled. Returns True if actually started."""
        if not self.enabled:
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="doom-wakeword")
        self._thread.start()
        return True

    def stop(self) -> None:
        """Signal the wake-word loop to stop."""
        self._stop.set()

    def _loop(self) -> None:
        try:
            import numpy as np
            import sounddevice as sd
            from openwakeword.model import Model
        except ImportError:
            # Optional dependency not installed; hotkey/click continue working normally.
            return

        try:
            oww = Model(wakeword_models=[self.model_name], inference_framework="onnx")
        except Exception as exc:
            if self._on_error:
                self._on_error(f"Wake-word model error: {exc}")
            return

        def _cb(indata: object, frames: int, time_info: object, status: object) -> None:
            if self._stop.is_set() or self._muted:
                return
            pcm = (np.squeeze(indata) * 32767.0).astype(np.int16)  # type: ignore[arg-type]
            scores = oww.predict(pcm)
            for key, score in scores.items():
                if self.model_name in key and self.try_trigger(float(score)):
                    oww.reset()
                    break

        try:
            with sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=1280,
                callback=_cb,
            ):
                while not self._stop.is_set():
                    self._stop.wait(timeout=0.2)
        except Exception as exc:
            if self._on_error:
                self._on_error(f"Microphone unavailable for wake word: {exc}")
