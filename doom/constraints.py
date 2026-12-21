"""Provider-independent hard-constraint validator for DOOM execution plans (Phase 1).

Applies identically to plans produced by local rules, Gemini, NVIDIA Nemotron, Groq, or mocks.
Never silently overrides an explicit user instruction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from doom.intent import Intent


@dataclass(frozen=True)
class ConstraintViolation:
    """Describes one explicit user constraint violated by a proposed plan."""

    constraint_kind: str
    expected: str
    actual: str
    reason: str


@dataclass(frozen=True)
class ConstraintResult:
    """Outcome of validating a plan against an Intent's hard constraints."""

    ok: bool
    violations: tuple[ConstraintViolation, ...] = field(default_factory=tuple)
    provider: str = "unknown"

    def summary(self) -> str:
        if self.ok:
            return "All constraints satisfied."
        return "; ".join(v.reason for v in self.violations)


def _norm(val: Any) -> str:
    return " ".join(str(val or "").strip().lower().split())


def _extract_step_platform(tool: str, args: dict[str, Any]) -> str | None:
    """Infer the platform/app targeted by a tool call generically from tool name/args."""
    if args.get("platform"):
        return _norm(args["platform"])
    if tool == "spotify_play":
        return "spotify"
    if tool == "send_message_by_name":
        return _norm(args.get("app") or "") or None
    if tool == "open_app":
        return _norm(args.get("app_name") or "") or None
    return None


def _matches_target(expected: str, actual: str) -> bool:
    exp = _norm(expected)
    act = _norm(actual)
    if not exp or not act:
        return False
    return exp == act or exp in act or act in exp


def validate_step(intent: Intent, tool_name: str, args: dict[str, Any] | None = None, *, provider: str = "unknown") -> ConstraintResult:
    """Validate a single planned tool call against the Intent's hard constraints."""
    return validate_plan(intent, [{"tool": tool_name, "args": dict(args or {})}], provider=provider)


