"""Offline local fast-path matcher (zero Gemini calls, < 2s response)."""

from __future__ import annotations

import re
from typing import Any

# Simple regex patterns for common offline commands.
_OPEN_APP_RE = re.compile(r"^(?:open|launch|start)\s+([a-z0-9 _\-]+)$", re.IGNORECASE)
_VOLUME_RE = re.compile(r"^(?:set\s+)?volume(?:\s+to)?\s+(\d{1,3})\s*%?$", re.IGNORECASE)
_MUTE_RE = re.compile(r"^mute(?:\s+audio|\s+sound)?$", re.IGNORECASE)
_UNMUTE_RE = re.compile(r"^unmute(?:\s+audio|\s+sound)?$", re.IGNORECASE)
_PLAY_PAUSE_RE = re.compile(r"^(?:play|pause|play\s+pause|media\s+play\s+pause)$", re.IGNORECASE)
_TIME_RE = re.compile(r"^(?:what(?:'s| is)\s+the\s+time|tell\s+time|time)$", re.IGNORECASE)
_UNDO_RE = re.compile(r"^(?:undo|undo\s+last|revert)$", re.IGNORECASE)
_SUMMARY_RE = re.compile(r"^what\s+did\s+you\s+do\s+today\??$", re.IGNORECASE)


def match_fast_path(text: str, known_apps: dict[str, list[str]]) -> tuple[str, dict[str, Any]] | None:
    """Return (tool_name, args) if text matches a local rule, else None."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return None

    m = _VOLUME_RE.match(cleaned)
    if m:
        return "set_volume", {"level": int(m.group(1))}

    if _MUTE_RE.match(cleaned):
        return "mute", {"state": True}

    if _UNMUTE_RE.match(cleaned):
        return "mute", {"state": False}

    if _PLAY_PAUSE_RE.match(cleaned):
        return "media_play_pause", {}

    if _TIME_RE.match(cleaned):
        return "tell_time", {}

    if _UNDO_RE.match(cleaned):
        return "undo_last", {}

    if _SUMMARY_RE.match(cleaned):
        return "action_summary", {}

    m = _OPEN_APP_RE.match(cleaned)
    if m:
        app_name = m.group(1).strip().lower()
        if app_name in known_apps:
            return "open_app", {"app_name": app_name}

    from doom.spotify_skill import parse_playback_request

    playback = parse_playback_request(cleaned)
    if playback is not None:
        query, kind = playback
        return "spotify_play", {"query": query, "kind": kind}

    low = cleaned.lower()
    if low in {"what do you remember", "what do you remember?", "show memories", "list memories"}:
        return "memory_list", {}
    if low in {"forget everything", "clear memory", "clear all memories"}:
        return "memory_forget_all", {}
    if low.startswith("remember "):
        return "memory_remember", {"text": cleaned[9:].strip()}
    if low.startswith("forget "):
        return "memory_forget", {"query": cleaned[7:].strip()}

    return None
