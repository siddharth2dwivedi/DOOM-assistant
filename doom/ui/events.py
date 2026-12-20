"""UI-independent event bus decoupling DOOM's agent/voice backend from any UI toolkit."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class UIEvent:
    """One state or progress event emitted by the agent loop or voice backend."""

    kind: str  # state | transcript | step | reply | level | confirm | error | cursor
    data: dict[str, Any] = field(default_factory=dict)


UIListener = Callable[[UIEvent], None]


class UIEventBus:
    """Thread-safe publish/subscribe hub for HUD/UI updates."""

    def __init__(self) -> None:
        self._listeners: list[UIListener] = []
        self._lock = threading.Lock()
        self.last_state: str = "idle"
        self.last_step: str = ""

    def subscribe(self, listener: UIListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def unsubscribe(self, listener: UIListener) -> None:
        with self._lock:
            self._listeners = [fn for fn in self._listeners if fn != listener]

    def emit(self, kind: str, **data: Any) -> None:
        if kind == "state":
            self.last_state = str(data.get("value", "idle"))
        elif kind == "step":
            self.last_step = str(data.get("text", ""))
        event = UIEvent(kind=kind, data=data)
        with self._lock:
            listeners = list(self._listeners)
        for fn in listeners:
            try:
                fn(event)
            except Exception:
                # Never let a UI callback break agent or voice execution.
                pass

    def set_state(self, value: str) -> None:
        self.emit("state", value=value)

    def set_step(self, number: int, text: str) -> None:
        self.emit("step", number=number, text=text)

    def set_transcript(self, text: str) -> None:
        self.emit("transcript", text=text)

    def set_reply(self, text: str) -> None:
        self.emit("reply", text=text)

    def set_level(self, value: float) -> None:
        self.emit("level", value=max(0.0, min(1.0, float(value))))

    def set_error(self, message: str) -> None:
        self.emit("error", message=message)

    def set_cursor(self, x: int, y: int, visible: bool = True) -> None:
        self.emit("cursor", x=x, y=y, visible=visible)

    def set_silence_progress(self, value: float) -> None:
        self.emit("silence", value=max(0.0, min(1.0, float(value))))
