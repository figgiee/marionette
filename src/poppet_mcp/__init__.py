"""The project's old import name: ``poppet_mcp`` is now :mod:`marionette_mcp`.

Kept so existing MCP client configs (``python -m poppet_mcp.server``) and scripts keep
working. ``poppet_mcp.<name>`` is the very module ``marionette_mcp.<name>``, not a copy,
so a server started either way registers its tools once.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import sys

import marionette_mcp

OLD, NEW = "poppet_mcp", "marionette_mcp"


class _Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(OLD + "."):
            return None
        real = importlib.util.find_spec(NEW + fullname[len(OLD) :])
        if real is None:
            return None
        spec = importlib.util.spec_from_loader(
            fullname, self, is_package=bool(real.submodule_search_locations)
        )
        spec.loader_state = real
        return spec

    def create_module(self, spec):
        return importlib.import_module(spec.loader_state.name)

    def exec_module(self, module):  # the real module already ran
        pass

    def get_code(self, fullname):  # ``python -m poppet_mcp.server``
        return importlib.util.find_spec(NEW + fullname[len(OLD) :]).loader.get_code(
            NEW + fullname[len(OLD) :]
        )


if not any(isinstance(f, _Alias) for f in sys.meta_path):
    sys.meta_path.insert(0, _Alias())

__version__ = marionette_mcp.__version__
__path__ = []  # submodules come from the finder above
