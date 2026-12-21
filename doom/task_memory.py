"""Persistent SQLite task-memory and parameterized workflow cache (Phase 3).

Storage: data/task_memory.db (git-ignored via data/).
Reuses doom.memory.is_sensitive_memory_text and doom.verifier.NON_IDEMPOTENT_TOOLS.

Key guarantees:
- Stores HOW to perform verified workflows (parameterized recipes), NOT private message
  contents, passwords, API keys, OTPs, or screenshots.
- Separates execution memory (task_recipes) from completed-state memory (state_cache).
- Never automatically replays non-idempotent actions (send, delete, pay, etc.).
- Marks repeatedly failing recipes stale so broken workflows are never replayed blindly.
"""

from __future__ import annotations

import json
import re
import sqlite3
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from doom.memory import is_sensitive_memory_text
from doom.registry import ToolRegistry
from doom.verifier import NON_IDEMPOTENT_TOOLS

DEFAULT_TASK_MEMORY_DB = Path(__file__).resolve().parent.parent / "data" / "task_memory.db"
STALE_FAILURE_THRESHOLD = 2


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _normalize_sig(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9{}_.:-]+", (text or "").lower()))


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 2}


def _contains_sensitive(obj: Any) -> bool:
    try:
        blob = json.dumps(obj, ensure_ascii=False)
    except Exception:
        blob = str(obj)
    return is_sensitive_memory_text(blob)


@dataclass(frozen=True)
class TaskRecipe:
    """One verified parameterized workflow stored in SQLite."""

    id: int
    signature: str
    category: str
    steps: list[dict[str, Any]]
    required_tools: list[str]
    postconditions: list[str]
    target_strategy: str
    success_count: int
    fail_count: int
    avg_ms: float
    median_ms: float
    confidence: float
    pinned: bool
    stale: bool
    last_success_at: str
    correction_notes: str

    def is_replay_safe(self) -> bool:
        """True only if active (not stale), confident, and contains zero non-idempotent tools."""
        if self.stale or self.confidence < 0.5:
            return False
        for t in self.required_tools:
            if t.strip().lower() in NON_IDEMPOTENT_TOOLS:
                return False
        return bool(self.steps)


