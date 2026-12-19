"""Append-only JSONL action and latency loggers with secret redaction."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_ACTION_LOG = Path(__file__).resolve().parent.parent / "logs" / "actions.jsonl"
DEFAULT_LATENCY_LOG = Path(__file__).resolve().parent.parent / "logs" / "latency.jsonl"

# Match common API key patterns (Google AIza..., long bearer/sk tokens)
_SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[^\s'\"]+"),
    re.compile(r"sk-[0-9A-Za-z_\-]{20,}"),
)
_SECRET_KEYS = {"api_key", "apikey", "key", "token", "secret", "password", "authorization", "audio"}


def redact_text(value: str) -> str:
    """Replace key-like strings with [REDACTED]."""
    cleaned = value
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def sanitize_value(value: Any) -> Any:
    """Recursively strip secrets and raw audio bytes before logging."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "[OMITTED_BYTES]"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for k, v in value.items():
            if str(k).lower() in _SECRET_KEYS:
                result[str(k)] = "[REDACTED]"
            else:
                result[str(k)] = sanitize_value(v)
        return result
    if isinstance(value, (list, tuple)):
        return [sanitize_value(item) for item in value]
    return value


class ActionLogger:
    """Logs every tool execution to logs/actions.jsonl."""

    def __init__(self, log_path: Path | None = None) -> None:
        self.log_path = log_path or DEFAULT_ACTION_LOG

    def log(
        self,
        tool: str,
        args: dict[str, Any],
        result: dict[str, Any],
        permission_level: str,
    ) -> None:
        """Append one sanitized JSON line for a tool call."""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "time": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "tool": tool,
            "args": sanitize_value(args),
            "result": sanitize_value(result),
            "permission_level": permission_level,
        }
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def summarize_today(self) -> str:
        """Return a short human-readable summary of today's logged actions."""
        if not self.log_path.exists():
            return "No actions logged today."
        today_prefix = datetime.now().astimezone().date().isoformat()
        entries: list[dict[str, Any]] = []
        with self.log_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if str(item.get("time", "")).startswith(today_prefix):
                    entries.append(item)

        if not entries:
            return "No actions logged today."

        counts: dict[str, int] = {}
        for item in entries:
            name = str(item.get("tool", "unknown"))
            counts[name] = counts.get(name, 0) + 1
        parts = [f"{name} ({count})" for name, count in sorted(counts.items())]
        return f"Today I ran {len(entries)} actions: {', '.join(parts)}."


class LatencyLogger:
    """Logs per-stage millisecond timings to logs/latency.jsonl."""

    def __init__(self, log_path: Path | None = None) -> None:
        self.log_path = log_path or DEFAULT_LATENCY_LOG

    def log(self, route: str, stages_ms: dict[str, float], total_ms: float) -> None:
        """Append one timing entry without user audio or secrets."""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "time": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "route": route,
            "stages_ms": {k: round(float(v), 2) for k, v in stages_ms.items()},
            "total_ms": round(float(total_ms), 2),
        }
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
