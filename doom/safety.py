"""Config-driven generic safety checks for DOOM (no per-app logic)."""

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

DEFAULT_CONFIRM_LABELS = (
    "send", "delete", "remove", "pay", "buy", "purchase", "uninstall", "erase", "format", "transfer"
)
DEFAULT_CONFIRM_KEYS = frozenset({"ctrl+shift+delete", "shift+delete"})


def is_sensitive_screen(title: str, extra_text: str = "") -> tuple[bool, str]:
    """Return (True, reason) when active screen looks like password, bank, or OTP."""
    combined = f"{title} {extra_text}".strip()
    m = _SENSITIVE_SCREEN_RE.search(combined)
    if m:
        return True, f"Sensitive screen detected ('{m.group(0)}'). Stopped for safety."
    return False, ""


def needs_confirmation_for_label(
    label: str,
    confirm_labels: list[str] | tuple[str, ...] = DEFAULT_CONFIRM_LABELS,
) -> tuple[bool, str]:
    """Return (True, keyword) if label matches any configured confirm_rules.labels keyword."""
    text = (label or "").strip()
    if not text or not confirm_labels:
        return False, ""
    pattern = r"\b(" + "|".join(re.escape(k.strip()) for k in confirm_labels if k.strip()) + r")\b"
    m = re.search(pattern, text, re.IGNORECASE)
    if m:
        return True, m.group(0).lower()
    return False, ""


def needs_confirmation_for_keys(
    keys: str,
    window_title: str = "",
    confirm_keys: set[str] | frozenset[str] = DEFAULT_CONFIRM_KEYS,
) -> tuple[bool, str]:
    """Return (True, reason) for destructive key combos or closing unsaved work."""
    normalized = "+".join(part.strip().lower() for part in keys.replace(" ", "").split("+") if part.strip())
    if normalized in confirm_keys:
        return True, f"'{keys}' is potentially destructive."
    if normalized in {"alt+f4", "ctrl+w"} and has_unsaved_indicator(window_title):
        return True, f"'{keys}' may close unsaved work in '{window_title}'."
    return False, ""


def has_unsaved_indicator(window_title: str) -> bool:
    """Heuristic for unsaved document marker (e.g. leading '*' in Notepad/editors)."""
    t = (window_title or "").strip()
    return t.startswith("*") or "unsaved" in t.lower() or " • " in t