def parameterize_step_args(tool: str, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Replace concrete example values with generic parameter placeholders when safe."""
    out: dict[str, Any] = {}
    params: dict[str, str] = {}
    for k, v in (args or {}).items():
        if k in {"app_name", "title_query", "query", "url", "browser", "recipient_name"} and isinstance(v, str):
            placeholder = "{" + k + "}"
            out[k] = placeholder
            params[k] = v
        elif k == "urls" and isinstance(v, list):
            out[k] = ["{url_" + str(i + 1) + "}" for i in range(len(v))]
            for i, u in enumerate(v):
                params[f"url_{i + 1}"] = str(u)
        else:
            out[k] = v
    return out, params


def instantiate_recipe(recipe: TaskRecipe, params: dict[str, Any]) -> list[dict[str, Any]]:
    """Fill generic `{param}` placeholders in a recipe without mutating the stored template."""

    def _fill(val: Any) -> Any:
        if isinstance(val, str):
            m = re.fullmatch(r"\{([a-zA-Z0-9_]+)\}", val.strip())
            if m and m.group(1) in params:
                return params[m.group(1)]
            out_s = val
            for pk, pv in params.items():
                if isinstance(pv, str):
                    out_s = out_s.replace("{" + pk + "}", pv)
            return out_s
        if isinstance(val, list):
            return [_fill(x) for x in val]
        if isinstance(val, dict):
            return {dk: _fill(dv) for dk, dv in val.items()}
        return val

    return [{"tool": s["tool"], "args": _fill(s.get("args") or {})} for s in recipe.steps]


def next_incomplete_step(steps: list[dict[str, Any]], completed_indices: set[int]) -> int | None:
    """Return index of the first incomplete step (never re-runs completed steps)."""
    for idx in range(len(steps)):
        if idx not in completed_indices:
            return idx
    return None


class TaskMemoryStore:
    """SQLite-backed task memory separating execution recipes from current state."""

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
                CREATE TABLE IF NOT EXISTS task_recipes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signature TEXT NOT NULL UNIQUE,
                    category TEXT NOT NULL DEFAULT 'general',
                    recipe_json TEXT NOT NULL,
                    required_tools_json TEXT NOT NULL,
                    postconditions_json TEXT NOT NULL,
                    target_strategy TEXT NOT NULL DEFAULT '',
                    success_count INTEGER NOT NULL DEFAULT 0,
                    fail_count INTEGER NOT NULL DEFAULT 0,
                    latencies_json TEXT NOT NULL DEFAULT '[]',
                    confidence REAL NOT NULL DEFAULT 0.8,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    stale INTEGER NOT NULL DEFAULT 0,
                    last_success_at TEXT NOT NULL DEFAULT '',
                    correction_notes TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS state_cache (
                    state_key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    observed_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def _row_to_recipe(self, row: tuple[Any, ...]) -> TaskRecipe:
        lats = json.loads(row[9] or "[]")
        avg_ms = round(statistics.mean(lats), 1) if lats else 0.0
        med_ms = round(statistics.median(lats), 1) if lats else 0.0
        return TaskRecipe(
            id=int(row[0]),
            signature=str(row[1]),
            category=str(row[2]),
            steps=json.loads(row[3]),
            required_tools=json.loads(row[4]),
            postconditions=json.loads(row[5]),
            target_strategy=str(row[6]),
            success_count=int(row[7]),
            fail_count=int(row[8]),
            avg_ms=avg_ms,
            median_ms=med_ms,
            confidence=float(row[10]),
            pinned=bool(row[11]),
            stale=bool(row[12]),
            last_success_at=str(row[13]),
            correction_notes=str(row[14]),
        )

    def save_verified_recipe(
        self,
        *,
        signature: str,
        category: str,
        steps: list[dict[str, Any]],
        postconditions: list[str] | None = None,
        target_strategy: str = "",
        latency_ms: float = 0.0,
        correction_notes: str = "",
    ) -> tuple[bool, str]:
        """Persist a verified workflow recipe (refuses secrets and private message bodies)."""
        norm_sig = _normalize_sig(signature)
        if not norm_sig or not steps:
            return False, "Signature and steps are required."

        # Strip sensitive message text before persisting any messaging tool recipe
        sanitized_steps: list[dict[str, Any]] = []
        req_tools: list[str] = []
        for s in steps:
            tool = str(s.get("tool") or "").strip()
            if not tool:
                continue
            args = dict(s.get("args") or {})
            if tool == "send_message_by_name" and "message" in args:
                args["message"] = "{content}"
            if _contains_sensitive(args) or is_sensitive_memory_text(norm_sig) or is_sensitive_memory_text(correction_notes):
                return False, "Refused to store sensitive data in task memory."
            sanitized_steps.append({"tool": tool, "args": args})
            if tool not in req_tools:
                req_tools.append(tool)

        if not sanitized_steps:
            return False, "No valid steps to save."

        now = _now_iso()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, success_count, fail_count, latencies_json, pinned, correction_notes FROM task_recipes WHERE signature = ?",
                (norm_sig,),
            ).fetchone()
            if row:
                rid, sc, fc, lats_raw, pinned, prev_notes = row
                lats = list(json.loads(lats_raw or "[]"))
                if latency_ms > 0:
                    lats.append(round(float(latency_ms), 1))
                    lats = lats[-20:]
                sc_new = int(sc) + 1
                conf = min(0.99, round(sc_new / max(1, sc_new + int(fc)), 2))
                notes = correction_notes or prev_notes
                conn.execute(
                    """
                    UPDATE task_recipes
                    SET category=?, recipe_json=?, required_tools_json=?, postconditions_json=?,
                        target_strategy=?, success_count=?, latencies_json=?, confidence=?,
                        stale=0, last_success_at=?, correction_notes=?
                    WHERE id=?
                    """,
                    (
                        category,
                        json.dumps(sanitized_steps),
                        json.dumps(req_tools),
                        json.dumps(list(postconditions or [])),
                        target_strategy,
                        sc_new,
                        json.dumps(lats),
                        conf,
                        now,
                        notes,
                        rid,
                    ),
                )
            else:
                lats = [round(float(latency_ms), 1)] if latency_ms > 0 else []
                conn.execute(
                    """
                    INSERT INTO task_recipes (
                        signature, category, recipe_json, required_tools_json, postconditions_json,
                        target_strategy, success_count, fail_count, latencies_json, confidence,
                        pinned, stale, last_success_at, correction_notes
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, 0, ?, 0.85, 0, 0, ?, ?)
                    """,
                    (
                        norm_sig,
                        category,
                        json.dumps(sanitized_steps),
                        json.dumps(req_tools),
                        json.dumps(list(postconditions or [])),
                        target_strategy,
                        json.dumps(lats),
                        now,
                        correction_notes,
                    ),
                )
            conn.commit()
        return True, f"Learned workflow '{norm_sig}'."

    def lookup_exact(self, signature: str, *, include_stale: bool = False) -> TaskRecipe | None:
        norm_sig = _normalize_sig(signature)
        if not norm_sig:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, signature, category, recipe_json, required_tools_json, postconditions_json, "
                "target_strategy, success_count, fail_count, latencies_json, confidence, pinned, stale, "
                "last_success_at, correction_notes FROM task_recipes WHERE signature = ?",
                (norm_sig,),
            ).fetchone()
        if not row:
            return None
        rec = self._row_to_recipe(row)
        if rec.stale and not include_stale:
            return None
        return rec

    def lookup_semantic(
        self,
        query: str,
        *,
        category: str | None = None,
        min_score: float = 0.5,
    ) -> TaskRecipe | None:
        """Find best active non-stale recipe by token overlap (plus category boost)."""
        q_toks = _tokens(query)
        if not q_toks:
            return None
        best_rec: TaskRecipe | None = None
        best_score = 0.0
        for rec in self.list_recipes(limit=100, include_stale=False):
            if category and rec.category != category:
                continue
            r_toks = _tokens(rec.signature) - {"url", "app", "name", "query", "browser", "container", "content", "contact"}
            if not r_toks:
                continue
            overlap = len(q_toks & r_toks) / max(1, len(r_toks))
            score = overlap * rec.confidence
            if rec.pinned:
                score += 0.1
            if score >= min_score and score > best_score:
                best_score = score
                best_rec = rec
        return best_rec

    def record_failure(self, recipe_id: int, reason: str = "") -> bool:
        """Increment failure count; mark recipe stale once threshold is reached."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT success_count, fail_count, correction_notes FROM task_recipes WHERE id = ?",
                (recipe_id,),
            ).fetchone()
            if not row:
                return False
            sc, fc, prev_notes = int(row[0]), int(row[1]), str(row[2] or "")
            fc_new = fc + 1
            conf = max(0.05, round(sc / max(1, sc + fc_new), 2))
            stale = 1 if fc_new >= STALE_FAILURE_THRESHOLD else 0
            note = f"{prev_notes} | fail: {reason[:80]}".strip(" |") if reason else prev_notes
            conn.execute(
                "UPDATE task_recipes SET fail_count=?, confidence=?, stale=?, correction_notes=? WHERE id=?",
                (fc_new, conf, stale, note[:400], recipe_id),
            )
            conn.commit()
            return bool(stale)

    def pin(self, query: str, pinned: bool = True) -> int:
        q = _normalize_sig(query)
        if not q:
            return 0
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE task_recipes SET pinned=? WHERE signature LIKE ?",
                (1 if pinned else 0, f"%{q}%"),
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def list_recipes(self, *, limit: int = 25, include_stale: bool = True) -> list[TaskRecipe]:
        sql = (
            "SELECT id, signature, category, recipe_json, required_tools_json, postconditions_json, "
            "target_strategy, success_count, fail_count, latencies_json, confidence, pinned, stale, "
            "last_success_at, correction_notes FROM task_recipes "
        )
        if not include_stale:
            sql += "WHERE stale = 0 "
        sql += "ORDER BY pinned DESC, last_success_at DESC, id DESC LIMIT ?"
        with self._connect() as conn:
            rows = conn.execute(sql, (limit,)).fetchall()
        return [self._row_to_recipe(r) for r in rows]

    def forget(self, query: str) -> int:
        q = _normalize_sig(query)
        if not q:
            return 0
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM task_recipes WHERE signature LIKE ? OR category LIKE ?", (f"%{q}%", f"%{q}%"))
            conn.commit()
            return int(cur.rowcount or 0)

    def forget_all(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM task_recipes")
            conn.commit()
            return int(cur.rowcount or 0)

    # --- State memory (strictly separate from execution recipes) ---
    def record_state(self, state_key: str, value: dict[str, Any]) -> None:
        if _contains_sensitive(value):
            return
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO state_cache (state_key, value_json, observed_at) VALUES (?, ?, ?)",
                (state_key.strip().lower(), json.dumps(value), _now_iso()),
            )
            conn.commit()

    def get_state(self, state_key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value_json, observed_at FROM state_cache WHERE state_key = ?",
                (state_key.strip().lower(),),
            ).fetchone()
        if not row:
            return None
        return {"value": json.loads(row[0]), "observed_at": str(row[1])}


