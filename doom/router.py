"""Model tier router for DOOM (Part 3f & Phase 6).

Tiers (configured in config.yaml):
1. local     -> offline fast-path rules
2. small     -> fast low-cost Gemini model
3. large     -> stronger Gemini model (after failures or complex goals)
4. fallback  -> optional external provider (e.g. NVIDIA Nemotron if NVIDIA_API_KEY present)
5. fallback_2 -> secondary fallback model
"""

from __future__ import annotations

from dataclasses import dataclass

from doom.config import DoomConfig, ModelTier
from doom.providers import (
    DEFAULT_CAPABILITIES,
    CircuitBreaker,
    ProviderCapability,
    ProviderTelemetry,
)


@dataclass(frozen=True)
class RouteDecision:
    tier_name: str
    kind: str
    model_id: str | None


class ModelRouter:
    """Selects model tier by capability, complexity, failures, quota caps, and circuit health."""

    def __init__(
        self,
        config: DoomConfig,
        *,
        provider_cap: int = 8,
        circuit_breaker: CircuitBreaker | None = None,
        telemetry: ProviderTelemetry | None = None,
        capabilities: dict[str, ProviderCapability] | None = None,
    ) -> None:
        self.config = config
        self.provider_cap = provider_cap
        self.usage: dict[str, int] = {}
        self.breaker = circuit_breaker or CircuitBreaker()
        self.telemetry = telemetry or ProviderTelemetry()
        self.capabilities = capabilities or DEFAULT_CAPABILITIES

    def _find_tier(self, name: str) -> ModelTier | None:
        for t in self.config.tiers:
            if t.name == name and t.enabled:
                return t
        return None

    def _tier_usable(self, tier: ModelTier | None, *, multi_step: bool = False) -> bool:
        if tier is None:
            return False
        if self.usage.get(tier.name, 0) >= self.provider_cap:
            return False
        if not self.breaker.allow(tier.name):
            return False
        cap = self.capabilities.get(tier.kind)
        if cap is not None:
            if not cap.supports_tool_calling:
                return False
            if multi_step and not cap.supports_multi_step:
                return False
        return True

    def pick(
        self,
        *,
        failures: int = 0,
        complex_goal: bool = False,
        multi_step: bool = False,
        exclude: set[str] | None = None,
    ) -> RouteDecision:
        """Choose the cheapest capable, healthy enabled tier under its per-command cap."""
        blocked = exclude or set()

        if failures >= 2 or complex_goal:
            large = self._find_tier("large")
            if large and large.name not in blocked and self._tier_usable(large, multi_step=multi_step):
                return RouteDecision(large.name, large.kind, large.model_id)

        small = self._find_tier("small")
        if small and small.name not in blocked and self._tier_usable(small, multi_step=multi_step):
            return RouteDecision(small.name, small.kind, small.model_id)

        if not multi_step:
            for name in ("fallback", "fallback_2"):
                fb = self._find_tier(name)
                if fb and fb.name not in blocked and self._tier_usable(fb, multi_step=False):
                    return RouteDecision(fb.name, fb.kind, fb.model_id)

        return RouteDecision("local", "rules", None)

    def record(self, tier_name: str, *, latency_ms: float = 0.0, ok: bool = True) -> None:
        self.usage[tier_name] = self.usage.get(tier_name, 0) + 1
        self.telemetry.record(tier_name, latency_ms, ok=ok)
        if ok:
            self.breaker.record_success(tier_name)
        else:
            self.breaker.record_failure(tier_name)
