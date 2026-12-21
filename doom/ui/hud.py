"""WebView2-based DOOM HUD overlay (pywebview) driven solely by UIEventBus."""

from __future__ import annotations

import ctypes
import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

from doom.ui import theme
from doom.ui.events import UIEvent, UIEventBus
from doom.ui.island import is_foreground_fullscreen

_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080


def _set_click_through(hwnd: int, enabled: bool) -> None:
    """Toggle Win32 click-through on the idle overlay window."""
    if not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        style = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        if enabled:
            new_style = style | _WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_TOOLWINDOW
        else:
            new_style = (style | _WS_EX_LAYERED | _WS_EX_TOOLWINDOW) & ~_WS_EX_TRANSPARENT
        user32.SetWindowLongW(hwnd, _GWL_EXSTYLE, new_style)
    except Exception:
        pass


def _find_hud_hwnd(title: str = "DOOM HUD") -> int:
    try:
        return int(ctypes.windll.user32.FindWindowW(None, title) or 0)
    except Exception:
        return 0


class _HudApi:
    """JS -> Python bridge exposed to pywebview."""

    def __init__(
        self,
        on_confirm: Callable[[bool], None],
        on_toggle_listen: Callable[[], None],
        on_toggle_mute: Callable[[], bool],
        on_set_wake_enabled: Callable[[bool], None],
        on_submit_text: Callable[[str], None],
    ) -> None:
        self._on_confirm = on_confirm
        self._on_toggle_listen = on_toggle_listen
        self._on_toggle_mute = on_toggle_mute
        self._on_set_wake_enabled = on_set_wake_enabled
        self._on_submit_text = on_submit_text

    def resolve_confirm(self, approved: bool) -> None:
        self._on_confirm(bool(approved))

    def toggle_listen(self) -> None:
        self._on_toggle_listen()

    def toggle_mute(self) -> bool:
        return bool(self._on_toggle_mute())

    def set_wake_enabled(self, enabled: bool) -> None:
        self._on_set_wake_enabled(bool(enabled))

    def submit_text(self, text: str) -> None:
        self._on_submit_text(str(text or ""))


