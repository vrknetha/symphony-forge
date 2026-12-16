"""Background runner resumes recovered work, retries pending cleanups, and picks up early plans.

Test-audit:
1. Protects the runner's consumption of the shared recovery inventory across agent-merge (with
   failing-then-passing checks and overlapping sources), human-merge (polling Ready without
   merging), pending merged-worktree cleanup retry (including unregistered leftover visibility
   from Plan read note 1), and worktree-less planning branches reaching owner approval.
2. Any regression in runner inventory pickup, merge-policy dispatch, deduplication of overlapping
   sources, pending-cleanup retry without builder relaunch, or planrun pickup fails this test.
3. Closest existing test: tests/test_runner_moves_approved_work_to_merge.py (local-only runner).
   New file because none of the existing runner tests cover worktree-less recovered items,
   pending-cleanup retries, or recovered planning branches from setup.
4. No production seam needed; exercises the real background runner, forge next, forge lanes,
   forge land, planrun, and the existing Git/GitHub/worker test fixtures.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from test_close import CLEAN, GREEN, env  # noqa: F401 -- pytest fixture import
from test_land import _agent, _red_checks, land  # noqa: F401 -- pytest fixture import
from test_runner_moves_approved_work_to_merge import (  # noqa: F401 -- pytest fixture import
    TWO_PART_PLAN,
    _human_merge,
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _wait_for,
    runner_cleanup,
)
from test_runner_teammate_recovery import _patch_multi_gh
from test_story import approved_constitution, ready as ready_story
from test_worker import calls

STORY = "FORGE-ORPHAN-1"
pytestmark = pytest.mark.platform


def _install_plan_runner_gh(land, tmp_path: Path) -> None:
    """Install MULTI_GH with open/merged PR listing, failing-head check support, and GraphQL FinishedFolders."""
    _install_multi_gh(land, tmp_path)
    _patch_multi_gh(land)
    gh = land.repo.bin / "gh"
    source = gh.read_text("utf-8")
    check_hook = '''
_fail_first = here / "gh-fail-first-check"
if _fail_first.exists() and args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:
    _endpoint = next((a for a in args if "/commits/" in a and "/check-runs" in a), "")
    _sha = _endpoint.split("/commits/", 1)[1].split("/check-runs", 1)[0] if "/commits/" in _endpoint else ""
    _saved = _fail_first.read_text("utf-8").split()
    if _sha and _sha not in _saved and len(_saved) < 2:
        _saved.append(_sha)
        _fail_first.write_text("\\n".join(_saved), "utf-8")
    if _sha and _sha in _saved:
        answer(json.dumps({"name": "tests", "status": "completed", "conclusion": "failure", "app": {"slug": "github-actions"}}) + "\\n"
               + json.dumps({"name": "forge-pr-check", "status": "completed", "conclusion": "success", "app": {"slug": "github-actions"}}) + "\\n")
'''
    marker = 'if args[:2] == ["pr", "list"] and "--head" not in args:'
    gh.write_text(source.replace(marker, check_hook + marker, 1), encoding="utf-8")


def _seed_old_orphan_fix(
    land,
    tmp_path: Path,
    monkeypatch,
    slug: str,
    *,
    overlapping: bool = False,
    open_pr: bool = True,
    with_proof: bool = True,
) -> tuple[str, str]:
    """Create an old unfinished fix (>8 days old), push it, and remove its local checkout."""
    branch = f"fix/{slug}"
    old = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()
    with monkeypatch.context() as past:
        past.setenv("FORGE_NOW", old)
        started = land.repo.forge(
            "fix", "start", f"Recover {slug}",
            "--done", f"{slug} is recovered and finished",
            "--slug", slug,
        )
        assert started.returncode == 0, started.stdout + started.stderr
    tree = tmp_path / f"repo-fix-{slug}"
    assert tree.is_dir()
    msg = (
        f"Implement {slug}\n\nProof list:\n- Done when: check: {slug} is recovered and finished"
        if with_proof else f"Implement {slug}"
    )
    land.commit(tree, f"{slug}.txt", f"work for {slug}\n", msg)
    land.repo.git("push", "-q", "-u", "origin", branch, cwd=tree)
    head = land.repo.git("rev-parse", "HEAD", cwd=tree)
    if open_pr:
        pr_path = land.repo.bin / f"pr-fix-{slug}.json"
        pr_path.write_text(json.dumps({
            "number": 41, "state": "OPEN",
            "body": "<!-- forge:begin -->\n<!-- forge:end -->",
            "headRefName": branch, "baseRefName": "main", "headRefOid": head,
            "isCrossRepository": False,
            "url": f"https://github.com/acme/client/pull/41",
        }), encoding="utf-8")
    land.repo.git("worktree", "remove", "--force", str(tree))
    if not overlapping:
        land.repo.git("branch", "-D", branch)
    return branch, head


def _seed_pending_cleanup(
    land,
    tmp_path: Path,
    slug: str,
    *,
    unregister: bool = False,
    write_record: bool = True,
) -> tuple[Path, Path, Path, dict[str, object]]:
    """Create a merged worktree and its pending.json cleanup record."""
    branch = f"fix/{slug}"
    started = land.repo.forge(
        "fix", "start", f"Cleanup {slug}",
        "--done", f"{slug} cleanup finishes",
        "--slug", slug,
    )
    assert started.returncode == 0, started.stdout + started.stderr
    tree = tmp_path / f"repo-fix-{slug}"
    land.commit(tree, f"{slug}.txt", f"merged {slug}\n",
                f"Done {slug}\n\nProof list:\n- Done when: check: {slug} cleanup finishes")
    head = land.repo.git("rev-parse", "HEAD", cwd=tree)
    land.repo.git("push", "-q", "-u", "origin", branch, cwd=tree)
    # Merge the fix onto origin/main so it is already merged.
    land.repo.git("merge", "-q", "--ff-only", branch)
    land.repo.git("push", "-q", "origin", "main")
    rec_dir = land.repo.path / ".git" / "forge" / "recovery" / slug
    rec_dir.mkdir(parents=True, exist_ok=True)
    moved = rec_dir / "removing"
    pending_path = rec_dir / "pending.json"
    record: dict[str, object] = {
        "item": slug,
        "branch": branch,
        "head": head,
        "original_path": str(tree.resolve()),
        "moved_path": str(moved.resolve()),
        "saved_copy": None,
    }
    if unregister:
        # Simulate Git unregistering the checkout while leaving the folder behind on disk.
        shutil.copytree(tree, moved)
        land.repo.git("worktree", "remove", "--force", str(tree))
    if write_record:
        pending_path.write_text(json.dumps(record), encoding="utf-8")
    return tree, moved, pending_path, record


def _wake_runner(land, monkeypatch) -> None:
    with monkeypatch.context() as live:
        live.delenv("FORGE_NO_RUNNER", raising=False)
        live.setenv("FORGE_RUNNER_TICK", "0.05")
        live.setenv("FORGE_RUNNER_PASS", "0.2")
        live.setenv("FORGE_NETWORK_RETRY_WAIT", "0.05")
        woke = land.repo.forge("lanes")
        assert woke.returncode == 0, woke.stdout + woke.stderr


@pytest.mark.parametrize("case", [
    "agent_merge_check_retry_and_overlap",
    "human_merge_polls_without_merging",
    "merged_cleanup_retry_and_unregistered_leftover",
    "recovered_plan_reaches_owner_approval",
])
def test_2_runner_resumes_recovered_work(case, land, tmp_path, monkeypatch, runner_cleanup):
    _install_plan_runner_gh(land, tmp_path)
    runs = land.repo.bin / "claude-sdk-calls.jsonl"

    if case == "agent_merge_check_retry_and_overlap":
        # Freshly set-up repo with agent merge and a failing CI check followed by a passing check.
        _agent(land, 'merge = "agent"\n')
        branch, head = _seed_old_orphan_fix(land, tmp_path, monkeypatch, "orphan-agent", overlapping=True)
        # Verify forge next (with auto-wake off) lists the same recovered item once.
        listed = land.repo.forge("next")
        assert listed.returncode == 0, listed.stdout + listed.stderr
        assert listed.stdout.count("The fix orphan-agent ") == 1, listed.stdout

        (land.repo.bin / "gh-fail-first-check").write_text("", encoding="utf-8")
        land.checks(GREEN)
        _red_checks(land)
        land.reviews(CLEAN, CLEAN)
        _wake_runner(land, monkeypatch)
        _wait_for(
            lambda: (land.repo.bin / "merge-order.jsonl").exists()
            and branch in [json.loads(line) for line in (land.repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines()]
            and _runner_exited(tmp_path),
            timeout=60,
            detail=lambda: _runner_log(land),
        )
        merges = [json.loads(line) for line in (land.repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines()]
        assert merges == [branch], merges
        assert not (tmp_path / "repo-fix-orphan-agent").exists()
        # Overlapping sources (local branch + remote branch + open PR + start tag) ran one repair
        # after the failing check and merged once.
        log = _runner_log(land)
        assert "Fix round 1 of 1: the worker fixes the failing checks." in log, log
        assert len(calls(runs)) == 1, f"{calls(runs)}\n{log}"
        assert "[orphan-agent] Closing orphan-agent." in _runner_log(land)

    elif case == "human_merge_polls_without_merging":
        _agent(land, 'merge = "human"\n')
        branch, _ = _seed_old_orphan_fix(land, tmp_path, monkeypatch, "orphan-human", overlapping=False)
        listed = land.repo.forge("next")
        assert listed.returncode == 0, listed.stdout + listed.stderr
        assert "The fix orphan-human " in listed.stdout, listed.stdout

        land.reviews(CLEAN)
        _wake_runner(land, monkeypatch)
        _wait_for(
            lambda: "orphan-human is ready; a human merges its pull request"
            in land.repo.forge("next", "--offline").stdout,
            timeout=60,
            detail=lambda: _runner_log(land),
        )
        # Human-merge repos poll Ready PRs without invoking gh pr merge.
        assert not land.gh_calls("pr", "merge"), land.gh_calls("pr", "merge")
        # Now simulate the human merging the PR on GitHub; runner polls, records merge, and cleans up.
        _human_merge(land, tmp_path, branch)
        _wait_for(
            lambda: not (tmp_path / "repo-fix-orphan-human").exists() and _runner_exited(tmp_path),
            timeout=60,
            detail=lambda: _runner_log(land),
        )
        assert not land.gh_calls("pr", "merge")

    elif case == "merged_cleanup_retry_and_unregistered_leftover":
        _agent(land, 'merge = "agent"\n')
        reg_tree, _, reg_pending, reg_record = _seed_pending_cleanup(
            land, tmp_path, "cleanup-reg", unregister=False, write_record=False)
        _, unreg_moved, unreg_pending, unreg_record = _seed_pending_cleanup(
            land, tmp_path, "cleanup-unreg", unregister=True, write_record=False)
        reg_pending.write_text(json.dumps(reg_record), encoding="utf-8")
        unreg_pending.write_text(json.dumps(unreg_record), encoding="utf-8")
        # Before waking the runner, forge next shows both pending records once without a build action.
        queue_before = land.repo.forge("next", "--queue")
        assert queue_before.returncode == 0, queue_before.stdout + queue_before.stderr
        assert queue_before.stdout.count("[cleanup-reg]") == 1, queue_before.stdout
        assert queue_before.stdout.count("[cleanup-unreg]") == 1, queue_before.stdout
        assert "Finish cleaning up the checkout." in queue_before.stdout

        # Fail the first worktree_recovery.finish_pending call for cleanup-reg to prove the runner
        # retries a failure on a still-registered checkout through the shared cleanup entry point.
        fail_once = tmp_path / "fail-cleanup-once"
        fail_once.write_text("1", encoding="utf-8")
        shim = land.repo.bin / "sitecustomize.py"
        with shim.open("a", encoding="utf-8") as out:
            out.write(f"""
