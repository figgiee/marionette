"""``python -m marionette_mcp.server`` must serve the pipeline tools, not just the core set."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SRC = str(Path(__file__).resolve().parents[1] / "src")


def _served_tools(
    toolsets: str | None, module: str = "marionette_mcp.server", var: str = "MARIONETTE_TOOLSETS"
) -> set[str]:
    async def names():
        env = {**os.environ, "PYTHONPATH": SRC}
        for old in ("MARIONETTE_TOOLSETS", "POPPET_TOOLSETS", "CASCADEUR_MCP_TOOLSETS"):
            env.pop(old, None)
        if toolsets is not None:
            env[var] = toolsets
        params = StdioServerParameters(command=sys.executable, args=["-m", module], env=env)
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


def test_the_old_module_name_and_settings_still_work():
    # The project was poppet_mcp (settings POPPET_*) before it was renamed marionette.
    tools = _served_tools("all", module="poppet_mcp.server", var="POPPET_TOOLSETS")
    assert "retime_take" in tools and "cascadeur_preflight" in tools


def test_default_serves_every_tool_as_one_fixed_list():
    tools = _served_tools(None)
    for name in ("cascadeur_preflight", "physics_pass", "cascadeur_guide", "list_toolsets"):
        assert name in tools
    assert "retime_take" in tools and "block_poses" in tools
    assert "enable_toolset" not in tools
    init = _served_tools.init
    assert "AutoPosing" in (init.instructions or "")
    assert "enable_toolset" not in (init.instructions or "")
    assert not init.capabilities.tools.listChanged


def test_a_narrowed_server_keeps_core():
    tools = _served_tools("physics")
    assert "set_point_physics" in tools and "cascadeur_preflight" in tools
    assert "retime_take" not in tools
