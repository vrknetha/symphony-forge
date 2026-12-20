"""Test ordered pull request heads together without changing a working tree."""
import json
import os
import re
import time
import uuid
from pathlib import Path

from forge import prcheck
from forge.workflows import repo_runtime as repo
from forge.workflows import checks


def require_current(top: Path, item: str, head: str, default: str) -> None:
    """Check the target and all pending heads again after individual check waits."""
    from forge.workflows import runner_log, stop_records

    if not (pin := os.environ.get(runner_log.PIN)):
        return
    target, members = json.loads(pin)
    if any(stop_records.stopped(top, name) for name in members):
        raise runner_log.Changed
    branch, original = members[item]
    expected = {f"refs/heads/{name}": sha for name, sha in members.values()}
    expected[f"refs/heads/{default}"] = target
    expected[f"refs/heads/{branch}"] = head
    refs = repo.git("ls-remote", "--refs", "origin", *expected, cwd=top)
    if {ref: sha for sha, ref in (line.split() for line in refs.splitlines())} != expected:
        raise runner_log.Changed
    if head == original:
        return
    # An individual catch-up can update its review record, but cannot add code.
    combined = combine(top, target, [original])
    if not combined or repo.run("git", "diff", "--quiet", combined, head, "--", ".",
                               f":(exclude){repo.state_path(item)}", cwd=top).returncode:
        raise runner_log.Changed


def combine(top: Path, target: str, heads: list[str]) -> str:
    """Return the combined commit, or an empty string on a conflict."""
    for head in heads:
        merged = repo.run("git", "merge-tree", "--write-tree", "--no-messages",
                          target, head, cwd=top)
        if merged.returncode:
            return ""
        target = repo.git("commit-tree", merged.stdout.strip(), "-p", target, "-p", head,
                          "-m", "Check ready changes together", cwd=top)
    return target


def _expected_jobs(top: Path, commit: str) -> set[str]:
    # Read the generated split at the commit under test. The runner's own checkout
    # can have a different test command, split or version of pytest-split.
    workflow = repo.read_blob(top, f"{commit}:{prcheck.WORKFLOW_PATH}") or ""
    job = prcheck.workflow_entries(workflow).get("tests", {})
    if not any(step.get("run") == "forge test --full" for step in job.get("steps", [])):
        return set()
    groups = job["env"]["FORGE_GROUPS"]
    if "strategy" not in job:
        return {"tests"} if groups == "1" else set()
    full = re.search(r"&& '([1-9]\d*)'", groups)
    if not full:
        return set()
    count = int(full[1])
    return {"tests", *(f"test group {group} of {count}" for group in range(1, count + 1))}


def _passed(top: Path, branch: str, commit: str, expected: set[str]) -> bool:
    deadline = time.monotonic() + float(os.environ.get("FORGE_CHECKS_WAIT", "3600"))
    while True:
        listed = repo.run("gh", "run", "list", "--workflow", "forge.yml", "--branch", branch,
                          "--commit", commit, "--event", "push", "--json",
                          "databaseId,headBranch,headSha,status,conclusion", cwd=top, timeout=60)
        if listed.returncode:
            return False
        runs = json.loads(listed.stdout)
        if runs:
            run, = runs
            if run["headBranch"] != branch or run["headSha"] != commit:
                return False
            if run["status"] == "completed":
                if run["conclusion"] != "success":
                    return False
                view = repo.run("gh", "run", "view", str(run["databaseId"]), "--json", "jobs",
                                cwd=top, timeout=60)
                if view.returncode:
                    return False
                jobs = json.loads(view.stdout)["jobs"]
                return expected <= {job["name"] for job in jobs
                                    if job["status"] == "completed" and job["conclusion"] == "success"}
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(checks.POLL, left))


def check(top: Path, target: str, heads: list[str]) -> str:
    """Return the tested commit only after every group passed on this push."""
    commit = combine(top, target, heads)
    if not commit:
        return ""
    branch = f"forge-batch/{uuid.uuid4().hex}"
    ref = f"refs/heads/{branch}"
    try:
        expected = _expected_jobs(top, commit)
        if not expected or repo.run("git", "push", f"--force-with-lease={ref}:",
                                    "origin", f"{commit}:{ref}", cwd=top).returncode:
            return ""
        try:
            passed = _passed(top, branch, commit, expected)
        finally:
            cleanup = repo.run("git", "push", f"--force-with-lease={ref}:{commit}",
                               "origin", f":{ref}", cwd=top)
        return commit if passed and not cleanup.returncode else ""
    except (ValueError, KeyError, TypeError, AttributeError):
        # Missing or unreadable workflow or GitHub evidence cannot authorize a merge.
        return ""
