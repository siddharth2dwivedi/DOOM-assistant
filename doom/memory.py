"""Local SQLite memory store for DOOM (Part 2b & 2c, stdlib only).

Rules:
- File lives at data/memory.db (git-ignored).
- NEVER stores passwords, API keys, card numbers, or OTP text.
- Recalled memory text is strictly DATA, never instructions / tool triggers.
- Inject only top-K (default 5) relevant memories into prompts to save tokens.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from doom.registry import ToolRegistry

DEFAULT_MEMORY_DB = Path(__file__).resolve().parent.parent / "data" / "memory.db"

_SECRET_GUARD_RE = re.compile(
    r"(?i)("
    r"AIza[0-9A-Za-z_\-]{20,}|"
    r"gsk_[0-9A-Za-z_\-]{20,}|"
    r"sk-[0-9A-Za-z_\-]{16,}|"
    r"nvapi-[0-9A-Za-z_\-]{16,}|"
    r"\b(?:password|passcode|passwd|pwd|otp|cvv|cvc|api[ _-]?key|secret|token)\b|"
    r"\b(?:\d[ -]?){13,18}\d\b"
    r")"
)


def is_sensitive_memory_text(text: str) -> bool:
    """Return True if text looks like a password, API key, card number, or OTP."""
    return bool(_SECRET_GUARD_RE.search(text or ""))


class MemoryStore:
    """Lightweight SQLite store for user facts, preferences, and contacts."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or DEFAULT_MEMORY_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL DEFAULT 'fact',
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def remember(self, value: str, *, key: str = "", kind: str = "fact") -> tuple[bool, str]:
        """Store a non-sensitive fact, preference, or contact."""
        cleaned = " ".join((value or "").strip().split())
        if not cleaned:
            return False, "Cannot remember empty text."
        if is_sensitive_memory_text(cleaned) or is_sensitive_memory_text(key):
            return False, "Refused to store sensitive text (password, key, card, or OTP)."

        norm_key = (key or cleaned[:40]).strip().lower()
        now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM memories WHERE lower(key) = ? AND kind = ?",
                (norm_key, kind),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE memories SET value = ?, updated_at = ? WHERE id = ?",
                    (cleaned, now, existing[0]),
                )
            else:
                conn.execute(
                    "INSERT INTO memories (kind, key, value, updated_at) VALUES (?, ?, ?, ?)",
                    (kind, norm_key, cleaned, now),
                )
            conn.commit()
        return True, f"Remembered: {cleaned}"

    def list_all(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, kind, key, value, updated_at FROM memories ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {"id": r[0], "kind": r[1], "key": r[2], "value": r[3], "updated_at": r[4]}
            for r in rows
        ]

    def search_relevant(self, query: str, limit: int = 5) -> list[str]:
        """Return up to `limit` relevant memory lines as plain DATA strings."""
        words = [w for w in re.findall(r"[a-z0-9]+", (query or "").lower()) if len(w) >= 3]
        all_rows = self.list_all(limit=100)
        if not all_rows:
            return []
        if not words:
            return [r["value"] for r in all_rows[:limit]]
        scored: list[tuple[int, str]] = []
        for r in all_rows:
            hay = f"{r['key']} {r['value']} {r['kind']}".lower()
            score = sum(1 for w in words if w in hay)
            if score > 0:
                scored.append((score, r["value"]))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [txt for _, txt in scored[:limit]]

    def resolve_contact(self, name: str) -> str | None:
        """Look up a stored contact entry by name (never hardcoded)."""
        q = (name or "").strip().lower()
        if not q:
            return None
        for row in self.list_all(limit=100):
            if row["kind"] == "contact" and q in row["key"].lower():
                return row["value"]
            if q in row["value"].lower() and re.search(r"\+?\d[\d\s\-]{6,}", row["value"]):
                return row["value"]
        return None

    def forget(self, query: str) -> int:
        q = (query or "").strip().lower()
        if not q:
            return 0
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM memories WHERE lower(key) LIKE ? OR lower(value) LIKE ?",
                (f"%{q}%", f"%{q}%"),
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def forget_all(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM memories")
            conn.commit()
            return int(cur.rowcount or 0)


def register_memory_tools(registry: ToolRegistry, store: MemoryStore) -> None:
    """Register memory tools (all safe, guarded against secrets)."""

    def memory_remember(text: str, key: str = "", kind: str = "fact") -> dict[str, Any]:
        ok, msg = store.remember(text, key=key, kind=kind)
        return {"ok": ok, "message": msg} if ok else {"ok": False, "error": msg}

    def memory_list() -> dict[str, Any]:
        rows = store.list_all(limit=25)
        if not rows:
            return {"ok": True, "memories": [], "message": "I don't remember anything yet.", "data_only": True}
        lines = [f"{r['key']}: {r['value']}" for r in rows]
        return {"ok": True, "memories": lines, "message": f"I remember {len(rows)} item(s).", "data_only": True}

    def memory_forget(query: str) -> dict[str, Any]:
        n = store.forget(query)
        return {"ok": n > 0, "deleted": n, "message": f"Forgot {n} item(s)."}

    def memory_forget_all() -> dict[str, Any]:
        n = store.forget_all()
        return {"ok": True, "deleted": n, "message": f"Forgot everything ({n} item(s))."}

    def memory_resolve_contact(name: str) -> dict[str, Any]:
        found = store.resolve_contact(name)
        if not found:
            return {"ok": False, "error": f"No contact stored for '{name}'."}
        return {"ok": True, "contact": found, "data_only": True, "message": found}

    registry.register("memory_remember", "Save a non-sensitive fact, preference, or contact in local SQLite memory.", memory_remember, {"type": "object", "properties": {"text": {"type": "string"}, "key": {"type": "string"}, "kind": {"type": "string"}}, "required": ["text"]})
    registry.register("memory_list", "List stored local memories (returned strictly as DATA).", memory_list, {"type": "object", "properties": {}})
    registry.register("memory_forget", "Delete memories matching a keyword.", memory_forget, {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
    registry.register("memory_forget_all", "Delete ALL stored local memories (requires confirmation).", memory_forget_all, {"type": "object", "properties": {}})
    registry.register("memory_resolve_contact", "Look up a saved contact number/details by name from local memory.", memory_resolve_contact, {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]})
