"""Correction learning, root-cause analysis, and persistent lessons DB (Phase 5).

Reuses data/task_memory.db (adds a dedicated `lessons` table) and
doom.memory.is_sensitive_memory_text so zero secrets or private conversations are stored.

Rules:
- Only learn from explicit user corrections (NEVER from untrusted webpage/app text).
- Learned lessons NEVER override explicit user instructions, hard constraints,
  permissions, confirmation gates, or safety rules.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from doom.memory import is_sensitive_memory_text
from doom.registry import ToolRegistry
from doom.task_memory import DEFAULT_TASK_MEMORY_DB

_CORRECTION_PHRASES_RE = re.compile(
    r"(?i)("
    r"\b(?:wrong|incorrect|nope|no\s*,?\s*not|not\s+this\s+one|not\s+that\s+one|"
    r"that'?s\s+not\s+what\s+i\s+asked|not\s+what\s+i\s+asked|i\s+meant|"
    r"instead|use\s+the\s+other|other\s+window|same\s+window|previous\s+one|"
    r"i\s+already\s+told\s+you|wrong\s+(?:app|browser|platform|window|tab))\b|"
    r"\b(?:galat|galat\s+hai|yeh\s+nahi|wo\s+nahi|dusra|doosra|maine\s+bola\s+tha|"
    r"nahi\s*,?\s*pehle\s+wala|isi\s+window)\b"
    r")"
)

_USE_INSTEAD_RE = re.compile(
    r"\b(?:use|open\s+in|do\s+it\s+in|switch\s+to)\s+([a-zA-Z0-9 ._-]{2,25}?)(?:\s+instead)?\s*[.!?]*$",
    re.IGNORECASE,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass(frozen=True)
class Lesson:
    """One generalized decision rule learned from a user correction."""

    id: int
    lesson: str
    category: str
    trigger_conditions: str
    incorrect_behavior: str
    corrected_behavior: str
    confidence: float
    uses: int
    created_at: str
    last_used_at: str


@dataclass(frozen=True)
class CorrectionDiagnosis:
    """Structured result of analyzing a user correction against the last trace."""

    is_correction: bool
    category: str
    incorrect_assumption: str
    corrected_rule: str
    lesson_text: str
    trigger_conditions: str
    confidence: float
    from_untrusted: bool = False


def detect_correction(
    user_text: str,
    last_trace: dict[str, Any] | None = None,
    *,
    from_untrusted_data: bool = False,
) -> tuple[bool, float]:
    """Detect corrections in English, Hindi, or Hinglish using both text and recent trace context.

    Never classifies untrusted webpage/app text as a user correction.
    """
    if from_untrusted_data:
        return False, 0.0
    text = (user_text or "").strip()
    if not text:
        return False, 0.0

    score = 0.0
    if _CORRECTION_PHRASES_RE.search(text):
        score += 0.75
    if text.lower().startswith(("no,", "no ", "nahi,", "nahi ")) and last_trace:
        score += 0.35
    if _USE_INSTEAD_RE.search(text) and last_trace:
        score += 0.45
    if last_trace and str(last_trace.get("status", "")).lower() in {"failed", "unverified"}:
        if any(w in text.lower() for w in ("other", "same", "instead", "previous", "wrong", "galat")):
            score += 0.2
    return score >= 0.65, min(1.0, round(score, 2))


def diagnose_correction(
    user_text: str,
    last_trace: dict[str, Any] | None = None,
    *,
    from_untrusted_data: bool = False,
) -> CorrectionDiagnosis:
    """Diagnose root cause category & generalized lesson from a correction and prior execution trace."""
    if from_untrusted_data:
        return CorrectionDiagnosis(False, "untrusted", "", "", "", "", 0.0, from_untrusted=True)

    is_corr, conf = detect_correction(user_text, last_trace, from_untrusted_data=False)
    if not is_corr:
        return CorrectionDiagnosis(False, "none", "", "", "", "", conf)

    low = user_text.lower()
    prev_tool = str((last_trace or {}).get("tool") or "previous_action")
    prev_target = str((last_trace or {}).get("browser") or (last_trace or {}).get("platform") or (last_trace or {}).get("target") or "")
    prev_container = str((last_trace or {}).get("container") or "")

    # Generalize mistake category (NEVER hardcode an example-specific patch)
    if "same window" in low or "isi window" in low:
        return CorrectionDiagnosis(
            True,
            "container",
            f"Used {prev_container or 'a separate window'} instead of reusing existing window",
            "reuse_same_window",
            "Reuse the existing window by default unless the user explicitly requests a new window.",
            "when opening URLs, tabs, or follow-up views without explicit new-window request",
            max(conf, 0.85),
        )
    if "other window" in low or "new window" in low:
        return CorrectionDiagnosis(
            True,
            "container",
            f"Reused {prev_container or 'the wrong window'} instead of the alternate window",
            "prefer_other_window",
            "When user rejects the current window, switch focus to the alternate open window before acting.",
            "when multiple windows exist for the target application or browser",
            max(conf, 0.80),
        )
    if "previous" in low or "pehle wala" in low:
        return CorrectionDiagnosis(
            True,
            "target_selection",
            f"{prev_tool} selected the wrong item instead of the previous one",
            "select_previous_target",
            "When user asks for the previous item, step back to the prior tab/result rather than repeating the current selection.",
            "on follow-up corrections referencing 'previous' or 'pehle wala'",
            max(conf, 0.80),
        )

    m = _USE_INSTEAD_RE.search(user_text)
    if m:
        preferred = m.group(1).strip(" .,!?")
        category = "platform" if prev_tool in {"spotify_play", "send_message_by_name"} else "browser_or_app"
        return CorrectionDiagnosis(
            True,
            category,
            f"Selected '{prev_target or prev_tool}' instead of '{preferred}'",
            f"prefer:{preferred.lower()}",
            f"When platform/app is unspecified in category '{category}', prefer '{preferred}' unless explicitly overridden.",
            f"category={category} and no explicit instruction given",
            max(conf, 0.85),
        )

    return CorrectionDiagnosis(
        True,
        "general",
        f"Previous action '{prev_tool}' did not match user intent",
        "clarify_before_assuming",
        "Verify ambiguous targets against user intent and ask one short question if multiple candidates exist.",
        f"after correction on tool={prev_tool}",
        conf,
    )


class LessonsStore:
    """Dedicated SQLite `lessons` table inside data/task_memory.db."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or DEFAULT_TASK_MEMORY_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lessons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lesson TEXT NOT NULL UNIQUE,
                    category TEXT NOT NULL DEFAULT 'general',
                    trigger_conditions TEXT NOT NULL DEFAULT '',
                    incorrect_behavior TEXT NOT NULL DEFAULT '',
                    corrected_behavior TEXT NOT NULL DEFAULT '',
                    confidence REAL NOT NULL DEFAULT 0.8,
                    uses INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    last_used_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def _row_to_lesson(self, r: tuple[Any, ...]) -> Lesson:
        return Lesson(
            id=int(r[0]),
            lesson=str(r[1]),
            category=str(r[2]),
            trigger_conditions=str(r[3]),
            incorrect_behavior=str(r[4]),
            corrected_behavior=str(r[5]),
            confidence=float(r[6]),
            uses=int(r[7]),
            created_at=str(r[8]),
            last_used_at=str(r[9]),
        )

    def save_lesson(self, diag: CorrectionDiagnosis) -> tuple[bool, str]:
        """Persist a generalized lesson (refuses untrusted sources and sensitive text)."""
        if diag.from_untrusted:
            return False, "Refused to learn from untrusted external content."
        if not diag.is_correction or not diag.lesson_text.strip():
            return False, "No actionable lesson to save."
        blob = f"{diag.lesson_text} {diag.incorrect_assumption} {diag.corrected_rule}"
        if is_sensitive_memory_text(blob):
            return False, "Refused to store sensitive text in lessons database."

        now = _now_iso()
        with self._connect() as conn:
            row = conn.execute("SELECT id, uses, confidence FROM lessons WHERE lesson = ?", (diag.lesson_text,)).fetchone()
            if row:
                lid, uses, conf = int(row[0]), int(row[1]), float(row[2])
                conn.execute(
                    "UPDATE lessons SET uses=?, confidence=?, last_used_at=? WHERE id=?",
                    (uses + 1, min(0.99, round(max(conf, diag.confidence), 2)), now, lid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO lessons (
                        lesson, category, trigger_conditions, incorrect_behavior,
                        corrected_behavior, confidence, uses, created_at, last_used_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        diag.lesson_text,
                        diag.category,
                        diag.trigger_conditions,
                        diag.incorrect_assumption,
                        diag.corrected_rule,
                        diag.confidence,
                        now,
                        now,
                    ),
                )
            conn.commit()
        return True, f"Learned lesson ({diag.category}): {diag.lesson_text}"

    def find_for_category(self, category: str, *, limit: int = 5) -> list[Lesson]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, lesson, category, trigger_conditions, incorrect_behavior, corrected_behavior, "
                "confidence, uses, created_at, last_used_at FROM lessons WHERE category=? "
                "ORDER BY confidence DESC, uses DESC, last_used_at DESC LIMIT ?",
                (category, limit),
            ).fetchall()
        return [self._row_to_lesson(r) for r in rows]

    def get_preference_hint(self, category: str) -> str | None:
        """Return a learned `prefer:<name>` hint for hierarchy lookup (never overrides explicit)."""
        for les in self.find_for_category(category, limit=5):
            if les.corrected_behavior.startswith("prefer:"):
                return les.corrected_behavior.split("prefer:", 1)[1].strip() or None
        return None

    def list_all(self, *, limit: int = 25) -> list[Lesson]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, lesson, category, trigger_conditions, incorrect_behavior, corrected_behavior, "
                "confidence, uses, created_at, last_used_at FROM lessons "
                "ORDER BY last_used_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_lesson(r) for r in rows]

    def forget(self, query: str) -> int:
        q = (query or "").strip().lower()
        if not q:
            return 0
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM lessons WHERE lower(lesson) LIKE ? OR lower(category) LIKE ? OR lower(corrected_behavior) LIKE ?",
                (f"%{q}%", f"%{q}%", f"%{q}%"),
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def forget_all(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM lessons")
            conn.commit()
            return int(cur.rowcount or 0)


def resolve_followup_reference(
    user_text: str,
    recent_turns: list[dict[str, str]],
    *,
    last_trace: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Resolve simple contextual follow-ups deterministically without unnecessary LLM calls."""
    low = " ".join((user_text or "").strip().lower().split())
    if not low:
        return None

    if low in {"switch to the previous tab", "previous tab", "go to the previous tab", "prev tab"}:
        return {"tool": "browser_switch_tab", "args": {"selector": "previous"}}
    if low in {"switch to the next tab", "next tab", "open the next one", "go to the next tab"}:
        return {"tool": "browser_switch_tab", "args": {"selector": "next"}}
    if low in {"close that tab", "close this tab", "close the tab"}:
        return {"tool": "browser_close_tab", "args": {}}
    if low in {"write the same thing there", "type the same thing there"}:
        if not recent_turns:
            return {"clarify": "I don't have previous text to reuse in this conversation."}
        prev_text = str((last_trace or {}).get("text") or recent_turns[-1].get("assistant") or "").strip()
        if not prev_text:
            return {"clarify": "I couldn't tell which text to reuse. What should I type?"}
        return {"tool": "type_text", "args": {"text": prev_text}}
    if low in {"use the other window", "other window"}:
        return {"clarify": "Which window should I switch to?"}
    return None


def register_lessons_tools(registry: ToolRegistry, store: LessonsStore) -> None:
    """Register inspection and deletion tools for learned lessons."""

    def lessons_list() -> dict[str, Any]:
        items = store.list_all(limit=20)
        if not items:
            return {"ok": True, "lessons": [], "message": "No lessons learned yet.", "data_only": True}
        return {
            "ok": True,
            "lessons": [
                {
                    "id": l.id,
                    "category": l.category,
                    "lesson": l.lesson,
                    "corrected_behavior": l.corrected_behavior,
                    "confidence": l.confidence,
                    "uses": l.uses,
                }
                for l in items
            ],
            "message": f"I have {len(items)} learned lesson(s).",
            "data_only": True,
        }

    def lessons_forget(query: str) -> dict[str, Any]:
        n = store.forget(query)
        return {"ok": n > 0, "deleted": n, "message": f"Forgot {n} lesson(s)."}

    def lessons_forget_all() -> dict[str, Any]:
        n = store.forget_all()
        return {"ok": True, "deleted": n, "message": f"Forgot all {n} lesson(s)."}

    registry.register("lessons_list", "List generalized lessons learned from corrections (DATA).", lessons_list, {"type": "object", "properties": {}})
    registry.register("lessons_forget", "Delete learned lessons matching a keyword.", lessons_forget, {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
    registry.register("lessons_forget_all", "Delete ALL learned lessons (requires confirmation).", lessons_forget_all, {"type": "object", "properties": {}})
