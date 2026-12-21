"""Universal computer-control tools for DOOM (Milestone 1.5a).

No per-app logic: works generically across any Windows app via:
- Win32 / psutil (windows & processes)
- winrt-windows-media-control (SMTC media sessions per app)
- pywinauto UIA (compact element tree, click, type, keys)
- mss + pillow (last-resort in-memory screenshot fallback; never saved to disk)
"""

from __future__ import annotations

import asyncio
import ctypes
import difflib
import io
import time
from typing import Any

from doom.config import DoomConfig
from doom.failure import make_failure
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.safety import (
    has_unsaved_indicator,
    is_sensitive_screen,
    needs_confirmation_for_keys,
    needs_confirmation_for_label,
)


def _get_foreground_title() -> str:
    """Return the title of the currently focused Windows window."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def _list_top_windows() -> list[dict[str, Any]]:
    """List visible top-level windows with hwnd, title, and pid."""
    results: list[dict[str, Any]] = []
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            results.append({"hwnd": int(hwnd), "title": title, "pid": int(pid.value)})
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
    except Exception:
        pass
    return results


def _find_window(title_query: str) -> dict[str, Any] | None:
    q = title_query.strip().lower()
    if not q:
        return None
    for win in _list_top_windows():
        if q in win["title"].lower():
            return win
    return None


def _find_window_by_process(proc_name: str) -> dict[str, Any] | None:
    """Find a visible top-level window owned by a process name (e.g. Spotify.exe)."""
    import psutil

    target = proc_name.strip().lower().removesuffix(".exe")
    if not target:
        return None
    for win in _list_top_windows():
        try:
            pname = psutil.Process(win["pid"]).name().lower().removesuffix(".exe")
            if pname == target:
                return win
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return None


async def _smtc_list_sessions_async() -> list[dict[str, Any]]:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Mgr

    mgr = await Mgr.request_async()
    out: list[dict[str, Any]] = []
    for session in mgr.get_sessions():
        source = getattr(session, "source_app_user_model_id", "") or ""
        try:
            pb = session.get_playback_info()
            status = str(getattr(pb, "playback_status", "UNKNOWN"))
        except Exception:
            status = "UNKNOWN"
        title = ""
        try:
            props = await session.try_get_media_properties_async()
            title = getattr(props, "title", "") or ""
        except Exception:
            pass
        out.append({"app_id": source, "status": status, "title": title})
    return out


async def _smtc_control_async(action: str, app_query: str = "") -> dict[str, Any]:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Mgr

    mgr = await Mgr.request_async()
    sessions = list(mgr.get_sessions())
    if not sessions:
        return {"ok": False, "error": "No active media sessions found."}

    target = None
    q = app_query.strip().lower()
    if q:
        for s in sessions:
            app_id = (getattr(s, "source_app_user_model_id", "") or "").lower()
            if q in app_id:
                target = s
                break
        if target is None:
            return {"ok": False, "error": f"No media session matching '{app_query}'."}
    else:
        target = mgr.get_current_session() or sessions[0]

    act = action.strip().lower()
    if act == "pause":
        ok = bool(await target.try_pause_async())
    elif act == "play":
        ok = bool(await target.try_play_async())
    elif act == "toggle":
        ok = bool(await target.try_toggle_play_pause_async())
    elif act == "next":
        ok = bool(await target.try_skip_next_async())
    elif act in {"prev", "previous"}:
        ok = bool(await target.try_skip_previous_async())
    else:
        return {"ok": False, "error": f"Unsupported media action '{action}'."}

    source = getattr(target, "source_app_user_model_id", "") or "media"
    if not ok:
        return {"ok": False, "error": f"Could not {act} session '{source}'."}
    return {"ok": True, "message": f"Sent '{act}' to media session '{source}'."}


def _wait_for_window(title_query: str, timeout_s: float = 4.0) -> dict[str, Any] | None:
    """Poll until a matching visible window appears (explicit wait-until-ready)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        found = _find_window(title_query) or _find_window_by_process(title_query)
        if found is not None:
            return found
        time.sleep(0.15)
    return None