import pathlib as _p_rec
try:
    from forge import worktree_recovery as _wr
    _orig_finish = _wr.finish_pending
    def _flaky_finish(top, record, *, report=None):
        flag = _p_rec.Path({fail_once.as_posix()!r})
        if record.get("item") == "cleanup-reg" and flag.exists():
            flag.unlink()
            return False
        return _orig_finish(top, record, report=report)
    _wr.finish_pending = _flaky_finish
except Exception:
    pass
""")
        _wake_runner(land, monkeypatch)
        _wait_for(
            lambda: not reg_pending.exists() and not reg_tree.exists() and _runner_exited(tmp_path),
            timeout=60,
            detail=lambda: _runner_log(land),
        )
        assert not fail_once.exists(), "First cleanup failure should have triggered a runner retry"
        assert not calls(runs), "Cleanup retry must never relaunch a builder"
        # Plan read note 1: the unregistered leftover stays on disk and visible once in the queue.
        assert unreg_pending.is_file()
        assert unreg_moved.is_dir()
        queue_after = land.repo.forge("next", "--queue")
        assert queue_after.returncode == 0, queue_after.stdout + queue_after.stderr
        assert "[cleanup-reg]" not in queue_after.stdout
        assert queue_after.stdout.count("[cleanup-unreg]") == 1, queue_after.stdout

    elif case == "recovered_plan_reaches_owner_approval":
        _agent(land, 'merge = "agent"\n')
        approved_constitution(land.repo)
        key = "ORPHANPLAN"
        branch = f"story/{key}"
        plan_tree = ready_story(land.repo, key, doc=TWO_PART_PLAN)
        state_path = plan_tree / f".factory/stories/{key}/story.json"
        state = json.loads(state_path.read_text("utf-8"))
        state["title"] = "Recovered plan"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        land.repo.git("add", "-A", cwd=plan_tree)
        land.repo.git("commit", "-qm", f"Save {branch} with passing cold read", cwd=plan_tree)
        land.repo.git("push", "-q", "-u", "origin", branch, cwd=plan_tree)
        land.repo.git("worktree", "remove", "--force", str(plan_tree))
        land.repo.git("branch", "-D", branch)
        assert not plan_tree.exists()

        # Auto-wake off: forge next shows the worktree-less planning branch waiting for checkout.
        listed = land.repo.forge("next")
        assert listed.returncode == 0, listed.stdout + listed.stderr
        assert "Recovered plan waits for a checkout." in listed.stdout, listed.stdout

        _wake_runner(land, monkeypatch)
        _wait_for(
            lambda: f"The plan for {key} needs you." in _runner_log(land)
            and "The plan is ready for your approval." in _runner_log(land)
            and _runner_exited(tmp_path),
            timeout=60,
            detail=lambda: _runner_log(land),
        )
        assert plan_tree.is_dir()
        offline = land.repo.forge("next", "--offline")
        assert offline.returncode == 0, offline.stdout + offline.stderr
        assert "The plan is ready for your approval." in offline.stdout, offline.stdout
