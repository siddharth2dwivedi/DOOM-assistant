"""Permission levels and confirmation gate for tool execution."""

from __future__ import annotations

from enum import Enum
from typing import Any, Callable


class PermissionLevel(str, Enum):
    """Safety tier for every DOOM tool."""

    READ = "READ"
    REVERSIBLE = "REVERSIBLE"
    IRREVERSIBLE = "IRREVERSIBLE"


ConfirmFn = Callable[[str, dict[str, Any]], bool]


def resolve_permission(tool_name: str, permission_map: dict[str, str]) -> PermissionLevel:
    """Return the tool's PermissionLevel. Unknown values default to IRREVERSIBLE."""
    raw = str(permission_map.get(tool_name, "")).strip().upper()
    if raw == PermissionLevel.READ.value:
        return PermissionLevel.READ
    if raw == PermissionLevel.REVERSIBLE.value:
        return PermissionLevel.REVERSIBLE
    return PermissionLevel.IRREVERSIBLE


def cli_confirm(tool_name: str, args: dict[str, Any]) -> bool:
    """Simple terminal confirmation prompt used when no UI gate is attached."""
    prompt = f"Confirm {tool_name}({args})? [yes/no]: "
    try:
        answer = input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"y", "yes", "haan", "ha"}


class ConfirmationGate:
    """Asks the user before any IRREVERSIBLE tool runs."""

    def __init__(self, confirm_fn: ConfirmFn | None = None) -> None:
        self._confirm_fn: ConfirmFn = confirm_fn or cli_confirm

    def set_handler(self, confirm_fn: ConfirmFn) -> None:
        """Swap in a UI or voice confirmation handler."""
        self._confirm_fn = confirm_fn

    def request(self, tool_name: str, args: dict[str, Any]) -> bool:
        """Return True only if the user explicitly confirms."""
        return bool(self._confirm_fn(tool_name, args))