def _match_element(win: Any, target_name: str, target_id: str) -> Any | None:
    """Find best UIA element via exact id -> exact name -> substring -> fuzzy match."""
    tn = target_name.strip().lower()
    ti = target_id.strip().lower()
    candidates: list[tuple[str, Any]] = []
    for elem in win.descendants():
        try:
            info = elem.element_info
            ename = (getattr(info, "name", "") or "").strip()
            eid = (getattr(info, "automation_id", "") or "").strip()
            if ti and eid.lower() == ti:
                return elem
            if tn and ename.lower() == tn:
                return elem
            if tn and ename:
                candidates.append((ename, elem))
        except Exception:
            continue
    if tn:
        for ename, elem in candidates:
            if tn in ename.lower():
                return elem
        names = [ename for ename, _ in candidates]
        close = difflib.get_close_matches(target_name.strip(), names, n=1, cutoff=0.6)
        if close:
            picked = close[0]
            for ename, elem in candidates:
                if ename == picked:
                    return elem
    return None


def _click_with_recovery(elem: Any) -> bool:
    """Scroll into view, then try invoke -> click_input -> parent click fallback."""
    try:
        if hasattr(elem, "scroll_into_view"):
            elem.scroll_into_view()
    except Exception:
        pass
    for fn in (
        lambda e: e.invoke(),
        lambda e: e.click_input(),
        lambda e: e.parent().click_input(),
    ):
        try:
            fn(elem)
            return True
        except Exception:
            continue
    return False


def _get_uia_window(window_title: str = "") -> Any:
    """Connect pywinauto UIA backend to target window or current foreground window."""
    from pywinauto import Desktop

    desktop = Desktop(backend="uia")
    q = window_title.strip().lower()
    if q:
        for w in desktop.windows():
            if q in (w.window_text() or "").lower():
                return w
        raise RuntimeError(f"Window matching '{window_title}' not found.")

    active_title = _get_foreground_title()
    for w in desktop.windows():
        if active_title and w.window_text().strip() == active_title:
            return w
    raise RuntimeError("No active window found for UI Automation.")


def _send_keys_string(keys: str) -> str:
    """Translate simple 'ctrl+w' / 'enter' / 'alt+f4' notation to pywinauto send_keys format."""
    mapping = {
        "ctrl": "^",
        "control": "^",
        "alt": "%",
        "shift": "+",
        "enter": "{ENTER}",
        "return": "{ENTER}",
        "esc": "{ESC}",
        "escape": "{ESC}",
        "tab": "{TAB}",
        "backspace": "{BACKSPACE}",
        "delete": "{DELETE}",
        "del": "{DELETE}",
        "space": " ",
        "up": "{UP}",
        "down": "{DOWN}",
        "left": "{LEFT}",
        "right": "{RIGHT}",
        "f4": "{F4}",
    }
    parts = [p.strip().lower() for p in keys.split("+") if p.strip()]
    if not parts:
        return ""
    mods = ""
    rest = []
    for p in parts:
        if p in {"ctrl", "control", "alt", "shift"}:
            mods += mapping[p]
        else:
            rest.append(mapping.get(p, p))
    return mods + "".join(rest)