class DoomHud:
    """Borderless always-on-top lower-centre WebView2 3D Emerald Core overlay."""

    def __init__(
        self,
        bus: UIEventBus,
        *,
        auto_hide_fullscreen: bool = True,
        max_fps: int = 60,
        reduced_motion: bool = False,
        pilot_cursor: bool = False,
        on_toggle_listen: Callable[[], None] | None = None,
        on_toggle_mute: Callable[[], bool] | None = None,
    ) -> None:
        self.bus = bus
        self._auto_hide = auto_hide_fullscreen
        self._max_fps = max(10, min(60, int(max_fps)))
        self._reduced_motion = bool(reduced_motion)
        self._pilot_cursor = bool(pilot_cursor)
        self._on_toggle_listen: Callable[[], None] = on_toggle_listen or (lambda: None)
        self._on_toggle_mute: Callable[[], bool] = on_toggle_mute or (lambda: False)
        self._on_set_wake_enabled: Callable[[bool], None] = lambda _en: None
        self._on_submit_text: Callable[[str], None] = lambda _txt: None
        self._muted = False
        self._window: Any | None = None
        self._hwnd = 0
        self._ready = False
        self._paused = False
        self._stop = threading.Event()
        self._confirm_event = threading.Event()
        self._confirm_answer = False

        self.bus.subscribe(self._on_event)

    def _eval(self, js: str) -> None:
        if self._window is not None and self._ready:
            try:
                self._window.evaluate_js(js)
            except Exception:
                pass

    def _handle_toggle_listen(self) -> None:
        try:
            self._on_toggle_listen()
        except Exception:
            pass

    def _handle_toggle_mute(self) -> bool:
        self._muted = not self._muted
        try:
            res = self._on_toggle_mute()
            if isinstance(res, bool):
                self._muted = res
        except Exception:
            pass
        self.bus.emit("muted", value=self._muted)
        return self._muted

    def _handle_set_wake_enabled(self, enabled: bool) -> None:
        try:
            self._on_set_wake_enabled(bool(enabled))
        except Exception:
            pass

    def _handle_submit_text(self, text: str) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            return
        threading.Thread(target=self._on_submit_text, args=(cleaned,), daemon=True, name="doom-hud-text").start()

    def _on_event(self, event: UIEvent) -> None:
        if not self._ready:
            return
        if event.kind == "state":
            # Keep the compact lower-centre reactor clickable for manual listen toggle.
            _set_click_through(self._hwnd, enabled=False)
        payload = json.dumps(event.data)
        self._eval(f"window.doomEvent({json.dumps(event.kind)}, {payload});")

    def request_confirmation(self, tool_name: str, args: dict[str, Any], timeout_s: float = 25.0) -> bool:
        """Show gold CONFIRM/CANCEL controls and block until user responds or times out."""
        self._confirm_event.clear()
        self._confirm_answer = False
        self.bus.set_state("confirm")
        self.bus.set_transcript("Confirmation required")
        self.bus.set_step(0, f"{tool_name}({args})")
        self._confirm_event.wait(timeout=timeout_s)
        self.bus.set_state("idle")
        return self._confirm_answer

    def _resolve_confirm(self, approved: bool) -> None:
        self._confirm_answer = approved
        self._confirm_event.set()

    def _monitor_loop(self) -> None:
        """Pause animation & hide HUD when another app is fullscreen."""
        while not self._stop.is_set():
            if self._auto_hide and self._window is not None:
                fs = is_foreground_fullscreen() and self.bus.last_state == "idle"
                if fs != self._paused:
                    self._paused = fs
                    self._eval(f"window.doomSetPaused({str(fs).lower()});")
                    try:
                        if fs:
                            self._window.hide()
                        else:
                            self._window.show()
                    except Exception:
                        pass
            self._stop.wait(timeout=0.35)

    def _on_loaded(self) -> None:
        self._ready = True
        self._hwnd = _find_hud_hwnd("DOOM HUD")
        _set_click_through(self._hwnd, enabled=False)
        vars_json = json.dumps(theme.to_css_vars())
        labels_json = json.dumps(theme.STATE_LABELS)
        self._eval(f"window.doomApplyTheme({vars_json}, {self._max_fps}, {str(self._reduced_motion).lower()}, {labels_json});")
        threading.Thread(target=self._monitor_loop, daemon=True, name="doom-hud-monitor").start()

    def run(self) -> None:
        """Launch the lower-centre WebView2 3D Emerald Core window on the main thread."""
        import webview

        html_path = Path(__file__).resolve().parent / "hud.html"
        api = _HudApi(
            self._resolve_confirm,
            self._handle_toggle_listen,
            self._handle_toggle_mute,
            self._handle_set_wake_enabled,
            self._handle_submit_text,
        )
        w, h = theme.REACTOR_WIDTH, theme.REACTOR_HEIGHT
        sw = int(ctypes.windll.user32.GetSystemMetrics(0))
        sh = int(ctypes.windll.user32.GetSystemMetrics(1))
        x = (sw - w) // 2
        y = max(12, sh - h - theme.BOTTOM_MARGIN)

        self._window = webview.create_window(
            "DOOM HUD",
            url=html_path.as_uri(),
            js_api=api,
            width=w,
            height=h,
            x=x,
            y=y,
            frameless=True,
            on_top=True,
            transparent=True,
            background_color=theme.VOID,
            easy_drag=False,
        )
        self._window.events.loaded += self._on_loaded
        try:
            webview.start(gui="edgechromium", debug=False)
        finally:
            self._stop.set()
            self.bus.unsubscribe(self._on_event)

    def close(self) -> None:
        self._stop.set()
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass
