"""Compatibility path for the state function_map helpers."""
import sys

from forge import state

if __name__ == "__main__":
    from pathlib import Path

    commit, groups, folder, output = sys.argv[1:]
    try:
        state.combine(commit, int(groups), Path(folder), Path(output))
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(str(error))
else:
    sys.modules[__name__] = state
