"""``python -m poppet_mcp.server`` must serve the pipeline tools, not just the core set."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SRC = str(Path(__file__).resolve().parents[1] / "src")


def _served_tools(toolsets: str | None) -> set[str]:
    async def names():
        env = {**os.environ, "PYTHONPATH": SRC}
        env.pop("CASCADEUR_MCP_TOOLSETS", None)
        env.pop("POPPET_TOOLSETS", None)
        if toolsets is not None:
            env["CASCADEUR_MCP_TOOLSETS"] = toolsets
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "poppet_mcp.server"], env=env
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                _served_tools.init = init
                return {t.name for t in (await session.list_tools()).tools}

    return asyncio.run(names())


def test_module_entry_point_serves_pipeline_tools():
    tools = _served_tools("all")
    for name in ("cascadeur_preflight", "block_poses", "render_frames", "lint_take", "retime_take"):
        assert name in tools


def test_default_serves_core_and_discovery_tools():
    tools = _served_tools(None)
    for name in ("cascadeur_preflight", "physics_pass", "cascadeur_guide", "enable_toolset"):
        assert name in tools
    assert "retime_take" not in tools and "block_poses" not in tools
    init = _served_tools.init
    assert "AutoPosing" in (init.instructions or "")
    assert init.capabilities.tools.listChanged is True
