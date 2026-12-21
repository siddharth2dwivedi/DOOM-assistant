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
_TIME_RE = re.compile(
    r"^(?:what(?:'s|\s+is)\s+the\s+time|what\s+time\s+is\s+it(?:\s+right\s+now)?|tell\s+time|time(?:\s+right\s+now)?)\??$",
    re.IGNORECASE,
)
_UNDO_RE = re.compile(r"^(?:undo|undo\s+last|revert)$", re.IGNORECASE)
_SUMMARY_RE = re.compile(r"^what\s+did\s+you\s+do\s+today\??$", re.IGNORECASE)


def match_fast_path(
    text: str,
    known_apps: dict[str, list[str]],
    *,
    apps_index: Any | None = None,
    confirmed_music_platform: str | None = None,
    intent: Any | None = None,
) -> tuple[str, dict[str, Any]] | None:
    """Return (tool_name, args) if text matches a local rule, else None.

    Respects explicit platform constraints so Spotify never overrides another platform.
    """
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
        # Allow indexed Start Menu apps on the fast path without burning a Gemini call.
        if apps_index is not None:
            res, app = apps_index.resolve(app_name)
            if res.status == "unique" and app is not None:
                return "open_app", {"app_name": app.name}

    from doom.intent import extract_intent, resolve_with_hierarchy
    from doom.spotify_skill import parse_playback_request

    playback = parse_playback_request(cleaned)
    if playback is not None:
        query, kind = playback
        parsed_intent = intent or extract_intent(cleaned)
        explicit_plat = getattr(parsed_intent, "explicit_platform", None)
        # Apply preference hierarchy: explicit > confirmed preference > (legacy default only if caller passed None)
        if explicit_plat is not None:
            if "spotify" not in explicit_plat.lower():
                return None
            chosen_plat = explicit_plat
        elif confirmed_music_platform is not None:
            chosen_plat, _src = resolve_with_hierarchy(
                explicit=None,
                confirmed_preference=confirmed_music_platform,
            )
            if not chosen_plat or "spotify" not in chosen_plat.lower():
                return None
        return "spotify_play", {"query": query, "kind": kind}

    low = cleaned.lower()
    if low in {"ruko", "cancel shutdown", "abort shutdown", "stop shutdown", "cancel restart"}:
        return "power_abort", {}
    if low in {"enroll my voice", "enroll voice"}:
        return "speaker_enroll", {}
    if low in {"delete my voiceprint", "delete voiceprint", "remove my voiceprint"}:
        return "speaker_delete", {}
    if low in {"show lessons", "what lessons have you learned", "list lessons"}:
        return "lessons_list", {}
    if low in {"forget all lessons", "clear all lessons"}:
        return "lessons_forget_all", {}
    if low.startswith("forget lesson "):
        return "lessons_forget", {"query": cleaned[14:].strip()}
    if low in {"what have you learned", "what have you learned?", "show recently learned tasks", "list learned tasks", "show learned workflows"}:
        return "task_memory_list", {}
    if low in {"forget all tasks", "clear all tasks"}:
        return "task_memory_forget_all", {}
    if low.startswith("forget task "):
        return "task_memory_forget", {"query": cleaned[12:].strip()}
    if low.startswith("pin workflow "):
        return "task_memory_pin", {"query": cleaned[13:].strip(), "pinned": True}
    if low in {"what do you remember", "what do you remember?", "show memories", "list memories"}:
        return "memory_list", {}
    if low in {"forget everything", "clear memory", "clear all memories"}:
        return "memory_forget_all", {}
    if low.startswith("remember "):
        return "memory_remember", {"text": cleaned[9:].strip()}
    if low.startswith("forget "):
        return "memory_forget", {"query": cleaned[7:].strip()}

    return None
