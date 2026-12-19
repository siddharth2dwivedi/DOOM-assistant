"""Global kill switch that cancels active tools, speech, and sessions."""

from __future__ import annotations

import threading
from typing import Callable


class KillSwitch:
    """Thread-safe cancellation flag with optional stop callbacks."""

    def __init__(self, kill_phrase: str = "doom stop") -> None:
        self._event = threading.Event()
        self._callbacks: list[Callable[[], None]] = []
        self._lock = threading.Lock()
        self.kill_phrase = kill_phrase.strip().lower()

    def register_callback(self, callback: Callable[[], None]) -> None:
        """Register a hook (e.g. stop TTS or close Gemini session) fired on trigger."""
        with self._lock:
            self._callbacks.append(callback)

    def trigger(self, reason: str = "kill_switch") -> None:
        """Abort all running work immediately."""
        self._event.set()
        with self._lock:
            callbacks = list(self._callbacks)
        for cb in callbacks:
            try:
                cb()
            except Exception:
                # Never let a failing callback block other stop hooks.
                pass

    def reset(self) -> None:
        """Clear the cancellation flag before starting a new command."""
        self._event.clear()

    @property
    def is_triggered(self) -> bool:
        """Return True if the kill switch is currently active."""
        return self._event.is_set()

    @property
    def event(self) -> threading.Event:
        """Expose the underlying threading.Event for wait() loops."""
        return self._event

    def matches_phrase(self, text: str) -> bool:
        """Check whether spoken/typed text contains the kill phrase."""
        normalized = " ".join(text.lower().strip().split())
        return bool(self.kill_phrase) and self.kill_phrase in normalized
