"""The generated review-merge-group job sets origin/HEAD before running pr-check.

Test-audit:
1. Protects the observable forge-review.yml contract: after actions/checkout@v7 and
   before verify, the review-merge-group job runs git remote set-head origin --auto so
   forge hook pr-check compares against the repo's real default branch (such as develop)
   even when a main branch also exists.
2. Omitting git remote set-head origin --auto leaves origin/HEAD unset after
   actions/checkout@v7, causing repo.default_branch() to fall back to main and pr-check
   to reject a clean reviewed branch as out of date.
3. Closest existing test is
   tests/test_review_job_uses_default_branch.py::test_1_review_job_sets_origin_head_for_non_main_default_branch,
   which only exercises the forge-pr-check job, not review-merge-group.
4. No production seam is needed; the test runs real forge sync, forge close, git, and
   forge hook pr-check against a bare remote whose HEAD is develop.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

from test_close import env  # noqa: F401 -- shared pytest fixture

STORY = "FIX-MERGE-GROUP-REVIEW-SET-HEAD"


def test_1_merge_group_review_job_sets_origin_head_for_non_main_default_branch(env, tmp_path):
    repo = env.repo
    repo.git("push", "-q", "origin", "main")

    # Sync workflows on a Forge branch, then publish them on develop while main stays older.
    _, sync_where = env.start(
        "sync-workflows", "fix/sync-workflows", ".factory/fixes/sync-workflows.json",
        {"kind": "fix", "why": "Sync workflows", "done_when": "Workflows are synced"},
        {"develop_only.py": "VALUE = 1\n"},
    )
    synced = repo.forge("sync", cwd=sync_where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    if repo.git("status", "--porcelain", cwd=sync_where):
        repo.git("add", "-A", cwd=sync_where)
        repo.git("commit", "-q", "-m", "Sync workflows", cwd=sync_where)
    develop_head = repo.git("rev-parse", "HEAD", cwd=sync_where)
    repo.git("push", "-q", "origin", f"{develop_head}:refs/heads/develop")
    remote = Path(repo.git("remote", "get-url", "origin"))
    subprocess.run(["git", "--git-dir", str(remote), "symbolic-ref", "HEAD",
                    "refs/heads/develop"], check=True, capture_output=True)
    repo.git("fetch", "-q", "origin")
    repo.git("remote", "set-head", "origin", "develop")
    repo.git("switch", "-qc", "develop", "origin/develop")

    item, _ = env.start_fix()
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr

    branch = f"fix/{item}"
    base = repo.git("rev-parse", "origin/develop")
    head = repo.git("rev-parse", f"origin/{branch}")

    # Simulate actions/checkout@v7 (detached HEAD, fetch-depth: 0, no origin/HEAD).
    checkout = tmp_path / "ci-checkout"
    subprocess.run(["git", "clone", "-q", str(remote), str(checkout)], check=True)
    subprocess.run(["git", "checkout", "-q", "--detach", base], cwd=checkout, check=True)
    subprocess.run(["git", "remote", "set-head", "origin", "-d"], cwd=checkout, check=True)

    workflow = yaml.load((checkout / ".github/workflows/forge-review.yml").read_text("utf-8"),
                         Loader=yaml.BaseLoader)
    steps = workflow["jobs"]["review-merge-group"]["steps"]
    checkout_index = next(i for i, step in enumerate(steps)
                          if step.get("uses", "").startswith("actions/checkout@"))
    verify_index = next(i for i, step in enumerate(steps) if step.get("id") == "verify")
    set_head_steps = [step for step in steps[checkout_index + 1:verify_index]
                      if "git remote set-head" in step.get("run", "")]
    for step in set_head_steps:
        assert step.get("if") is None
        subprocess.run(step["run"].split(), cwd=checkout, check=True)

    checked = repo.forge("hook", "pr-check", "--base", base, "--head", head,
                         "--branch", branch, cwd=checkout)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert f"forge-pr-check passed for {branch}." in checked.stdout
    assert set_head_steps, "review-merge-group must set origin/HEAD after checkout"
    symref = subprocess.check_output(
        ["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
        cwd=checkout, text=True).strip()
    assert symref == "origin/develop"
