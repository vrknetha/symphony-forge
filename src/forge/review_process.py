"""Compatibility imports and the entry point for reviews that need a workflow."""
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forge.adapters.review_process import (
    CLAUDE_FILE_TOOLS, LAUNCHER as LAUNCHER, _relative_path as _relative_path,
    dispatch, owned as owned, snapshot as snapshot, windows_job as windows_job,
)
from forge.adapters import review_process


def access(engine: str) -> str:
    """The pinned Autoreview profiles, including the launcher's checkout restrictions."""
    if engine == "codex":
        return ("Autoreview's read-only sandbox allows checkout reads and limited host file reads. "
                "It blocks file writes, shell network access and connected tools. Built-in web search is enabled.")
    if engine == "claude":
        return (f"Autoreview's restricted file tools ({CLAUDE_FILE_TOOLS}) read only the checkout. "
                "Built-in web search is enabled. Shell commands, file writes and connected tools are disabled.")
    from forge import agent_tools

    return agent_tools.access(engine, build=False)


def main() -> None:
    review_process.main(_engine())


def _engine():
    if os.environ.get("FORGE_REVIEW_ENGINE") == "antigravity":
        from forge import antigravity
        return antigravity
    return None


if __name__ == "__main__":
    dispatch(_engine())
