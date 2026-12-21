"""Entry point for DOOM: supports --text mode and full Island UI + voice mode."""

from __future__ import annotations

import argparse
import sys

from doom.brain import DoomBrain
from doom.config import DoomConfig, load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.apps_index import AppsIndex
from doom.browser_tools import register_browser_tools
from doom.browser_window import register_browser_window_tools
from doom.context_tools import register_context_tools
from doom.conversation import ConversationMemory
from doom.lessons import LessonsStore, register_lessons_tools
from doom.mcp_client import register_mcp_servers
from doom.memory import MemoryStore, register_memory_tools
from doom.message_skill import register_message_skill
from doom.plugins import load_enabled_plugins
from doom.spotify_skill import register_spotify_skill
from doom.task_memory import TaskMemoryStore, register_task_memory_tools
from doom.tools import register_default_tools
from doom.undo import UndoStack
from doom.universal_tools import register_universal_tools
from doom.voice.base import VoiceBackend, VoiceCallbacks


def build_runtime() -> tuple[DoomConfig, DoomBrain, ToolRegistry, KillSwitch, ConfirmationGate, LatencyLogger]:
    """Wire together config, logger, kill switch, permissions, undo, tools, and brain."""
    config = load_config()
    action_logger = ActionLogger()
    latency_logger = LatencyLogger()
    kill_switch = KillSwitch(kill_phrase=config.kill_phrase)
    gate = ConfirmationGate()
    undo_stack = UndoStack()

    registry = ToolRegistry(
        allowlist=config.allowlist,
        permission_map=config.permissions,
        action_logger=action_logger,
        confirmation_gate=gate,
        kill_switch=kill_switch,
    )
    apps_index = AppsIndex()
    register_default_tools(registry, config, action_logger, undo_stack, apps_index=apps_index)
    register_universal_tools(registry, config, gate)
    register_spotify_skill(registry, config)
    register_context_tools(registry)
    memory_store = MemoryStore()
    register_memory_tools(registry, memory_store)
    task_memory = TaskMemoryStore()
    register_task_memory_tools(registry, task_memory)
    lessons_store = LessonsStore()
    register_lessons_tools(registry, lessons_store)
    register_message_skill(registry, config, gate, memory_store)
    register_browser_window_tools(registry, config, gate)
    browser_session = register_browser_tools(registry, config, gate)
    kill_switch.register_callback(browser_session.close)

    # Part 3: Plugins (disabled unless listed in config.yaml) & MCP servers
    load_enabled_plugins(registry, (config.raw.get("plugins") or {}).get("enabled", []))
    register_mcp_servers(registry, list(config.raw.get("mcp_servers") or []))

    conversation = ConversationMemory(max_turns=int((config.raw.get("conversation") or {}).get("max_turns", 10)))
    brain = DoomBrain(
        config=config,
        registry=registry,
        kill_switch=kill_switch,
        latency_logger=latency_logger,
        memory_store=memory_store,
        conversation=conversation,
        apps_index=apps_index,
        task_memory=task_memory,
        lessons_store=lessons_store,
    )
    kill_switch.register_callback(brain.close)
    return config, brain, registry, kill_switch, gate, latency_logger


class AutoVoiceBackend(VoiceBackend):
    """Uses Gemini Live first; on Live error switches gracefully to fallback voice."""

    def __init__(
        self,
        live: VoiceBackend,
        fallback: VoiceBackend,
        callbacks: VoiceCallbacks,
        latency_logger: LatencyLogger,
    ) -> None:
        self._live = live
        self._fallback = fallback
        self._callbacks = callbacks
        self._latency_logger = latency_logger
        self.active_name = "live"
        self._active: VoiceBackend = live
        self._latency_logger.log("voice_path_live", {}, 0.0)

    def handle_live_failure(self, reason: str) -> None:
        """Switch to fallback backend, notify UI with one line, and log active path."""
        self.active_name = "fallback"
        self._active = self._fallback
        self._latency_logger.log("voice_path_fallback", {}, 0.0)
        short = reason.splitlines()[0][:80]
        self._callbacks.on_action(f"Live error ({short}); using fallback voice.")
        self._callbacks.on_state("idle")

    def start_listening(self) -> None:
        self._active.start_listening()

    def stop_speaking(self) -> None:
        self._active.stop_speaking()

    def close_session(self) -> None:
        self._active.close_session()

    @property
    def is_speaking(self) -> bool:
        return self._active.is_speaking


