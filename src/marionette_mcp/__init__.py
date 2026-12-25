"""marionette-mcp — a typed MCP tool layer for Cascadeur 2026.2+.

The importable package is :mod:`marionette_mcp`. The MCP server entry point is
``marionette_mcp.server:main`` (console script: ``marionette-mcp``).
"""

import os as _os

__version__ = "1.2.0"

# numpy's bundled OpenBLAS reserves work memory for every CPU thread when it loads: about
# 740 MB on a 32-thread PC, in each running server. The server's matrices are 3x3, so one
# thread is enough. This has to run before the first numpy import; a value the user has set
# is kept.
_os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

# Settings under the project's earlier names (POPPET_*, CASCADEUR_MCP_*) still apply.
for _old in ("POPPET_", "CASCADEUR_MCP_"):
    for _key, _value in list(_os.environ.items()):
        if _key.startswith(_old):
            _os.environ.setdefault("MARIONETTE_" + _key[len(_old) :], _value)
