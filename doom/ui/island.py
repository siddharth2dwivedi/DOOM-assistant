"""Borderless always-on-top Dynamic Island UI built with CustomTkinter."""

from __future__ import annotations

import ctypes
import math
import threading
import time
from typing import Any, Callable

from doom.ui import theme


def is_foreground_fullscreen() -> bool:
    """Detect whether another app occupies the full primary monitor on Windows."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        rect = RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        screen_w = user32.GetSystemMetrics(0)
        screen_h = user32.GetSystemMetrics(1)
        return rect.left <= 0 and rect.top <= 0 and rect.right >= screen_w and rect.bottom >= screen_h
    except Exception:
        return False


class DoomIsland:
    """Compact pill at screen top that expands on wake/confirm and auto-hides in fullscreen."""

    def __init__(
        self,
        *,
        on_wake_click: Callable[[], None] | None = None,
        on_kill_click: Callable[[], None] | None = None,
        auto_hide_fullscreen: bool = True,
    ) -> None:
        import customtkinter as ctk

        self._on_wake_click = on_wake_click
        self._on_kill_click = on_kill_click
        self._auto_hide = auto_hide_fullscreen

        self.state = "idle"
        self.audio_level = 0.0
        self._phase = 0.0
        self._expanded = False
        self._confirm_event = threading.Event()
        self._confirm_answer = False
        self._own_hwnd = 0

        ctk.set_appearance_mode("dark")
        self.root = ctk.CTk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(fg_color=theme.VOID)

        # Single outer frame with 1px steel border
        self.shell = ctk.CTkFrame(
            self.root,
            fg_color=theme.PANEL,
            border_width=theme.BORDER_WIDTH,
            border_color=theme.STEEL,
            corner_radius=8,
        )
        self.shell.pack(fill="both", expand=True, padx=1, pady=1)

        # Header row (always visible)
        self.header = ctk.CTkFrame(self.shell, fg_color="transparent")
        self.header.pack(fill="x", padx=10, pady=(5, 2))

        self.canvas = ctk.CTkCanvas(
            self.header,
            width=26,
            height=20,
            bg=theme.PANEL,
            highlightthickness=0,
        )
        self.canvas.pack(side="left", padx=(0, 6))

        self.wordmark = ctk.CTkLabel(
            self.header,
            text=theme.WORDMARK_TEXT,
            font=theme.FONT_WORDMARK,
            text_color=theme.EMERALD,
        )
        self.wordmark.pack(side="left")
        self.wordmark.bind("<Button-1>", lambda _e: self._on_wake_click and self._on_wake_click())

        self.status_badge = ctk.CTkLabel(
            self.header,
            text="",
            font=theme.FONT_SMALL,
            text_color=theme.STEEL,
        )
        self.status_badge.pack(side="right")

        # Expandable details area
        self.body = ctk.CTkFrame(self.shell, fg_color="transparent")
        self.transcript_lbl = ctk.CTkLabel(
            self.body,
            text="",
            font=theme.FONT_SMALL,
            text_color=theme.STEEL,
            wraplength=theme.EXPANDED_WIDTH - 40,
            justify="left",
            anchor="w",
        )
        self.transcript_lbl.pack(fill="x", padx=10, pady=(2, 2))

        self.action_lbl = ctk.CTkLabel(
            self.body,
            text="",
            font=theme.FONT_BODY,
            text_color=theme.TEXT,
            wraplength=theme.EXPANDED_WIDTH - 40,
            justify="left",
            anchor="w",
        )
        self.action_lbl.pack(fill="x", padx=10, pady=(0, 6))

        self.btn_row = ctk.CTkFrame(self.body, fg_color="transparent")
        self.confirm_btn = ctk.CTkButton(
            self.btn_row,
            text="CONFIRM",
            width=96,
            height=26,
            font=theme.FONT_BUTTON,
            fg_color=theme.GOLD,
            text_color=theme.VOID,
            hover_color="#dfb73c",
            command=lambda: self._resolve_confirm(True),
        )
        self.cancel_btn = ctk.CTkButton(
            self.btn_row,
            text="CANCEL",
            width=96,
            height=26,
            font=theme.FONT_BUTTON,
            fg_color=theme.GUNMETAL,
            text_color=theme.TEXT,
            hover_color=theme.DANGER,
            command=lambda: self._resolve_confirm(False),
        )
        self.confirm_btn.pack(side="left", padx=(0, 8))
        self.cancel_btn.pack(side="left")

        self._apply_geometry(expanded=False)
        self.root.update_idletasks()
        self._own_hwnd = self.root.winfo_id()
        self.root.after(80, self._tick)

    def _apply_geometry(self, expanded: bool) -> None:
        self._expanded = expanded
        w = theme.EXPANDED_WIDTH if expanded else theme.PILL_WIDTH
        h = theme.EXPANDED_HEIGHT if expanded else theme.PILL_HEIGHT
        sw = self.root.winfo_screenwidth()
        x = (sw - w) // 2
        self.root.geometry(f"{w}x{h}+{x}+{theme.TOP_MARGIN}")
        if expanded:
            self.body.pack(fill="both", expand=True)
        else:
            self.body.pack_forget()
            self.btn_row.pack_forget()

    def set_state(self, state: str) -> None:
        """Thread-safe state switch (idle, listening, thinking, speaking, error, confirm)."""
        def _update() -> None:
            self.state = state
            color = theme.STATE_COLORS.get(state, theme.EMERALD)
            self.wordmark.configure(text_color=color)
            self.shell.configure(border_color=theme.GOLD if state == "confirm" else (theme.DANGER if state == "error" else theme.STEEL))
            self.status_badge.configure(text="" if state == "idle" else state.upper(), text_color=color)
            self._apply_geometry(expanded=(state != "idle"))
            if state != "confirm":
                self.btn_row.pack_forget()

        self.root.after(0, _update)

    def set_transcript(self, text: str) -> None:
        self.root.after(0, lambda: self.transcript_lbl.configure(text=text))

    def set_action(self, text: str) -> None:
        self.root.after(0, lambda: self.action_lbl.configure(text=text))

    def set_level(self, level: float) -> None:
        self.audio_level = max(0.0, min(1.0, float(level)))

    def request_confirmation(self, tool_name: str, args: dict[str, Any], timeout_s: float = 20.0) -> bool:
        """Show gold CONFIRM / CANCEL buttons and wait for user choice."""
        self._confirm_event.clear()
        self._confirm_answer = False

        def _show() -> None:
            self.set_state("confirm")
            self.transcript_lbl.configure(text="Confirmation required")
            self.action_lbl.configure(text=f"Run {tool_name}({args})?")
            self.btn_row.pack(anchor="w", padx=10, pady=(2, 8))

        self.root.after(0, _show)
        self._confirm_event.wait(timeout=timeout_s)
        self.set_state("idle")
        return self._confirm_answer

    def _resolve_confirm(self, approved: bool) -> None:
        self._confirm_answer = approved
        self._confirm_event.set()

    def _draw_indicator(self) -> None:
        c = self.canvas
        c.delete("all")
        self._phase += 0.25
        color = theme.STATE_COLORS.get(self.state, theme.EMERALD)

        if self.state == "idle":
            # Dim emerald pill with slow pulse
            r = 4 + 1.5 * math.sin(self._phase * 0.4)
            c.create_oval(13 - r, 10 - r, 13 + r, 10 + r, fill=theme.EMERALD, outline="")
        elif self.state == "listening":
            # Bright glow level meter bars
            for i in range(4):
                amp = 3 + int(7 * min(1.0, self.audio_level + 0.25 * abs(math.sin(self._phase + i))))
                x = 4 + i * 6
                c.create_rectangle(x, 10 - amp, x + 3, 10 + amp, fill=theme.GLOW, outline="")
        elif self.state == "thinking":
            # Rotating segmented arc
            start = int((self._phase * 40) % 360)
            c.create_arc(5, 2, 21, 18, start=start, extent=110, style="arc", outline=theme.GLOW, width=2)
            c.create_arc(5, 2, 21, 18, start=start + 180, extent=110, style="arc", outline=theme.EMERALD, width=2)
        elif self.state == "speaking":
            # Waveform bars
            for i in range(5):
                h = 2 + int(6 * abs(math.sin(self._phase * 1.3 + i * 0.9)))
                x = 3 + i * 5
                c.create_rectangle(x, 10 - h, x + 2, 10 + h, fill=theme.GLOW, outline="")
        elif self.state in {"error", "confirm"}:
            c.create_oval(7, 4, 19, 16, fill=color, outline="")

    def _tick(self) -> None:
        self._draw_indicator()
        if self._auto_hide:
            if self.state == "idle" and is_foreground_fullscreen():
                self.root.withdraw()
            else:
                self.root.deiconify()
        self.root.after(90, self._tick)

    def run(self) -> None:
        """Start the Tkinter event loop on the main thread."""
        self.root.mainloop()

    def close(self) -> None:
        """Close the island window."""
        self.root.after(0, self.root.destroy)
