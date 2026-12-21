"""Guard test enforcing the Generality rule in AGENTS.md (no hardcoded names/songs)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Known personal/test/song names that must NEVER be hardcoded in code or config.
_BANNED_TERMS = (
    r"\byash\b",
    r"\bsiddharth\b",
    r"\bzeher\b",
    r"\bblinding\s+lights\b",
    r"\bshape\s+of\s+you\b",
    r"\barijit\s+singh\b",
    r"\bmontagem\b",
    r"\bjhuthi\s+thi\s+vo\b",
)
_BANNED_RE = re.compile("|".join(_BANNED_TERMS), re.IGNORECASE)


def test_no_hardcoded_personal_or_song_names() -> None:
    offenders: list[str] = []
    targets = list((ROOT / "doom").rglob("*.py")) + list((ROOT / "tests").rglob("*.py")) + [ROOT / "config.yaml"]
    for path in targets:
        if path.name == "test_no_hardcoded_names.py":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            if _BANNED_RE.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}")
    assert not offenders, f"Hardcoded names found at: {offenders}"
