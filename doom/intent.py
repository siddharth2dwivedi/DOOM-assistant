"""Universal structured Intent representation and preference hierarchy (Phase 1).

No hardcoded personal, contact, song, or app-specific logic:
platform/browser/app sets can be passed from config.yaml, and unknown names
stated explicitly by the user are still captured verbatim as hard constraints.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_MARKERS = frozenset(
    {
        "kholo", "khol", "chalao", "chala", "bajao", "baja", "karo", "kar", "band",
        "pe", "par", "mein", "me", "batao", "dikhao", "likho", "bhejo", "galat",
        "nahi", "haan", "abhi", "phir", "dobara", "pehle", "aaj", "kya", "kaise",
    }
)

_CORRECTION_PATTERNS = (
    re.compile(r"\b(?:wrong|incorrect|not this one|not that one|other app|other application)\b", re.IGNORECASE),
    re.compile(r"\b(?:i already told you|same window|wrong platform|wrong browser|wrong app)\b", re.IGNORECASE),
    re.compile(r"\b(?:galat|yeh nahi|wo nahi|dusra|doosra|maine bola tha)\b", re.IGNORECASE),
)

_FOLLOWUP_PATTERNS = (
    re.compile(r"^(?:now|also|and then|then|next|switch to|open the next|previous)\b", re.IGNORECASE),
    re.compile(r"\b(?:that one|this one|the same thing|same to|do that again|it again)\b", re.IGNORECASE),
)

_REPETITION_PATTERNS = (
    re.compile(r"\b(?:repeat|again|do that again|dobara|phir se)\b", re.IGNORECASE),
)

_NEW_WINDOW_RE = re.compile(r"\b(?:new\s+window|separate\s+window|alag\s+window|nayi\s+window)\b", re.IGNORECASE)
_SAME_WINDOW_RE = re.compile(r"\b(?:same\s+window|existing\s+window|current\s+window|isi\s+window)\b", re.IGNORECASE)
_TAB_RE = re.compile(r"\b(?:new\s+tabs?|tabs?|tab\s+mein|tab\s+me)\b", re.IGNORECASE)
_WINDOW_WORD_RE = re.compile(r"\bwindows?\b", re.IGNORECASE)
_ORDER_RE = re.compile(r"\b(?:in\s+order|in\s+that\s+order|first\b.*\bthen|followed\s+by|phir)\b", re.IGNORECASE)

# Extract "<verb> ... (on|in|using|via) <target>" or "<target> (pe|par|me|mein)"
_TARGET_AFTER_PREP_RE = re.compile(
    r"\b(?:on|in|using|via)\s+(?:the\s+|my\s+)?([a-zA-Z0-9][a-zA-Z0-9 ._-]{0,30}?)"
    r"(?=\s+(?:and|then|with|to|for|using|via|in|on|as|new|same|tab|window)\b|[,.!?]|$)",
    re.IGNORECASE,
)
_TARGET_BEFORE_HINDI_PREP_RE = re.compile(
    r"\b([a-zA-Z0-9][a-zA-Z0-9 ._-]{0,25}?)\s+(?:pe|par|mein|me)\b",
    re.IGNORECASE,
)
_STOP_TARGETS = frozenset(
    {
        "a", "an", "the", "this", "that", "it", "same", "new", "existing", "current",
        "tab", "tabs", "window", "windows", "order", "english", "hindi", "hinglish",
        "background", "foreground", "front", "desktop", "screen", "my", "your", "here", "there",
    }
)

_SEND_TO_RE = re.compile(
    r"\b(?:message|msg|text|send\s+(?:a\s+)?(?:message|email|mail)?\s*to)\s+([a-zA-Z0-9][a-zA-Z0-9 ._-]{0,30}?)(?=\s+(?:on|in|via|saying|that|:)|[,.!?]|$)",
    re.IGNORECASE,
)

_PLAY_ACTION_RE = re.compile(r"\b(?:play|listen|stream|chala\s*do|chalao|bajao|baja\s*do)\b", re.IGNORECASE)
_OPEN_ACTION_RE = re.compile(r"\b(?:open|launch|start|kholo|khol\s*do)\b", re.IGNORECASE)
_SEARCH_ACTION_RE = re.compile(r"\b(?:search|look\s*up|find|google|khojo)\b", re.IGNORECASE)
_CLOSE_ACTION_RE = re.compile(r"\b(?:close|quit|exit|band\s*karo|band\s*kar\s*do)\b", re.IGNORECASE)
_SWITCH_ACTION_RE = re.compile(r"\b(?:switch|focus|go\s+to|next\s+tab|previous\s+tab|prev\s+tab)\b", re.IGNORECASE)
_SEND_ACTION_RE = re.compile(r"\b(?:send|message|msg|email|bhejo)\b", re.IGNORECASE)
_COMPOSE_ACTION_RE = re.compile(r"\b(?:write|draft|compose|type|likho)\b", re.IGNORECASE)


@dataclass(frozen=True)
class HardConstraint:
    """One explicit user-stated constraint that no provider plan may violate."""

    kind: str  # platform | application | browser | container | order | count | destination | sequence
    value: str
    source: str = "explicit"


@dataclass(frozen=True)
class Intent:
    """Common structured intent extracted before routing or planning."""

    raw_text: str
    action: str = "unknown"
    objects: tuple[str, ...] = ()
    explicit_platform: str | None = None
    explicit_application: str | None = None
    explicit_browser: str | None = None
    container: str | None = None  # "tab" | "same_window" | "new_window" | "window"
    expected_count: int | None = None
    order_required: bool = False
    destination: str | None = None
    language: str = "en"
    continues_previous: bool = False
    is_correction: bool = False
    is_repetition: bool = False
    expected_final_state: str = ""
    constraints: tuple[HardConstraint, ...] = ()
    conflicts: tuple[str, ...] = field(default_factory=tuple)

    def has_conflicts(self) -> bool:
        return bool(self.conflicts)


def detect_command_language(text: str) -> str:
    """Classify command language as 'hi' (Devanagari), 'hinglish', or 'en'."""
    if _DEVANAGARI_RE.search(text or ""):
        return "hi"
    tokens = set(re.findall(r"[a-z]+", (text or "").lower()))
    if tokens & _HINGLISH_MARKERS:
        return "hinglish"
    return "en"


def resolve_with_hierarchy(
    *,
    explicit: str | None = None,
    confirmed_preference: str | None = None,
    learned_lesson: str | None = None,
    os_default: str | None = None,
) -> tuple[str | None, str]:
    """Apply strict priority: Explicit > Confirmed preference > Learned lesson > OS default > Ask."""
    for value, source in (
        (explicit, "explicit"),
        (confirmed_preference, "confirmed_preference"),
        (learned_lesson, "learned_lesson"),
        (os_default, "os_default"),
    ):
        cleaned = (value or "").strip()
        if cleaned:
            return cleaned, source
    return None, "ask_user"


def _normalize_token_set(items: Iterable[str] | None) -> set[str]:
    return {" ".join(str(x).strip().lower().split()) for x in (items or []) if str(x).strip()}


def _split_ordered_objects(text: str) -> list[str]:
    """Split multi-object phrases separated by commas, 'and', or 'then'."""
    # Strip trailing container/platform clause before splitting objects.
    cleaned = re.sub(
        r"\s+(?:in|on|using|via)\s+(?:a\s+|the\s+|my\s+)?(?:same|new|existing)?\s*(?:window|tab|browser|[a-z0-9._-]+).*$",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^(?:open|launch|start|play|close|search|look\s+up|visit)\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip(" .,!?")
    if not cleaned:
        return []
    parts = re.split(r"\s*(?:,|\band\s+then\b|\bthen\b|\band\b|\baur\b)\s*", cleaned, flags=re.IGNORECASE)
    return [p.strip(" .,!?") for p in parts if p.strip(" .,!?")]


def _detect_action(text: str) -> str:
    if _SEND_ACTION_RE.search(text):
        return "send"
    if _PLAY_ACTION_RE.search(text):
        return "play"
    if _CLOSE_ACTION_RE.search(text):
        return "close"
    if _SWITCH_ACTION_RE.search(text):
        return "switch"
    if _SEARCH_ACTION_RE.search(text):
        return "search"
    if _COMPOSE_ACTION_RE.search(text):
        return "compose"
    if _OPEN_ACTION_RE.search(text):
        return "open"
    if text.strip().endswith("?") or text.lower().startswith(("what", "when", "where", "who", "how", "why")):
        return "query"
    return "unknown"


def _expected_state_for(action: str, objects: tuple[str, ...], container: str | None) -> str:
    if not action or action == "unknown":
        return ""
    obj_str = ", ".join(objects[:4]) if objects else "target"
    if container:
        return f"{action}:{obj_str} ({container})"
    return f"{action}:{obj_str}"


def extract_intent(
    text: str,
    *,
    known_apps: Iterable[str] | None = None,
    known_browsers: Iterable[str] | None = None,
    known_platforms: Iterable[str] | None = None,
) -> Intent:
    """Parse raw user command into a structured Intent with hard constraints."""
    raw = " ".join((text or "").strip().split())
    if not raw:
        return Intent(raw_text="")

    apps_set = _normalize_token_set(known_apps)
    browsers_set = _normalize_token_set(known_browsers)
    platforms_set = _normalize_token_set(known_platforms)

    action = _detect_action(raw)
    language = detect_command_language(raw)
    is_correction = any(p.search(raw) for p in _CORRECTION_PATTERNS)
    is_repetition = any(p.search(raw) for p in _REPETITION_PATTERNS)
    continues_previous = any(p.search(raw) for p in _FOLLOWUP_PATTERNS)

    # Container detection & conflict check
    has_new_win = bool(_NEW_WINDOW_RE.search(raw))
    has_same_win = bool(_SAME_WINDOW_RE.search(raw))
    has_tab = bool(_TAB_RE.search(raw))
    conflicts: list[str] = []
    container: str | None = None

    if has_new_win and has_same_win:
        conflicts.append("Conflicting container instructions: both 'same window' and 'new window' requested.")
        container = None
    elif has_new_win:
        container = "new_window"
    elif has_same_win:
        container = "same_window"
    elif has_tab:
        container = "tab"
    elif _WINDOW_WORD_RE.search(raw):
        container = "window"

    # Extract explicit targets mentioned via prepositions (English + Hindi/Hinglish)
    explicit_targets: list[str] = []
    for rx in (_TARGET_AFTER_PREP_RE, _TARGET_BEFORE_HINDI_PREP_RE):
        for m in rx.finditer(raw):
            cand = " ".join(m.group(1).strip().lower().split())
            if not cand or cand in _STOP_TARGETS:
                continue
            if cand.startswith(("a ", "an ", "the ")):
                cand = cand.split(" ", 1)[1].strip()
            if cand and cand not in _STOP_TARGETS and cand not in explicit_targets:
                explicit_targets.append(cand)

    explicit_browser: str | None = None
    explicit_platform: str | None = None
    explicit_application: str | None = None

    for t in explicit_targets:
        if t in browsers_set or t.endswith(" browser"):
            explicit_browser = t.removesuffix(" browser").strip()
            explicit_application = explicit_application or explicit_browser
        elif t in platforms_set:
            explicit_platform = t
        elif t in apps_set:
            explicit_application = t
        elif action in {"play", "search", "send"} and explicit_platform is None:
            # Generic fallback: ANY explicit target after on/in/using/via/pe/par is a hard constraint.
            explicit_platform = t
        elif explicit_application is None:
            explicit_application = t

    # Destination extraction for messaging actions
    destination: str | None = None
    if action == "send":
        sm = _SEND_TO_RE.search(raw)
        if sm:
            dest_cand = sm.group(1).strip(" .,!?")
            if dest_cand.lower() not in _STOP_TARGETS:
                destination = dest_cand

    # Ordered objects
    raw_objs = _split_ordered_objects(raw) if action in {"open", "play", "search", "close"} else []
    objects = tuple(raw_objs)
    order_required = bool(_ORDER_RE.search(raw)) or (len(objects) >= 2 and action in {"open", "search"})
    expected_count = len(objects) if len(objects) >= 2 else (1 if objects else None)

    constraints: list[HardConstraint] = []
    if explicit_platform:
        constraints.append(HardConstraint("platform", explicit_platform))
    if explicit_browser:
        constraints.append(HardConstraint("browser", explicit_browser))
    if explicit_application:
        constraints.append(HardConstraint("application", explicit_application))
    if container:
        constraints.append(HardConstraint("container", container))
    if destination:
        constraints.append(HardConstraint("destination", destination))
    if order_required and expected_count and expected_count >= 2:
        constraints.append(HardConstraint("order", " | ".join(objects)))
        constraints.append(HardConstraint("count", str(expected_count)))

    return Intent(
        raw_text=raw,
        action=action,
        objects=objects,
        explicit_platform=explicit_platform,
        explicit_application=explicit_application,
        explicit_browser=explicit_browser,
        container=container,
        expected_count=expected_count,
        order_required=order_required,
        destination=destination,
        language=language,
        continues_previous=continues_previous,
        is_correction=is_correction,
        is_repetition=is_repetition,
        expected_final_state=_expected_state_for(action, objects, container),
        constraints=tuple(constraints),
        conflicts=tuple(conflicts),
    )
