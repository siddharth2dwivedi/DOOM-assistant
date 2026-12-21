"""Windows SAPI TTS voice selector matching reply language when installed."""

from __future__ import annotations

import re
from typing import Any

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")


def detect_language(text: str) -> str:
    """Lightweight script detector: returns 'hi' for Devanagari, else 'en'."""
    if _DEVANAGARI_RE.search(text or ""):
        return "hi"
    return "en"


def list_sapi_voices() -> list[dict[str, str]]:
    """Return installed Windows SAPI voices with description and LCID hex code."""
    import comtypes.client

    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    out: list[dict[str, str]] = []
    for token in voice.GetVoices():
        out.append(
            {
                "description": str(token.GetDescription() or ""),
                "language": str(token.GetAttribute("Language") or ""),
            }
        )
    return out


def select_sapi_voice(voice_obj: Any, text: str) -> tuple[bool, str]:
    """Select a matching installed SAPI voice for `text` (hi -> 439 LCID, en -> 409 LCID)."""
    lang = detect_language(text)
    target_lcids = ("439", "4009") if lang == "hi" else ("409", "809", "4009")
    try:
        tokens = voice_obj.GetVoices()
        for token in tokens:
            lcid = str(token.GetAttribute("Language") or "").lower()
            desc = str(token.GetDescription() or "")
            if any(code in lcid for code in target_lcids):
                voice_obj.Voice = token
                return True, desc
    except Exception:
        pass
    return False, f"No installed SAPI voice for '{lang}' (using default)."
