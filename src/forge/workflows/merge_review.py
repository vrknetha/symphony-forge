"""Keep a clean review and isolate changes to Git's merge of its reviewed head."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from forge import docskip, repo
from forge.workflows import event_log, plan_records, proof, review_history


def blocking_level(top: Path, item: str, state: dict[str, Any], base: str,
                   commit: str = "HEAD", docs_base: str | None = None) -> str:
    """Docs/assets and unsigned client prototype fixes get a light review."""
    if ("/" in item or state.get("kind") != "fix" or
            state.get("allow_large") != "Prototype before sign-off"):
        return "P0" if docskip.only_docs(top, docs_base or base, event_log.DOC_EXCLUDES, head=commit) else "P1"
    # A prototype fix is light only before sign-off, on the base, the head or the default branch.
    return "P0" if repo.is_prototype(top, refs=(base, commit, plan_records.landed_ref(top))) else "P1"


def before_coding(top: Path, base: str, head: str = "HEAD") -> str:
    """Read the newest planning lines, ahead of any inherited parent approach."""
    for _, message, files in repo.commit_log(top, base, head):
        if files and all(path.startswith(event_log.BOOKKEEPING) for path in files):
            continue
        found = re.search(r"^Before coding:\nNeed: [^\n]+\nSimplest option: [^\n]+\n"
                          r"Existing code reused: [^\n]+", message, re.M)
        if found:
            return found[0]
    return ""


def repairs(top: Path, reviewed: str) -> bool:
    """Read worker merge repairs before replay can remove their history."""
    files = repo.git("log", "--ancestry-path", "--merges", "--remerge-diff", "--format=",
                     "--name-only", "-z", f"{reviewed}..HEAD", cwd=top).split("\0")
    return any(path and not path.startswith(event_log.BOOKKEEPING) for path in files)


def base(top: Path, item: str, state: dict[str, Any], target: str,
         previous: dict[str, Any]) -> str:
    """Return a synthetic base only when the earlier review still covers its inputs."""
    reviewed = previous.get("commit")
    if (not reviewed or "skipped" in previous or review_history.blocking(previous)
            or state.get("stacked_on") or target.startswith("forge-stack/")):
        return ""
    if (previous.get("blocking_level") == "P0"
            and blocking_level(top, item, state, target) != "P0"):
        return ""
    if repo.run("git", "merge-base", "--is-ancestor", reviewed, "HEAD", cwd=top).returncode:
        return ""
    incoming = repo.git("merge-base", target, "HEAD", cwd=top)
    if repo.run("git", "merge-base", "--is-ancestor", incoming, reviewed, cwd=top).returncode == 0:
        return ""
    if "/" in item:
        key = item.split("/", 1)[0]
        if repo.run("git", "show", f"{reviewed}:plans/{key}.md", cwd=top).stdout != proof.task(top, item)[0]:
            return ""
        def entry(commit: str) -> Any:
            shown = repo.run("git", "show", f"{commit}:plans/roadmap.json", cwd=top)
            items = json.loads(shown.stdout).get("items", []) if shown.returncode == 0 else []
            return next((value for value in items if value.get("key") == key), {})
        if entry(reviewed) != entry("HEAD"):
            return ""
    else:
        shown = repo.run("git", "show", f"{reviewed}:{repo.state_path(item)}", cwd=top)
        if shown.returncode:
            return ""
        saved = json.loads(shown.stdout)
        if any(saved.get(key, "") != state.get(key, "") for key in ("why", "done_when")):
            return ""
    # Exclude incoming main on both reads so its worker evidence cannot replace this item's.
    if (before_coding(top, incoming, reviewed) != before_coding(top, incoming)
            or any(proof.commit_paragraph(top, incoming, label, reviewed) !=
                   proof.commit_paragraph(top, incoming, label)
                   for label in ("Functional check:", "Proof list:"))):
        return ""
    merged = repo.run("git", "merge-tree", "--write-tree", "--no-messages", reviewed, incoming, cwd=top)
    if merged.returncode not in (0, 1):
        merged.check_returncode()
    # A separate index leaves the worker's staged changes untouched.
    with tempfile.TemporaryDirectory(prefix="forge-merge-review-") as folder:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(folder) / "index")}
        repo.run("git", "read-tree", merged.stdout.splitlines()[0], cwd=top, env=env).check_returncode()
        named = [f":(exclude,literal){path}" for path in sorted(plan_records.owner_records(state))]
        repo.run("git", "reset", "-q", "HEAD", "--", ".factory", "plans", *named,
                 cwd=top, env=env).check_returncode()
        tree = repo.run("git", "write-tree", cwd=top, env=env)
        tree.check_returncode()
    return repo.git("commit-tree", tree.stdout.strip(), "-p", reviewed,
                    "-m", "Earlier review merged with the default branch", cwd=top)


def covers(top: Path, item: str, state: dict[str, Any], target: str,
           previous: dict[str, Any]) -> bool:
    merged = base(top, item, state, target, previous)
    if not merged:
        return False
    files = repo.git("diff", "--name-only", "-z", merged, "HEAD", cwd=top).split("\0")
    named = plan_records.owner_records(state)
    return not any(path and (not path.startswith(event_log.BOOKKEEPING) or path in named) for path in files)
