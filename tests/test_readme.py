"""The README is also the PyPI page and the MCP registry's proof of ownership."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import marionette_mcp

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_readme_links_are_absolute():
    # PyPI renders the README outside the repository, where a relative link leads nowhere.
    relative = re.findall(r"\]\((?!https?://|#)[^)]+\)", README)
    assert not relative, f"relative links break on PyPI: {relative}"


def test_registry_file_matches_the_package():
    server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    (package,) = server["packages"]
    assert package["registryType"] == "pypi" and package["identifier"] == project["name"]
    assert server["version"] == package["version"] == marionette_mcp.__version__
    assert len(server["description"]) <= 100
    # The registry checks ownership by finding this marker in the README on PyPI; it must
    # be followed by whitespace or the end of a comment.
    assert re.search(rf"mcp-name: {re.escape(server['name'])}(\s|-->)", README)
