"""Acyclic leaf helpers for task plans, started parts, merge lookups, and worktree cleanup."""
from __future__ import annotations

import contextlib
import errno
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.git.item_records import (
    branch_item as branch_item,
    merged as _merged,
    show as show,
)
from forge.workflows.repo_runtime import git, run
from forge.state.item_records import (
    rows as rows,
    sections as sections,
)
from forge.workflows import plan_records, resources, run_records
from forge.workflows.pins import main_ref as main_ref
from forge.workflows.plan_records import (
    COORDINATOR_GUIDES as COORDINATOR_GUIDES,
    _dropped as _dropped,
    _overlap as _overlap,
    approval_hash as approval_hash,
    cell_list as cell_list,
    developer as developer,
    github_login as github_login,
    owner as owner,
    unbuilt_fix as unbuilt_fix,
)


def read_plan(top: Path, key: str, history: dict[str, Any] | None = None) -> tuple[str, Exception | None]:
    """Read or merge one story plan, isolating per-story conflicts and unreadable files."""
    if history is not None and key in history.get("plan_errors", {}):
        return "", history["plan_errors"][key]
    try:
        return plan_records._plan(top, key, history=history), None
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise
        if history is not None:
            history.setdefault("plan_errors", {})[key] = exc
        return "", exc
    except (repo.Refused, UnicodeDecodeError, subprocess.CalledProcessError) as exc:
        if history is not None:
            history.setdefault("plan_errors", {})[key] = exc
        return "", exc


def part_removed(top: Path, item: str, history: dict[str, Any] | None = None) -> bool:
    """A current story plan exists and no longer lists this part."""
    key, part = item.split("/", 1)
    plan = read_plan(top, key, history)[0]
    return bool(plan) and part not in rows(sections(plan))


def started_parts(top: Path, main: str, history: dict[str, Any] | None) -> dict[str, list[str] | None]:
    """Started, unmerged parts and their branch scopes. Removed parts have no scope."""
    if history is not None and "started parts" in history:
        return history["started parts"]
    found: dict[str, list[str] | None] = {}
    refs = ([ref for ref in history["ref_states"] if ref.startswith(("refs/heads/task/", "refs/remotes/origin/task/"))]
            if history is not None else repo.git("for-each-ref", "--format=%(refname)", "refs/heads/task/",
                                                 "refs/remotes/origin/task/", cwd=top).splitlines())
    for ref in refs:
        branch = "task/" + ref.split("/task/", 1)[1]
        paths = (history["ref_states"][ref] if history is not None else
                 repo.git("ls-tree", "-r", "--name-only", ref, "--", ".factory/stories", cwd=top).splitlines())
        for rel in paths:
            match = re.fullmatch(r"\.factory/stories/([^/]+)/tasks/([^/]+)\.json", rel)
            if not match or f"task/{match[1]}-{match[2]}" != branch:
                continue
            key, part = match.groups()
            item = f"{key}/{part}"
            if (rel in history["states"] if history is not None else _merged(main, item, top)):
                continue
            if _dropped(key, top, history):
                continue
            if part_removed(top, item, history):
                found[item] = None
                continue
            text = (history["docs"].get(f"{ref}:plans/{key}.md", "") if history is not None else
                    show(ref, f"plans/{key}.md", top) or "")
            found[item] = cell_list(rows(sections(text)).get(part, {}).get("Scope", ""))
    if history is not None:
        history["started parts"] = found
    return found


def _started(main: str, top: Path | None = None,
             history: dict[str, Any] | None = None) -> dict[str, list[str]]:
    """Every story's active, unmerged parts, each with its Scope."""
    return {item: scope for item, scope in started_parts(top or repo.root(), main, history).items()
            if scope is not None}


def start_base(main: str, key: str, row: dict[str, Any], history: dict[str, Any] | None = None,
               top: Path | None = None) -> str:
    """Branch from the default once it has the story plan or the required work from another story."""
    if (any("/" in dep for dep in cell_list(row.get("After", "")))
            or any(not dep.startswith(f"{key}/") for dep in row.get("after", []))
            or (history["docs"].get(f"{main}:plans/{key}.md") is not None if history is not None
                else show(main, f"plans/{key}.md") is not None)):
        return main
    return plan_records.plan_ref(top or repo.root(), key, history)


def _merge_commit(main: str, item: str, top: Path | None = None) -> str:
    """The default branch commit that brought this item's state, however it was merged."""
    return git("log", "--first-parent", "--diff-filter=A", "-1", "--format=%H", main,
               "--", repo.state_path(item), cwd=top)


