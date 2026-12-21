"""Universal UI action layer with recovery chain, postcondition check, and control cache.

Recovery chain for clicking/activating any UIA element:
1. scroll_into_view (best effort)
2. invoke()
3. select()
4. click_input()
5. parent().click_input()
6. element rectangle center click (SetCursorPos + mouse click)
7. keyboard Enter fallback (if focused)

Caches stable control identifiers per app in data/ui_cache.json (git-ignored).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

DEFAULT_UI_CACHE = Path(__file__).resolve().parent.parent / "data" / "ui_cache.json"


class ControlCache:
    """Git-ignored cache mapping (app_key, role_key) -> stable automation_id/name."""

    def __init__(self, cache_path: Path | None = None) -> None:
        self.path = cache_path or DEFAULT_UI_CACHE
        self._data: dict[str, dict[str, str]] = {}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._data = raw
            except (OSError, json.JSONDecodeError):
                self._data = {}

    def get(self, app_key: str, slot: str) -> str | None:
        return self._data.get(app_key.lower(), {}).get(slot.lower())

    def set(self, app_key: str, slot: str, identifier: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data.setdefault(app_key.lower(), {})[slot.lower()] = identifier
        try:
            self.path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        except OSError:
            pass

    def invalidate(self, app_key: str, slot: str) -> None:
        bucket = self._data.get(app_key.lower())
        if bucket and slot.lower() in bucket:
            del bucket[slot.lower()]
            try:
                self.path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            except OSError:
                pass


def _rect_center_click(elem: Any) -> None:
    import ctypes

    rect = elem.rectangle()
    cx = int((rect.left + rect.right) / 2)
    cy = int((rect.top + rect.bottom) / 2)
    user32 = ctypes.windll.user32
    user32.SetCursorPos(cx, cy)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP


def activate_element(
    elem: Any,
    *,
    verify_fn: Callable[[], bool] | None = None,
    retries: int = 1,
) -> tuple[bool, str]:
    """Execute universal activation recovery chain and verify optional postcondition."""
    attempts = [
        ("invoke", lambda e: e.invoke()),
        ("select", lambda e: e.select()),
        ("click_input", lambda e: e.click_input()),
        ("parent_click", lambda e: e.parent().click_input()),
        ("rect_click", _rect_center_click),
    ]

    for _ in range(retries + 1):
        try:
            if hasattr(elem, "scroll_into_view"):
                elem.scroll_into_view()
        except Exception:
            pass

        for method_name, fn in attempts:
            try:
                fn(elem)
                if verify_fn is None:
                    return True, method_name
                time.sleep(0.15)
                if verify_fn():
                    return True, method_name
            except Exception:
                continue
    return False, "all_methods_failed"
