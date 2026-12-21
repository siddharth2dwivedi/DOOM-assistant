"""Built-in Phase 1 tools for DOOM (Windows 11 safe, no shell=True)."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

from doom.config import DoomConfig
from doom.failure import make_failure
from doom.logger import ActionLogger
from doom.registry import ToolRegistry
from doom.undo import UndoStack

DEFAULT_UNDO_FILE = Path(__file__).resolve().parent.parent / "logs" / "undo_state.json"

# Windows virtual-key code for Media Play/Pause
_VK_MEDIA_PLAY_PAUSE = 0xB3
_KEYEVENTF_KEYUP = 0x0002


def _get_volume_interface() -> Any:
    """Return the Windows default speaker IAudioEndpointVolume interface via pycaw."""
    from pycaw.pycaw import AudioUtilities

    speakers = AudioUtilities.GetSpeakers()
    return speakers.EndpointVolume


def _save_persisted_undo(undo_file: Path, kind: str, value: Any) -> None:
    """Store minimal last reversible state so CLI --text 'undo' works across runs."""
    undo_file.parent.mkdir(parents=True, exist_ok=True)
    undo_file.write_text(json.dumps({"kind": kind, "value": value}), encoding="utf-8")


def _pop_persisted_undo(undo_file: Path) -> dict[str, Any] | None:
    """Load and clear the last persisted undo entry if present."""
    if not undo_file.exists():
        return None
    try:
        data = json.loads(undo_file.read_text(encoding="utf-8"))
        undo_file.unlink(missing_ok=True)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _is_valid_https_url(url: str) -> bool:
    """Allow only https:// URLs with a non-empty hostname."""
    parsed = urlparse(url.strip())
    return parsed.scheme.lower() == "https" and bool(parsed.netloc)


