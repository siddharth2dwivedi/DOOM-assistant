"""Generic safety checks for DOOM's universal agent loop (no per-app logic)."""

from __future__ import annotations

import re

# Hard-stop screen keywords (password managers, bank/payment pages, OTP/2FA)
_SENSITIVE_SCREEN_RE = re.compile(
    r"\b("
    r"password|passcode|pin\s+code|sign\s*in|log\s*in|credential|"
    r"bank|banking|upi|otp|one[- ]time\s+password|2fa|verification\s+code|"
    r"netbanking|checkout|credit\s+card|debit\s+card|cvv|paypal|stripe|razorpay"
    r")\b",
    re.IGNORECASE,
)

# Actions matching these labels/intents must pass through the confirmation gate
_CONFIRM_LABEL_RE = re.compile(
    r"\b(send|submit|delete|remove|pay|buy|purchase|confirm|uninstall|erase|format|transfer)\b",
    re.IGNORECASE,
)

# Keyboard shortcuts that can delete, submit, or close unsaved work
_DESTRUCTIVE_KEYS = {
    "alt+f4",
    "ctrl+shift+delete",
    "shift+delete",
    "ctrl+w",
}


def is_sensitive_screen(title: str, extra_text: str = "") -> tuple[bool, str]:
    """Return (True, reason) when the active screen looks like password, bank, or OTP."""
    combined = f"{title} {extra_text}".strip()
    m = _SENSITIVE_SCREEN_RE.search(combined)
    if m:
        return True, f"Sensitive screen detected ('{m.group(0)}'). Action stopped for safety."
    return False, ""


def needs_confirmation_for_label(label: str) -> tuple[bool, str]:
    """Return (True, keyword) if clicking/targeting a label may be irreversible."""
    m = _CONFIRM_LABEL_RE.search(label or "")
    if m:
        return True, m.group(0).lower()
    return False, ""


def needs_confirmation_for_keys(keys: str, window_title: str = "") -> tuple[bool, str]:
    """Return (True, reason) for destructive key combos or closing unsaved windows."""
    normalized = "+".join(part.strip().lower() for part in keys.replace(" ", "").split("+") if part.strip())
    if normalized in _DESTRUCTIVE_KEYS:
        if "*" in window_title or "unsaved" in window_title.lower():
            return True, f"'{keys}' may close unsaved work in '{window_title}'."
        if normalized in {"alt+f4", "ctrl+shift+delete", "shift+delete"}:
            return True, f"'{keys}' is potentially destructive."
    return False, ""


def has_unsaved_indicator(window_title: str) -> bool:
    """Heuristic for unsaved document marker (e.g. leading '*' in Notepad/editors)."""
    t = (window_title or "").strip()
    return t.startswith("*") or "unsaved" in t.lower() or " • " in t
