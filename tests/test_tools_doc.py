"""docs/tools.md and the README's tool count come from the registered tools."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from marionette_mcp import tools_doc
from marionette_mcp.server import mcp

ROOT = Path(__file__).resolve().parents[1]


def test_tools_doc_is_current():
    assert tools_doc.DOC.read_text(encoding="utf-8") == tools_doc.render(), (
        "docs/tools.md is out of date: run `python -m marionette_mcp.tools_doc`"
    )
    assert tools_doc.main(["--check"]) == 0


def test_tools_doc_lists_every_tool_once():
    names = [t.name for t in asyncio.run(mcp.list_tools())]
    text = tools_doc.render()
    for name in names:
        assert text.count(f"| `{name}` |") == 1, name


def test_readme_states_the_real_tool_count():
    count = len(asyncio.run(mcp.list_tools()))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    claimed = re.findall(r"\*\*(\d+) (?:typed )?tools\b", readme)
    assert claimed and set(claimed) == {str(count)}, (
        f"README says {claimed} tools; the server registers {count}"
    )
