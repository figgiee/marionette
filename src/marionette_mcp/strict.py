"""A FastMCP server that refuses arguments a tool does not declare.

FastMCP validates the arguments a tool declares and drops the rest without a word, so
``physics_pass(frame_strat=0)`` would run with the default instead of failing. Here every
tool's input schema says ``additionalProperties: false`` and a call that names an
undeclared argument is refused before the tool runs, with the declared names and the
closest match.

The schemas a client receives also lose pydantic's generated ``title`` fields ("Frame
Start" for ``frame_start``): they repeat the property name and cost about 11 KB across
the tool list.
"""

from __future__ import annotations

import difflib
from collections.abc import Sequence
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ContentBlock
from mcp.types import Tool as MCPTool


def unknown_arguments(declared: Sequence[str], arguments: dict[str, Any]) -> str | None:
    """The refusal for ``arguments`` a tool does not declare, or None when all are known."""
    unknown = sorted(k for k in arguments if k not in declared)
    if not unknown:
        return None
    parts = []
    for name in unknown:
        close = difflib.get_close_matches(name, declared, n=1, cutoff=0.6)
        parts.append(f"{name!r} (did you mean {close[0]!r}?)" if close else repr(name))
    takes = ", ".join(declared) if declared else "no arguments"
    return (
        f"unknown argument{'s' if len(unknown) > 1 else ''} {', '.join(parts)}. It takes: {takes}."
    )


def without_titles(schema: Any) -> Any:
    """``schema`` without generated titles. A property that is itself named ``title`` stays:
    its value is a schema (a dict), a generated title is a string."""
    if isinstance(schema, dict):
        return {
            k: without_titles(v)
            for k, v in schema.items()
            if not (k == "title" and isinstance(v, str))
        }
    if isinstance(schema, list):
        return [without_titles(v) for v in schema]
    return schema


class StrictFastMCP(FastMCP):
    async def list_tools(self) -> list[MCPTool]:
        tools = await super().list_tools()
        for tool in tools:
            tool.inputSchema = {**without_titles(tool.inputSchema), "additionalProperties": False}
            if tool.outputSchema is not None:
                tool.outputSchema = without_titles(tool.outputSchema)
        return tools

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> Sequence[ContentBlock] | dict[str, Any]:
        tool = self._tool_manager.get_tool(name)
        if tool is not None:
            refusal = unknown_arguments(
                list(tool.parameters.get("properties", {})), arguments or {}
            )
            if refusal:
                raise ToolError(f"{name}: {refusal}")
        return await super().call_tool(name, arguments)