def _select_voice_backend(
    config: DoomConfig,
    brain: DoomBrain,
    registry: ToolRegistry,
    kill_switch: KillSwitch,
    callbacks: VoiceCallbacks,
    latency_logger: LatencyLogger,
    event_bus: object | None = None,
) -> VoiceBackend:
    from doom.voice.fallback import FallbackVoiceBackend
    from doom.voice.gemini_live import GeminiLiveBackend
    from doom.voice.handsfree import HandsFreeVoiceBackend
    from doom.voice.hybrid import HybridVoiceBackend

    choice = config.voice_backend.strip().lower()
    if choice == "handsfree":
        latency_logger.log("voice_path_handsfree", {}, 0.0)
        return HandsFreeVoiceBackend(config, brain, kill_switch, callbacks, latency_logger, event_bus=event_bus)
    if choice == "hybrid":
        latency_logger.log("voice_path_hybrid", {}, 0.0)
        return HybridVoiceBackend(config, brain, kill_switch, callbacks, latency_logger)

    fallback = FallbackVoiceBackend(config, brain, kill_switch, callbacks, latency_logger)
    if choice == "fallback" or (choice == "auto" and not config.api_key):
        latency_logger.log("voice_path_fallback", {}, 0.0)
        return fallback
    auto: AutoVoiceBackend | None = None
    live = GeminiLiveBackend(
        config,
        registry,
        kill_switch,
        callbacks,
        latency_logger,
        on_failure=lambda err: auto.handle_live_failure(err) if auto else None,
    )
    if choice == "live":
        latency_logger.log("voice_path_live", {}, 0.0)
        return live
    auto = AutoVoiceBackend(live, fallback, callbacks, latency_logger)
    return auto


