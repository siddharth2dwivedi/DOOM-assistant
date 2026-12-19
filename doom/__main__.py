"""Entry point for DOOM: supports --text mode and (in M2/M4) voice + island UI."""

from __future__ import annotations

import argparse
import sys

from doom.brain import DoomBrain
from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.tools import register_default_tools
from doom.undo import UndoStack


def build_runtime() -> tuple[DoomBrain, ToolRegistry, KillSwitch]:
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
    return brain, registry, kill_switch


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description="DOOM personal voice assistant (Phase 1)")
    parser.add_argument("--text", type=str, help="Run one command in text mode and exit.")
    args = parser.parse_args(argv)

    try:
        brain, _, _ = build_runtime()
    except Exception as exc:
        print(f"DOOM startup error: {exc}")
        return 1

    if args.text is not None:
        reply = brain.handle_text(args.text)
        print(reply)
        return 0

    print("DOOM text REPL ready. Type 'exit' to quit. (Voice & Island UI arrive in M2/M4.)")
    while True:
        try:
            line = input("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            break
        if line.lower() in {"exit", "quit"}:
            print("Goodbye.")
            break
        if not line:
            continue
        print(f"DOOM> {brain.handle_text(line)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
