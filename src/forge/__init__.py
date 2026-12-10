"""Forge: one small tool that takes a story from approval to a merged pull request."""

import os as _os

# The release tag is "v" + this.
__version__ = "1.2.59"

if _os.environ.get("_FORGE_MAP_TRACE") and (
        "forge.function_map" not in _os.environ.get("PYTEST_PLUGINS", "").split(",")):
    from forge import function_map as _function_map

    _function_map.start()
