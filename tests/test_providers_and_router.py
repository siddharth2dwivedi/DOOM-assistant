"""Tests for Phase 6: Multi-Provider Schema, Circuit Breaker & Router-Driven Failover."""

from __future__ import annotations

from unittest.mock import patch

from doom.agent import AgentLoop
from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.providers import (
    DEFAULT_CAPABILITIES,
    CircuitBreaker,
    ProviderRequest,
    ProviderResponse,
    ProviderTelemetry,
)
from doom.registry import ToolRegistry
from doom.router import ModelRouter


def test_provider_schema_and_capabilities() -> None:
    req = ProviderRequest(goal="open notepad", task_category="planning", multi_step=False)
    assert req.timeout_seconds == 10.0

    resp = ProviderResponse(provider="gemini", model_id="m1", tool="open_app", args={"app_name": "notepad"}, latency_ms=120.0)
    assert resp.to_decision() == {"tool": "open_app", "args": {"app_name": "notepad"}, "provider": "gemini"}

    assert DEFAULT_CAPABILITIES["groq"].supports_stt is True
    assert DEFAULT_CAPABILITIES["gemini"].supports_multi_step is True
    assert DEFAULT_CAPABILITIES["nvidia"].supports_multi_step is False
    assert DEFAULT_CAPABILITIES["rules"].sends_cloud_data is False


def test_circuit_breaker_open_cooldown_and_reset() -> None:
    cb = CircuitBreaker(failure_threshold=2, cooldown_seconds=30.0)
    assert cb.allow("small", now=0.0) is True
    assert cb.record_failure("small", now=1.0) is False
    assert cb.record_failure("small", now=2.0) is True
    assert cb.is_open("small", now=10.0) is True
    # Half-open after cooldown
    assert cb.allow("small", now=35.0) is True
    cb.record_success("small")
    assert cb.is_open("small", now=36.0) is False


def test_telemetry_median_and_errors() -> None:
    tel = ProviderTelemetry(window=5)
    tel.record("small", 100.0, ok=True)
    tel.record("small", 300.0, ok=True)
    tel.record("small", 200.0, ok=False)
    assert tel.median_ms("small") == 200.0
    assert tel.error_count("small") == 1
    snap = tel.snapshot()
    assert snap["small"]["samples"] == 3


def test_router_failover_with_breaker_and_multistep_guard() -> None:
    cfg = load_config()
    cb = CircuitBreaker(failure_threshold=1, cooldown_seconds=60.0)
    router = ModelRouter(cfg, provider_cap=2, circuit_breaker=cb)

    first = router.pick(multi_step=False)
    assert first.kind == "gemini"

    # Trip Gemini breaker -> single-step falls back to NVIDIA
    router.record(first.tier_name, latency_ms=500.0, ok=False)
    fb = router.pick(multi_step=False)
    assert fb.kind == "nvidia"

    # Multi-step MUST NOT pick NVIDIA (measured 1/3 multi-step pass rate)
    ms = router.pick(multi_step=True)
    assert ms.kind == "rules"


def test_agent_loop_router_driven_failover_and_constraint_guard(tmp_path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    reg = ToolRegistry(
        allowlist={"open_url", "spotify_play", "get_active_window"},
        permission_map={"open_url": "READ", "spotify_play": "REVERSIBLE", "get_active_window": "READ"},
        action_logger=ActionLogger(tmp_path / "a.jsonl"),
        confirmation_gate=ConfirmationGate(lambda *_: False),
        kill_switch=ks,
    )
    reg.register("get_active_window", "w", lambda: {"ok": True, "title": "Desktop"})
    reg.register("spotify_play", "s", lambda query, kind="top": {"ok": True})
    reg.register("open_url", "u", lambda url: {"ok": True, "verified": True, "message": "Opened."})

    router = ModelRouter(cfg, provider_cap=3)
    loop = AgentLoop(
        config=cfg,
        registry=reg,
        kill_switch=ks,
        latency_logger=LatencyLogger(tmp_path / "l.jsonl"),
        router=router,
    )

    with (
        patch.object(loop, "_plan_with_gemini", side_effect=RuntimeError("429 quota")),
        patch.object(loop, "_get_nvidia_fallback_models", return_value=["nvidia/mock"]),
        patch.object(loop, "_plan_with_nvidia", return_value={"done": True, "reply": "Fallback replied.", "provider": "nvidia"}),
    ):
        reply = loop.run("explain photosynthesis briefly")

    assert reply == "Fallback replied."
    assert router.telemetry.error_count("small") == 1
    assert router.usage.get("fallback", 0) == 1
