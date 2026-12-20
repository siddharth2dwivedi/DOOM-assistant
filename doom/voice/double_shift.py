"""Non-suppressing Double Shift activation hotkey detector and pynput listener.

Rules:
- Never suppresses or blocks Shift (normal typing & Shift+letter always work).
- Clean tap = Shift pressed and released within max_tap_hold_ms with NO other key
  or mouse click in between (auto-repeat ignored).
- Two clean taps within double_tap_ms trigger DOOM, then wait cooldown_ms.
- Works on standard Windows 11 apps without Admin; blocked over elevated (Admin)
  windows due to Windows UIPI.
"""

from __future__ import annotations

import time
from typing import Callable


class DoubleShiftDetector:
    """Pure state machine for clean Double Shift detection (easy to unit test)."""

    def __init__(
        self,
        *,
        target_key: str = "either",
        double_tap_ms: int = 350,
        max_tap_hold_ms: int = 250,
        cooldown_ms: int = 600,
    ) -> None:
        self.target_key = target_key.strip().lower()
        self.double_tap_s = double_tap_ms / 1000.0
        self.max_hold_s = max_tap_hold_ms / 1000.0
        self.cooldown_s = cooldown_ms / 1000.0

        self._shift_down_at: float | None = None
        self._shift_side: str | None = None
        self._dirty_hold = False
        self._last_clean_tap_at: float | None = None
        self._cooldown_until = 0.0

    def _matches_side(self, side: str) -> bool:
        if self.target_key == "either":
            return side in {"left", "right"}
        return side == self.target_key

    def on_shift_press(self, side: str, now: float | None = None) -> None:
        if not self._matches_side(side):
            return
        t = time.monotonic() if now is None else now
        # Ignore OS key auto-repeat while Shift is already held down.
        if self._shift_down_at is not None:
            return
        self._shift_down_at = t
        self._shift_side = side
        self._dirty_hold = False

    def on_shift_release(self, side: str, now: float | None = None) -> bool:
        """Return True when the second clean tap completes a Double Shift trigger."""
        if self._shift_down_at is None or side != self._shift_side:
            return False
        t = time.monotonic() if now is None else now
        held_s = t - self._shift_down_at
        was_dirty = self._dirty_hold
        self._shift_down_at = None
        self._shift_side = None
        self._dirty_hold = False

        if t < self._cooldown_until:
            return False
        if was_dirty or held_s > self.max_hold_s:
            self._last_clean_tap_at = None
            return False

        if self._last_clean_tap_at is not None and (t - self._last_clean_tap_at) <= self.double_tap_s:
            self._last_clean_tap_at = None
            self._cooldown_until = t + self.cooldown_s
            return True

        self._last_clean_tap_at = t
        return False

    def on_other_key(self) -> None:
        """Any non-Shift key invalidates both current hold and pending first tap."""
        if self._shift_down_at is not None:
            self._dirty_hold = True
        self._last_clean_tap_at = None

    def on_mouse_click(self) -> None:
        """Any mouse click invalidates current Shift hold and pending first tap."""
        if self._shift_down_at is not None:
            self._dirty_hold = True
        self._last_clean_tap_at = None


class DoubleShiftListener:
    """Non-suppressing pynput observer that fires on_trigger on clean Double Shift."""

    def __init__(
        self,
        *,
        on_trigger: Callable[[], None],
        target_key: str = "either",
        double_tap_ms: int = 350,
        max_tap_hold_ms: int = 250,
        cooldown_ms: int = 600,
    ) -> None:
        self._on_trigger = on_trigger
        self.detector = DoubleShiftDetector(
            target_key=target_key,
            double_tap_ms=double_tap_ms,
            max_tap_hold_ms=max_tap_hold_ms,
            cooldown_ms=cooldown_ms,
        )
        self._kb_listener: object | None = None
        self._mouse_listener: object | None = None

    def start(self) -> None:
        from pynput import keyboard, mouse

        def _shift_side(key: object) -> str | None:
            if key == keyboard.Key.shift_l:
                return "left"
            if key == keyboard.Key.shift_r:
                return "right"
            if key == keyboard.Key.shift:
                return "left"
            return None

        def _on_press(key: object) -> None:
            side = _shift_side(key)
            if side:
                self.detector.on_shift_press(side)
            else:
                self.detector.on_other_key()

        def _on_release(key: object) -> None:
            side = _shift_side(key)
            if side and self.detector.on_shift_release(side):
                self._on_trigger()

        def _on_click(_x: int, _y: int, _btn: object, pressed: bool) -> None:
            if pressed:
                self.detector.on_mouse_click()

        kb = keyboard.Listener(on_press=_on_press, on_release=_on_release, suppress=False)
        kb.daemon = True
        kb.start()
        self._kb_listener = kb

        ms = mouse.Listener(on_click=_on_click, suppress=False)
        ms.daemon = True
        ms.start()
        self._mouse_listener = ms

    def stop(self) -> None:
        for obj in (self._kb_listener, self._mouse_listener):
            if obj is not None:
                try:
                    obj.stop()  # type: ignore[attr-defined]
                except Exception:
                    pass
        self._kb_listener = None
        self._mouse_listener = None
