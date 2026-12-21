"""Universal default-browser & tab/window management layer (Phase 4A).

Uses the actual Windows default browser (from Registry UserChoice) via Win32 +
pywinauto UIA + standard keyboard shortcuts so existing user windows and logins
are reused by default. Never assumes Chrome.

Playwright/CDP (doom/browser_tools.py) remains available strictly for deep DOM
automation or explicit dedicated-profile requests.
"""

from __future__ import annotations

import ctypes
import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from doom.config import DoomConfig
from doom.failure import make_failure
from doom.intent import resolve_with_hierarchy
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.safety import has_unsaved_indicator, is_sensitive_screen
from doom.text_output import insert_text
from doom.universal_tools import _list_top_windows

KNOWN_BROWSER_PROCESSES = ("brave", "chrome", "msedge", "firefox", "opera", "vivaldi")


@dataclass(frozen=True)
class BrowserInfo:
    """Resolved browser executable and process metadata."""

    name: str
    process_name: str
    exe_path: str | None
    source: str  # explicit | confirmed_preference | learned_lesson | os_default
    prog_id: str | None = None


def _is_https_url(url: str) -> bool:
    parsed = urlparse((url or "").strip())
    return parsed.scheme.lower() == "https" and bool(parsed.netloc)


def _extract_exe_from_command(cmd_str: str) -> str | None:
    if not cmd_str:
        return None
    try:
        parts = shlex.split(cmd_str, posix=False)
        if parts:
            exe = parts[0].strip('"')
            return exe
    except ValueError:
        pass
    m = re.match(r'^"([^"]+\.exe)"', cmd_str.strip(), re.IGNORECASE)
    if m:
        return m.group(1)
    m2 = re.match(r"^(\S+\.exe)", cmd_str.strip(), re.IGNORECASE)
    return m2.group(1) if m2 else None


def detect_default_browser() -> BrowserInfo | None:
    """Detect the actual Windows default HTTPS browser from HKCU UserChoice."""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
        ) as k:
            prog_id, _ = winreg.QueryValueEx(k, "ProgId")
            prog_id = str(prog_id or "")
        if not prog_id:
            return None
        with winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT,
            rf"{prog_id}\shell\open\command",
        ) as k:
            cmd_str, _ = winreg.QueryValueEx(k, "")
        exe = _extract_exe_from_command(str(cmd_str or ""))
        proc = Path(exe).stem.lower() if exe else prog_id.lower()
        return BrowserInfo(
            name=proc,
            process_name=proc,
            exe_path=exe,
            source="os_default",
            prog_id=prog_id,
        )
    except Exception:
        return None


def _find_exe_for_browser_name(browser_name: str, apps_map: dict[str, list[str]]) -> str | None:
    key = browser_name.strip().lower()
    if key in apps_map and apps_map[key]:
        cand = apps_map[key][0]
        if cand.lower().endswith(".exe") and Path(cand).exists():
            return cand
    # Common Windows install paths resolved by name lookup (never assumes a single default)
    prog_files = [Path(r"C:\Program Files"), Path(r"C:\Program Files (x86)")]
    hints = {
        "brave": [r"BraveSoftware\Brave-Browser\Application\brave.exe"],
        "chrome": [r"Google\Chrome\Application\chrome.exe"],
        "edge": [r"Microsoft\Edge\Application\msedge.exe"],
        "msedge": [r"Microsoft\Edge\Application\msedge.exe"],
        "firefox": [r"Mozilla Firefox\firefox.exe"],
    }
    for rel in hints.get(key, []):
        for root in prog_files:
            p = root / rel
            if p.exists():
                return str(p)
    return None