def main(argv: list[str] | None = None) -> int:
    """CLI / GUI entry point."""
    parser = argparse.ArgumentParser(description="DOOM personal voice assistant (Phase 1)")
    parser.add_argument("--text", type=str, help="Run one command in text mode and exit.")
    args = parser.parse_args(argv)

    try:
        config, brain, registry, kill_switch, gate, latency_logger = build_runtime()
    except Exception as exc:
        print(f"DOOM startup error: {exc}")
        return 1

    if args.text is not None:
        reply = brain.handle_text(args.text)
        print(reply)
        return 0

    from doom.ui.events import UIEventBus
    from doom.voice.hotkeys import HotkeyManager
    from doom.voice.wakeword import WakeWordListener

    bus = UIEventBus()
    brain._event_bus = bus
    ui_mode = str(config.ui_config.get("mode", "hud")).strip().lower()
    use_hud = ui_mode == "hud"

    ui_obj: object
    if use_hud:
        try:
            from doom.ui.hud import DoomHud

            hud = DoomHud(
                bus,
                auto_hide_fullscreen=bool(config.ui_config.get("auto_hide_fullscreen", True)),
                max_fps=int(config.ui_config.get("max_fps", 60)),
                reduced_motion=bool(config.ui_config.get("reduced_motion", False)),
                pilot_cursor=bool(config.ui_config.get("pilot_cursor", False)),
            )
            gate.set_handler(hud.request_confirmation)
            ui_obj = hud
        except Exception:
            use_hud = False

    if not use_hud:
        from doom.ui.island import DoomIsland

        island = DoomIsland(
            auto_hide_fullscreen=bool(config.ui_config.get("auto_hide_fullscreen", True)),
        )
        gate.set_handler(island.request_confirmation)
        bus.subscribe(
            lambda ev: (
                island.set_state(str(ev.data.get("value", "idle"))) if ev.kind == "state"
                else island.set_transcript(str(ev.data.get("text", ""))) if ev.kind == "transcript"
                else island.set_action(str(ev.data.get("text", ev.data.get("message", "")))) if ev.kind in {"step", "reply", "error"}
                else island.set_level(float(ev.data.get("value", 0.0))) if ev.kind == "level"
                else None
            )
        )
        ui_obj = island

    callbacks = VoiceCallbacks(
        on_state=bus.set_state,
        on_transcript=bus.set_transcript,
        on_action=lambda msg: bus.set_step(0, msg),
        on_reply=bus.set_reply,
        on_level=bus.set_level,
        on_error=lambda msg: (bus.set_state("error"), bus.set_error(msg)),
    )
    backend = _select_voice_backend(config, brain, registry, kill_switch, callbacks, latency_logger, event_bus=bus)
    if use_hud:
        ui_obj._on_toggle_listen = backend.start_listening  # type: ignore[attr-defined]
    else:
        ui_obj._on_wake_click = backend.start_listening  # type: ignore[attr-defined]
        ui_obj._on_kill_click = lambda: kill_switch.trigger("ui")  # type: ignore[attr-defined]

    from doom.voice.double_shift import DoubleShiftListener

    hk_sec = config.raw.get("hotkey", {}) or {}
    double_shift = DoubleShiftListener(
        on_trigger=backend.start_listening,
        target_key=str(hk_sec.get("key", "either")),
        double_tap_ms=int(hk_sec.get("double_tap_ms", 350)),
        max_tap_hold_ms=int(hk_sec.get("max_tap_hold_ms", 250)),
        cooldown_ms=int(hk_sec.get("cooldown_ms", 600)),
    )
    double_shift.start()

    legacy_ptt = bool((config.raw.get("hotkeys") or {}).get("legacy_ptt_enabled", False))
    hotkeys = HotkeyManager(
        ptt_hotkey=config.ptt_hotkey if legacy_ptt else config.kill_hotkey,
        kill_hotkey=config.kill_hotkey,
        on_ptt=backend.start_listening if legacy_ptt else (lambda: kill_switch.trigger("hotkey")),
        on_kill=lambda: kill_switch.trigger("hotkey"),
    )
    hotkeys.start()

    wake_sec = config.raw.get("wake_word", {}) or {}
    wake_ack = bool(wake_sec.get("acknowledge", False))
    wake_ack_text = str(wake_sec.get("acknowledge_text", "Yes? I'm listening."))

    def _on_wake() -> None:
        if getattr(backend, "is_muted", False):
            return
        bus.set_state("wake")
        bus.set_step(0, "DOOM ONLINE")
        if wake_ack:
            try:
                import comtypes.client

                v = comtypes.client.CreateObject("SAPI.SpVoice")
                v.Speak(wake_ack_text, 1)
            except Exception:
                pass
        backend.start_listening()

    wake = WakeWordListener(
        enabled=config.wake_word_enabled,
        model_name=config.wake_word_model,
        wake_phrase=str(wake_sec.get("phrase", "Hey DOOM")),
        threshold=config.wake_word_threshold,
        cooldown_seconds=float(wake_sec.get("cooldown_seconds", 2.0)),
        sample_rate=config.sample_rate,
        on_wake=_on_wake,
        on_error=lambda msg: (bus.set_state("error"), bus.set_error(msg)),
    )

    if use_hud:
        def _toggle_mute() -> bool:
            new_muted = not bool(getattr(backend, "is_muted", False))
            if hasattr(backend, "set_muted"):
                backend.set_muted(new_muted)
            wake.set_muted(new_muted)
            return new_muted

        def _submit_text(cmd_text: str) -> None:
            bus.set_transcript(cmd_text)
            bus.set_state("thinking")
            reply = brain.handle_text(cmd_text)
            bus.set_reply(reply)
            bus.set_state("success")

        ui_obj._on_toggle_mute = _toggle_mute  # type: ignore[attr-defined]
        ui_obj._on_set_wake_enabled = wake.set_enabled  # type: ignore[attr-defined]
        ui_obj._on_submit_text = _submit_text  # type: ignore[attr-defined]
    wake.start()

    try:
        ui_obj.run()  # type: ignore[attr-defined]
    finally:
        wake.stop()
        hotkeys.stop()
        double_shift.stop()
        backend.close_session()
    return 0


if __name__ == "__main__":
    sys.exit(main())
