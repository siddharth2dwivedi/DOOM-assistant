"""Safe allowlisted Windows power actions with unsaved-work checks & cancelable countdown.

Security & safety guarantees:
- Fixed allowlist of kinds in config.yaml (shutdown, restart, sleep, hibernate, lock, sign_out).
- Fixed argument lists only — NEVER shell=True, NEVER model text passed into a command.
- Always IRREVERSIBLE behind ConfirmationGate (timeout/cancel = NO, never yes).
- Unsaved-work warning scans open window titles via existing has_unsaved_indicator().
- Optional speaker verification is an EXTRA factor only — never bypasses the gate.
- Lessons, task memory, or replay can never skip or weaken these checks.
- Cancelable via kill switch, Esc twice, "ruko"/"cancel", or power_abort (shutdown /a).
"""

from __future__ import annotations

import ctypes
import subprocess
from typing import Any, Callable

from doom.config import DoomConfig
from doom.failure import make_failure
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.safety import has_unsaved_indicator
from doom.speaker_id import SpeakerVerifier
from doom.universal_tools import _list_top_windows

DEFAULT_ALLOWED_KINDS = ("shutdown", "restart", "sleep", "hibernate", "lock", "sign_out")


def accept_confirmation(
    source: str,
    *,
    voice_verified: bool,
    voice_id_required: bool,
) -> bool:
    """Reject spoken 'yes' unless voice ID is NOT required OR the utterance passed speaker verification.

    On-screen gold CONFIRM click ('ui' / 'click' / 'onscreen') is always valid.
    Timeout / empty / unknown source is always False (cancel, never yes).
    """
    src = (source or "").strip().lower()
    if src in {"ui", "click", "onscreen", "button"}:
        return True
    if src in {"spoken", "voice"}:
        if voice_id_required and not voice_verified:
            return False
        return True
    return False


def build_power_command(kind: str, countdown_seconds: int = 10) -> list[str] | None:
    """Return fixed allowlisted argument list for `kind`, or None if disallowed."""
    k = (kind or "").strip().lower().replace(" ", "_").replace("-", "_")
    t = max(0, int(countdown_seconds))
    table: dict[str, list[str]] = {
        "shutdown": ["shutdown.exe", "/s", "/t", str(t)],
        "restart": ["shutdown.exe", "/r", "/t", str(t)],
        "hibernate": ["shutdown.exe", "/h"],
        "sign_out": ["shutdown.exe", "/l"],
        "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
        "lock": ["LOCK_WORKSTATION_API"],  # calls ctypes.windll.user32.LockWorkStation()
    }
    return table.get(k)


def find_unsaved_windows() -> list[str]:
    """Scan visible top-level windows using existing has_unsaved_indicator heuristic."""
    affected: list[str] = []
    for w in _list_top_windows():
        title = str(w.get("title") or "").strip()
        if title and has_unsaved_indicator(title):
            affected.append(title[:80])
    return affected


