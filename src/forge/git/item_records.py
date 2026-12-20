"""Read and write item records in Git checkouts."""
import json
import os
import re
from pathlib import Path
from typing import Any

from forge.git.transport import (
    _SNAPSHOT_MISS, _common_path, current_branch, default_branch, forge_dir, git, history_snapshot,
    read_blob, root, run, snapshot_blob,
)
from forge.state import item_records
from forge.state.item_records import ITEM, rows, sections
from forge.state.settings import REFUSALS, refuse


def branch_item(branch: str, top: Path) -> tuple[str, dict[str, Any]] | None:
    """The story, task or fix whose state in this checkout marks the branch as Forge's."""
    kind, _, name = branch.partition("/")
    if kind == "task":  # task/<KEY>-<TASK>: both may hold hyphens, so try every split
        items = [f"{name[:i]}/{name[i + 1:]}" for i, char in enumerate(name) if char == "-"]
    else:  # Older fix records can use forge/<name>.
        items = [name] if kind in ("story", "fix", "forge") else []
    for item in items:
        if (ITEM.fullmatch(item) and (state := read_state(item, top)) is not None
                and (kind != "task" or state.get("branch") == branch)):
            return item, state
    return None


def merged(main: str, item: str, top: Path | None = None) -> bool:
    """A story waits for every part. A part or fix waits for its state on the default branch."""
    here = top or root()
    if (snapshot := history_snapshot(here)) is not None and snapshot.get("landed") == main:
        if "/" not in item and item.isupper():
            parts = rows(sections(snapshot.get("docs", {}).get(f"{main}:plans/{item}.md", "")))
            return bool(parts) and all(merged(main, f"{item}/{part}", here) for part in parts)
        rel = item_records.state_path(item)
        return rel in snapshot.get("states", ()) or rel in snapshot.get("omitted_fixes", ())
    if "/" not in item and item.isupper():
        parts = rows(sections(show(main, f"plans/{item}.md", here) or ""))
        return bool(parts) and all(merged(main, f"{item}/{part}", here) for part in parts)
    return read_blob(here, f"{main}:{item_records.state_path(item)}") is not None


def show(ref: str, rel: str, top: Path | None = None) -> str | None:
    """A file's text at a commit, or None when it isn't there."""
    if top is not None and (found := snapshot_blob(top, f"{ref}:{rel}")) is not _SNAPSHOT_MISS:
        return found
    done = run("git", "show", f"{ref}:{rel}", cwd=top)
    return done.stdout if done.returncode == 0 else None


def _item_file(checkout: Path, item: str, suffix: str, kind: str, *, create: bool = True) -> Path:
    from forge.state.run_files import item_file

    folder = forge_dir(checkout) if create else _common_path(checkout) / "forge"
    return item_file(folder, item, suffix, kind, create=create)


def ready_path(item: str, top: Path) -> Path:
    """An item's uncommitted ready receipt in the shared git directory."""
    item_records.state_path(item)  # Validate before using the item in a path.
    return forge_dir(top) / "ready" / f"{item}.json"


def roadmap(top: Path | None = None) -> list[dict[str, Any]]:
    return item_records.roadmap(top or root())


# --- .factory state: one file per story, task or fix -----------------------------------

def read_state(item: str, top: Path | None = None) -> dict[str, Any] | None:
    rel = item_records.state_path(item)
    return item_records.read_state(top or root(), rel)


def write_state(item: str, data: dict[str, Any], top: Path | None = None) -> str:
    """Write an item's state in a checkout on a work branch. Returns the repo-relative path."""
    top = top or root()
    _work_branch(top)
    previous = read_state(item, top) or {}
    if not previous:
        data.setdefault("accounting_since", item_records.now())
    elif previous.get("accounting_since"):
        data.setdefault("accounting_since", previous["accounting_since"])
    item_records.date_transitions(data, previous)
    rel = item_records.state_path(item)
    path = top / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    # Bytes, so Windows writes the same LF file as everyone else.
    tmp.write_bytes((json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    os.replace(tmp, path)
    return rel


def commit_state(message: str, *paths: str, top: Path | None = None) -> bool:
    """Commit these repo-relative paths (state and the docs that go with it) on the work branch.

    The git hooks run as usual. Returns False when nothing changed.
    """
    top = top or root()
    _work_branch(top)
    git("add", "--", *paths, cwd=top)
    if run("git", "diff", "--cached", "--quiet", "--", *paths, cwd=top).returncode == 0:
        return False
    git("commit", "-q", "-m", message, "--", *paths, cwd=top)
    return True


def _work_branch(top: Path) -> str:
    """The checkout's branch. Refuses the default branch (once it has a commit) and a detached HEAD."""
    branch = current_branch(top)
    born = run("git", "rev-parse", "--verify", "-q", "HEAD", cwd=top).returncode == 0
    if not branch or (born and branch == default_branch(top)):
        refuse(REFUSALS["default_branch"], branch=branch or "a detached HEAD")
    return branch


def fix_base(top: Path, state: dict[str, Any], base: str, *tips: str) -> str:
    """Exclude the unmerged parent and incoming default changes from a stacked fix's size."""
    # With several tips, git takes the merge base with a merge of all of them.
    fork = git("merge-base", base, *tips, cwd=top)
    start, parent = str(state.get("base", "")), str(state.get("stacked_on", ""))
    if not (ITEM.fullmatch(parent) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", start)
            and run("git", "merge-base", "--is-ancestor", start, tips[0], cwd=top).returncode == 0
            and not merged(fork, parent, top)):
        return fork
    if run("git", "merge-base", "--is-ancestor", fork, start, cwd=top).returncode == 0:
        return start
    # Default-only merges need both inherited trees; conflict resolutions count as own changes.
    # shortcut: this merge order needs Git 2.38+, add a fallback if older Git clients need it.
    tree_merge = run("git", "merge-tree", "--write-tree", start, fork, cwd=top)
    if tree_merge.returncode not in (0, 1):
        tree_merge.check_returncode()
    tree = tree_merge.stdout.splitlines()[0]
    # Reuse the inherited tree once close has connected it to the child's history.
    for entry in git("log", "--format=%H %T", tips[0], "--not", start, fork, cwd=top).splitlines():
        commit, inherited = entry.split()
        if inherited == tree:
            return commit
    return git("-c", "user.name=Forge", "-c", "user.email=forge@localhost",
               "commit-tree", tree, "-p", start, "-p", fork, "-m", "Fix size baseline", cwd=top)
