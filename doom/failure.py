"""Standard structured failure format for every DOOM tool."""

from __future__ import annotations

from typing import Any


def make_failure(step_failed: str, reason: str, suggestion: str = "") -> dict[str, Any]:
    """Return a uniform failure dict: {ok, step_failed, reason, suggestion, error}."""
    return {
        "ok": False,
        "step_failed": step_failed,
        "reason": reason,
        "suggestion": suggestion,
        "error": f"{step_failed}: {reason}",
        "data_only": True,
    }
