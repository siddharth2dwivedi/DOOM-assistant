"""Sample DOOM plugin (disabled by default until added to config.yaml plugins.enabled)."""

from __future__ import annotations

from typing import Any

NAME = "sample_greet"
DESCRIPTION = "Simple read-only greeting plugin demonstrating the one-file plugin format."
PERMISSIONS = {"sample_greet": "READ"}


def _greet(target: str = "owner") -> dict[str, Any]:
    clean = (target or "owner").strip()[:40]
    return {"ok": True, "message": f"Greetings, {clean}."}


TOOLS = [
    {
        "name": "sample_greet",
        "description": "Return a short formal greeting.",
        "func": _greet,
        "parameters": {
            "type": "object",
            "properties": {"target": {"type": "string"}},
        },
    }
]
