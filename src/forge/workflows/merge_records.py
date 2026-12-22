"""Resolve a lone part drop record conflict during a story update."""

import re
from datetime import datetime
from pathlib import Path
from subprocess import CompletedProcess

from forge import time_records
from forge.workflows import repo_runtime as repo
from forge.workflows import plan_records


def _drop_time(folder: Path, path: str, stage: int) -> datetime | None:
    state = plan_records.json_of(repo.read_blob(folder, f":{stage}:{path}"))
    drop = state.get("drop")
    if state.get("status") == "dropped" and isinstance(drop, dict):
        return time_records.when(drop.get("at"))
    return None


def update_story(folder: Path, main: str) -> CompletedProcess[str]:
    merged = repo.run("git", "merge", "-q", "--no-edit", main, cwd=folder)
    if not merged.returncode:
        return merged
    path = repo.git("diff", "--name-only", "--diff-filter=U", "-z", cwd=folder).removesuffix("\0")
    if not re.fullmatch(r"\.factory/stories/[A-Z][A-Z0-9-]*/tasks/[A-Z0-9][A-Z0-9-]*\.json", path):
        return merged
    ours, theirs = (_drop_time(folder, path, stage) for stage in (2, 3))
    if ours is None or theirs is None or ours == theirs:
        return merged
    side = "--ours" if ours > theirs else "--theirs"
    repo.git("checkout", side, "--", path, cwd=folder)
    repo.git("add", "--", path, cwd=folder)
    return repo.run("git", "commit", "-q", "--no-edit", cwd=folder)
