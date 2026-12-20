"""GitHub pull request lookup and gh helper shared below checks and close_remote (acyclic leaf)."""
from __future__ import annotations

import contextlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.workflows import merge_checks, refusals


def gh(top: Path, *args: str, item: str = "") -> str:
    action = args[:2]
    accepted_url = ""

    def observed():
        nonlocal accepted_url
        if action == ("pr", "create"):
            def option(name):
                return args[args.index(name) + 1]

            result = repo.run("gh", "pr", "list", "--head", option("--head"), "--base",
                              option("--base"), "--state", "open", "--json", "number,url", cwd=top)
            if result.returncode:
                return None
            rows = json.loads(result.stdout)
            if not isinstance(rows, list):
                return None
            if not rows:
                return False
            accepted_url = rows[0].get("url", "")
            return True if accepted_url else None
        field = "body" if action == ("pr", "edit") else "isDraft"
        result = repo.run("gh", "pr", "view", args[2], "--json", field, cwd=top)
        current = json.loads(result.stdout).get(field) if not result.returncode else None
        if field == "body":
            wanted = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
            return current.replace("\r\n", "\n") == wanted if isinstance(current, str) else None
        return current == ("--undo" in args) if isinstance(current, bool) else None

    done = (merge_checks.write(top, args, observed, item, "the pull request update")
            if item else repo.run("gh", *args, cwd=top))
    if done is None:
        return accepted_url
    if done.returncode:
        problem = (done.stderr or done.stdout or f"exit code {done.returncode}").strip()
        if item and re.search(r"HTTP\s+(401|403)|permission|not accessible by integration", problem, re.I):
            repo.refuse(refusals.CLOSE_REMOTE["publish"], problem=problem,
                        action="sign in with a GitHub account that can update this pull request")
        if action == ("pr", "edit") and "--body-file" in args:
            action_text = ("wait for GitHub's rate limit to reset"
                           if re.search(r"rate[ -]?limit|HTTP\s+429", problem, re.I)
                           else "fix the GitHub problem")
            repo.refuse(refusals.CLOSE_REMOTE["publish"], problem=problem, action=action_text)
        if done.stderr.strip() == repo.REFUSALS["no_github"][0]:
            repo.refuse(repo.REFUSALS["no_github"])
        raise subprocess.CalledProcessError(done.returncode, ["gh", *args], done.stdout, done.stderr)
    return done.stdout


def _pull_request(top: Path, branch: str, *, gh_fn=None) -> dict[str, Any] | None:
    """The branch's open pull request, else its merged one, else None."""
    from forge import release

    production = release.setting(top)
    caller = gh_fn or gh
    prs = json.loads(caller(
        top, "pr", "list", "--head", branch, "--state", "all",
        "--json", "number,state,body,isDraft,mergeable,mergeStateStatus,baseRefName,mergedAt,mergeCommit,mergedBy,headRefOid"))
    return next((pr for state in ("OPEN", "MERGED") for pr in prs
                 if pr.get("state") == state and (production is None or pr.get("baseRefName") != production)),
                None)


def branch_pr(top: Path, state: dict[str, Any], *, gh_fn=None) -> dict[str, Any] | None:
    """The item's open pull request, found on GitHub by its branch; None without one, without
    GitHub or when the branch was never pushed."""
    branch = state.get("branch") or repo.current_branch(top)
    if repo.run("git", "rev-parse", "-q", "--verify", f"refs/remotes/origin/{branch}", cwd=top).returncode:
        return None
    with contextlib.suppress(repo.Refused, subprocess.CalledProcessError, ValueError):
        pr = _pull_request(top, branch, gh_fn=gh_fn)
        return pr if pr and pr.get("state") == "OPEN" else None
    return None
