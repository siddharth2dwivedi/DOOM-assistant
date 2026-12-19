"""Swappable voice backend interface shared by Gemini Live and fallback modes."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable


@dataclass
class VoiceCallbacks:
    """UI and app hooks driven by any voice backend."""

    on_state: Callable[[str], None] = lambda state: None
    on_transcript: Callable[[str], None] = lambda text: None
    on_action: Callable[[str], None] = lambda text: None
    on_reply: Callable[[str], None] = lambda text: None
    on_level: Callable[[float], None] = lambda level: None
    on_error: Callable[[str], None] = lambda msg: None


class VoiceBackend(ABC):
    """Abstract interface so Gemini Live and local STT/TTS remain swappable."""

    @abstractmethod
    def start_listening(self) -> None:
        """Open the mic and start handling a command (or barge-in if speaking)."""

    @abstractmethod
    def stop_speaking(self) -> None:
        """Interrupt active audio output immediately (barge-in / kill switch)."""

    @abstractmethod
    def close_session(self) -> None:
        """Release mic, speaker, and network session."""

    @property
    @abstractmethod
    def is_speaking(self) -> bool:
        """Return True while DOOM is actively outputting speech."""