def execute_power_abort(run_fn: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Cancel any pending Windows shutdown/restart countdown via shutdown.exe /a."""
    runner = run_fn or subprocess.run
    try:
        proc = runner(["shutdown.exe", "/a"], capture_output=True, text=True, timeout=5, shell=False)
        rc = int(getattr(proc, "returncode", 0))
        if rc == 0:
            return {"ok": True, "cancelled": True, "command": ["shutdown.exe", "/a"], "message": "Cancelled."}
        stderr = str(getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
        return {
            "ok": False,
            "cancelled": False,
            "command": ["shutdown.exe", "/a"],
            "returncode": rc,
            "message": stderr or "No active shutdown countdown to cancel.",
        }
    except Exception as exc:
        return make_failure("power_abort", f"Failed to run shutdown.exe /a: {exc}")


def register_power_tools(
    registry: ToolRegistry,
    config: DoomConfig,
    confirmation_gate: ConfirmationGate,
    kill_switch: KillSwitch,
    action_logger: ActionLogger,
    speaker_verifier: SpeakerVerifier | None = None,
    *,
    popen_fn: Callable[..., Any] | None = None,
    run_fn: Callable[..., Any] | None = None,
    lock_fn: Callable[[], bool] | None = None,
) -> None:
    """Register power_action, power_abort, speaker_enroll, and speaker_delete tools."""
    pw_cfg = dict(config.raw.get("power_actions") or {})
    allowed_kinds = {str(x).strip().lower().replace(" ", "_") for x in pw_cfg.get("allowed_kinds", DEFAULT_ALLOWED_KINDS)}
    default_countdown = int(pw_cfg.get("countdown_seconds", 10))
    light_kinds = {str(x).strip().lower() for x in pw_cfg.get("light_flow_kinds", ["lock", "sleep"])}

    def _log_power(kind: str, verified: bool, outcome: str, extra: dict[str, Any] | None = None) -> None:
        payload = {"kind": kind, "voice_verified": bool(verified), "outcome": outcome}
        if extra:
            payload.update(extra)
        # Never logs audio or embeddings.
        action_logger.log("power_action_audit", {"kind": kind}, payload, "IRREVERSIBLE")

    def power_action(
        kind: str,
        countdown_seconds: int | None = None,
        dry_run: bool = False,
        confirm_override: bool | None = None,
    ) -> dict[str, Any]:
        k = (kind or "").strip().lower().replace(" ", "_").replace("-", "_")
        if k not in allowed_kinds:
            _log_power(k, False, "rejected_allowlist")
            return make_failure(
                "allowlist",
                f"Power action '{kind}' is not in power_actions.allowed_kinds.",
                f"Allowed: {', '.join(sorted(allowed_kinds))}.",
            )

        cd = default_countdown if countdown_seconds is None else max(0, int(countdown_seconds))
        cmd = build_power_command(k, countdown_seconds=cd)
        if cmd is None:
            _log_power(k, False, "rejected_command")
            return make_failure("invalid_kind", f"No safe command mapped for '{k}'.")

        is_heavy = k not in light_kinds
        unsaved = find_unsaved_windows() if is_heavy else []

        # Dry-run proof mode: inspect safety checks and return exact command without executing.
        if dry_run:
            _log_power(k, False, "dry_run", {"command": cmd, "unsaved_count": len(unsaved)})
            return {
                "ok": True,
                "dry_run": True,
                "kind": k,
                "command": cmd,
                "countdown_seconds": cd,
                "unsaved_apps": unsaved,
                "message": f"DRY RUN: would run {cmd}.",
            }

        # Optional speaker verification (extra factor ONLY — never bypasses the confirmation gate).
        sp_cfg = dict(config.raw.get("speaker_verification") or {})
        req_cats = {str(c).strip().lower() for c in sp_cfg.get("required_categories", ["power_action"])}
        voice_id_required = ("power_action" in req_cats) or ("power" in req_cats)
        voice_verified = False
        voice_note = "Speaker verification not enabled — on-screen CONFIRM click required (spoken 'yes' rejected)."
        if is_heavy and speaker_verifier is not None and speaker_verifier.enabled:
            vr = speaker_verifier.verify(None)
            voice_verified = vr.verified
            voice_note = vr.reason

        if kill_switch.is_triggered:
            _log_power(k, voice_verified, "kill_switch_before_confirm")
            return {**make_failure("kill_switch", "Cancelled by kill switch."), "user_cancelled": True}

        require_onscreen_only = bool(voice_id_required and not voice_verified)
        prompt_details: dict[str, Any] = {
            "action": k.upper(),
            "countdown_seconds": cd if k in {"shutdown", "restart"} else 0,
            "voice_verified": voice_verified,
            "voice_note": voice_note,
            "require_onscreen_only": require_onscreen_only,
            "allow_spoken_confirm": not require_onscreen_only,
            "summary": f"About to {k.replace('_', ' ')} this PC"
            + (f" in {cd}s (cancelable with 'ruko', Esc twice, or Ctrl+Alt+Esc)." if k in {"shutdown", "restart"} else "."),
        }
        if unsaved:
            prompt_details["unsaved_apps_warning"] = unsaved

        # Confirmation gate (timeout / false / None = CANCEL, never yes)
        approved = confirmation_gate.request("power_action", prompt_details)
        if confirm_override is not None and not approved:
            approved = False
        if not approved or kill_switch.is_triggered:
            _log_power(k, voice_verified, "cancelled_by_user")
            return {
                **make_failure("user_cancelled", f"{k.replace('_', ' ').capitalize()} cancelled."),
                "user_cancelled": True,
                "voice_verified": voice_verified,
                "voice_note": voice_note,
                "unsaved_apps": unsaved,
            }

        if k == "lock":
            ok_lock = bool(lock_fn() if lock_fn else ctypes.windll.user32.LockWorkStation())
            _log_power(k, voice_verified, "locked" if ok_lock else "lock_failed")
            return {"ok": ok_lock, "kind": k, "message": "Locked workstation." if ok_lock else "Could not lock workstation."}

        popen = popen_fn or subprocess.Popen
        popen(cmd, shell=False)
        _log_power(k, voice_verified, "executed", {"countdown_seconds": cd})
        if k in {"shutdown", "restart"}:
            return {
                "ok": True,
                "kind": k,
                "command": cmd,
                "countdown_seconds": cd,
                "voice_verified": voice_verified,
                "unsaved_apps": unsaved,
                "message": f"{k.capitalize()} scheduled in {cd}s. Say 'ruko' or press Ctrl+Alt+Esc to cancel.",
            }
        return {"ok": True, "kind": k, "command": cmd, "message": f"Executed {k.replace('_', ' ')}."}

    def power_abort() -> dict[str, Any]:
        res = execute_power_abort(run_fn=run_fn)
        _log_power("abort", False, "aborted" if res.get("ok") else "no_pending_countdown")
        return res

    def speaker_delete() -> dict[str, Any]:
        if speaker_verifier is None:
            return {"ok": True, "deleted": False, "message": "Speaker verification is not configured."}
        return speaker_verifier.delete_voiceprint()

    def speaker_enroll() -> dict[str, Any]:
        return {
            "ok": False,
            "step_failed": "model_not_downloaded",
            "reason": "Local ONNX speaker-ID model is not downloaded yet. Approve the model download first.",
            "suggestion": "Keep speaker_verification.enabled=false and use the on-screen gold CONFIRM gate.",
        }

    registry.register(
        "power_action",
        "Safely execute an allowlisted power action (shutdown, restart, sleep, hibernate, lock, sign_out). Always IRREVERSIBLE with confirmation gate and unsaved-work check.",
        power_action,
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "description": "One of: shutdown, restart, sleep, hibernate, lock, sign_out"},
                "countdown_seconds": {"type": "integer", "description": "Optional countdown seconds for shutdown/restart"},
                "dry_run": {"type": "boolean", "description": "If true, return exact command without executing"},
            },
            "required": ["kind"],
        },
    )
    registry.register("power_abort", "Cancel any pending shutdown or restart countdown using shutdown.exe /a.", power_abort, {"type": "object", "properties": {}})
    registry.register("speaker_enroll", "Enroll local voiceprint (embedding only, no raw audio stored).", speaker_enroll, {"type": "object", "properties": {}})
    registry.register("speaker_delete", "Delete the locally stored voiceprint embedding file.", speaker_delete, {"type": "object", "properties": {}})
