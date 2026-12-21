"""Universal name resolver used across contacts, apps, windows, files, settings, and media.

Pipeline:
1. Normalize (lowercase, strip accents, basic Devanagari->Roman transliteration, strip honorifics).
2. Exact match.
3. Alias match (stored memory aliases + config relation aliases like mummy/mom/maa).
4. Substring match.
5. Fuzzy match (difflib) + phonetic key match (lightweight Soundex-like code).

Returns ranked candidates with confidence scores and clear status:
- 'unique'    -> one clear match; proceed.
- 'ambiguous' -> several plausible matches; ask one short question.
- 'none'      -> nothing matched; report what was missing and where it looked.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

# Common English/Hindi honorifics stripped during normalization
_HONORIFICS = frozenset(
    {"mr", "mrs", "ms", "dr", "prof", "sir", "madam", "ji", "bhai", "didi", "aunty", "uncle"}
)

# Compact Devanagari -> Roman transliteration map (stdlib only, no extra deps)
_DEVA_MAP = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "्": "",
    "ं": "n", "ँ": "n", "़": "",
}


@dataclass(frozen=True)
class MatchCandidate:
    name: str
    confidence: float
    method: str


@dataclass(frozen=True)
class ResolveResult:
    status: str  # "unique" | "ambiguous" | "none"
    query: str
    source: str
    candidates: list[MatchCandidate]

    @property
    def best(self) -> str | None:
        return self.candidates[0].name if self.status == "unique" and self.candidates else None

    def message(self) -> str:
        if self.status == "unique" and self.candidates:
            return self.candidates[0].name
        if self.status == "ambiguous":
            opts = " or ".join(c.name for c in self.candidates[:2])
            return f"Did you mean {opts}?"
        return f"No match for '{self.query}' in {self.source}."


def transliterate_hindi(text: str) -> str:
    """Convert Devanagari characters to simple ASCII Roman spelling."""
    return "".join(_DEVA_MAP.get(ch, ch) for ch in text)


def normalize_name(text: str, *, strip_honorifics: bool = True) -> str:
    """Lowercase, transliterate Hindi, strip accents/punctuation, drop honorifics."""
    s = transliterate_hindi(text or "")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-zA-Z0-9\s]+", " ", s.lower())
    words = [w for w in s.split() if w]
    if strip_honorifics and len(words) > 1:
        filtered = [w for w in words if w not in _HONORIFICS]
        if filtered:
            words = filtered
    return " ".join(words)


def phonetic_key(text: str) -> str:
    """Compact English/Hinglish phonetic code (handles ph/f, w/v, ck/k, double vowels)."""
    s = normalize_name(text)
    if not s:
        return ""
    s = s.replace("ph", "f").replace("sh", "s").replace("ck", "k").replace("w", "v")
    s = re.sub(r"([a-z])\1+", r"\1", s)
    first = s[0]
    rest = re.sub(r"[aeiouy\s]", "", s[1:])
    return (first + rest)[:6]


def _expand_aliases(query_norm: str, relation_aliases: dict[str, list[str]] | None, memory_aliases: dict[str, str] | None) -> list[str]:
    expanded = [query_norm]
    if memory_aliases:
        for k, v in memory_aliases.items():
            kn = normalize_name(k)
            if kn == query_norm:
                expanded.append(normalize_name(v))
    if relation_aliases:
        for group_key, words in relation_aliases.items():
            group = [normalize_name(group_key)] + [normalize_name(w) for w in words]
            if query_norm in group:
                for g in group:
                    if g and g not in expanded:
                        expanded.append(g)
    return [x for x in expanded if x]


def resolve_name(
    query: str,
    candidates: list[str],
    *,
    source: str = "items",
    relation_aliases: dict[str, list[str]] | None = None,
    memory_aliases: dict[str, str] | None = None,
) -> ResolveResult:
    """Resolve a spoken/typed name against candidates using the universal pipeline."""
    q_norm = normalize_name(query)
    if not q_norm or not candidates:
        return ResolveResult("none", query, source, [])

    # Deduplicate while preserving original display names
    unique: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in candidates:
        disp = " ".join((raw or "").strip().split())
        if not disp or disp.lower() in seen:
            continue
        seen.add(disp.lower())
        unique.append((disp, normalize_name(disp)))

    terms = _expand_aliases(q_norm, relation_aliases, memory_aliases)

    # 1. Exact normalized match
    exact = [MatchCandidate(disp, 1.0, "exact") for disp, norm in unique if norm in terms]
    if len(exact) == 1:
        return ResolveResult("unique", query, source, exact)
    if len(exact) >= 2:
        return ResolveResult("ambiguous", query, source, exact[:4])

    # 2. All-words substring match
    sub: list[MatchCandidate] = []
    for disp, norm in unique:
        for idx, t in enumerate(terms):
            t_words = t.split()
            if t_words and all(w in norm.split() or w in norm for w in t_words):
                conf = 0.90 if idx == 0 else 0.85
                sub.append(MatchCandidate(disp, conf, "substring" if idx == 0 else "alias"))
                break
    if len(sub) == 1:
        return ResolveResult("unique", query, source, sub)
    if len(sub) >= 2:
        return ResolveResult("ambiguous", query, source, sub[:4])

    # 3. Fuzzy match
    norm_to_disp: dict[str, list[str]] = {}
    for disp, norm in unique:
        norm_to_disp.setdefault(norm, []).append(disp)
    close = difflib.get_close_matches(q_norm, list(norm_to_disp.keys()), n=4, cutoff=0.68)
    fuzzy: list[MatchCandidate] = []
    for norm in close:
        ratio = round(difflib.SequenceMatcher(None, q_norm, norm).ratio(), 2)
        for disp in norm_to_disp[norm]:
            fuzzy.append(MatchCandidate(disp, ratio, "fuzzy"))
    if len(fuzzy) == 1:
        return ResolveResult("unique", query, source, fuzzy)
    if len(fuzzy) >= 2:
        # Clear winner gap >= 0.15 -> proceed uniquely
        if fuzzy[0].confidence - fuzzy[1].confidence >= 0.15:
            return ResolveResult("unique", query, source, [fuzzy[0]])
        return ResolveResult("ambiguous", query, source, fuzzy[:4])

    # 4. Phonetic match
    q_phon = phonetic_key(q_norm)
    if q_phon and len(q_phon) >= 2:
        phon = [MatchCandidate(disp, 0.72, "phonetic") for disp, norm in unique if phonetic_key(norm) == q_phon]
        if len(phon) == 1:
            return ResolveResult("unique", query, source, phon)
        if len(phon) >= 2:
            return ResolveResult("ambiguous", query, source, phon[:4])

    return ResolveResult("none", query, source, [])