def resolve_browser(
    *,
    explicit: str | None = None,
    confirmed_preference: str | None = None,
    learned_lesson: str | None = None,
    apps_map: dict[str, list[str]] | None = None,
) -> BrowserInfo | None:
    """Resolve target browser using strict hierarchy: Explicit > Preference > Lesson > OS default."""
    os_def = detect_default_browser()
    chosen, source = resolve_with_hierarchy(
        explicit=explicit,
        confirmed_preference=confirmed_preference,
        learned_lesson=learned_lesson,
        os_default=os_def.name if os_def else None,
    )
    if not chosen:
        return None
    norm = chosen.strip().lower()
    if os_def and (norm == os_def.process_name or norm in os_def.name):
        return BrowserInfo(
            name=os_def.name,
            process_name=os_def.process_name,
            exe_path=os_def.exe_path,
            source=source,
            prog_id=os_def.prog_id,
        )
    proc_alias = "msedge" if norm == "edge" else norm
    exe = _find_exe_for_browser_name(norm, apps_map or {})
    return BrowserInfo(name=norm, process_name=proc_alias, exe_path=exe, source=source)


def find_browser_windows(process_name: str) -> list[dict[str, Any]]:
    """Return visible top-level windows owned by the specified browser process."""
    import psutil

    target = process_name.strip().lower().removesuffix(".exe")
    if target == "edge":
        target = "msedge"
    out: list[dict[str, Any]] = []
    for w in _list_top_windows():
        try:
            pname = psutil.Process(w["pid"]).name().lower().removesuffix(".exe")
            if pname == target:
                out.append({**w, "process": pname})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out


def _focus_hwnd(hwnd: int) -> bool:
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.12)
    return int(user32.GetForegroundWindow() or 0) == int(hwnd)


def scan_browser_tabs(hwnd: int) -> dict[str, Any]:
    """Read ordered TabItem titles and address bar URL from a real browser window via UIA."""
    from pywinauto import Desktop

    desk = Desktop(backend="uia")
    win = next((w for w in desk.windows() if getattr(w, "handle", None) == hwnd), None)
    if win is None:
        return {"ok": False, "tabs": [], "url": "", "title": ""}

    tabs_raw: list[tuple[int, str, Any]] = []
    for elem in win.descendants(control_type="TabItem"):
        try:
            info = elem.element_info
            name = (getattr(info, "name", "") or "").strip()
            if not name:
                continue
            try:
                left = int(elem.rectangle().left)
            except Exception:
                left = 0
            tabs_raw.append((left, name[:120], elem))
        except Exception:
            continue

    tabs_raw.sort(key=lambda t: t[0])
    tabs = [{"index": i + 1, "title": name} for i, (_, name, _) in enumerate(tabs_raw)]

    url = ""
    for elem in win.descendants(control_type="Edit"):
        try:
            info = elem.element_info
            name_low = (getattr(info, "name", "") or "").lower()
            if "address" in name_low or "search" in name_low:
                try:
                    url = str(elem.get_value() or "").strip()
                except Exception:
                    url = ""
                break
        except Exception:
            continue

    return {
        "ok": True,
        "hwnd": hwnd,
        "title": (win.window_text() or "")[:120],
        "url": url,
        "tab_count": len(tabs),
        "tabs": tabs,
        "_tab_elems": [e for _, _, e in tabs_raw],
    }


def _match_tab_index(selector: str, tabs: list[dict[str, Any]]) -> int | None:
    """Resolve tab selector (1-based index, relative keyword, title, or hostname) to 0-based index."""
    if not tabs:
        return None
    s = (selector or "").strip().lower()
    if not s:
        return None
    if s.isdigit():
        idx = int(s) - 1
        return idx if 0 <= idx < len(tabs) else None
    if s == "first":
        return 0
    if s == "last":
        return len(tabs) - 1
    # Title or hostname substring match
    for i, tab in enumerate(tabs):
        tlow = str(tab.get("title", "")).lower()
        if s in tlow:
            return i
    return None


