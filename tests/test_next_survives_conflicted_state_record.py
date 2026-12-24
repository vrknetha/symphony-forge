"""forge next survives conflicted .factory state records across fix, task, and story worktrees.

Test-audit:
1. Protects #686's refusal and isolation contracts:
   (a) when a fix, task, or story worktree is left mid-merge with Git conflict markers in its
       `.factory/.../*.json` record, `forge next`, `forge next --queue`, and `forge next --offline`
       do not crash, name the conflicted worktree, suggest `git -C <worktree> merge --abort`, and
       keep listing healthy items even when hotspots exist;
   (b) a direct single-item command (`forge close <fix>`) names the worktree's conflicted file
       and suggests `git -C <worktree> merge --abort`;
   (c) running the suggested `git merge --abort` restores clean `forge next` output.
2. Any regression in `item_records.read_state` conflict detection, `recovery.inventory`/
   `recovery.lines`/`recovery.queue_rows`, or any multi-item scan caller (`workqueue`,
   `work_queue`, `board_reads`, `spotted`, `doctor`) fails this test.
3. Closest existing tests: `tests/test_contracts.py` (tests non-conflict malformed JSON refusal on
   `forge close`) and `tests/test_next_reports_merge_conflicts.py` (tests clean-JSON `conflict`
   status after a product-file conflict). New file because neither tests Git conflict markers
   inside `.factory/.../*.json` during `forge next` / `--queue` / `--offline`.
4. No production seam needed; exercises real Git worktrees, real `git merge` conflicts, and real
   `forge next`, `forge next --queue`, `forge next --offline`, and `forge close` subprocesses.
"""
from __future__ import annotations

import json
import shlex
import subprocess
from pathlib import Path

import pytest

from test_close import env  # noqa: F401 -- pytest fixture import
from test_runner_moves_approved_work_to_merge import TWO_PART_PLAN, _approve, _setup_two_part_story
from test_story import approved_constitution

STORY = "next-survives-conflicted-state-record"
pytestmark = pytest.mark.platform


def _create_state_conflict(repo, worktree: Path, rel: str) -> None:
    """Create a real unfinished Git merge leaving conflict markers in `worktree / rel`."""
    main_text = json.dumps({"branch": "conflict-from-main", "status": "merged", "why": "Merged on main"}, indent=2) + "\n"
    (repo.path / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo.path / rel).write_text(main_text, encoding="utf-8")
    repo.git("add", rel)
    repo.git("commit", "-q", "-m", f"Add conflicting {rel} on main")
    repo.git("push", "-q", "origin", "main")
    merged = subprocess.run(["git", "merge", "--no-edit", "origin/main"], cwd=worktree, capture_output=True, text=True)
    assert merged.returncode != 0, f"Expected real Git merge conflict in {rel}"
    text = (worktree / rel).read_text(encoding="utf-8")
    assert "<<<<<<<" in text and "=======" in text and ">>>>>>>" in text, text