def create_tools(
    config: DoomConfig,
    action_logger: ActionLogger,
    undo_stack: UndoStack,
    undo_file: Path | None = None,
    apps_index: Any | None = None,
) -> dict[str, tuple[str, Any, dict[str, Any]]]:
    """Build tool definitions bound to config, logger, and undo stack."""
    persisted_undo_path = undo_file or DEFAULT_UNDO_FILE

    def open_app(app_name: str) -> dict[str, Any]:
        import time as _t
        from doom.universal_tools import _find_window, _find_window_by_process

        key = app_name.strip().lower()
        cmd = config.apps.get(key)
        if cmd:
            target = cmd[0]
            # URI schemes (e.g. spotify:, whatsapp:, ms-settings:) only allowed if listed in config.yaml.
            if target.endswith(":"):
                scheme = target[:-1].strip().lower()
                if scheme not in config.allowed_uri_schemes:
                    return make_failure(
                        "uri_allowlist",
                        f"URI scheme '{scheme}:' is not allowed in config.yaml.",
                        "Add the scheme to allowed_uri_schemes in config.yaml if trusted.",
                    )
                os.startfile(target)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(cmd, shell=False)

            # Postcondition verification: confirm a window or process exists (bounded wait)
            exe_hint = Path(target).stem if not target.endswith(":") else key
            matched = None
            deadline = _t.monotonic() + 2.5
            while _t.monotonic() < deadline:
                matched = _find_window(key) or _find_window_by_process(exe_hint)
                if matched:
                    break
                _t.sleep(0.15)
            if matched:
                return {
                    "ok": True,
                    "verified": True,
                    "verification_evidence": f"Window '{matched['title'][:60]}' (pid={matched['pid']}) exists.",
                    "message": f"Opened {key}.",
                }
            return {
                "ok": False,
                "verified": False,
                **make_failure(
                    "verify_launch",
                    f"Launched {key}, but no visible window or process appeared within 2.5s.",
                    "Check if the app is slow to start or minimized to the system tray.",
                ),
            }

        # Universal fallback: resolve against indexed Start Menu apps (no per-app config needed).
        if apps_index is not None:
            res, app = apps_index.resolve(app_name)
            if res.status == "unique" and app is not None:
                launch_res = apps_index.launch(app)
                if launch_res.get("ok"):
                    matched = None
                    deadline = _t.monotonic() + 2.5
                    while _t.monotonic() < deadline:
                        matched = _find_window(app.name) or _find_window(key)
                        if matched:
                            break
                        _t.sleep(0.15)
                    launch_res["verified"] = bool(matched)
                    launch_res["verification_evidence"] = (
                        f"Window '{matched['title'][:60]}' exists."
                        if matched
                        else "Window not yet visible within 2.5s."
                    )
                    if not matched:
                        launch_res["ok"] = False
                        launch_res.update(
                            make_failure(
                                "verify_launch",
                                f"Launched '{app.name}', but could not verify its window within 2.5s.",
                                "Wait a moment or check Task Manager.",
                            )
                        )
                return launch_res
            if res.status == "ambiguous":
                return {
                    **make_failure("resolve_app", res.message(), "Clarify which application you meant."),
                    "ambiguous": True,
                }
        return {
            **make_failure(
                "resolve_app",
                f"I don't know the app '{app_name}'.",
                "Check the name or add an alias in config.yaml.",
            ),
            "error": f"I don't know the app '{app_name}'. Add it in config.yaml.",
        }

    def open_url(url: str) -> dict[str, Any]:
        cleaned = url.strip()
        if not _is_valid_https_url(cleaned):
            return {"ok": False, "error": "Only https:// URLs are allowed."}
        webbrowser.open(cleaned)
        return {"ok": True, "message": f"Opened {cleaned}."}

    def search_web(query: str) -> dict[str, Any]:
        cleaned = query.strip()
        if not cleaned:
            return {"ok": False, "error": "Search query cannot be empty."}
        url = f"https://www.google.com/search?q={quote_plus(cleaned)}"
        webbrowser.open(url)
        return {"ok": True, "message": f"Searched the web for {cleaned}."}

    def set_volume(level: int) -> dict[str, Any]:
        clamped = max(0, min(100, int(level)))
        vol = _get_volume_interface()
        prev = round(vol.GetMasterVolumeLevelScalar() * 100)
        vol.SetMasterVolumeLevelScalar(clamped / 100.0, None)
        actual = round(vol.GetMasterVolumeLevelScalar() * 100)
        verified = abs(actual - clamped) <= 2

        def _restore() -> str:
            iface = _get_volume_interface()
            iface.SetMasterVolumeLevelScalar(prev / 100.0, None)
            return f"Volume restored to {prev}%."

        undo_stack.push("set_volume", f"volume {prev}%", _restore)
        _save_persisted_undo(persisted_undo_path, "volume", prev)
        if not verified:
            return {
                **make_failure(
                    "verify_volume",
                    f"Requested volume {clamped}%, but system reports {actual}%.",
                    "Check if an audio driver or device lock is blocking volume changes.",
                ),
                "verified": False,
                "previous_volume": prev,
                "actual_volume": actual,
            }
        return {
            "ok": True,
            "verified": True,
            "verification_evidence": f"System volume read back as {actual}% (target {clamped}%).",
            "message": f"Volume set to {actual}%.",
            "previous_volume": prev,
        }

    def mute(state: bool | None = None) -> dict[str, Any]:
        vol = _get_volume_interface()
        prev_mute = bool(vol.GetMute())
        new_mute = (not prev_mute) if state is None else bool(state)
        vol.SetMute(int(new_mute), None)

        def _restore() -> str:
            iface = _get_volume_interface()
            iface.SetMute(int(prev_mute), None)
            return f"Mute restored to {'on' if prev_mute else 'off'}."

        undo_stack.push("mute", f"mute {prev_mute}", _restore)
        _save_persisted_undo(persisted_undo_path, "mute", prev_mute)
        label = "muted" if new_mute else "unmuted"
        return {"ok": True, "message": f"Audio {label}.", "previous_mute": prev_mute}

    def media_play_pause() -> dict[str, Any]:
        user32 = ctypes.windll.user32
        user32.keybd_event(_VK_MEDIA_PLAY_PAUSE, 0, 0, 0)
        user32.keybd_event(_VK_MEDIA_PLAY_PAUSE, 0, _KEYEVENTF_KEYUP, 0)

        def _restore() -> str:
            user32.keybd_event(_VK_MEDIA_PLAY_PAUSE, 0, 0, 0)
            user32.keybd_event(_VK_MEDIA_PLAY_PAUSE, 0, _KEYEVENTF_KEYUP, 0)
            return "Toggled media play/pause back."

        undo_stack.push("media_play_pause", "media toggle", _restore)
        _save_persisted_undo(persisted_undo_path, "media_play_pause", True)
        return {"ok": True, "message": "Toggled media play/pause."}

    def tell_time() -> dict[str, Any]:
        now = datetime.now().astimezone()
        formatted = now.strftime("%I:%M %p on %A, %d %B %Y")
        return {"ok": True, "message": f"It is {formatted}."}

    def action_summary() -> dict[str, Any]:
        summary = action_logger.summarize_today()
        return {"ok": True, "message": summary}

    def undo_last() -> dict[str, Any]:
        if len(undo_stack) > 0:
            ok, msg = undo_stack.undo_last()
            # Keep persisted file in sync so stale undo does not linger.
            persisted_undo_path.unlink(missing_ok=True)
            return {"ok": ok, "message": msg}

        saved = _pop_persisted_undo(persisted_undo_path)
        if not saved:
            return {"ok": False, "message": "Nothing to undo."}

        kind = saved.get("kind")
        value = saved.get("value")
        if kind == "volume":
            vol = _get_volume_interface()
            vol.SetMasterVolumeLevelScalar(max(0, min(100, int(value))) / 100.0, None)
            return {"ok": True, "message": f"Volume restored to {int(value)}%."}
        if kind == "mute":
            vol = _get_volume_interface()
            vol.SetMute(int(bool(value)), None)
            return {"ok": True, "message": f"Mute restored to {'on' if value else 'off'}."}
        if kind == "media_play_pause":
            return media_play_pause()
        return {"ok": False, "message": "Nothing to undo."}

    return {
        "open_app": (
            "Open a whitelisted Windows application by name from config.yaml.",
            open_app,
            {
                "type": "object",
                "properties": {"app_name": {"type": "string", "description": "App name like notepad or calculator."}},
                "required": ["app_name"],
            },
        ),
        "open_url": (
            "Open a specific https:// URL ONLY when the user explicitly asks to open that URL. Never use as a substitute for app actions.",
            open_url,
            {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "Full https:// URL."}},
                "required": ["url"],
            },
        ),
        "search_web": (
            "Search the web ONLY when the user explicitly asks to search or look up information online. Never substitute for app actions like playing music or messaging.",
            search_web,
            {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Search query text."}},
                "required": ["query"],
            },
        ),
        "set_volume": (
            "Set system master volume (0-100).",
            set_volume,
            {
                "type": "object",
                "properties": {"level": {"type": "integer", "description": "Volume percent from 0 to 100."}},
                "required": ["level"],
            },
        ),
        "mute": (
            "Mute, unmute, or toggle system audio.",
            mute,
            {
                "type": "object",
                "properties": {"state": {"type": "boolean", "description": "True to mute, False to unmute."}},
            },
        ),
        "media_play_pause": (
            "Toggle media play/pause.",
            media_play_pause,
            {"type": "object", "properties": {}},
        ),
        "tell_time": (
            "Tell the current local time and date.",
            tell_time,
            {"type": "object", "properties": {}},
        ),
        "action_summary": (
            "Summarize actions performed today from the action log.",
            action_summary,
            {"type": "object", "properties": {}},
        ),
        "undo_last": (
            "Undo the most recent reversible action such as volume or mute.",
            undo_last,
            {"type": "object", "properties": {}},
        ),
    }


def register_default_tools(
    registry: ToolRegistry,
    config: DoomConfig,
    action_logger: ActionLogger,
    undo_stack: UndoStack,
    undo_file: Path | None = None,
    apps_index: Any | None = None,
) -> None:
    """Register all Phase 1 built-in tools into the given registry."""
    specs = create_tools(config, action_logger, undo_stack, undo_file=undo_file, apps_index=apps_index)
    for name, (desc, func, params) in specs.items():
        registry.register(name, desc, func, params)