def register_task_memory_tools(registry: ToolRegistry, store: TaskMemoryStore) -> None:
    """Register natural-language task-memory inspection and deletion tools."""

    def task_memory_list() -> dict[str, Any]:
        recipes = store.list_recipes(limit=20, include_stale=True)
        if not recipes:
            return {"ok": True, "recipes": [], "message": "I haven't learned any workflows yet.", "data_only": True}
        summary = [
            {
                "signature": r.signature,
                "category": r.category,
                "success_count": r.success_count,
                "fail_count": r.fail_count,
                "median_ms": r.median_ms,
                "confidence": r.confidence,
                "pinned": r.pinned,
                "stale": r.stale,
            }
            for r in recipes
        ]
        return {"ok": True, "recipes": summary, "message": f"I have learned {len(recipes)} workflow(s).", "data_only": True}

    def task_memory_forget(query: str) -> dict[str, Any]:
        n = store.forget(query)
        return {"ok": n > 0, "deleted": n, "message": f"Forgot {n} learned workflow(s)."}

    def task_memory_forget_all() -> dict[str, Any]:
        n = store.forget_all()
        return {"ok": True, "deleted": n, "message": f"Forgot all {n} learned workflow(s)."}

    def task_memory_pin(query: str, pinned: bool = True) -> dict[str, Any]:
        n = store.pin(query, pinned=pinned)
        return {"ok": n > 0, "updated": n, "message": f"{'Pinned' if pinned else 'Unpinned'} {n} workflow(s)."}

    registry.register("task_memory_list", "Show learned workflows and their stats (returned as DATA).", task_memory_list, {"type": "object", "properties": {}})
    registry.register("task_memory_forget", "Delete learned workflows matching a query.", task_memory_forget, {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
    registry.register("task_memory_forget_all", "Delete ALL learned workflows (requires confirmation).", task_memory_forget_all, {"type": "object", "properties": {}})
    registry.register("task_memory_pin", "Pin or unpin a learned workflow.", task_memory_pin, {"type": "object", "properties": {"query": {"type": "string"}, "pinned": {"type": "boolean"}}, "required": ["query"]})
