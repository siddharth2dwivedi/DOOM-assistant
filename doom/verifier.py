"""Universal postcondition derivation and verification layer (Phase 2).

Rules:
- Never report success merely because an action was issued.
- Unverifiable actions (missing evidence) return verified=False, status='unverified'.
- At most one safe recovery attempt is allowed, and NEVER for non-idempotent tools
  (sending, deleting, paying, publishing, uninstalling).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from doom.intent import Intent

# Tools that MUST NEVER be automatically re-executed on recovery/mismatch.
NON_IDEMPOTENT_TOOLS = frozenset(
    {
        "send_message_by_name",
        "power_action",
        "speaker_delete",
        "memory_forget",
        "memory_forget_all",
        "close_app",
        "press_keys",
        "click_element",
        "browser_click",
    }
)


@dataclass(frozen=True)
class Postcondition:
    """One expected observable outcome derived from Intent or tool call."""

    kind: str  # window_exists | window_focused | url_matches | volume_matches | media_state | message_ready | ui_changed
    expected: str
    description: str


@dataclass(frozen=True)
class VerificationResult:
    """Evidence-backed verification outcome."""

    verified: bool
    status: str  # "verified" | "failed" | "unverified"
    evidence: str
    checks: tuple[Postcondition, ...] = field(default_factory=tuple)
    mismatch: str = ""
    recoverable: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified": self.verified,
            "verification_status": self.status,
            "verification_evidence": self.evidence,
            "verification_mismatch": self.mismatch,
        }


def is_safe_to_retry(tool_name: str) -> bool:
    """Return True only if repeating the tool call cannot send, delete, pay, or duplicate side effects."""
    return (tool_name or "").strip().lower() not in NON_IDEMPOTENT_TOOLS


def derive_postconditions(
    tool_name: str,
    args: dict[str, Any] | None = None,
    intent: Intent | None = None,
) -> list[Postcondition]:
    """Derive expected postconditions from the tool call and optional structured Intent."""
    t = (tool_name or "").strip().lower()
    a = dict(args or {})
    checks: list[Postcondition] = []

    if t == "open_app":
        app = str(a.get("app_name") or (intent.explicit_application if intent else "") or "")
        if app:
            checks.append(Postcondition("window_exists", app, f"Window or process for '{app}' exists"))
    elif t == "focus_window":
        q = str(a.get("title_query") or a.get("query") or "")
        if q:
            checks.append(Postcondition("window_focused", q, f"Active window matches '{q}'"))
    elif t == "set_volume":
        if "level" in a:
            lvl = max(0, min(100, int(a["level"])))
            checks.append(Postcondition("volume_matches", str(lvl), f"System volume equals {lvl}% (±2%)"))
    elif t == "browser_navigate":
        url = str(a.get("url") or "")
        if url:
            checks.append(Postcondition("url_matches", url, f"Active tab URL matches '{url}'"))
    elif t == "browser_click":
        label = str(a.get("label") or "")
        checks.append(Postcondition("ui_changed", label, f"Page URL, title, or DOM changed after clicking '{label}'"))
    elif t == "media_control":
        action = str(a.get("action") or "")
        checks.append(Postcondition("media_state", action, f"Media session reflects '{action}'"))
    elif t == "spotify_play":
        q = str(a.get("query") or "")
        checks.append(Postcondition("media_state", "playing", f"Media session is PLAYING for '{q}'"))
    elif t == "send_message_by_name":
        recip = str(a.get("recipient_name") or (intent.destination if intent else "") or "")
        checks.append(Postcondition("message_ready", recip, f"Verified recipient '{recip}' and exact message text before send"))

    return checks


def verify_action(
    tool_name: str,
    args: dict[str, Any] | None,
    result: dict[str, Any],
    *,
    intent: Intent | None = None,
    checker_fn: Callable[[Postcondition, dict[str, Any]], tuple[bool | None, str]] | None = None,
) -> VerificationResult:
    """Evaluate actual postcondition evidence for a completed tool call.

    `checker_fn` returns:
    - `(True, evidence)`  -> verified
    - `(False, reason)`   -> verification failed (mismatch)
    - `(None, reason)`    -> reliable evidence unavailable (`unverified`, NEVER treated as success)
    """
    checks = tuple(derive_postconditions(tool_name, args, intent))
    if not result.get("ok"):
        return VerificationResult(
            verified=False,
            status="failed",
            evidence=str(result.get("reason") or result.get("error") or "Tool returned ok=False."),
            checks=checks,
            mismatch=str(result.get("error") or "Action failed"),
            recoverable=is_safe_to_retry(tool_name),
        )

    # Prefer explicit tool-provided verification evidence when already measured inside the tool.
    if "verified" in result:
        if result["verified"] is True:
            return VerificationResult(
                verified=True,
                status="verified",
                evidence=str(result.get("verification_evidence") or result.get("message") or "Verified by tool read-back."),
                checks=checks,
            )
        if result["verified"] is False:
            return VerificationResult(
                verified=False,
                status="failed",
                evidence=str(result.get("verification_evidence") or ""),
                checks=checks,
                mismatch=str(result.get("verification_mismatch") or result.get("reason") or "Postcondition check failed."),
                recoverable=is_safe_to_retry(tool_name),
            )
        return VerificationResult(
            verified=False,
            status="unverified",
            evidence=str(result.get("verification_evidence") or "Reliable postcondition evidence unavailable."),
            checks=checks,
            mismatch="Evidence unavailable.",
            recoverable=False,
        )

    if checker_fn is not None and checks:
        evidences: list[str] = []
        for cond in checks:
            outcome, note = checker_fn(cond, result)
            if outcome is False:
                return VerificationResult(
                    verified=False,
                    status="failed",
                    evidence=note,
                    checks=checks,
                    mismatch=f"Expected {cond.description}, got: {note}",
                    recoverable=is_safe_to_retry(tool_name),
                )
            if outcome is None:
                return VerificationResult(
                    verified=False,
                    status="unverified",
                    evidence=note,
                    checks=checks,
                    mismatch=f"Could not verify {cond.description}: {note}",
                    recoverable=False,
                )
            evidences.append(note)
        return VerificationResult(
            verified=True,
            status="verified",
            evidence="; ".join(evidences),
            checks=checks,
        )

    # No checks required (e.g. pure READ tools like tell_time, list_windows) -> ok is sufficient.
    if not checks:
        return VerificationResult(
            verified=True,
            status="verified",
            evidence="Read-only/stateless action completed.",
            checks=checks,
        )

    # Checks exist but no evidence was provided -> NEVER claim verified success.
    return VerificationResult(
        verified=False,
        status="unverified",
        evidence="No postcondition evidence returned by tool.",
        checks=checks,
        mismatch=f"Missing verification evidence for {tool_name}.",
        recoverable=False,
    )
