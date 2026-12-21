"""Generic Spotify playback skill/recipe (zero hardcoded songs or artists).

Supports English and Hindi/Hinglish phrases:
- "play <query>", "play my <playlist>", "play some <mood/genre>"
- "play song/playlist/album/artist <query> [on spotify]"
- "spotify pe <query> chala do", "<query> chala do", "<query> bajao"

Flow:
1. Open Spotify search URI (spotify:search:<encoded>) — allowed only via config.allowed_uri_schemes.
2. Wait for Spotify window and UI results to load.
3. Prefer matching section/button via pywinauto UIA (playlist/album/artist/song/top result).
4. Verify via winrt SMTC media_list_sessions that Spotify status == PLAYING (4).
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any
from urllib.parse import quote

from doom.config import DoomConfig
from doom.failure import make_failure
from doom.registry import ToolRegistry
from doom.universal_tools import _find_window, _find_window_by_process, _smtc_list_sessions_async

# Hindi / Hinglish & English playback patterns
_PLAY_PATTERNS = (
    # "spotify pe <x> chala do" / "spotify par <x> chalao"
    re.compile(r"^spotify\s+(?:pe|par|me|mein)\s+(.+?)\s+(?:chala\s*do|chalao|bajao|baja\s*do|play\s*karo)$", re.IGNORECASE),
    # "<x> on spotify" variants
    re.compile(r"^(?:play|start)\s+(.+?)\s+(?:on|in)\s+spotify$", re.IGNORECASE),
    # "<x> chala do" / "<x> bajao" (excluding bare "play" / "pause")
    re.compile(r"^(?:gaana\s+)?(.+?)\s+(?:chala\s*do|chalao|bajao|baja\s*do)$", re.IGNORECASE),
    # "play <x>" (skip plain "play" / "play pause")
    re.compile(r"^play\s+(?!pause$)(.+)$", re.IGNORECASE),
)

_TYPE_PREFIXES = (
    (re.compile(r"^(?:my\s+)?playlist\s+(.+)$", re.IGNORECASE), "playlist"),
    (re.compile(r"^my\s+(.+?)\s+playlist$", re.IGNORECASE), "playlist"),
    (re.compile(r"^my\s+(.+)$", re.IGNORECASE), "playlist"),
    (re.compile(r"^(?:the\s+)?album\s+(.+)$", re.IGNORECASE), "album"),
    (re.compile(r"^(?:the\s+)?artist\s+(.+)$", re.IGNORECASE), "artist"),
    (re.compile(r"^(?:the\s+)?song\s+(.+)$", re.IGNORECASE), "song"),
    (re.compile(r"^(?:the\s+)?track\s+(.+)$", re.IGNORECASE), "song"),
    (re.compile(r"^some\s+(.+)$", re.IGNORECASE), "top"),
)


def parse_playback_request(text: str) -> tuple[str, str] | None:
    """Return (query, requested_type) if text asks to play music, else None."""
    cleaned = " ".join((text or "").strip().split())
    if not cleaned:
        return None
    low = cleaned.lower()
    if low in {"play", "pause", "play pause", "resume"}:
        return None

    raw_query = None
    for pat in _PLAY_PATTERNS:
        m = pat.match(cleaned)
        if m:
            raw_query = m.group(1).strip(" .,!?\"'")
            break
    if not raw_query:
        return None

    kind = "top"
    query = raw_query
    for type_re, detected_kind in _TYPE_PREFIXES:
        tm = type_re.match(query)
        if tm:
            query = tm.group(1).strip(" .,!?\"'")
            kind = detected_kind
            break

    # Remove trailing "playlist" / "album" / "song" hints while keeping query clean
    if kind == "top":
        for suffix, detected_kind in ((" playlist", "playlist"), (" album", "album"), (" song", "song"), (" artist", "artist")):
            if query.lower().endswith(suffix) and len(query) > len(suffix):
                query = query[: -len(suffix)].strip()
                kind = detected_kind
                break

    if not query:
        return None
    return query, kind


def _spotify_session_info() -> dict[str, Any] | None:
    """Return current Spotify SMTC session dict if present."""
    try:
        sessions = asyncio.run(_smtc_list_sessions_async())
    except Exception:
        return None
    for s in sessions:
        if "spotify" in str(s.get("app_id", "")).lower():
            return s
    return None


def _is_playing_status(status: Any) -> bool:
    s = str(status).upper()
    return s == "4" or "PLAYING" in s


def _find_spotify_window() -> dict[str, Any] | None:
    """Spotify title changes to 'Artist - Track' when playing; match by process name first."""
    return _find_window_by_process("spotify") or _find_window("spotify")


def _click_play_in_spotify(query: str, kind: str) -> bool:
    """Use pywinauto UIA on Spotify window to play the best matching result."""
    from pywinauto import Desktop, keyboard

    win_info = _find_spotify_window()
    if win_info is None:
        return False

    desktop = Desktop(backend="uia")
    win = None
    for w in desktop.windows():
        try:
            if w.handle == win_info["hwnd"]:
                win = w
                break
        except Exception:
            continue
    if win is None:
        return False

    try:
        win.set_focus()
    except Exception:
        pass

    time.sleep(0.3)

    # Walk Spotify UIA descendants after search filter chips ("Playlists"/"Artists"/"Albums").
    saw_filter_chip = False
    target_btn = None
    chip_target = {"playlist": "playlists", "album": "albums", "artist": "artists"}.get(kind)

    descendants = list(win.descendants())
    if chip_target:
        for elem in descendants:
            try:
                info = elem.element_info
                if str(getattr(info, "control_type", "")) == "ListItem":
                    name = (getattr(info, "name", "") or "").strip().lower()
                    if name == chip_target:
                        elem.click_input()
                        time.sleep(0.9)
                        descendants = list(win.descendants())
                        break
            except Exception:
                continue

    for elem in descendants:
        try:
            info = elem.element_info
            ctype = str(getattr(info, "control_type", "") or "")
            name = (getattr(info, "name", "") or "").strip()
            nlow = name.lower()
            if ctype == "ListItem" and nlow in {"albums", "playlists", "artists", "podcasts & shows", "genres & moods"}:
                saw_filter_chip = True
                continue
            if not saw_filter_chip or ctype != "Button":
                continue
            if nlow == "play" or (nlow.startswith("play ") and "pause" not in nlow and "add to" not in nlow):
                target_btn = elem
                break
        except Exception:
            continue

    if target_btn is not None:
        try:
            target_btn.click_input()
            return True
        except Exception:
            try:
                target_btn.invoke()
                return True
            except Exception:
                pass

    # For Playlists/Artists/Albums tabs, the card hides its Play button until opened:
    # open the first matching card after the filter chip, then click its page Play button.
    if chip_target:
        saw_chip = False
        first_card = None
        for elem in descendants:
            try:
                info = elem.element_info
                ctype = str(getattr(info, "control_type", "") or "")
                name = (getattr(info, "name", "") or "").strip()
                nlow = name.lower()
                if ctype == "ListItem" and nlow in {"albums", "playlists", "artists", "podcasts & shows", "genres & moods"}:
                    saw_chip = True
                    continue
                if saw_chip and ctype in {"Button", "Link"} and name and nlow not in {"all", "songs", "albums", "playlists", "artists"}:
                    if len(name) >= 2:
                        first_card = elem
                        break
            except Exception:
                continue
        if first_card is not None:
            try:
                first_card.click_input()
                time.sleep(1.2)
                for elem in win.descendants():
                    try:
                        info = elem.element_info
                        if str(getattr(info, "control_type", "")) == "Button":
                            nlow = (getattr(info, "name", "") or "").strip().lower()
                            if nlow == "play" or (nlow.startswith("play ") and "pause" not in nlow):
                                elem.click_input()
                                return True
                    except Exception:
                        continue
            except Exception:
                pass

    return False


def play_on_spotify(config: DoomConfig, query: str, kind: str = "top") -> dict[str, Any]:
    """Generic Spotify search + play + SMTC PLAYING verification."""
    from doom.text_output import sanitize_query

    cleaned_query = sanitize_query(query)
    if not cleaned_query:
        return {"ok": False, "error": "Playback query cannot be empty."}
    if "spotify" not in config.allowed_uri_schemes:
        return {"ok": False, "error": "URI scheme 'spotify:' is not allowed in config.yaml."}

    was_open = _find_spotify_window() is not None
    # Encode query safely for Spotify search URI (chip filter handles playlist/album/artist).
    encoded = quote(cleaned_query, safe="")
    search_uri = f"spotify:search:{encoded}"

    prev_info = _spotify_session_info()
    prev_title = (prev_info or {}).get("title", "")

    os.startfile(search_uri)  # type: ignore[attr-defined]

    # Wait for Spotify window (longer if cold-starting).
    wait_limit = 8.0 if not was_open else 2.5
    deadline = time.monotonic() + wait_limit
    while time.monotonic() < deadline:
        if _find_spotify_window() is not None:
            break
        time.sleep(0.25)

    if _find_spotify_window() is None:
        return make_failure("open_spotify", "Spotify window did not open in time.", "Verify Spotify is installed and allowed.")

    # Give Spotify SPA time to load search results for the query.
    time.sleep(2.0 if not was_open else 1.5)

    clicked = _click_play_in_spotify(cleaned_query, kind)
    if not clicked:
        return make_failure(
            "click_play",
            f"Could not find a playable result for '{cleaned_query}' in Spotify.",
            "Try a shorter query or specify song/playlist/artist.",
        )

    # Poll SMTC to verify playback actually started (PLAYING).
    verify_deadline = time.monotonic() + 4.0
    info = None
    while time.monotonic() < verify_deadline:
        info = _spotify_session_info()
        if info and _is_playing_status(info.get("status")):
            if info.get("title") and (info.get("title") != prev_title or not _is_playing_status((prev_info or {}).get("status"))):
                return {
                    "ok": True,
                    "verified": True,
                    "verification_evidence": f"SMTC status PLAYING for '{info['title']}'.",
                    "title": info["title"],
                    "query": cleaned_query,
                    "kind": kind,
                    "message": f"Playing {info['title']}.",
                }
        time.sleep(0.35)

    was_playing = _is_playing_status((prev_info or {}).get("status"))
    info = info or _spotify_session_info()
    if info and _is_playing_status(info.get("status")):
        if not was_playing or (info.get("title") and info.get("title") != prev_title):
            return {
                "ok": True,
                "verified": True,
                "verification_evidence": f"SMTC status PLAYING for '{info.get('title') or cleaned_query}'.",
                "title": info.get("title", ""),
                "query": cleaned_query,
                "kind": kind,
                "message": f"Playing {info.get('title') or cleaned_query}.",
            }
        return {
            **make_failure(
                "verify_playback",
                f"Spotify stayed on '{info.get('title')}' instead of playing '{cleaned_query}'.",
                "Retry or check whether the track is available.",
            ),
            "verified": False,
            "last_session": info,
        }
    return {
        **make_failure(
            "verify_playback",
            f"Spotify did not start playing '{cleaned_query}'.",
            "Check Spotify UI visibility and active audio output.",
        ),
        "verified": False,
        "last_session": info,
    }


def register_spotify_skill(registry: ToolRegistry, config: DoomConfig) -> None:
    """Register the generic spotify_play tool into the registry."""

    def spotify_play(query: str, kind: str = "top") -> dict[str, Any]:
        return play_on_spotify(config, query, kind)

    registry.register(
        "spotify_play",
        "Search and play any song, playlist, album, artist, or mood on Spotify generically.",
        spotify_play,
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-form search query."},
                "kind": {"type": "string", "description": "Optional: top, song, playlist, album, artist."},
            },
            "required": ["query"],
        },
    )
