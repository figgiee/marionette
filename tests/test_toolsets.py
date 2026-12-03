"""Toolsets: every tool belongs to exactly one set, and the list is fixed for a session."""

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
    toolsets._served.clear()
    toolsets._served.update(toolsets.TOOLSETS)


def test_every_tool_is_in_exactly_one_set():
    claimed = Counter(t for ts in toolsets.TOOLSETS.values() for t in ts.tools)
    assert [t for t, n in claimed.items() if n > 1] == []
    assert _names() == set(claimed)


def test_no_tool_changes_the_list_mid_session():
    # Switching sets on per session conflicts with clients that cache tools/list and with
    # MCP 2026-07-28, which expects the same list on every connection.
    assert "enable_toolset" not in _names()


def test_core_is_small():
    assert len(toolsets.TOOLSETS["core"].tools) <= 35


def test_env_parsing():
    assert toolsets.DEFAULT == "all"
    assert toolsets.requested_toolsets("all") == (set(toolsets.TOOLSETS), [])
    names, unknown = toolsets.requested_toolsets("physics, nope")
    assert names == {"core", "physics"} and unknown == ["nope"]
    assert toolsets.requested_toolsets("core")[0] == {"core"}


def test_list_toolsets_serves_everything_by_default():
    listed = toolsets.list_toolsets()
    assert all(s["served"] for s in listed["toolsets"])
    assert "note" not in listed


def test_narrowing_drops_tools_and_says_how_to_get_them(restore_tools):
    dropped = toolsets.apply_toolsets({"core", "physics"})
    assert "retime_take" in dropped and "set_point_physics" not in dropped
    assert _names() == set(toolsets.TOOLSETS["core"].tools) | set(
        toolsets.TOOLSETS["physics"].tools
    )
    listed = toolsets.list_toolsets()
    served = {s["name"]: s["served"] for s in listed["toolsets"]}
    assert served["core"] and served["physics"] and not served["takes"]
    assert "takes" in listed["note"] and toolsets.ENV in listed["note"]
