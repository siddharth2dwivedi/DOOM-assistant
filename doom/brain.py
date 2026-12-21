"""Gemini brain with function calling, HTTP 429 backoff, and fast-path routing."""

from __future__ import annotations

import time
from typing import Any, Callable

from doom.config import DoomConfig
from doom.constraints import validate_step
from doom.conversation import ConversationMemory
from doom.fast_path import match_fast_path
from doom.intent import extract_intent
from doom.killswitch import KillSwitch
from doom.lessons import diagnose_correction, resolve_followup_reference
from doom.logger import LatencyLogger
from doom.registry import ToolRegistry


def _is_rate_limit_error(exc: Exception) -> bool:
    """Detect HTTP 429 / RESOURCE_EXHAUSTED errors without tight coupling."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code == 429:
        return True
    msg = str(exc).upper()
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "RATE LIMIT" in msg


def call_with_429_backoff(
    fn: Callable[[], Any],
    *,
    max_retries: int = 3,
    base_delay: float = 1.5,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    """Retry a callable with exponential backoff on HTTP 429 errors."""
    attempt = 0
    while True:
        try:
            return fn()
        except Exception as exc:
            if not _is_rate_limit_error(exc) or attempt >= max_retries:
                raise
            delay = base_delay * (2**attempt)
            sleep_fn(delay)
            attempt += 1


def _build_gemini_tools(registry: ToolRegistry) -> list[Any]:
    """Build google-genai FunctionDeclaration objects from allowlisted tools."""
    from google.genai import types

    declarations = []
    for spec in registry.list_tools():
        declarations.append(
            types.FunctionDeclaration(
                name=spec.name,
                description=spec.description,
                parameters=spec.parameters,
            )
        )
    return [types.Tool(function_declarations=declarations)] if declarations else []


class DoomBrain:
    """Coordinates kill switch, offline fast path, and Gemini function calling."""

    def __init__(
        self,
        config: DoomConfig,
        registry: ToolRegistry,
        kill_switch: KillSwitch,
        latency_logger: LatencyLogger | None = None,
        event_bus: Any | None = None,
        memory_store: Any | None = None,
        conversation: ConversationMemory | None = None,
        apps_index: Any | None = None,
        task_memory: Any | None = None,
        lessons_store: Any | None = None,
    ) -> None:
        self.config = config
        self.registry = registry
        self.kill_switch = kill_switch
        self.latency_logger = latency_logger or LatencyLogger()
        self._event_bus = event_bus
        self._memory_store = memory_store
        self._apps_index = apps_index
        self._task_memory = task_memory
        self._lessons_store = lessons_store
        self._last_trace: dict[str, Any] | None = None
        max_turns = int((config.raw.get("conversation") or {}).get("max_turns", 10))
        self.conversation = conversation or ConversationMemory(max_turns=max_turns)
        self._client: Any | None = None

    def _get_client(self) -> Any:
        """Lazily construct the Gemini client only when needed."""
        if not self.config.api_key:
            raise RuntimeError("Missing GEMINI_API_KEY. Add it to .env to use Gemini.")
        if self._client is None:
            from google import genai

            self._client = genai.Client(
                api_key=self.config.api_key,
                http_options={"api_version": self.config.api_version},
            )
        return self._client

    def close(self) -> None:
        """Close the Gemini client session if open."""
        self._client = None

    def handle_text(self, user_text: str) -> str:
        """Process one user command using fast path first, then Gemini fallback."""
        start = time.perf_counter()
        stages: dict[str, float] = {}

        if self.kill_switch.matches_phrase(user_text):
            self.kill_switch.trigger("spoken_phrase")
            return "DOOM stopped."

        self.kill_switch.reset()

        low = " ".join((user_text or "").strip().lower().split())
        if any(p in low for p in ("forget this conversation", "clear this conversation", "clear conversation", "is baat ko bhool jao")):
            self.conversation.clear()
            return "Conversation cleared."
        if any(p in low for p in ("what did you say before", "what did you just say", "repeat what you said", "repeat that", "tumne pehle kya kaha", "pehle kya bola")):
            return self.conversation.last_reply()

        # Phase 1: Parse structured intent & check for internal constraint conflicts
        prefs = self.config.raw.get("preferences") or {}
        intent = extract_intent(
            user_text,
            known_apps=self.config.apps.keys(),
            known_browsers=prefs.get("known_browsers"),
            known_platforms=prefs.get("known_platforms"),
        )
        if intent.has_conflicts():
            reply = " ".join(intent.conflicts)
            self.conversation.add(user_text, reply)
            return reply

        # Phase 5: Correction detection & root-cause lesson learning (zero unnecessary LLM call)
        if self._lessons_store is not None:
            diag = diagnose_correction(user_text, self._last_trace)
            if diag.is_correction:
                ok_l, msg_l = self._lessons_store.save_lesson(diag)
                reply = f"Understood. {diag.lesson_text}" if ok_l else msg_l
                self.conversation.add(user_text, reply)
                return reply

        # Phase 5: Deterministic contextual follow-up resolution (tab/window/reuse)
        follow = resolve_followup_reference(
            user_text,
            self.conversation.recent(limit=5),
            last_trace=self._last_trace,
        )
        if follow is not None:
            if "clarify" in follow:
                reply = str(follow["clarify"])
                self.conversation.add(user_text, reply)
                return reply
            chk = validate_step(intent, follow["tool"], follow.get("args") or {}, provider="followup")
            if not chk.ok:
                reply = f"Stopped: {chk.summary()}"
                self.conversation.add(user_text, reply)
                return reply
            res = self.registry.dispatch(follow["tool"], follow.get("args") or {})
            self._last_trace = {"tool": follow["tool"], "args": follow.get("args") or {}, "status": "ok" if res.get("ok") else "failed"}
            reply = str(res.get("message") if res.get("ok") else res.get("error") or "Follow-up failed.")
            self.conversation.add(user_text, reply)
            return reply

        confirmed_music = str(prefs.get("music_platform") or "")

        # Tier 0: Local offline fast path (no Gemini call, < 2s)
        fast = match_fast_path(
            user_text,
            self.config.apps,
            apps_index=self._apps_index,
            confirmed_music_platform=confirmed_music,
            intent=intent,
        )
        if fast is not None:
            tool_name, args = fast
            check = validate_step(intent, tool_name, args, provider="local")
            if not check.ok:
                reply = f"Stopped: {check.summary()}"
                self.conversation.add(user_text, reply)
                return reply
            t0 = time.perf_counter()
            result = self.registry.dispatch(tool_name, args)
            stages["tool"] = (time.perf_counter() - t0) * 1000.0
            total = (time.perf_counter() - start) * 1000.0
            self.latency_logger.log("fast_path", stages, total)
            self._last_trace = {
                "tool": tool_name,
                "args": args,
                "status": "ok" if result.get("ok") else "failed",
                "target": args.get("app_name") or args.get("query") or "",
                "text": args.get("text") or "",
            }
            reply = str(result.get("message", "Done.")) if result.get("ok") else str(result.get("error") or result.get("message") or "Action failed.")
            self.conversation.add(user_text, reply)
            return reply

        # Tier 1+: Multi-step general agent loop (observe -> plan ONE step -> act -> verify)
        if not self.config.api_key:
            return "GEMINI_API_KEY is missing in .env; offline commands like 'open notepad' still work."

        if not self.config.get_active_gemini_model():
            return "No enabled Gemini model is configured in config.yaml."

        from doom.agent import AgentLoop

        agent = AgentLoop(
            config=self.config,
            registry=self.registry,
            kill_switch=self.kill_switch,
            latency_logger=self.latency_logger,
            event_bus=self._event_bus,
            memory_store=self._memory_store,
            task_memory=self._task_memory,
            conversation=self.conversation,
            lessons_store=self._lessons_store,
        )
        reply = agent.run(user_text, intent=intent)
        self.conversation.add(user_text, reply)
        return reply
