"""A call that names an argument the tool does not declare is refused, not run with defaults."""

from __future__ import annotations

import asyncio

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from marionette_mcp import server
from marionette_mcp.server import mcp
from marionette_mcp.strict import unknown_arguments, without_titles


def _tools() -> dict:
    return {t.name: t for t in asyncio.run(mcp.list_tools())}


def test_every_tool_schema_closes_its_arguments():
    for name, tool in _tools().items():
        assert tool.inputSchema.get("additionalProperties") is False, name


def test_a_misspelt_argument_is_refused_before_the_tool_runs(monkeypatch):
    sent = []
    monkeypatch.setattr(server, "_call", lambda command, **p: sent.append(command) or {})
    with pytest.raises(ToolError) as err:
        asyncio.run(mcp.call_tool("set_current_frame", {"frame": 3, "frme": 4}))
    assert "unknown argument 'frme' (did you mean 'frame'?)" in str(err.value)
    assert "It takes: frame." in str(err.value)
    assert sent == []

    asyncio.run(mcp.call_tool("set_current_frame", {"frame": 3}))
    assert sent == ["frame_set"]


def test_a_tool_without_arguments_says_so():
    with pytest.raises(ToolError, match="list_toolsets: unknown argument 'verbose'. It takes: no"):
        asyncio.run(mcp.call_tool("list_toolsets", {"verbose": True}))


def test_several_unknown_arguments_are_all_named():
    message = unknown_arguments(
        ["objects", "frame_start", "frame_end"], {"objects": [], "x": 1, "frame_strat": 0}
    )
    assert message.startswith("unknown arguments 'frame_strat' (did you mean 'frame_start'?), 'x'.")
    assert unknown_arguments(["a"], {"a": 1}) is None and unknown_arguments([], {}) is None


def test_an_unknown_tool_still_reads_as_one():
    with pytest.raises(ToolError, match="Unknown tool: nope"):
        asyncio.run(mcp.call_tool("nope", {"x": 1}))


def test_generated_titles_are_dropped_but_a_title_argument_stays():
    tools = _tools()
    # answer_dialog takes an argument that is itself called "title".
    props = tools["answer_dialog"].inputSchema["properties"]
    assert set(props) == {"title", "button"} and props["title"]["type"] == "string"
    assert "title" not in tools["set_current_frame"].inputSchema
    assert "title" not in tools["set_current_frame"].inputSchema["properties"]["frame"]
    assert "title" not in tools["take_audit"].outputSchema
    assert without_titles(
        {"title": "X", "properties": {"title": {"title": "Title", "type": "string"}}}
    ) == {"properties": {"title": {"type": "string"}}}
