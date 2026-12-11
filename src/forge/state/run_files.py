"""Paths and file operations for shared run records and turn logs."""

import json
import os
import time
from pathlib import Path
from typing import Any

from forge.state import refuse

RECORD_REFUSAL = ("Forge couldn't update {record} because another program kept it open.",
                  "close whatever reads {record}, then run the command again")


def append_turn(path: Path, line: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(line) + "\n")


def item_file(forge_dir: Path, item: str, suffix: str, kind: str, *, create: bool = True) -> Path:
    """The item's record (.json), lock (.lock) or turn log (.log), in git's folder that every
    worktree shares: threads/task/<STORY>/<TASK>, threads/fix/<name>, threads/read/<item>,
    threads/story/<STORY>."""
    # A cold read's item is its story key or spec slug, so reads get their own folder: a spec and
    # a fix of one name never share a conversation.
    folder = {"Grill": "read", "Ask": "ask", "Plan": "story"}.get(kind) or ("task" if "/" in item else "fix")
    path = forge_dir / "threads" / folder / f"{item}{suffix}"
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def read_record(path: Path) -> dict[str, Any]:
    """A record or lock, or {} when it is missing or unreadable."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_record(path: Path, **fields: Any) -> None:
    """Add fields to the item's record through a temporary file and a rename, so it stays whole."""
    tmp = path.with_suffix(".lock.tmp" if path.suffix == ".lock" else ".tmp")
    tmp.write_text(json.dumps({**read_record(path), **fields}, indent=2) + "\n", encoding="utf-8")
    for wait in (0.05,) * 40 + (0,):  # Windows refuses the rename while a reader has the file open
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if not wait:  # nothing unwritten counts as recorded: refuse, and let the caller clean up
                tmp.unlink(missing_ok=True)
                refuse(RECORD_REFUSAL, record=path)
            time.sleep(wait)
