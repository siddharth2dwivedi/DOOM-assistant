"""Common multi-provider schema, capability registry, latency stats, and circuit breakers (Phase 6).

No provider is called unconditionally. Routing decisions use measured capabilities,
quota caps, timeouts, and circuit-breaker health. Task-memory hits still run BEFORE
any provider call.
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ProviderRequest:
    """Provider-independent planning request."""

    goal: str
    task_category: str = "planning"
    history: list[dict[str, Any]] = field(default_factory=list)
    observation: dict[str, Any] = field(default_factory=dict)
    multi_step: bool = False
    timeout_seconds: float = 10.0


@dataclass(frozen=True)
class ProviderResponse:
    """Provider-independent planning response."""

    provider: str
    model_id: str | None
    tool: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    done: bool = False
    reply: str = ""
    latency_ms: float = 0.0
    error: str = ""

    def to_decision(self) -> dict[str, Any]:
        if self.tool:
            return {"tool": self.tool, "args": dict(self.args), "provider": self.provider}
        return {"done": True, "reply": self.reply, "provider": self.provider}


@dataclass(frozen=True)
class ProviderCapability:
    """Measured capabilities and privacy metadata for one provider kind."""

    kind: str
    supports_stt: bool = False
    supports_tool_calling: bool = False
    supports_multi_step: bool = False
    supports_composition: bool = False
    default_timeout_seconds: float = 10.0
    sends_cloud_data: bool = True


DEFAULT_CAPABILITIES: dict[str, ProviderCapability] = {
    "rules": ProviderCapability("rules", supports_tool_calling=True, supports_multi_step=False, sends_cloud_data=False),
    "groq": ProviderCapability("groq", supports_stt=True, supports_tool_calling=False, default_timeout_seconds=10.0),
    "gemini": ProviderCapability("gemini", supports_tool_calling=True, supports_multi_step=True, supports_composition=True, default_timeout_seconds=15.0),
    # Measured 1/3 multi-step pass rate -> single-step tool calls & composition only.
    "nvidia": ProviderCapability("nvidia", supports_tool_calling=True, supports_multi_step=False, supports_composition=True, default_timeout_seconds=10.0),
}


class CircuitBreaker:
    """Simple per-provider circuit breaker preventing repeated calls to failing APIs."""

    def __init__(self, *, failure_threshold: int = 3, cooldown_seconds: float = 30.0) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_seconds = float(cooldown_seconds)
        self._failures: dict[str, int] = {}
        self._opened_at: dict[str, float] = {}

    def allow(self, key: str, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else now
        opened = self._opened_at.get(key)
        if opened is None:
            return True
        if t - opened >= self.cooldown_seconds:
            # Half-open: permit one probe request.
            return True
        return False

    def record_success(self, key: str) -> None:
        self._failures.pop(key, None)
        self._opened_at.pop(key, None)

    def record_failure(self, key: str, now: float | None = None) -> bool:
        """Increment failure count. Returns True if circuit transitioned to open."""
        t = time.monotonic() if now is None else now
        cnt = self._failures.get(key, 0) + 1
        self._failures[key] = cnt
        if cnt >= self.failure_threshold:
            self._opened_at[key] = t
            return True
        return False

    def is_open(self, key: str, now: float | None = None) -> bool:
        return not self.allow(key, now=now)


class ProviderTelemetry:
    """In-memory rolling latency and error counter per provider tier."""

    def __init__(self, *, window: int = 20) -> None:
        self.window = max(1, int(window))
        self._latencies: dict[str, list[float]] = {}
        self._errors: dict[str, int] = {}

    def record(self, key: str, latency_ms: float, *, ok: bool = True) -> None:
        if latency_ms > 0:
            arr = self._latencies.setdefault(key, [])
            arr.append(round(float(latency_ms), 1))
            if len(arr) > self.window:
                del arr[: len(arr) - self.window]
        if not ok:
            self._errors[key] = self._errors.get(key, 0) + 1

    def median_ms(self, key: str) -> float:
        arr = self._latencies.get(key) or []
        return round(statistics.median(arr), 1) if arr else 0.0

    def error_count(self, key: str) -> int:
        return self._errors.get(key, 0)

    def snapshot(self) -> dict[str, dict[str, Any]]:
        keys = set(self._latencies) | set(self._errors)
        return {
            k: {"median_ms": self.median_ms(k), "samples": len(self._latencies.get(k) or []), "errors": self.error_count(k)}
            for k in sorted(keys)
        }
