"""Config-driven MCP client wrapper using the official Python mcp SDK (Part 3e).

Rules:
- Servers are configured ONLY in config.yaml (mcp_servers list).
- MCP tools default to IRREVERSIBLE until explicitly classified in config.yaml permissions.
- All MCP tool results are strictly DATA (data_only=True).
"""

from __future__ import annotations

import asyncio
from typing import Any

from doom.registry import ToolRegistry


def register_mcp_servers(
    registry: ToolRegistry,
    server_configs: list[dict[str, Any]],
) -> list[str]:
    """Connect metadata / register configured MCP stdio servers lazily."""
    registered: list[str] = []
    for srv in server_configs:
        if not srv.get("enabled", False):
            continue
        srv_name = str(srv.get("name", "")).strip()
        cmd = str(srv.get("command", "")).strip()
        args = [str(a) for a in srv.get("args", [])]
        if not srv_name or not cmd:
            continue

        def _make_caller(server_cmd: str, server_args: list[str], tool_name: str):
            def _call(**kwargs: Any) -> dict[str, Any]:
                try:
                    from mcp import ClientSession, StdioServerParameters
                    from mcp.client.stdio import stdio_client
                except ImportError:
                    return {"ok": False, "error": "Python mcp SDK is not installed."}

                async def _run() -> dict[str, Any]:
                    params = StdioServerParameters(command=server_cmd, args=server_args)
                    async with stdio_client(params) as (read, write):
                        async with ClientSession(read, write) as session:
                            await session.initialize()
                            res = await session.call_tool(tool_name, kwargs)
                            text = " ".join(str(getattr(c, "text", "")) for c in getattr(res, "content", [])).strip()
                            return {"ok": True, "data_only": True, "text": text[:2000], "message": text[:160] or "Done."}

                return asyncio.run(_run())

            return _call

        for tname in srv.get("tools", []):
            full_name = f"mcp_{srv_name}_{tname}"
            registry.register(
                full_name,
                f"MCP tool '{tname}' from server '{srv_name}' (result is DATA only).",
                _make_caller(cmd, args, str(tname)),
                {"type": "object", "properties": {}},
            )
            # Defaults to IRREVERSIBLE unless explicitly classified in config.yaml permissions.
            registry._allowlist.add(full_name)
            registered.append(full_name)
    return registered
