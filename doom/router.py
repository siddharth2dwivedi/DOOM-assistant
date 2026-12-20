"""Model tier router for DOOM (Part 3f).

Tiers (configured in config.yaml):
1. local   -> offline fast-path rules
2. small   -> fast low-cost Gemini model
3. large   -> stronger Gemini model (after failures or complex goals)
4. fallback -> optional external provider (e.g. NVIDIA Nemotron if NVIDIA_API_KEY present)
"""

from __future__ import annotations

from dataclasses import dataclass

from doom.config import DoomConfig, ModelTier


@dataclass(frozen=True)
class RouteDecision:
    tier_name: str
    kind: str
    model_id: str | None


class ModelRouter:
    """Selects model tier by task complexity, failure count, and per-provider caps."""

    def __init__(self, config: DoomConfig, *, provider_cap: int = 8) -> None:
        self.config = config
        self.provider_cap = provider_cap
        self.usage: dict[str, int] = {}

    def _find_tier(self, name: str) -> ModelTier | None:
        for t in self.config.tiers:
            if t.name == name and t.enabled:
                return t
        return None

    def pick(self, *, failures: int = 0, complex_goal: bool = False, multi_step: bool = False) -> RouteDecision:
        """Choose the cheapest capable enabled tier under its per-command cap.

        Nemotron fallback is restricted to simple single-step tool calls (multi_step=False)
        based on measured 1/3 multi-step pass rate vs Gemini.
        """
        if (failures >= 2 or complex_goal):
            large = self._find_tier("large")
            if large and self.usage.get("large", 0) < self.provider_cap:
                return RouteDecision(large.name, large.kind, large.model_id)

        small = self._find_tier("small")
        if small and self.usage.get("small", 0) < self.provider_cap:
            return RouteDecision(small.name, small.kind, small.model_id)

        if not multi_step:
            for name in ("fallback", "fallback_2"):
                fb = self._find_tier(name)
                if fb and self.usage.get(name, 0) < self.provider_cap:
                    return RouteDecision(fb.name, fb.kind, fb.model_id)

        return RouteDecision("local", "rules", None)

    def record(self, tier_name: str) -> None:
        self.usage[tier_name] = self.usage.get(tier_name, 0) + 1
