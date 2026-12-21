"""Optional openWakeWord listener ('hey jarvis' placeholder) behind config flag."""

from __future__ import annotations

import threading
from typing import Callable


class WakeWordListener:
    """Listens for a wake word only when enabled=True in config.yaml.

    Lazy-imports openwakeword and sounddevice so idle RAM stays minimal when disabled.
    """

    def __init__(
        self,
        *,
        enabled: bool,
        model_name: str = "hey_jarvis",
        threshold: float = 0.5,
        sample_rate: int = 16000,
        on_wake: Callable[[], None],
    ) -> None:
        self.enabled = enabled
        self.model_name = model_name
        self.threshold = threshold
        self.sample_rate = sample_rate
        self._on_wake = on_wake
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        """Start wake-word thread if enabled. Returns True if actually started."""
        if not self.enabled:
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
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
            # Optional dependency not installed; hotkey continues working normally.
            return

        oww = Model(wakeword_models=[self.model_name], inference_framework="onnx")
        from pathlib import Path

        target_key = Path(self.model_name).stem.lower()

        def _cb(indata: object, frames: int, time_info: object, status: object) -> None:
            if self._stop.is_set():
                return
            pcm = (np.squeeze(indata) * 32767.0).astype(np.int16)  # type: ignore[arg-type]
            scores = oww.predict(pcm)
            for key, score in scores.items():
                if target_key in key.lower() and float(score) >= self.threshold:
                    self._on_wake()
                    oww.reset()
                    break

        with sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=1280,
            callback=_cb,
        ):
            while not self._stop.is_set():
                self._stop.wait(timeout=0.2)
