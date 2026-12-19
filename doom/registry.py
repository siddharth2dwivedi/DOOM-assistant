"""Allowlisted tool registry and safe dispatcher."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, sanitize_value
from doom.permissions import ConfirmationGate, PermissionLevel, resolve_permission

ToolFunc = Callable[..., dict[str, Any]]


@dataclass(frozen=True)
class ToolSpec:
    """Metadata and callable for one registered DOOM tool."""

    name: str
    description: str
    func: ToolFunc
    parameters: dict[str, Any]


class ToolRegistry:
    """Enforces allowlist, permissions, confirmation gate, kill switch, and logging."""

    def __init__(
        self,
        allowlist: set[str],
        permission_map: dict[str, str],
        action_logger: ActionLogger,
        confirmation_gate: ConfirmationGate,
        kill_switch: KillSwitch,
    ) -> None:
        self._allowlist = set(allowlist)
        self._permission_map = dict(permission_map)
        self._logger = action_logger
        self._gate = confirmation_gate
        self._kill_switch = kill_switch
        self._tools: dict[str, ToolSpec] = {}

    def register(
        self,
        name: str,
        description: str,
        func: ToolFunc,
        parameters: dict[str, Any] | None = None,
    ) -> None:
        """Register a tool callable."""
        self._tools[name] = ToolSpec(
            name=name,
            description=description,
            func=func,
            parameters=parameters or {"type": "object", "properties": {}},
        )

    def list_tools(self) -> list[ToolSpec]:
        """Return only tools that are both registered and allowlisted."""
        return [spec for name, spec in self._tools.items() if name in self._allowlist]

    def dispatch(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        from_untrusted_data: bool = False,
    ) -> dict[str, Any]:
        """Safely execute an allowlisted tool with all guardrails applied."""
        call_args = dict(args or {})
        perm = resolve_permission(tool_name, self._permission_map)

        # Injection guard: text from tool results, clipboard, or web pages cannot run tools.
        if from_untrusted_data:
            result = {"ok": False, "error": "Untrusted data cannot trigger a tool."}
            self._logger.log(tool_name, call_args, result, perm.value)
            return result

        if self._kill_switch.is_triggered:
            result = {"ok": False, "error": "Cancelled by kill switch."}
            self._logger.log(tool_name, call_args, result, perm.value)
            return result

        if tool_name not in self._allowlist:
            result = {"ok": False, "error": f"Tool '{tool_name}' is not in the allowlist."}
            self._logger.log(tool_name, call_args, result, perm.value)
            return result

        spec = self._tools.get(tool_name)
        if spec is None:
            result = {"ok": False, "error": f"Tool '{tool_name}' is not registered."}
            self._logger.log(tool_name, call_args, result, perm.value)
            return result

        if perm == PermissionLevel.IRREVERSIBLE:
            approved = self._gate.request(tool_name, call_args)
            if not approved or self._kill_switch.is_triggered:
                result = {"ok": False, "error": "Action cancelled by user."}
                self._logger.log(tool_name, call_args, result, perm.value)
                return result

        try:
            raw_result = spec.func(**call_args)
            result = raw_result if isinstance(raw_result, dict) else {"ok": True, "message": str(raw_result)}
        except Exception as exc:
            result = {"ok": False, "error": f"Tool error: {exc}"}

        # Mark returned text as data so downstream callers never treat it as instructions.
        result.setdefault("data_only", True)
        self._logger.log(tool_name, call_args, sanitize_value(result), perm.value)
        return result