def test_1_next_and_queue_isolate_conflicted_fix_task_and_story_records(env, tmp_path, monkeypatch, claude_payload):
    repo = env.repo
    approved_constitution(repo)
    # Seed a hotspot on main so spotted.hotspot_lines also scans fix worktrees during forge next.
    repo.write("app.py", "x = 1\n")
    repo.write("plans/spotted/seed.json", json.dumps({
        "items": [{"key": "seed-1", "file": "app.py", "kind": "bug", "text": "Problem 1", "status": "open"},
                  {"key": "seed-2", "file": "app.py", "kind": "bug", "text": "Problem 2", "status": "open"},
                  {"key": "seed-3", "file": "app.py", "kind": "bug", "text": "Problem 3", "status": "open"}],
    }))
    repo.git("add", "app.py", "plans/spotted/seed.json")
    repo.git("commit", "-q", "-m", "Seed hotspot")
    repo.git("push", "-q", "origin", "main")

    # 1) A healthy active fix that must stay visible.
    healthy_item = "healthy-fix"
    assert repo.forge("fix", "start", "Healthy fix", "--done", "Healthy fix finishes",
                      "--slug", healthy_item).returncode == 0
    healthy_tree = tmp_path / f"repo-fix-{healthy_item}"
    (healthy_tree / "healthy.txt").write_text("healthy change\n", encoding="utf-8")
    repo.git("add", "healthy.txt", cwd=healthy_tree)
    repo.git("commit", "-q", "-m", "Healthy change", cwd=healthy_tree)

    # 2) A conflicted fix worktree left mid-merge with conflict markers in .factory/fixes/broken-fix.json.
    broken_item = "broken-fix"
    assert repo.forge("fix", "start", "Broken fix", "--done", "Broken fix finishes",
                      "--slug", broken_item).returncode == 0
    broken_tree = tmp_path / f"repo-fix-{broken_item}"
    (broken_tree / "broken.txt").write_text("broken change\n", encoding="utf-8")
    repo.git("add", "broken.txt", cwd=broken_tree)
    repo.git("commit", "-q", "-m", "Broken change", cwd=broken_tree)

    # 3) A conflicted task worktree left mid-merge with conflict markers in .factory/stories/CONF-1/tasks/ONE.json.
    story_folder = _setup_two_part_story(env, key="CONF-1", plan=TWO_PART_PLAN)
    _approve(env, story_folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    started_task = repo.forge("task", "start", "CONF-1/ONE")
    assert started_task.returncode == 0, started_task.stdout + started_task.stderr
    task_tree = tmp_path / "repo-CONF-1-ONE"

    # 4) A conflicted story worktree left mid-merge with conflict markers in .factory/stories/CONF-2/story.json.
    story_two_folder = _setup_two_part_story(env, key="CONF-2", plan=TWO_PART_PLAN)

    # Create real Git merge conflicts on all three state files.
    _create_state_conflict(repo, broken_tree, f".factory/fixes/{broken_item}.json")
    _create_state_conflict(repo, task_tree, ".factory/stories/CONF-1/tasks/ONE.json")
    _create_state_conflict(repo, story_two_folder, ".factory/stories/CONF-2/story.json")

    env.gh.respond("pr", "list", stdout="[]")

    # forge next succeeds, names each conflicted worktree, suggests git -C <worktree> merge --abort,
    # and keeps listing the healthy fix.
    shown = repo.forge("next")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    assert f"The fix {healthy_item}" in shown.stdout, shown.stdout
    for tree in (broken_tree, task_tree, story_two_folder):
        assert str(tree) in shown.stdout, shown.stdout
        assert f"Next: git -C {shlex.quote(str(tree))} merge --abort" in shown.stdout, shown.stdout
    assert "merge conflict markers" in shown.stdout, shown.stdout

    # forge next --queue succeeds, marks all three conflicted worktrees Needs you with their
    # abort commands, and keeps listing healthy-fix.
    queued = repo.forge("next", "--queue")
    assert queued.returncode == 0, queued.stdout + queued.stderr
    assert f"[{healthy_item}]" in queued.stdout, queued.stdout
    for item_id, tree in ((broken_item, broken_tree), ("CONF-1/ONE", task_tree), ("CONF-2", story_two_folder)):
        line = next((row for row in queued.stdout.splitlines() if f"[{item_id}]" in row), "")
        assert "Needs you" in line, queued.stdout
        assert f"git -C {shlex.quote(str(tree))} merge --abort" in line, queued.stdout

    # forge next --offline reports all three conflicted worktrees with their abort commands
    # (taking precedence over any saved stop on a conflicted item) while preserving healthy-fix.
    runner_json = repo.path / ".git" / "forge" / "runner.json"
    runner_json.parent.mkdir(parents=True, exist_ok=True)
    runner_json.write_text(json.dumps({
        "stopped": [healthy_item, broken_item],
        "told": {},
        "runner_stops": {
            healthy_item: {
                "branch": f"fix/{healthy_item}",
                "head": repo.git("rev-parse", "HEAD", cwd=healthy_tree),
                "kind": "manual",
                "reason": "You stopped this item.",
                "next_step": f"Run forge land {healthy_item} when ready.",
            },
            broken_item: {
                "branch": f"fix/{broken_item}",
                "head": repo.git("rev-parse", "HEAD", cwd=broken_tree),
                "kind": "manual",
                "reason": "You stopped this item.",
                "next_step": f"Run forge land {broken_item} when ready.",
            },
        },
    }), encoding="utf-8")
    offline = repo.forge("next", "--offline")
    assert offline.returncode == 0, offline.stdout + offline.stderr
    assert f"{healthy_item} needs you:" in offline.stdout, offline.stdout
    assert f"Run forge land {broken_item} when ready." not in offline.stdout, offline.stdout
    for item_id, tree in ((broken_item, broken_tree), ("CONF-1/ONE", task_tree), ("CONF-2", story_two_folder)):
        assert f"{item_id} needs you:" in offline.stdout, offline.stdout
        assert str(tree) in offline.stdout, offline.stdout
        assert f"Next: git -C {shlex.quote(str(tree))} merge --abort" in offline.stdout, offline.stdout
    runner_json.unlink()

    # A direct single-item command gives the worktree-specific merge --abort refusal.
    direct = repo.forge("close", broken_item)
    assert direct.returncode == 1
    assert str(broken_tree / f".factory/fixes/{broken_item}.json") in direct.stderr, direct.stderr
    assert f"Next: git -C {shlex.quote(str(broken_tree))} merge --abort" in direct.stderr, direct.stderr
    assert "git checkout -- .factory/fixes/" not in direct.stderr, direct.stderr

    # Running the suggested git merge --abort restores clean state in all three worktrees.
    for tree in (broken_tree, task_tree, story_two_folder):
        subprocess.run(["git", "-C", str(tree), "merge", "--abort"], check=True)
    recovered = repo.forge("next")
    assert recovered.returncode == 0, recovered.stdout + recovered.stderr
    assert "merge conflict markers" not in recovered.stdout, recovered.stdout
    assert f"The fix {healthy_item}" in recovered.stdout, recovered.stdout

    # Non-conflict decoding errors still produce the bad_state refusal (not UnboundLocalError).
    (broken_tree / f".factory/fixes/{broken_item}.json").write_bytes(b"\xff\xfeinvalid")
    bad_encoding = repo.forge("close", broken_item)
    assert bad_encoding.returncode == 1
    assert f".factory/fixes/{broken_item}.json is not usable:" in bad_encoding.stderr, bad_encoding.stderr
    assert "UnboundLocalError" not in bad_encoding.stderr, bad_encoding.stderr
