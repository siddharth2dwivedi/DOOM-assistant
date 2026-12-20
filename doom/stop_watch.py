"""Esc-twice and mouse-move stop watcher for DOOM agent runs.

Adapted in spirit from OpenUltron (Apache-2.0, src/ultron/server/pilot_mode.py,
which credits Freefall MIT). Uses only stdlib + Windows user32 via ctypes.
"""

from __future__ import annotations

import ctypes
import threading
import time

MOVED_PX = 40  # Moving the mouse this many Manhattan pixels stops the run.
_VK_ESCAPE = 0x1B


def _cursor_pos() -> tuple[int, int]:
    """Return current screen pointer position (x, y)."""
    try:
        pt = (ctypes.c_long * 2)()
        ctypes.windll.user32.GetCursorPos(pt)
        return int(pt[0]), int(pt[1])
    except Exception:
        return 0, 0


class StopWatcher:
    """Stops an active agent run on Esc pressed twice in 1s or user mouse nudge."""

    def __init__(self, *, moved_px: int = MOVED_PX) -> None:
        self.why = ""
        self.quiet_until = 0.0  # Ignore DOOM's own synthetic Escape presses
        self.cursor: tuple[int, int] | None = None
        self._moved_px = moved_px
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True, name="doom-esc-watch")

    def start(self) -> None:
        if not self._thread.is_alive():
            self._done.clear()
            self._thread.start()

    def _watch(self) -> None:
        try:
            user32 = ctypes.windll.user32
        except Exception:
            return
        presses: list[float] = []
        was_down = False
        while not self._done.is_set():
            down = bool(user32.GetAsyncKeyState(_VK_ESCAPE) & 0x8000)
            now = time.time()
            if down and not was_down and now > self.quiet_until:
                presses = [t for t in presses if now - t < 1.0] + [now]
                if len(presses) >= 2:
                    self.why = "You pressed Esc twice, so I stopped."
                    break
            was_down = down
            time.sleep(0.025)

    def silence_esc(self, seconds: float = 0.4) -> None:
        """Temporarily ignore Esc while DOOM itself sends an Escape key."""
        self.quiet_until = max(self.quiet_until, time.time() + seconds)

    def mark_cursor(self) -> None:
        """Record pointer position right after DOOM performs an action."""
        self.cursor = _cursor_pos()

    def check_stopped(self) -> str:
        """Return stop reason string if triggered, else empty string."""
        if self.why:
            return self.why
        if self.cursor is not None:
            x, y = _cursor_pos()
            if abs(x - self.cursor[0]) + abs(y - self.cursor[1]) > self._moved_px:
                self.why = "You moved the mouse, so I stopped."
        return self.why

    def close(self) -> None:
        self._done.set()