def forge_merged(main: str, item: str, top: Path | None = None) -> str:
    """The default branch commit where Forge merged this item, or an empty string."""
    commit = _merge_commit(main, item, top)
    if commit and f"Forge-merged: {item}" in git("show", "-s", "--format=%B", commit, cwd=top).splitlines():
        return commit
    return ""


def _folder(name: str) -> Path:
    """A new worktree folder next to the main checkout, named <repo>-<name>."""
    main = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).parent
    return main.parent / f"{main.name}-{name}"


def worktree_files(path: Path) -> list[str]:
    """Local files that finished-work cleanup must preserve, including ignored data."""
    status = run("git", "status", "--porcelain", "-z", "--no-renames", "--ignored=matching",
                 "--untracked-files=all", cwd=path)
    status.check_returncode()
    generated = {file for file, text in resources.shims(path, repo.config(path)).items()
                 if not file.is_symlink() and file.is_file() and file.read_text(encoding="utf-8") == text}
    return [entry[3:] for entry in status.stdout.split("\0") if entry and not (
        entry[3:] == "uv.lock" and entry[:2] not in ("??", "!!") or
        entry[:2] == "??" and path / entry[3:] in generated or
        entry[:2] == "!!" and entry.endswith("/") and Path(entry[3:]).name in repo.CACHES)]


def _removable(path: Path, ref: str, head: str) -> bool:
    return (not (path / ".gitmodules").exists()
            and repo.git("rev-parse", "--symbolic-full-name", "HEAD", cwd=path) == ref
            and repo.git("show-ref", "--hash", "--verify", "HEAD", cwd=path) == head
            and not worktree_files(path))


def _remove_finished(main: Path, path: Path, ref: str, head: str, report, *,
                     restore_lock: bool):
    if not restore_lock and repo.git("status", "--porcelain", "--", "uv.lock", cwd=path):
        return None
    scratch = Path(tempfile.mkdtemp(prefix=".forge-tidy-", dir=path.parent))
    moved = scratch / "worktree"
    try:
        done = repo.run("git", "worktree", "move", str(path), str(moved), cwd=main)
        if done.returncode:
            return done
        if run_records._checkout_in_use(moved) or not _removable(moved, ref, head):
            return None
        if restore_lock:
            if repo.run("git", "diff", "--cached", "--quiet", "--", "uv.lock", cwd=moved).returncode:
                return None  # Tests do not stage their lockfile changes.
            if repo.run("git", "diff", "--quiet", "--", "uv.lock", cwd=moved).returncode == 1:
                repo.git("checkout", "--", "uv.lock", cwd=moved)
        untracked = {moved / name for name in repo.git(
            "ls-files", "--others", "--exclude-standard", "-z", cwd=moved).split("\0")}
        for shim, expected in resources.shims(moved, repo.config(moved)).items():
            if shim in untracked and not shim.is_symlink() and resources.read(shim) == expected:
                shim.unlink()
        if not _removable(moved, ref, head):
            return None
        return repo.run("git", "-c", "status.showUntrackedFiles=all", "worktree", "remove", str(moved), cwd=main)
    finally:
        if moved.exists():
            restored = repo.run("git", "worktree", "move", str(moved), str(path), cwd=main)
            if restored.returncode and report is not None:
                report(f"Forge kept the worktree at {moved}: {run_records._last(restored)}",
                       f"git worktree move {repo.quote(str(moved))} {repo.quote(str(path))}")
        with contextlib.suppress(OSError):
            scratch.rmdir()  # Never delete files if Git could not move the worktree back.


@contextlib.contextmanager
def worktree_cleanup(top: Path, item: str, *, own_merge: bool = False):
    """Hold the guard from the check for active users through removal."""
    from forge.workflows import codex_records as codex

    key = repo.forge_dir(top) / ("worktree-" + item.replace("/", "-").casefold())
    with codex._one_at_a_time(key):
        for path in key.parent.glob(f"{key.name}.*.use"):
            if own_merge and path.name.startswith(f"{key.name}.{os.getpid()}."):
                continue  # This land command is done with its checkout when merge finishes.
            if not codex._dropped_if_dead(path):
                yield False
                return
        yield True


settings_allowed = run_records.settings_allowed


def _restore_settings(item: str, top: Path, state: dict[str, Any]) -> None:
    if run_records._git_status(top, "--", "forge.toml") and not settings_allowed(item, top, state):
        merging = repo.merge_open(top)
        source, name = ("MERGE_HEAD", "the incoming merge") if merging else ("HEAD", "this branch")
        repo.git("restore", f"--source={source}", "--staged", "--worktree", "--", "forge.toml", cwd=top)
        print(f"Restored uncommitted forge.toml changes from {name}; settings change in their own fix.",
              flush=True)
