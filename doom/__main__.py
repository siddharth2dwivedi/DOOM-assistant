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
from doom.tools import register_default_tools
from doom.undo import UndoStack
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
    register_default_tools(registry, config, action_logger, undo_stack)

    brain = DoomBrain(
        config=config,
        registry=registry,
        kill_switch=kill_switch,
        latency_logger=latency_logger,
    )
    kill_switch.register_callback(brain.close)
    return config, brain, registry, kill_switch, gate, latency_logger


def _select_voice_backend(
    config: DoomConfig,
    brain: DoomBrain,
    registry: ToolRegistry,
    kill_switch: KillSwitch,
    callbacks: VoiceCallbacks,
    latency_logger: LatencyLogger,
) -> VoiceBackend:
    from doom.voice.fallback import FallbackVoiceBackend
    from doom.voice.gemini_live import GeminiLiveBackend

    choice = config.voice_backend.strip().lower()
    if choice == "fallback":
        return FallbackVoiceBackend(config, brain, kill_switch, callbacks, latency_logger)
    if choice == "live" or (choice == "auto" and config.api_key):
        return GeminiLiveBackend(config, registry, kill_switch, callbacks, latency_logger)
    return FallbackVoiceBackend(config, brain, kill_switch, callbacks, latency_logger)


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

    from doom.ui.island import DoomIsland
    from doom.voice.hotkeys import HotkeyManager
    from doom.voice.wakeword import WakeWordListener

    island = DoomIsland(
        auto_hide_fullscreen=bool(config.ui_config.get("auto_hide_fullscreen", True)),
    )
    gate.set_handler(island.request_confirmation)

    callbacks = VoiceCallbacks(
        on_state=island.set_state,
        on_transcript=island.set_transcript,
        on_action=island.set_action,
        on_reply=island.set_action,
        on_level=island.set_level,
        on_error=lambda msg: (island.set_state("error"), island.set_action(msg)),
    )
    backend = _select_voice_backend(config, brain, registry, kill_switch, callbacks, latency_logger)
    island._on_wake_click = backend.start_listening
    island._on_kill_click = lambda: kill_switch.trigger("ui")

    hotkeys = HotkeyManager(
        ptt_hotkey=config.ptt_hotkey,
        kill_hotkey=config.kill_hotkey,
        on_ptt=backend.start_listening,
        on_kill=lambda: kill_switch.trigger("hotkey"),
    )
    hotkeys.start()

    wake = WakeWordListener(
        enabled=config.wake_word_enabled,
        model_name=config.wake_word_model,
        threshold=config.wake_word_threshold,
        sample_rate=config.sample_rate,
        on_wake=backend.start_listening,
    )
    wake.start()

    try:
        island.run()
    finally:
        wake.stop()
        hotkeys.stop()
        backend.close_session()
    return 0


if __name__ == "__main__":
    sys.exit(main())