def register_browser_window_tools(
    registry: ToolRegistry,
    config: DoomConfig,
    confirmation_gate: ConfirmationGate,
) -> None:
    """Register universal default-browser tab & window tools into the registry."""

    def _get_browser(explicit: str = "") -> BrowserInfo | None:
        prefs = config.raw.get("preferences") or {}
        return resolve_browser(
            explicit=explicit or None,
            confirmed_preference=str(prefs.get("browser") or "") or None,
            apps_map=config.apps,
        )

    def _ensure_window(binfo: BrowserInfo, *, new_window: bool = False, initial_url: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
        wins = find_browser_windows(binfo.process_name)
        if wins and not new_window:
            return wins[0], None
        if not binfo.exe_path or not Path(binfo.exe_path).exists():
            return None, f"Executable not found for browser '{binfo.name}'."
        cmd = [binfo.exe_path]
        if new_window:
            cmd.append("--new-window")
        if initial_url:
            cmd.append(initial_url)
        prev_hwnds = {w["hwnd"] for w in wins}
        subprocess.Popen(cmd, shell=False)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = find_browser_windows(binfo.process_name)
            if new_window:
                fresh = [w for w in cur if w["hwnd"] not in prev_hwnds]
                if fresh:
                    return fresh[0], None
            elif cur:
                return cur[0], None
            time.sleep(0.2)
        return None, f"Browser '{binfo.name}' window did not appear in time."

    def browser_list_tabs(browser: str = "") -> dict[str, Any]:
        binfo = _get_browser(browser)
        if not binfo:
            return make_failure("resolve_browser", "Could not detect a default or requested browser.")
        wins = find_browser_windows(binfo.process_name)
        if not wins:
            return {
                "ok": True,
                "browser": binfo.name,
                "source": binfo.source,
                "windows": [],
                "tab_count": 0,
                "tabs": [],
                "message": f"No open windows for '{binfo.name}'.",
            }
        details = []
        for w in wins:
            snap = scan_browser_tabs(w["hwnd"])
            snap.pop("_tab_elems", None)
            details.append(snap)
        total = sum(int(d.get("tab_count", 0)) for d in details)
        return {
            "ok": True,
            "browser": binfo.name,
            "source": binfo.source,
            "window_count": len(details),
            "tab_count": total,
            "windows": details,
            "tabs": details[0].get("tabs", []) if details else [],
            "data_only": True,
        }

    def browser_open_tabs(urls: list[str], browser: str = "", new_window: bool = False) -> dict[str, Any]:
        from pywinauto import keyboard

        cleaned_urls = [str(u).strip() for u in (urls or []) if str(u).strip()]
        if not cleaned_urls:
            return make_failure("validate_urls", "At least one https:// URL is required.")
        for u in cleaned_urls:
            if not _is_https_url(u):
                return make_failure("validate_url", f"Only https:// URLs are allowed (got '{u}').")

        binfo = _get_browser(browser)
        if not binfo:
            return make_failure("resolve_browser", "Could not resolve target browser.")

        existing_wins = find_browser_windows(binfo.process_name)
        win, err = _ensure_window(binfo, new_window=new_window, initial_url=cleaned_urls[0] if (new_window or not existing_wins) else None)
        if err or not win:
            return make_failure("open_browser", err or "Browser window unavailable.")

        hwnd = win["hwnd"]
        before_snap = scan_browser_tabs(hwnd)
        before_count = int(before_snap.get("tab_count", 0))

        # Wait briefly if we just spawned a new window with URL[0] already passed on CLI
        spawned_with_first = bool(new_window or not existing_wins)
        urls_to_type = cleaned_urls[1:] if spawned_with_first else cleaned_urls

        _focus_hwnd(hwnd)
        for u in urls_to_type:
            keyboard.send_keys("^t", pause=0.04)
            time.sleep(0.18)
            keyboard.send_keys("^l", pause=0.04)
            time.sleep(0.1)
            insert_text(u)
            keyboard.send_keys("{ENTER}", pause=0.05)
            time.sleep(0.35)

        if spawned_with_first:
            time.sleep(0.5)

        after_snap = scan_browser_tabs(hwnd)
        after_count = int(after_snap.get("tab_count", 0))
        sensitive, reason = is_sensitive_screen(after_snap.get("title", ""), after_snap.get("url", ""))
        if sensitive:
            return {**make_failure("sensitive_screen", reason), "sensitive_stop": True}

        expected_delta = len(urls_to_type)
        count_ok = after_count >= before_count + expected_delta if before_count > 0 else after_count >= len(cleaned_urls)
        return {
            "ok": count_ok,
            "verified": count_ok,
            "verification_evidence": f"{binfo.name} hwnd={hwnd} tabs {before_count}->{after_count} (requested {len(cleaned_urls)} ordered URL(s)).",
            "browser": binfo.name,
            "browser_source": binfo.source,
            "hwnd": hwnd,
            "new_window": bool(new_window or not existing_wins),
            "tab_count": after_count,
            "tabs": after_snap.get("tabs", []),
            "message": f"Opened {len(cleaned_urls)} tab(s) in {binfo.name}." if count_ok else f"Tab count verification failed ({before_count}->{after_count}).",
        }

    def browser_switch_tab(selector: str, browser: str = "") -> dict[str, Any]:
        from pywinauto import keyboard

        binfo = _get_browser(browser)
        if not binfo:
            return make_failure("resolve_browser", "Could not resolve target browser.")
        wins = find_browser_windows(binfo.process_name)
        if not wins:
            return make_failure("find_browser", f"No open window for '{binfo.name}'.")
        hwnd = wins[0]["hwnd"]
        before = scan_browser_tabs(hwnd)
        tabs = before.get("tabs", [])
        elems = before.get("_tab_elems", [])
        sel_low = (selector or "").strip().lower()

        _focus_hwnd(hwnd)
        if sel_low == "next":
            keyboard.send_keys("^{TAB}", pause=0.04)
        elif sel_low in {"prev", "previous"}:
            keyboard.send_keys("^+{TAB}", pause=0.04)
        else:
            idx = _match_tab_index(selector, tabs)
            if idx is None:
                return make_failure("find_tab", f"No tab matching '{selector}' in {binfo.name}.", "Use browser_list_tabs to check open tabs.")
            if idx < 8:
                keyboard.send_keys(f"^{idx + 1}", pause=0.04)
            elif idx < len(elems):
                elems[idx].click_input()
            else:
                return make_failure("switch_tab", f"Tab index {idx + 1} could not be activated.")

        time.sleep(0.2)
        after = scan_browser_tabs(hwnd)
        changed = after.get("title") != before.get("title") or after.get("url") != before.get("url")
        return {
            "ok": True,
            "verified": True if changed else None,
            "verification_evidence": f"Active tab title='{after.get('title', '')[:60]}' in {binfo.name}.",
            "browser": binfo.name,
            "title": after.get("title", ""),
            "url": after.get("url", ""),
            "message": f"Switched tab in {binfo.name}.",
        }

    def browser_close_tab(selector: str = "", browser: str = "") -> dict[str, Any]:
        from pywinauto import keyboard

        binfo = _get_browser(browser)
        if not binfo:
            return make_failure("resolve_browser", "Could not resolve target browser.")
        wins = find_browser_windows(binfo.process_name)
        if not wins:
            return make_failure("find_browser", f"No open window for '{binfo.name}'.")
        hwnd = wins[0]["hwnd"]
        before = scan_browser_tabs(hwnd)
        before_count = int(before.get("tab_count", 0))
        if has_unsaved_indicator(before.get("title", "")):
            approved = confirmation_gate.request("browser_close_tab", {"browser": binfo.name, "title": before.get("title", "")})
            if not approved:
                return {**make_failure("user_cancelled", "Tab close cancelled by user."), "user_cancelled": True}

        if selector.strip():
            sw = browser_switch_tab(selector, browser=binfo.name)
            if not sw.get("ok"):
                return sw
        _focus_hwnd(hwnd)
        keyboard.send_keys("^w", pause=0.04)
        time.sleep(0.25)
        after = scan_browser_tabs(hwnd)
        after_count = int(after.get("tab_count", 0))
        decreased = after_count < before_count
        return {
            "ok": decreased or before_count == 0,
            "verified": decreased,
            "verification_evidence": f"{binfo.name} tab count {before_count}->{after_count}.",
            "tab_count": after_count,
            "message": f"Closed tab in {binfo.name}." if decreased else f"Tab count did not decrease ({before_count}->{after_count}).",
        }

    def browser_tab_action(action: str, browser: str = "") -> dict[str, Any]:
        from pywinauto import keyboard

        act = (action or "").strip().lower()
        shortcuts = {
            "reload": "{F5}",
            "back": "%{LEFT}",
            "forward": "%{RIGHT}",
            "duplicate": "^l%d",
            "move_new_window": "^+n",
        }
        if act == "pin":
            return make_failure("unsupported_shortcut", "Pinning tabs has no universal keyboard shortcut across all browsers.", "Use browser UIA context menu if needed.")
        if act not in shortcuts:
            return make_failure("invalid_action", f"Unsupported browser tab action '{action}'.", "Supported: reload, back, forward, duplicate, move_new_window.")

        binfo = _get_browser(browser)
        if not binfo:
            return make_failure("resolve_browser", "Could not resolve target browser.")
        wins = find_browser_windows(binfo.process_name)
        if not wins:
            return make_failure("find_browser", f"No open window for '{binfo.name}'.")
        hwnd = wins[0]["hwnd"]
        before = scan_browser_tabs(hwnd)
        _focus_hwnd(hwnd)
        if act == "duplicate":
            keyboard.send_keys("^l", pause=0.04)
            time.sleep(0.08)
            keyboard.send_keys("%{ENTER}", pause=0.04)
        else:
            keyboard.send_keys(shortcuts[act], pause=0.05)
        time.sleep(0.35)
        after = scan_browser_tabs(hwnd)
        return {
            "ok": True,
            "verified": True if (act == "duplicate" and after.get("tab_count", 0) > before.get("tab_count", 0)) else None,
            "verification_evidence": f"Executed '{act}' on {binfo.name} (tabs {before.get('tab_count', 0)}->{after.get('tab_count', 0)}).",
            "message": f"Executed {act} in {binfo.name}.",
        }

    specs = [
        ("browser_list_tabs", "List windows and ordered tabs of the resolved default/requested browser.", browser_list_tabs, {"type": "object", "properties": {"browser": {"type": "string"}}}),
        (
            "browser_open_tabs",
            "Open one or multiple ordered https:// URLs in the real default browser (reuses existing window unless new_window=true).",
            browser_open_tabs,
            {
                "type": "object",
                "properties": {
                    "urls": {"type": "array", "items": {"type": "string"}},
                    "browser": {"type": "string"},
                    "new_window": {"type": "boolean"},
                },
                "required": ["urls"],
            },
        ),
        ("browser_switch_tab", "Switch tab by 1-based index, next/previous/first/last, title, or hostname.", browser_switch_tab, {"type": "object", "properties": {"selector": {"type": "string"}, "browser": {"type": "string"}}, "required": ["selector"]}),
        ("browser_close_tab", "Close the active or selected tab in the resolved browser.", browser_close_tab, {"type": "object", "properties": {"selector": {"type": "string"}, "browser": {"type": "string"}}}),
        ("browser_tab_action", "Perform reload, back, forward, duplicate, or move_new_window on active browser tab.", browser_tab_action, {"type": "object", "properties": {"action": {"type": "string"}, "browser": {"type": "string"}}, "required": ["action"]}),
    ]
    for name, desc, func, params in specs:
        registry.register(name, desc, func, params)