def validate_plan(
    intent: Intent,
    plan_steps: list[dict[str, Any]],
    *,
    provider: str = "unknown",
) -> ConstraintResult:
    """Validate a proposed sequence of tool calls against all hard constraints."""
    violations: list[ConstraintViolation] = []

    # 0. Internal conflicts inside the user's explicit instruction
    if intent.conflicts:
        for msg in intent.conflicts:
            violations.append(ConstraintViolation("conflict", "consistent instruction", "conflicting instruction", msg))
        return ConstraintResult(ok=False, violations=tuple(violations), provider=provider)

    for step in plan_steps:
        tool = _norm(step.get("tool"))
        args = dict(step.get("args") or {})
        if not tool:
            continue

        actual_platform = _extract_step_platform(tool, args)

        # 1. Explicit platform enforcement (never silently substitute another platform)
        if intent.explicit_platform:
            if tool == "spotify_play" and not _matches_target(intent.explicit_platform, "spotify"):
                violations.append(
                    ConstraintViolation(
                        "platform",
                        intent.explicit_platform,
                        "spotify",
                        f"Plan tried to use Spotify, but you explicitly asked for '{intent.explicit_platform}'.",
                    )
                )
            elif tool == "send_message_by_name" and actual_platform and not _matches_target(intent.explicit_platform, actual_platform):
                violations.append(
                    ConstraintViolation(
                        "platform",
                        intent.explicit_platform,
                        actual_platform,
                        f"Plan targeted '{actual_platform}', but you explicitly asked for '{intent.explicit_platform}'.",
                    )
                )
            elif tool == "open_app" and actual_platform and not _matches_target(intent.explicit_platform, actual_platform):
                # Allow opening an explicitly requested browser alongside a platform
                if not (intent.explicit_browser and _matches_target(intent.explicit_browser, actual_platform)):
                    violations.append(
                        ConstraintViolation(
                            "platform",
                            intent.explicit_platform,
                            actual_platform,
                            f"Plan tried to open '{actual_platform}', which conflicts with '{intent.explicit_platform}'.",
                        )
                    )

        # 2. Explicit browser enforcement
        if intent.explicit_browser:
            arg_browser = _norm(args.get("browser"))
            if arg_browser and not _matches_target(intent.explicit_browser, arg_browser):
                violations.append(
                    ConstraintViolation(
                        "browser",
                        intent.explicit_browser,
                        arg_browser,
                        f"Plan selected browser '{arg_browser}', but you explicitly asked for '{intent.explicit_browser}'.",
                    )
                )
            elif tool.startswith("browser_") and not arg_browser and not _matches_target(intent.explicit_browser, "chrome"):
                violations.append(
                    ConstraintViolation(
                        "browser",
                        intent.explicit_browser,
                        "chrome_cdp",
                        f"Plan used Chrome CDP ({tool}), but you explicitly asked for '{intent.explicit_browser}'.",
                    )
                )

        # 3. Explicit application enforcement for open/close/focus actions
        if intent.explicit_application and tool in {"open_app", "focus_window"}:
            target = _norm(args.get("app_name") or args.get("title_query") or args.get("query"))
            if target and not _matches_target(intent.explicit_application, target):
                if not (intent.explicit_platform and _matches_target(intent.explicit_platform, target)):
                    violations.append(
                        ConstraintViolation(
                            "application",
                            intent.explicit_application,
                            target,
                            f"Plan targeted '{target}', but you explicitly asked for '{intent.explicit_application}'.",
                        )
                    )

        # 4. Container enforcement (tab vs same_window vs new_window)
        if intent.container:
            if "new_window" in args:
                want_new = intent.container == "new_window"
                got_new = bool(args.get("new_window"))
                if want_new != got_new:
                    violations.append(
                        ConstraintViolation(
                            "container",
                            intent.container,
                            "new_window" if got_new else "same_window",
                            f"Plan container ({'new_window' if got_new else 'same_window'}) conflicts with '{intent.container}'.",
                        )
                    )
            arg_container = _norm(args.get("container"))
            if arg_container and arg_container != intent.container:
                violations.append(
                    ConstraintViolation(
                        "container",
                        intent.container,
                        arg_container,
                        f"Plan used '{arg_container}', but you explicitly asked for '{intent.container}'.",
                    )
                )

        # 5. Destination enforcement for messaging
        if intent.destination and tool == "send_message_by_name":
            actual_dest = _norm(args.get("recipient_name"))
            if actual_dest and not _matches_target(intent.destination, actual_dest):
                violations.append(
                    ConstraintViolation(
                        "destination",
                        intent.destination,
                        actual_dest,
                        f"Plan recipient '{actual_dest}' conflicts with requested destination '{intent.destination}'.",
                    )
                )

    # 6. Multi-object count & order check when multiple navigation/open steps are supplied
    if intent.order_required and intent.expected_count and intent.expected_count >= 2 and len(plan_steps) >= 2:
        open_targets: list[str] = []
        for s in plan_steps:
            t = _norm(s.get("tool"))
            a = dict(s.get("args") or {})
            if t in {"open_url", "browser_navigate", "open_app"}:
                tgt = _norm(a.get("url") or a.get("app_name") or "")
                if tgt:
                    open_targets.append(tgt)
        if open_targets:
            if len(open_targets) != intent.expected_count:
                violations.append(
                    ConstraintViolation(
                        "count",
                        str(intent.expected_count),
                        str(len(open_targets)),
                        f"Plan has {len(open_targets)} target(s), but you asked for {intent.expected_count}.",
                    )
                )
            else:
                # Verify requested order is preserved across targets
                idx_cursor = 0
                for req_obj in intent.objects:
                    req_norm = _norm(req_obj)
                    found_at = None
                    for i in range(idx_cursor, len(open_targets)):
                        if req_norm in open_targets[i] or open_targets[i] in req_norm:
                            found_at = i
                            break
                    if found_at is None:
                        violations.append(
                            ConstraintViolation(
                                "order",
                                " -> ".join(intent.objects),
                                " -> ".join(open_targets),
                                f"Plan changed the requested order or dropped '{req_obj}'.",
                            )
                        )
                        break
                    idx_cursor = found_at + 1

    return ConstraintResult(ok=not violations, violations=tuple(violations), provider=provider)
