"""Reconcile remote branch work before close chooses its review head."""
import json
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from forge.workflows import repo_runtime as repo
from forge.workflows import merge_checks
from forge.workflows.merge_checks import (
    blocked_in_ci as blocked_in_ci,
    push_replay as push_replay,
    reconcile as reconcile,
    replay_backup_ref as replay_backup_ref,
    replay_file as replay_file,
    write as write,
)

from forge.workflows.refusals import CLOSE_REMOTE as REFUSALS


@contextmanager
def using_worktree(top: Path, item: str):
    """Keep cleanup out from checkout lookup through the last use."""
    from forge.workflows import codex_records as codex
    from forge.workflows import pins

    repo.state_path(item)  # Validate before using the name in a lock path.
    key = repo.forge_dir(top) / ("worktree-" + item.replace("/", "-").casefold())
    with codex._one_at_a_time(key):
        lease = tempfile.NamedTemporaryFile(mode="ab", dir=key.parent,
                                            prefix=f"{key.name}.{os.getpid()}.", suffix=".use", delete=False)
        if not codex._try_lock(lease):
            lease.close()
            Path(lease.name).unlink()
            raise OSError(f"Could not protect worktree for {item}")

    def release() -> None:
        if lease.closed:
            return
        with codex._one_at_a_time(key):
            codex._unlock(lease)
            lease.close()
            Path(lease.name).unlink()

    pins._worktree_releases.add(release)
    try:
        yield
    finally:
        pins._worktree_releases.remove(release)
        release()


from forge.workflows.task_records import worktree_cleanup as worktree_cleanup


from forge.workflows import pr_lookup

gh = pr_lookup.gh


def save_replay(top: Path, branch: str, original: str, lease: str) -> None:
    """Keep the rollback head and lease until the reviewed replay is published."""
    path = replay_file(top, branch)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"original": original, "lease": lease}), encoding="utf-8")
    temporary.replace(path)


def replay_lease(top: Path, item: str, branch: str, original: str,
                 remote_refusal: tuple[str, str]) -> str:
    remote = repo.git("ls-remote", "--heads", "origin", f"refs/heads/{branch}", cwd=top)
    lease = remote.split()[0] if remote else ""
    if lease and repo.run("git", "merge-base", "--is-ancestor", lease, original, cwd=top).returncode:
        repo.refuse(remote_refusal, branch=branch, item=item)
    return lease


def fix_change_sources(top: Path, state: dict, default: str, is_record) -> dict[str, str]:
    """The last own commit for each product path, before any later merge resolution."""
    refs = [default]
    if base := state.get("base"):
        if repo.run("git", "merge-base", "--is-ancestor", base, "HEAD", cwd=top).returncode == 0:
            refs.append(base)
    own = repo.git("rev-list", "--first-parent", "--no-merges", "HEAD", "--not", *refs,
                   cwd=top).splitlines()
    sources: dict[str, str] = {}
    for commit in own:
        paths = repo.git("diff-tree", "--no-commit-id", "--name-only", "--no-renames",
                         "-r", "-z", commit, cwd=top)
        for path in paths.split("\0"):
            if path and not is_record(path):
                sources.setdefault(path, commit)
    return sources


def replay_baseline(top: Path, item: str, base: str, target: str, original: str) -> str:
    """A commit with the default branch's tree that counts as already holding what is not the
    part's own work: its start, the default branch, and every commit that a merge on the part's
    line took from its parent's unmerged branch. Such a commit descends from the start and
    lacks the part's own state file, which its first commit adds. Replay and merge skip all of them."""
    def has(old: str, new: str) -> bool:
        return repo.run("git", "merge-base", "--is-ancestor", old, new, cwd=top).returncode == 0

    merged = repo.git("log", "--first-parent", "--merges", "--format=%P", f"{base}..{original}", cwd=top)
    taken = [commit for line in merged.splitlines() for commit in line.split()[1:]
             if has(base, commit) and not has(commit, target)
             and repo.run("git", "cat-file", "-e", f"{commit}:{repo.state_path(item)}", cwd=top).returncode]
    parents = dict.fromkeys((base, target, *taken))
    return repo.git("-c", "user.name=Forge", "-c", "user.email=forge@localhost",
                    "commit-tree", f"{target}^{{tree}}", *(arg for parent in parents for arg in ("-p", parent)),
                    "-m", "Follow-up replay baseline", cwd=top)


def squash_replay(top: Path, baseline: str, original: str, target: str, tree: str) -> str:
    """Keep record snapshots before one product commit, with all worker messages.

    Review history reads first-parent snapshots. Fixes also need their start record
    before the product work, so a teammate can still recognise a completed build.
    """
    commits = repo.git("rev-list", "--reverse", "--first-parent", f"{baseline}..{original}",
                       cwd=top).splitlines()
    messages, parent = [], target
    with tempfile.TemporaryDirectory() as folder:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(folder) / "index")}
        repo.git("read-tree", target, cwd=top, env=env)
        for sha in commits:
            message = repo.git("show", "-s", "--format=%B", sha, cwd=top)
            messages.append(message)
            paths = repo.git("diff", "--name-only", "-z", f"{sha}^", sha, "--",
                             ".factory", "plans", cwd=top).rstrip("\0").split("\0")
            if not paths[0]:
                continue
            for path in paths:
                entry = repo.git("ls-tree", sha, "--", path, cwd=top)
                if entry:
                    updated = repo.run("git", "update-index", "--index-info", input=entry + "\n",
                                       cwd=top, env=env)
                    updated.check_returncode()
                else:
                    repo.git("update-index", "--force-remove", "--", path, cwd=top, env=env)
            snapshot = repo.git("write-tree", cwd=top, env=env)
            saved = repo.run("git", "commit-tree", snapshot, "-p", parent,
                             input=message, cwd=top)
            saved.check_returncode()
            parent = saved.stdout.strip()
    saved = repo.run("git", "commit-tree", tree, "-p", parent, cwd=top,
                     input="Replay the part's final changes\n\n" + "\n\n".join(reversed(messages)))
    saved.check_returncode()
    return saved.stdout.strip()


def _pull_request(top: Path, branch: str) -> dict | None:
    """The branch's open pull request, else its merged one, else None."""
    from forge.workflows import pr_lookup

    return pr_lookup._pull_request(top, branch, gh_fn=gh)


def branch_pr(top: Path, state: dict) -> dict | None:
    """The item's open pull request, found on GitHub by its branch; None without one, without
    GitHub or when the branch was never pushed."""
    from forge.workflows import pr_lookup

    return pr_lookup.branch_pr(top, state, gh_fn=gh)


def push_ready(top: Path, branch: str, *, reviewed: bool = False, wait: bool = True,
               for_screens: bool = False) -> bool:
    """Merge rejected remote history; retry other push failures after 1, 2 and 4 seconds."""
    from forge.workflows import checks

    return checks.push_ready(top, branch, reviewed=reviewed, wait=wait, for_screens=for_screens)
