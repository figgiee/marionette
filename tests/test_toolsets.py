"""Toolsets: every tool belongs to exactly one set, and only core is on by default."""

from __future__ import annotations

import asyncio
from collections import Counter

import pytest

from marionette_mcp import toolsets
from marionette_mcp.server import mcp


def _names() -> set[str]:
    return {t.name for t in asyncio.run(mcp.list_tools())}


@pytest.fixture
def restore_tools():
    registry = toolsets._tool_registry()
    saved = dict(registry)
    yield
    registry.clear()
    registry.update(saved)
    toolsets._hidden.clear()
    toolsets._enabled.clear()


def test_every_tool_is_in_exactly_one_set():
    claimed = Counter(t for ts in toolsets.TOOLSETS.values() for t in ts.tools)
    assert [t for t, n in claimed.items() if n > 1] == []
    assert _names() == set(claimed)


def test_core_is_small():
    assert len(toolsets.TOOLSETS["core"].tools) <= 35


def test_env_parsing():
    assert toolsets.requested_toolsets("all") == (set(toolsets.TOOLSETS), [])
    names, unknown = toolsets.requested_toolsets("physics, nope")
    assert names == {"core", "physics"} and unknown == ["nope"]
    assert toolsets.requested_toolsets("core")[0] == {"core"}


def test_apply_core_then_enable(restore_tools):
    toolsets.apply_toolsets({"core"})
    assert _names() == set(toolsets.TOOLSETS["core"].tools)

    class Session:
        notified = 0

        async def send_tool_list_changed(self):
            Session.notified += 1

    class Ctx:
        session = Session()

    out = asyncio.run(toolsets.enable_toolset("physics", Ctx()))
    assert "set_point_physics" in out["added_tools"] and out["client_notified"]
    assert "set_point_physics" in _names()
    listed = {s["name"]: s["enabled"] for s in toolsets.list_toolsets()["toolsets"]}
    assert listed["physics"] and listed["core"] and not listed["takes"]
    assert "error" in asyncio.run(toolsets.enable_toolset("nope", Ctx()))
