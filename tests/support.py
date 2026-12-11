"""Helpers shared by the test modules."""

import importlib
from types import ModuleType


def require(module_name: str) -> ModuleType:
    """Import a module the build must provide, failing with an assertion when it is absent."""
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        missing = error.name or ""
        if missing != module_name and not module_name.startswith(missing + "."):
            raise
        raise AssertionError("Implement " + module_name) from None
