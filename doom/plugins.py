"""Plugin loader: one skill = one .py file in plugins/, disabled until enabled in config.yaml."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from doom.registry import ToolRegistry

DEFAULT_PLUGINS_DIR = Path(__file__).resolve().parent.parent / "plugins"


def discover_plugins(plugins_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return metadata for every .py plugin file found (without enabling them)."""
    folder = plugins_dir or DEFAULT_PLUGINS_DIR
    if not folder.exists():
        return []
    found: list[dict[str, Any]] = []
    for py_file in sorted(folder.glob("*.py")):
        if py_file.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(f"doom_plugin_{py_file.stem}", py_file)
        if spec is None or spec.loader is None:
            continue
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        name = str(getattr(mod, "NAME", py_file.stem))
        found.append(
            {
                "name": name,
                "file": py_file.name,
                "description": str(getattr(mod, "DESCRIPTION", "")),
                "permissions": dict(getattr(mod, "PERMISSIONS", {})),
                "tools": list(getattr(mod, "TOOLS", [])),
            }
        )
    return found


def load_enabled_plugins(
    registry: ToolRegistry,
    enabled_names: list[str] | set[str],
    plugins_dir: Path | None = None,
) -> list[str]:
    """Load ONLY plugins explicitly listed in config.yaml plugins.enabled.

    All plugin tools pass through ToolRegistry allowlist, permissions, and confirmation gate.
    """
    enabled = {str(n).strip() for n in enabled_names if str(n).strip()}
    if not enabled:
        return []

    loaded: list[str] = []
    for plugin in discover_plugins(plugins_dir):
        if plugin["name"] not in enabled:
            continue
        perms = plugin["permissions"]
        for tool in plugin["tools"]:
            tname = str(tool["name"])
            registry.register(
                tname,
                str(tool.get("description", "")),
                tool["func"],
                tool.get("parameters", {"type": "object", "properties": {}}),
            )
            # Add to allowlist only because the owner enabled this plugin in config.yaml.
            registry._allowlist.add(tname)
            # Unknown permission defaults to IRREVERSIBLE inside resolve_permission().
            if tname in perms:
                registry._permission_map[tname] = str(perms[tname]).upper()
        loaded.append(plugin["name"])
    return loaded