def register_universal_tools(
    registry: ToolRegistry,
    config: DoomConfig,
    confirmation_gate: ConfirmationGate,
) -> None:
    """Register generic Milestone 1.5a tools into the registry."""
    max_elements = config.agent_max_ui_elements

    def list_windows() -> dict[str, Any]:
        wins = _list_top_windows()
        compact = [{"title": w["title"][:80], "pid": w["pid"]} for w in wins[:30]]
        return {"ok": True, "windows": compact, "count": len(compact)}

    def get_active_window() -> dict[str, Any]:
        title = _get_foreground_title()
        sensitive, reason = is_sensitive_screen(title)
        return {"ok": True, "title": title, "sensitive": sensitive, "warning": reason}

    def focus_window(title_query: str) -> dict[str, Any]:
        match = _find_window(title_query) or _find_window_by_process(title_query) or _wait_for_window(title_query, timeout_s=3.0)
        if not match:
            return make_failure(
                "find_window",
                f"No visible window matches '{title_query}'.",
                "Open the app first or check list_windows.",
            )
        hwnd = match["hwnd"]
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE if minimized
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        focused = int(user32.GetForegroundWindow() or 0)
        if focused != int(hwnd):
            return {
                **make_failure(
                    "verify_focus",
                    f"Tried to focus '{match['title']}', but another window stayed in the foreground.",
                    "Retry once or click the window manually if Windows blocks focus stealing.",
                ),
                "verified": False,
            }
        return {
            "ok": True,
            "verified": True,
            "verification_evidence": f"Foreground hwnd={focused} matches '{match['title'][:60]}'.",
            "message": f"Focused '{match['title']}'.",
        }

    def list_ui_elements(window_title: str = "") -> dict[str, Any]:
        win = _get_uia_window(window_title)
        title = win.window_text() or ""
        sensitive, reason = is_sensitive_screen(title)
        if sensitive:
            return {"ok": False, "error": reason, "sensitive_stop": True}

        items: list[dict[str, str]] = []
        for elem in win.descendants():
            if len(items) >= max_elements:
                break
            info = elem.element_info
            role = str(getattr(info, "control_type", "") or "")
            if role == "PasswordEdit":
                return {
                    "ok": False,
                    "error": "Password field detected. Action stopped for safety.",
                    "sensitive_stop": True,
                }
            name = (getattr(info, "name", "") or "").strip()
            auto_id = (getattr(info, "automation_id", "") or "").strip()
            if not name and not auto_id:
                continue
            items.append({"name": name[:60], "role": role, "id": auto_id[:40]})
        return {"ok": True, "window": title[:80], "elements": items, "count": len(items)}

    def click_element(name: str = "", element_id: str = "", window_title: str = "") -> dict[str, Any]:
        win = _get_uia_window(window_title)
        title = win.window_text() or ""
        sensitive, reason = is_sensitive_screen(title)
        if sensitive:
            return {"ok": False, "error": reason, "sensitive_stop": True}

        label_to_check = f"{name} {element_id}".strip()
        need_confirm, kw = needs_confirmation_for_label(label_to_check, config.confirm_labels)
        if need_confirm:
            approved = confirmation_gate.request(
                "click_element",
                {"window": title[:60], "target": label_to_check, "reason": f"Matches '{kw}'"},
            )
            if not approved:
                return {"ok": False, "error": "Action cancelled by user confirmation gate."}

        elem = _match_element(win, name, element_id)
        if elem is None:
            return {"ok": False, "error": f"Element not found (name='{name}', id='{element_id}')."}
        info = elem.element_info
        clicked_label = getattr(info, "name", "") or getattr(info, "automation_id", "") or name
        if _click_with_recovery(elem):
            return {"ok": True, "message": f"Clicked '{clicked_label}'."}
        return {"ok": False, "error": f"Found '{clicked_label}' but click failed after recovery attempts."}

    def type_text(
        text: str,
        window_title: str = "",
        press_enter: bool = False,
        allow_placeholders: bool = False,
    ) -> dict[str, Any]:
        from doom.text_output import find_placeholders, insert_text, normalize_text

        title = window_title.strip() or _get_foreground_title()
        sensitive, reason = is_sensitive_screen(title)
        if sensitive:
            return {"ok": False, "error": reason, "sensitive_stop": True}

        # Double-check active window is not sensitive before sending any keystrokes.
        fg_title = _get_foreground_title()
        fg_sens, fg_reason = is_sensitive_screen(fg_title)
        if fg_sens:
            return {"ok": False, "error": fg_reason, "sensitive_stop": True}

        normalized = normalize_text(text)
        if not allow_placeholders:
            placeholders = find_placeholders(normalized)
            if placeholders:
                return {
                    "ok": False,
                    "error": f"Missing details for placeholders: {', '.join(placeholders[:4])}. Please provide them before I write.",
                    "placeholders": placeholders,
                }

        if window_title.strip():
            focus_window(window_title)

        # Prevent press_enter=True from silently sending messages in chat/mail windows.
        if press_enter:
            fg_now = _get_foreground_title().lower()
            send_hints = ("whatsapp", "telegram", "slack", "discord", "mail", "gmail", "outlook", "messages", "chat")
            if any(h in fg_now for h in send_hints) and "send" in config.confirm_labels:
                approved = confirmation_gate.request(
                    "type_text",
                    {"window": _get_foreground_title()[:60], "text": normalized[:60], "reason": "Enter may send a message"},
                )
                if not approved:
                    return {"ok": False, "error": "Send cancelled by user confirmation gate."}

        res = insert_text(normalized)
        if press_enter:
            from pywinauto import keyboard

            keyboard.send_keys("{ENTER}")
        return {
            "ok": True,
            "method": res["method"],
            "message": f"Typed into '{_get_foreground_title() or title}' ({res['method']}).",
        }

    def press_keys(keys: str, window_title: str = "") -> dict[str, Any]:
        title = window_title.strip() or _get_foreground_title()
        sensitive, reason = is_sensitive_screen(title)
        if sensitive:
            return {"ok": False, "error": reason, "sensitive_stop": True}

        need_confirm, c_reason = needs_confirmation_for_keys(keys, title, config.confirm_keys)
        if need_confirm:
            approved = confirmation_gate.request(
                "press_keys",
                {"window": title[:60], "keys": keys, "reason": c_reason},
            )
            if not approved:
                return {"ok": False, "error": "Action cancelled by user confirmation gate."}

        if window_title.strip():
            focus_window(window_title)

        from pywinauto import keyboard

        formatted = _send_keys_string(keys)
        if not formatted:
            return {"ok": False, "error": "Empty key combination."}
        keyboard.send_keys(formatted, pause=0.02)
        return {"ok": True, "message": f"Pressed '{keys}'."}

    def close_app(process_name: str) -> dict[str, Any]:
        import psutil

        target = process_name.strip().lower().removesuffix(".exe")
        if not target:
            return {"ok": False, "error": "Process name cannot be empty."}

        matched = []
        for proc in psutil.process_iter(["pid", "name"]):
            pname = (proc.info.get("name") or "").lower().removesuffix(".exe")
            if pname == target:
                matched.append(proc)

        if not matched:
            return {"ok": False, "error": f"No running process found for '{process_name}'."}

        # Confirm close_app ONLY when unsaved work is detected (driven by config.yaml confirm_rules).
        win = _find_window(target)
        win_title = win["title"] if win else process_name
        unsaved = has_unsaved_indicator(win_title)
        if config.confirm_close_only_if_unsaved and unsaved:
            approved = confirmation_gate.request(
                "close_app",
                {"process_name": process_name, "window": win_title, "reason": "May have unsaved work"},
            )
            if not approved:
                return {"ok": False, "error": "Close cancelled by user."}

        closed = 0
        for proc in matched:
            try:
                proc.terminate()
                closed += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        if closed == 0:
            return {"ok": False, "error": f"Could not close '{process_name}' (access denied or exited)."}
        return {"ok": True, "message": f"Closed {target}."}

    def media_list_sessions() -> dict[str, Any]:
        sessions = asyncio.run(_smtc_list_sessions_async())
        return {"ok": True, "sessions": sessions, "count": len(sessions)}

    def media_control(action: str, app_query: str = "") -> dict[str, Any]:
        res = asyncio.run(_smtc_control_async(action, app_query))
        if not res.get("ok"):
            return make_failure(
                "media_control",
                str(res.get("error") or f"Failed to execute media action '{action}'."),
                "Check active sessions with media_list_sessions.",
            )
        act_low = (action or "").strip().lower()
        if act_low in {"play", "pause", "stop"}:
            time.sleep(0.25)
            try:
                sessions = asyncio.run(_smtc_list_sessions_async())
                q = (app_query or "").strip().lower()
                matched = [s for s in sessions if not q or q in str(s.get("app_id", "")).lower()]
                if matched:
                    status_str = str(matched[0].get("status", "")).upper()
                    expected = {"play": "PLAYING", "pause": "PAUSED", "stop": "STOPPED"}[act_low]
                    ok_state = expected in status_str or (act_low == "play" and "4" in status_str) or (act_low == "pause" and "5" in status_str)
                    res["verified"] = ok_state
                    res["verification_evidence"] = f"SMTC status after '{act_low}': {status_str}."
                    if not ok_state:
                        return {
                            **make_failure(
                                "verify_media_state",
                                f"Sent '{act_low}', but session status is {status_str}.",
                                "The player may ignore remote media commands.",
                            ),
                            "verified": False,
                        }
                else:
                    res["verified"] = None
                    res["verification_evidence"] = "No matching SMTC session available for read-back."
            except Exception:
                res["verified"] = None
                res["verification_evidence"] = "SMTC read-back unavailable."
        return res

    def screenshot_observe() -> dict[str, Any]:
        """Last-resort in-memory screenshot capture (never saved to disk)."""
        title = _get_foreground_title()
        sensitive, reason = is_sensitive_screen(title)
        if sensitive:
            return {"ok": False, "error": reason, "sensitive_stop": True}

        import mss
        from PIL import Image

        with mss.mss() as sct:
            mon = sct.monitors[1]
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.rgb)
            img.thumbnail((1024, 576))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=70)
            size_bytes = len(buf.getvalue())
        # Never persist screenshots to disk; return metadata only here.
        return {
            "ok": True,
            "window": title[:80],
            "width": img.size[0],
            "height": img.size[1],
            "jpeg_bytes_len": size_bytes,
            "message": f"Captured in-memory view of '{title[:60]}' ({img.size[0]}x{img.size[1]}).",
        }

    tools = [
        ("list_windows", "List visible top-level windows (compact).", list_windows, {"type": "object", "properties": {}}),
        ("get_active_window", "Get the currently focused window title and safety status.", get_active_window, {"type": "object", "properties": {}}),
        (
            "focus_window",
            "Bring a visible window matching title_query to the foreground.",
            focus_window,
            {"type": "object", "properties": {"title_query": {"type": "string"}}, "required": ["title_query"]},
        ),
        (
            "list_ui_elements",
            "Inspect compact UI Automation elements (name, role, id; max 40) of a window.",
            list_ui_elements,
            {"type": "object", "properties": {"window_title": {"type": "string"}}},
        ),
        (
            "click_element",
            "Click a UI element by name or automation id (gated for send/delete/pay/buy/confirm/uninstall).",
            click_element,
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "element_id": {"type": "string"},
                    "window_title": {"type": "string"},
                },
            },
        ),
        (
            "type_text",
            "Type text into the target/active window (hard-stopped on password/bank/OTP screens).",
            type_text,
            {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "window_title": {"type": "string"},
                    "press_enter": {"type": "boolean"},
                },
                "required": ["text"],
            },
        ),
        (
            "press_keys",
            "Press a keyboard shortcut such as 'ctrl+w', 'enter', or 'alt+f4' (destructive combos gated).",
            press_keys,
            {
                "type": "object",
                "properties": {"keys": {"type": "string"}, "window_title": {"type": "string"}},
                "required": ["keys"],
            },
        ),
        (
            "close_app",
            "Close a running application generically by process name (confirms only if unsaved work is detected).",
            close_app,
            {"type": "object", "properties": {"process_name": {"type": "string"}}, "required": ["process_name"]},
        ),
        ("media_list_sessions", "List active Windows media sessions (SMTC).", media_list_sessions, {"type": "object", "properties": {}}),
        (
            "media_control",
            "Control a Windows media session (play, pause, toggle, next, previous). Optional app_query filters by app.",
            media_control,
            {
                "type": "object",
                "properties": {
                    "action": {"type": "string"},
                    "app_query": {"type": "string"},
                },
                "required": ["action"],
            },
        ),
        (
            "screenshot_observe",
            "Last-resort in-memory screenshot capture when UI Automation returns nothing (never saved to disk).",
            screenshot_observe,
            {"type": "object", "properties": {}},
        ),
    ]
    for name, desc, func, params in tools:
        registry.register(name, desc, func, params)
