"""Gemini brain with function calling, HTTP 429 backoff, and fast-path routing."""

from __future__ import annotations

import time
from typing import Any, Callable

from doom.config import DoomConfig
from doom.fast_path import match_fast_path
from doom.killswitch import KillSwitch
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
    ) -> None:
        self.config = config
        self.registry = registry
        self.kill_switch = kill_switch
        self.latency_logger = latency_logger or LatencyLogger()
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

        # Tier 0: Local offline fast path (no Gemini call, < 2s)
        fast = match_fast_path(user_text, self.config.apps)
        if fast is not None:
            tool_name, args = fast
            t0 = time.perf_counter()
            result = self.registry.dispatch(tool_name, args)
            stages["tool"] = (time.perf_counter() - t0) * 1000.0
            total = (time.perf_counter() - start) * 1000.0
            self.latency_logger.log("fast_path", stages, total)
            if result.get("ok"):
                return str(result.get("message", "Done."))
            return str(result.get("error") or result.get("message") or "Action failed.")

        # Tier 1+: Gemini function calling
        if not self.config.api_key:
            return "GEMINI_API_KEY is missing in .env; offline commands like 'open notepad' still work."

        model_id = self.config.get_active_gemini_model()
        if not model_id:
            return "No enabled Gemini model is configured in config.yaml."

        try:
            from google.genai import types

            client = self._get_client()
            tools = _build_gemini_tools(self.registry)
            gen_config = types.GenerateContentConfig(
                system_instruction=self.config.persona,
                tools=tools,
            )

            t0 = time.perf_counter()
            response = call_with_429_backoff(
                lambda: client.models.generate_content(
                    model=model_id,
                    contents=user_text,
                    config=gen_config,
                ),
                max_retries=self.config.max_retries_429,
                base_delay=self.config.backoff_base_seconds,
            )
            stages["gemini"] = (time.perf_counter() - t0) * 1000.0
        except Exception as exc:
            total = (time.perf_counter() - start) * 1000.0
            self.latency_logger.log("gemini_error", stages, total)
            if _is_rate_limit_error(exc):
                return "Gemini rate limit reached (HTTP 429). Please wait a few seconds and try again."
            return "Could not reach Gemini right now. Check your internet connection or API key."

        if self.kill_switch.is_triggered:
            return "DOOM stopped."

        # Check for tool calls requested by the model.
        function_calls = getattr(response, "function_calls", None) or []
        if function_calls:
            replies: list[str] = []
            for fc in function_calls:
                name = getattr(fc, "name", "")
                args = dict(getattr(fc, "args", None) or {})
                t_tool = time.perf_counter()
                res = self.registry.dispatch(name, args)
                stages["tool"] = stages.get("tool", 0.0) + (time.perf_counter() - t_tool) * 1000.0
                if res.get("ok"):
                    replies.append(str(res.get("message", "Done.")))
                else:
                    replies.append(str(res.get("error") or res.get("message") or "Action failed."))
            total = (time.perf_counter() - start) * 1000.0
            self.latency_logger.log("gemini_tool", stages, total)
            return " ".join(replies[:2])

        total = (time.perf_counter() - start) * 1000.0
        self.latency_logger.log("gemini_text", stages, total)
        text = (getattr(response, "text", None) or "").strip()
        return text or "I did not understand that. Could you rephrase?"
