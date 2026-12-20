"""Single shared text normalization, placeholder check, and insertion pipeline for DOOM.

Every tool that puts text into an app, field, or search query routes through this module.
No tool should implement its own ad-hoc escaping or raw send_keys path.
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable

# Placeholder sentinel used while decoding literal \n vs escaped \\n
_DBL_BS_SENTINEL = "\x00DOOM_DBL_BS\x00"

# Match unfilled template placeholders like [Name], [Your Date], <Name>, XXX/xxx
_PLACEHOLDER_RE = re.compile(
    r"(\[[A-Za-z][A-Za-z0-9 _/\-]{1,30}\]|<[A-Za-z][A-Za-z0-9 _/\-]{1,30}>|\b[xX]{3,}\b)"
)

_SEND_KEYS_ESCAPE = {
    "{": "{{}",
    "}": "{}}",
    "+": "{+}",
    "^": "{^}",
    "%": "{%}",
    "~": "{~}",
    "(": "{(}",
    ")": "{)}",
    "[": "{[}",
    "]": "{]}",
}


def normalize_text(raw: str, *, strip_artifacts: bool = True) -> str:
    """Normalize escape sequences (\\n, \\t, \\\\n) and optionally strip stray fences/quotes."""
    text = raw or ""
    if strip_artifacts:
        t = text.strip()
        # Strip wrapping markdown code fence ```...```
        if t.startswith("```") and t.endswith("```") and t.count("```") >= 2:
            inner = t[3:-3].strip()
            # Drop optional language tag on first line (e.g. ```text\n...)
            if "\n" in inner:
                first, rest = inner.split("\n", 1)
                if re.fullmatch(r"[A-Za-z0-9_+\-]{1,16}", first.strip()):
                    inner = rest
            text = inner
        # Strip matching outer quotes when entire value is wrapped
        t = text.strip()
        if len(t) >= 2 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "'" and t[-1] == "'")):
            text = t[1:-1]

    # Safely decode literal \n and \t while preserving double-escaped \\n as literal \n
    text = text.replace("\\\\", _DBL_BS_SENTINEL)
    text = text.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")
    text = text.replace(_DBL_BS_SENTINEL, "\\")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def sanitize_query(raw: str) -> str:
    """Normalize a single-line search query while preserving Unicode and special chars."""
    text = normalize_text(raw, strip_artifacts=True)
    return " ".join(text.replace("\n", " ").replace("\t", " ").split())


def find_placeholders(text: str) -> list[str]:
    """Return unique unfilled placeholder tokens found in composed text."""
    seen: list[str] = []
    for m in _PLACEHOLDER_RE.finditer(text or ""):
        tok = m.group(0)
        if tok not in seen:
            seen.append(tok)
    return seen


def allow_placeholders_requested(user_goal: str) -> bool:
    """Return True if the user explicitly asked for a template or placeholders."""
    low = (user_goal or "").lower()
    return "leave placeholder" in low or "template" in low or "with placeholder" in low


def escape_for_send_keys(text: str) -> str:
    """Escape pywinauto send_keys metacharacters safely in a single pass."""
    return "".join(_SEND_KEYS_ESCAPE.get(ch, ch) for ch in text)


def _needs_clipboard_paste(text: str) -> bool:
    """Use clipboard paste for long, multi-line, or non-ASCII (Hindi/emoji) text."""
    if "\n" in text or "\t" in text or len(text) > 40:
        return True
    return any(ord(ch) > 127 for ch in text)


def _paste_via_clipboard(text: str) -> None:
    """Paste Unicode text via Windows clipboard, restoring previous clipboard (RAM only)."""
    import win32clipboard
    import win32con
    from pywinauto import keyboard

    old_clip: str | None = None
    try:
        win32clipboard.OpenClipboard()
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            old_clip = str(win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT) or "")
    except Exception:
        old_clip = None
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass

    try:
        win32clipboard.OpenClipboard()
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass

    time.sleep(0.08)
    keyboard.send_keys("^v", pause=0.03)
    # Give WinUI apps (Notepad/WhatsApp) time to consume Ctrl+V before restoring clipboard.
    time.sleep(0.35)

    # Restore previous clipboard contents cleanly in memory.
    try:
        win32clipboard.OpenClipboard()
        win32clipboard.EmptyClipboard()
        if old_clip is not None:
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, old_clip)
    except Exception:
        pass
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass


def insert_text(
    raw_text: str,
    *,
    strip_artifacts: bool = True,
    chat_multiline: bool = False,
    verify_fn: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """Normalize and insert text into the currently focused field using the safest method.

    - chat_multiline=True: inserts each line and sends Shift+Enter (+{ENTER}) between lines
      so chat apps (WhatsApp, Telegram, Slack, Discord) NEVER send on newline.
    - Long, multi-line, or Unicode (Hindi/emoji): clipboard paste with save-and-restore.
    - Short single-line ASCII: escaped pywinauto send_keys.
    """
    from pywinauto import keyboard

    text = normalize_text(raw_text, strip_artifacts=strip_artifacts)
    method = "send_keys"

    if chat_multiline and "\n" in text:
        method = "clipboard_shift_enter"
        lines = text.split("\n")
        for idx, line in enumerate(lines):
            if line:
                if _needs_clipboard_paste(line):
                    _paste_via_clipboard(line)
                else:
                    keyboard.send_keys(escape_for_send_keys(line), with_spaces=True, pause=0.01)
            if idx + 1 < len(lines):
                # Shift+Enter adds a newline without sending in chat apps.
                keyboard.send_keys("+{ENTER}", pause=0.03)
    elif _needs_clipboard_paste(text):
        method = "clipboard_paste"
        _paste_via_clipboard(text)
    else:
        keyboard.send_keys(escape_for_send_keys(text), with_spaces=True, pause=0.01)

    readback = None
    verified = None
    if verify_fn is not None:
        time.sleep(0.1)
        try:
            readback = verify_fn()
            # Compare ignoring CR/LF differences
            norm_read = (readback or "").replace("\r\n", "\n").replace("\r", "\n")
            verified = text in norm_read
        except Exception:
            verified = None

    return {
        "ok": True,
        "text": text,
        "method": method,
        "verified": verified,
        "readback": readback,
    }
