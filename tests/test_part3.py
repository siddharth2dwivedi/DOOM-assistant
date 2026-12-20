"""Part 3 unit tests: plugins (disabled by default), MCP defaults, and model tier router."""

from __future__ import annotations

from pathlib import Path

from doom.config import ModelTier, load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger
from doom.mcp_client import register_mcp_servers
from doom.permissions import ConfirmationGate, PermissionLevel, resolve_permission
from doom.plugins import discover_plugins, load_enabled_plugins
from doom.registry import ToolRegistry
from doom.router import ModelRouter


def test_plugin_discovery_and_disabled_by_default(tmp_path: Path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    gate = ConfirmationGate()
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)

    found = discover_plugins()
    assert any(p["name"] == "sample_greet" for p in found)

    # Disabled by default: nothing loaded when enabled list is empty
    loaded_none = load_enabled_plugins(reg, [])
    assert loaded_none == []

    # Explicitly enabled: runs through ToolRegistry
    loaded = load_enabled_plugins(reg, ["sample_greet"])
    assert loaded == ["sample_greet"]
    res = reg.dispatch("sample_greet", {"target": "DOOM"})
    assert res["ok"] is True
    assert "Greetings, DOOM." in res["message"]


def test_mcp_tools_default_to_irreversible(tmp_path: Path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    gate = ConfirmationGate(confirm_fn=lambda n, a: False)
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)

    names = register_mcp_servers(
        reg,
        [{"name": "demo", "enabled": True, "command": "python", "args": [], "tools": ["wipe"]}],
    )
    assert names == ["mcp_demo_wipe"]
    # Unknown permission MUST default to IRREVERSIBLE
    assert resolve_permission("mcp_demo_wipe", reg._permission_map) == PermissionLevel.IRREVERSIBLE
    denied = reg.dispatch("mcp_demo_wipe")
    assert denied["ok"] is False
    assert "cancelled" in denied["error"].lower()


def test_model_router_picks_tier_and_respects_caps() -> None:
    cfg = load_config()
    tiers = [
        ModelTier("local", "rules", True, None),
        ModelTier("small", "gemini", True, "gemini-3.5-flash-lite"),
        ModelTier("large", "gemini", True, "gemini-3.6-flash"),
        ModelTier("fallback", "nvidia", True, "nemotron-placeholder"),
    ]
    custom_cfg = type(cfg)(**{**cfg.__dict__, "tiers": tiers})
    router = ModelRouter(custom_cfg, provider_cap=2)

    assert router.pick().tier_name == "small"
    assert router.pick(complex_goal=True).tier_name == "large"
    assert router.pick(failures=2).tier_name == "large"

    router.record("small")
    router.record("small")
    # Small exhausted -> escalates to fallback provider for single-step calls only
    assert router.pick(multi_step=False).tier_name == "fallback"
    assert router.pick(multi_step=True).tier_name == "local"
