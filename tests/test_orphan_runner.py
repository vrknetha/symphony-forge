"""Background runner resumes recovered work, retries pending cleanups, and picks up early plans.

Test-audit:
1. Protects the runner's consumption of the shared recovery inventory across agent-merge (with
   failing-then-passing checks and overlapping sources), human-merge (polling Ready without
   merging), recovered story tasks with local published-owner-stop exclusion, pending
   merged-worktree cleanup retry at the real Git boundary (including unregistered leftover
   visibility from Plan read note 1), and worktree-less planning branches reaching owner approval.
2. Any regression in runner inventory pickup, recovered task/story dispatch, local published
   owner-stop exclusion, merge-policy dispatch, deduplication of overlapping sources, real
   Git-boundary pending-cleanup retry without builder relaunch, or planrun pickup fails this test.
3. Closest existing test: tests/test_runner_moves_approved_work_to_merge.py (local-only runner).
   New file because none of the existing runner tests cover worktree-less recovered fixes/tasks,
   local published owner-stop exclusion, Git-boundary pending-cleanup retries, or recovered
   planning branches from setup.
4. No production seam needed; exercises the real background runner, forge next, forge lanes,
   forge doctor --fix, forge land, planrun, and third-party Git/GitHub/worker edge stubs only.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import _install
from test_close import CLEAN, GREEN, env  # noqa: F401 -- pytest fixture import
from test_land import _agent, _red_checks, land  # noqa: F401 -- pytest fixture import
from test_runner_moves_approved_work_to_merge import (  # noqa: F401 -- pytest fixture import
    TWO_PART_PLAN,
    _approve,
    _human_merge,
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _setup_two_part_story,
    _wait_for,
    runner_cleanup,
)
from test_runner_teammate_recovery import _patch_multi_gh
from test_story import approved_constitution, ready as ready_story
from test_worker import calls

STORY = "FORGE-ORPHAN-1"
pytestmark = pytest.mark.platform


def _install_plan_runner_gh(land, tmp_path: Path) -> None:
    """Install MULTI_GH with open/merged PR listing, failing-first-check support, and GraphQL FinishedFolders."""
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


def _install_git_remove_edge(land) -> None:
    """Wrap the real git binary at the third-party edge to simulate worktree-remove failures."""
    real_git = shutil.which("git")
    assert real_git, "git must be available on PATH"
    _install(land.repo.bin, "git", f'''#!{sys.executable}
import os, pathlib, shutil, subprocess, sys

here = pathlib.Path(__file__).resolve().parent
real_git = {real_git!r}
args = sys.argv[1:]

# Detect `git ... worktree remove <target>` at the Git CLI boundary.
idx = next((i for i in range(len(args) - 2) if args[i] == "worktree" and args[i + 1] == "remove"), -1)
if idx >= 0:
    target = args[idx + 2]
    target_path = pathlib.Path(target)
    branch = ""
    if target_path.exists():
        br = subprocess.run([real_git, "-C", target, "branch", "--show-current"],
                            capture_output=True, text=True)
        branch = br.stdout.strip()
    fail_always = here / f"git-fail-always-{{branch.removeprefix('fix/')}}"
    if branch.startswith("fix/") and fail_always.exists():
        counts = here / f"git-remove-attempts-{{branch.removeprefix('fix/')}}"
        with counts.open("a", encoding="utf-8") as log:
            log.write("1\\n")
        sys.stderr.write("fatal: failed to remove worktree: Permission denied\\n")
        sys.exit(1)
    fail_reg = here / "git-fail-remove-reg"
    if branch == "fix/cleanup-reg" and fail_reg.exists():
        remaining = int(fail_reg.read_text("utf-8").strip() or "0")
        if remaining > 0:
            fail_reg.write_text(str(remaining - 1), "utf-8")
            sys.stderr.write("fatal: failed to remove worktree: directory busy\\n")
            sys.exit(1)
    unreg_flag = here / "git-unreg-remove-unreg"
    if branch == "fix/cleanup-unreg" and unreg_flag.exists():
        unreg_flag.unlink()
        # Simulate Git unregistering the worktree metadata while leaving the directory on disk.
        git_file = target_path / ".git"
        if git_file.is_file():
            text = git_file.read_text("utf-8").strip()
            if text.startswith("gitdir:"):
                admin = pathlib.Path(text.split(":", 1)[1].strip())
                if not admin.is_absolute():
                    admin = (target_path / admin).resolve()
                shutil.rmtree(admin, ignore_errors=True)
        sys.stderr.write("fatal: unregistered worktree metadata but directory remained\\n")
        sys.exit(1)

res = subprocess.run([real_git, *args])
sys.exit(res.returncode)
''')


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
            "url": "https://github.com/acme/client/pull/41",
        }), encoding="utf-8")
    land.repo.git("worktree", "remove", "--force", str(tree))
    if not overlapping:
        land.repo.git("branch", "-D", branch)
    return branch, head


def _finish_merged_dirty_worktree(land, tmp_path: Path, slug: str, number: int) -> Path:
    """Commit, merge, and dirty an already-started fix worktree with confirmed merged PR metadata."""
    branch = f"fix/{slug}"
    tree = tmp_path / f"repo-fix-{slug}"
    land.commit(tree, f"{slug}.txt", f"merged {slug}\n",
                f"Done {slug}\n\nProof list:\n- Done when: check: {slug} cleanup finishes")
    head = land.repo.git("rev-parse", "HEAD", cwd=tree)
    land.repo.git("push", "-q", "-u", "origin", branch, cwd=tree)
    land.repo.git("merge", "-q", "--no-edit", branch)
    land.repo.git("push", "-q", "origin", "main")
    merged_at = datetime.now(timezone.utc).isoformat()
    (land.repo.bin / f"merged-fix-{slug}").write_text(head, encoding="utf-8")
    (land.repo.bin / f"pr-fix-{slug}.json").write_text(json.dumps({
        "number": number,
        "state": "MERGED",
        "body": "<!-- forge:begin -->\n<!-- forge:end -->",
        "headRefName": branch,
        "baseRefName": "main",
        "headRefOid": head,
        "mergedAt": merged_at,
        "isCrossRepository": False,
        "url": f"https://github.com/acme/client/pull/{number}",
    }), encoding="utf-8")
    # Add an untracked local file so real cleanup_merged_worktree saves and verifies a recovery copy.
    (tree / "local-note.txt").write_text(f"unsaved note for {slug}\n", encoding="utf-8")
    return tree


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
    "recovered_task_and_local_owner_stop",
    "merged_cleanup_retry_and_unregistered_leftover",
    "staggered_failed_cleanups_exit_without_looping",
    "recovered_plan_reaches_owner_approval",
])
def test_2_runner_resumes_recovered_work(case, land, tmp_path, monkeypatch, claude_payload, runner_cleanup):
    _install_plan_runner_gh(land, tmp_path)
    runs = land.repo.bin / "claude-sdk-calls.jsonl"

    if case == "agent_merge_check_retry_and_overlap":
        # Freshly set-up repo with agent merge and a failing CI check followed by a passing check.
        _agent(land, 'merge = "agent"\n')
        branch, _ = _seed_old_orphan_fix(land, tmp_path, monkeypatch, "orphan-agent", overlapping=True)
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
        assert "[orphan-agent] Closing orphan-agent." in log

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

    elif case == "recovered_task_and_local_owner_stop":
        # Approved story whose checkout is missing, with an unfinished recovered part (ONE),
        # dependent part (TWO), and a separate local checkout carrying a published owner stop.
        _agent(land, 'merge = "agent"\n')
        key = "ORPHANSTORY"
        story_folder = _setup_two_part_story(land, key=key, plan=TWO_PART_PLAN)
        _approve(land, story_folder, TWO_PART_PLAN, claude_payload, monkeypatch)
        monkeypatch.delenv("CLAUDECODE", raising=False)
        monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")

        item_one = f"{key}/ONE"
        branch_one = f"task/{key}-ONE"
        branch_two = f"task/{key}-TWO"
        old = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()
        with monkeypatch.context() as past:
            past.setenv("FORGE_NOW", old)
            started = land.repo.forge("task", "start", item_one)
            assert started.returncode == 0, started.stdout + started.stderr
        tree_one = tmp_path / f"repo-{key}-ONE"
        assert tree_one.is_dir()
        land.commit(tree_one, "one.txt", "first part\n",
                    "Complete ONE\n\nProof list:\n- 1: check: First part is done.")
        land.repo.git("push", "-q", "-u", "origin", branch_one, cwd=tree_one)
        head_one = land.repo.git("rev-parse", "HEAD", cwd=tree_one)
        (land.repo.bin / f"pr-task-{key}-ONE.json").write_text(json.dumps({
            "number": 44, "state": "OPEN",
            "body": "<!-- forge:begin -->\n<!-- forge:end -->",
            "headRefName": branch_one, "baseRefName": "main", "headRefOid": head_one,
            "isCrossRepository": False,
            "url": "https://github.com/acme/client/pull/44",
        }), encoding="utf-8")
        # Remove both the task checkout/branch and the approved story checkout/branch so the
        # runner must recover both the approved story and its missing part from shared inventory.
        land.repo.git("worktree", "remove", "--force", str(tree_one))
        land.repo.git("branch", "-D", branch_one)
        land.repo.git("worktree", "remove", "--force", str(story_folder))
        land.repo.git("branch", "-D", f"story/{key}")

        # Seed a separate fix that ALREADY has a local checkout and NO local runner stop,
        # but whose open PR carries a published owner stop from a teammate.
        stopped_slug = "local-owner-stopped"
        stopped_branch = f"fix/{stopped_slug}"
        started_stop = land.repo.forge(
            "fix", "start", "Local checkout with published owner stop",
            "--done", "Owner resolves the stop first",
            "--slug", stopped_slug,
        )
        assert started_stop.returncode == 0, started_stop.stdout + started_stop.stderr
        stopped_tree = tmp_path / f"repo-fix-{stopped_slug}"
        land.commit(stopped_tree, "owner-stop.txt", "waiting on owner\n",
                    "Waiting on owner\n\nProof list:\n- Done when: check: Owner resolves the stop first")
        land.repo.git("push", "-q", "-u", "origin", stopped_branch, cwd=stopped_tree)
        stopped_head = land.repo.git("rev-parse", "HEAD", cwd=stopped_tree)
        stop_marker = json.dumps({
            "head": stopped_head, "kind": "owner",
            "reason": "Owner review needed before continuing.",
            "next_step": f"forge land {stopped_slug}",
            "recipient_login": "alice",
        })
        (land.repo.bin / f"pr-fix-{stopped_slug}.json").write_text(json.dumps({
            "number": 45, "state": "OPEN",
            "body": f"<!-- forge:begin -->\n<!-- forge:runner-stop {stop_marker} -->\n<!-- forge:end -->",
            "headRefName": stopped_branch, "baseRefName": "main", "headRefOid": stopped_head,
            "isCrossRepository": False,
            "url": "https://github.com/acme/client/pull/45",
        }), encoding="utf-8")
        assert stopped_tree.is_dir()

        listed = land.repo.forge("next")
        assert listed.returncode == 0, listed.stdout + listed.stderr
        assert listed.stdout.count(f"{item_one} ") == 1, listed.stdout

        land.reviews(CLEAN, CLEAN)
        _wake_runner(land, monkeypatch)
        _wait_for(
            lambda: (land.repo.bin / "merge-order.jsonl").exists()
            and branch_two in [json.loads(line) for line in (land.repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines()]
            and _runner_exited(tmp_path),
            timeout=90,
            detail=lambda: _runner_log(land),
        )
        merges = [json.loads(line) for line in (land.repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines()]
        assert merges == [branch_one, branch_two], merges
        assert not tree_one.exists()
        assert stopped_tree.is_dir(), "Local checkout with published owner stop must stay untouched"
        assert f"[{stopped_slug}]" not in _runner_log(land), _runner_log(land)

    elif case == "merged_cleanup_retry_and_unregistered_leftover":
        _agent(land, 'merge = "agent"\n')
        # Start both fixes before marking either merged so fix start's own tidy never cleans the first.
        for slug in ("cleanup-reg", "cleanup-unreg"):
            started = land.repo.forge(
                "fix", "start", f"Cleanup {slug}",
                "--done", f"{slug} cleanup finishes",
                "--slug", slug,
            )
            assert started.returncode == 0, started.stdout + started.stderr
        reg_tree = _finish_merged_dirty_worktree(land, tmp_path, "cleanup-reg", number=51)
        unreg_tree = _finish_merged_dirty_worktree(land, tmp_path, "cleanup-unreg", number=52)
        _install_git_remove_edge(land)
        # Fail git worktree remove twice for cleanup-reg (once during forge next to leave a
        # real pending.json + registered checkout, once on the runner's first pass to prove retry).
        fail_reg = land.repo.bin / "git-fail-remove-reg"
        fail_reg.write_text("2", encoding="utf-8")
        (land.repo.bin / "git-unreg-remove-unreg").write_text("1", encoding="utf-8")

        # Run real `forge next` (auto-wake off) so doctor.tidy_finished creates genuine saved
        # copies and pending.json records when Git refuses worktree removal at the Git boundary.
        tidied = land.repo.forge("next")
        assert tidied.returncode == 0, tidied.stdout + tidied.stderr
        reg_pending = land.repo.path / ".git" / "forge" / "recovery" / "cleanup-reg" / "pending.json"
        unreg_pending = land.repo.path / ".git" / "forge" / "recovery" / "cleanup-unreg" / "pending.json"
        assert reg_pending.is_file(), "Real cleanup must record pending.json when Git refuses removal"
        assert unreg_pending.is_file(), "Real cleanup must keep pending.json for unregistered leftover"
        assert fail_reg.read_text("utf-8").strip() == "1"
        unreg_record = json.loads(unreg_pending.read_text("utf-8"))
        unreg_leftover = Path(unreg_record["moved_path"])
        assert unreg_leftover.is_dir() and not unreg_tree.exists()

        # Before waking the runner, forge next --queue shows both pending records once without a build action.
        queue_before = land.repo.forge("next", "--queue")
        assert queue_before.returncode == 0, queue_before.stdout + queue_before.stderr
        assert queue_before.stdout.count("[cleanup-reg]") == 1, queue_before.stdout
        assert queue_before.stdout.count("[cleanup-unreg]") == 1, queue_before.stdout
        assert "Finish cleaning up the checkout." in queue_before.stdout

        _wake_runner(land, monkeypatch)
        _wait_for(
            lambda: not reg_pending.exists() and not reg_tree.exists() and _runner_exited(tmp_path),
            timeout=60,
            detail=lambda: _runner_log(land),
        )
        assert fail_reg.read_text("utf-8").strip() == "0", (
            "Runner should have retried after the Git-boundary worktree-remove refusal"
        )
        assert not calls(runs), "Cleanup retry must never relaunch a builder"
        # Saved recovery copy for cleanup-reg stays intact after pending.json clears.
        reg_copies = list((land.repo.path / ".git" / "forge" / "recovery" / "cleanup-reg").glob("*/manifest.json"))
        assert reg_copies, "Verified recovery copy must remain after pending cleanup completes"
        # Plan read note 1: the unregistered leftover stays on disk and visible once in the queue.
        assert unreg_pending.is_file()
        assert unreg_leftover.is_dir()
        queue_after = land.repo.forge("next", "--queue")
        assert queue_after.returncode == 0, queue_after.stdout + queue_after.stderr
        assert "[cleanup-reg]" not in queue_after.stdout
        assert queue_after.stdout.count("[cleanup-unreg]") == 1, queue_after.stdout

    elif case == "staggered_failed_cleanups_exit_without_looping":
        _agent(land, 'merge = "agent"\n')
        for slug in ("cleanup-a", "cleanup-b"):
            started = land.repo.forge(
                "fix", "start", f"Cleanup {slug}",
                "--done", f"{slug} cleanup finishes",
                "--slug", slug,
            )
            assert started.returncode == 0, started.stdout + started.stderr
        _finish_merged_dirty_worktree(land, tmp_path, "cleanup-a", number=61)
        _finish_merged_dirty_worktree(land, tmp_path, "cleanup-b", number=62)
        _install_git_remove_edge(land)
        (land.repo.bin / "git-fail-always-cleanup-a").write_text("1", encoding="utf-8")
        (land.repo.bin / "git-fail-always-cleanup-b").write_text("1", encoding="utf-8")
        attempts_a = land.repo.bin / "git-remove-attempts-cleanup-a"
        attempts_b = land.repo.bin / "git-remove-attempts-cleanup-b"
        pending_a = land.repo.path / ".git" / "forge" / "recovery" / "cleanup-a" / "pending.json"
        pending_b = land.repo.path / ".git" / "forge" / "recovery" / "cleanup-b" / "pending.json"

        # Seed only cleanup-a's pending record first so its retry window starts ahead of cleanup-b.
        # Keep cleanup-b out of the first forge next by holding its merged PR file until after.
        pr_b = land.repo.bin / "pr-fix-cleanup-b.json"
        saved_pr_b = pr_b.read_text("utf-8")
        pr_b.unlink()
        seeded_a = land.repo.forge("next")
        assert seeded_a.returncode == 0, seeded_a.stdout + seeded_a.stderr
        assert pending_a.is_file() and not pending_b.exists()
        attempts_a.unlink(missing_ok=True)

        # Wake the runner with cleanup-a pending, wait for its first retry pass, then create
        # cleanup-b's pending record so cleanup-a and cleanup-b have staggered retry deadlines.
        with monkeypatch.context() as live:
            live.delenv("FORGE_NO_RUNNER", raising=False)
            live.setenv("FORGE_RUNNER_TICK", "0.05")
            live.setenv("FORGE_RUNNER_PASS", "0.2")
            live.setenv("FORGE_NETWORK_RETRY_WAIT", "0.5")
            assert land.repo.forge("lanes").returncode == 0
        _wait_for(lambda: attempts_a.exists() and len(attempts_a.read_text("utf-8").splitlines()) >= 1,
                  timeout=15, detail=lambda: _runner_log(land))
        pr_b.write_text(saved_pr_b, encoding="utf-8")
        seeded_b = land.repo.forge("next")
        assert seeded_b.returncode == 0, seeded_b.stdout + seeded_b.stderr
        assert pending_b.is_file()
        attempts_a.unlink(missing_ok=True)
        attempts_b.unlink(missing_ok=True)

        _wait_for(lambda: _runner_exited(tmp_path), timeout=15, detail=lambda: _runner_log(land))
        count_a = len(attempts_a.read_text("utf-8").splitlines()) if attempts_a.exists() else 0
        count_b = len(attempts_b.read_text("utf-8").splitlines()) if attempts_b.exists() else 0
        assert 1 <= count_a <= 3, f"cleanup-a retried too many times: {count_a}"
        assert 1 <= count_b <= 3, f"cleanup-b retried too many times: {count_b}"
        assert pending_a.is_file() and pending_b.is_file()
        queue_after = land.repo.forge("next", "--queue")
        assert queue_after.returncode == 0, queue_after.stdout + queue_after.stderr
        assert queue_after.stdout.count("[cleanup-a]") == 1, queue_after.stdout
        assert queue_after.stdout.count("[cleanup-b]") == 1, queue_after.stdout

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
