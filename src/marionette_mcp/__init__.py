"""marionette-mcp — a typed MCP tool layer for Cascadeur 2026.2+.

The importable package is :mod:`marionette_mcp`. The MCP server entry point is
``marionette_mcp.server:main`` (console script: ``marionette-mcp``).
"""

import os as _os

__version__ = "1.2.0"

# Settings under the project's earlier names (POPPET_*, CASCADEUR_MCP_*) still apply.
for _old in ("POPPET_", "CASCADEUR_MCP_"):
    for _key, _value in list(_os.environ.items()):
        if _key.startswith(_old):
            _os.environ.setdefault("MARIONETTE_" + _key[len(_old) :], _value)
