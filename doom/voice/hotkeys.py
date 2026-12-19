"""Global hotkey listener using pynput (non-admin friendly on Windows 11)."""

from __future__ import annotations

from typing import Callable


class HotkeyManager:
    """Registers push-to-talk and kill-switch global hotkeys via pynput."""

    def __init__(
        self,
        ptt_hotkey: str,
        kill_hotkey: str,
        on_ptt: Callable[[], None],
        on_kill: Callable[[], None],
    ) -> None:
        self.ptt_hotkey = ptt_hotkey
        self.kill_hotkey = kill_hotkey
        self._on_ptt = on_ptt
        self._on_kill = on_kill
        self._listener: object | None = None

    def start(self) -> None:
        """Start listening in a background daemon thread."""
        from pynput import keyboard

        hotkeys = {
            self.ptt_hotkey: self._on_ptt,
            self.kill_hotkey: self._on_kill,
        }
        listener = keyboard.GlobalHotKeys(hotkeys)
        listener.daemon = True
        listener.start()
        self._listener = listener

    def stop(self) -> None:
        """Stop the hotkey listener cleanly."""
        if self._listener is not None:
            try:
                self._listener.stop()  # type: ignore[attr-defined]
            except Exception:
                pass
            self._listener = None
