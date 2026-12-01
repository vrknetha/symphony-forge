"""Restore a story through Forge, real Git and the GitHub pull request edge."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from test_close import env, finding, report  # noqa: F401
from test_fix_drop import _github, _pr, _start
from test_land import _agent
from test_runner_moves_approved_work_to_merge import (
    _approve, _human_merge, _install_multi_gh,
    _runner_exited, _runner_log, _setup_two_part_story, _wait_for, land, runner_cleanup,
)
from test_story_hold import INDEPENDENT_PARTS_PLAN, _start_one

STORY = "FORGE-STORYHOLD-1"


@pytest.mark.platform
@pytest.mark.parametrize("case", ["recreate", "keep", "branch-only", "merged", "task-overlap",
                                 "fix-overlap", "ahead", "behind", "diverged", "legacy", "runner", "options"])
def test_4_restore_story(land, tmp_path, monkeypatch, claude_payload, case):
    repo = land.repo
    if case == "runner":
        # Only the restore is recent. The original approval and part start have aged out.
        monkeypatch.setenv("FORGE_NOW", (datetime.now(timezone.utc) - timedelta(days=8)).isoformat())
    folder, part = _start_one(land, tmp_path, monkeypatch, claude_payload, INDEPENDENT_PARTS_PLAN)
    branch = f"task/{STORY}-ONE"
    if case == "merged":
        _human_merge(land, tmp_path, branch)
        repo.git("worktree", "remove", str(part))
        repo.git("branch", "-d", branch)
        repo.git("push", "origin", "--delete", branch)
        made = repo.forge("task", "start", f"{STORY}/TWO")
        assert made.returncode == 0, made.stdout + made.stderr
        branch = f"task/{STORY}-TWO"
        part = repo.path.parent / f"{repo.path.name}-{STORY}-TWO"
    database = _github(repo, [_pr() | {"headRefName": branch}])
    held = repo.forge("story", "drop", STORY, "--later")
    assert held.returncode == 0, held.stdout + held.stderr
    held_tip = repo.git("rev-parse", f"origin/story/{STORY}")

    if case == "keep":
        again = repo.forge("story", "drop", STORY, "--later")
        assert again.returncode == 0, again.stdout + again.stderr
        assert repo.git("rev-parse", f"origin/story/{STORY}") == held_tip
    if case == "legacy":
        # Old releases saved only the reason, author and date.
        path = f".factory/stories/{STORY}/story.json"
        state = json.loads((folder / path).read_text("utf-8"))
        state["drop"] = {field: state["drop"][field] for field in ("because", "at", "by")}
        land.commit(folder, path, json.dumps(state), "Record a drop from an older release")
        repo.git("push", "origin", f"story/{STORY}", cwd=folder)
        _github(repo, [
            _pr("CLOSED") | {"headRefName": branch},
            _pr() | {"headRefName": f"story/{STORY}", "number": 8, "url": "https://github.com/acme/shop/pull/8"},
            _pr("CLOSED") | {"headRefName": f"task/{STORY}-OTHER-ONE", "number": 9,
                            "url": "https://github.com/acme/shop/pull/9"},
        ])
    if case == "merged":
        held_board = repo.forge("board", "--json")
        assert held_board.returncode == 0, held_board.stdout + held_board.stderr
        ids = {row["id"] for row in json.loads(held_board.stdout)["items"]}
        assert STORY not in ids and f"{STORY}/TWO" not in ids
        repo.git("worktree", "remove", str(part))
        repo.git("branch", "-d", branch)
    if case in ("recreate", "branch-only"):
        repo.git("worktree", "remove", str(part))
        if case == "recreate":
            repo.git("branch", "-d", branch)
        # A different worktree can still carry the old dropped story record.
        repo.git("worktree", "add", "-b", "story/STALE", str(tmp_path / "stale"), held_tip)
    if case == "task-overlap":
        plan = INDEPENDENT_PARTS_PLAN.replace("First part lands", "Other work lands")
        other = _setup_two_part_story(land, key="OTHER", plan=plan)
        _approve(land, other, plan, claude_payload, monkeypatch)
        started = repo.forge("task", "start", "OTHER/ONE")
        assert started.returncode == 0, started.stdout + started.stderr
    if case == "fix-overlap":
        fix = _start(repo, "other-work")
        land.commit(fix, "one.txt", "Other work\n", "Work on the same file")
    if case in ("behind", "diverged"):
        peer = tmp_path / "peer"
        repo.git("worktree", "add", "--detach", str(peer), f"origin/{branch}")
        land.commit(peer, "one.txt", "Published work\n", "Build on another machine")
        repo.git("push", "origin", f"HEAD:refs/heads/{branch}", cwd=peer)
        repo.git("worktree", "remove", str(peer))
    if case in ("ahead", "diverged"):
        land.commit(part, "one.txt", "Local work\n", "Keep local work")
    if case in ("ahead", "behind", "diverged"):
        local_tip = repo.git("rev-parse", branch)
        published_tip = repo.git("rev-parse", f"origin/{branch}")
        assert local_tip != published_tip

    options = ("--later",) if case == "options" else ()
    if case == "runner":
        monkeypatch.delenv("FORGE_NOW")
    restored = repo.forge("story", "drop", STORY, "--undo", *options)
    if case in ("task-overlap", "fix-overlap", "diverged", "options"):
        assert restored.returncode == 1, restored.stdout + restored.stderr
        [line] = restored.stderr.splitlines()
        assert {
            "task-overlap": "OTHER/ONE", "fix-overlap": "other-work",
            "diverged": "differ", "options": "--undo",
        }[case] in line
        if case == "diverged":
            assert repo.git("rev-parse", branch) == local_tip
        assert repo.git("rev-parse", f"origin/story/{STORY}") == held_tip
        assert json.loads(database.read_text("utf-8"))[0]["state"] == "CLOSED"
        return

    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert part.is_dir()
    if case in ("ahead", "behind"):
        assert repo.git("rev-parse", branch) == (local_tip if case == "ahead" else published_tip)
        assert repo.git("rev-parse", f"origin/{branch}") == published_tip
    if case == "merged":
        assert not repo.git("branch", "--list", f"task/{STORY}-ONE")
    if case == "legacy":
        assert "Reopen these pull requests by hand:" in restored.stdout
        assert "/pull/7" in restored.stdout and "/pull/8" in restored.stdout
        assert "/pull/9" not in restored.stdout
        assert json.loads(database.read_text("utf-8"))[0]["state"] == "CLOSED"
    else:
        assert json.loads(database.read_text("utf-8"))[0]["state"] == "OPEN"
    board = repo.forge("board", "--json")
    assert board.returncode == 0, board.stdout + board.stderr
    assert STORY in {row["id"] for row in json.loads(board.stdout)["items"]}
    upcoming = repo.forge("next")
    assert upcoming.returncode == 0, upcoming.stdout + upcoming.stderr
    assert any(line.startswith("Next: forge ") and f"{STORY}/" in line
               for line in upcoming.stdout.splitlines()), upcoming.stdout
    if case == "runner":
        _agent(land, "task_review_rounds = 1\n")
        # Independent workers edit different files, as their scopes require.
        sdk = repo.bin / "claude_agent_sdk" / "__init__.py"
        sdk.write_text(sdk.read_text("utf-8").replace(
            'Path(f"work-{done + 1}.txt")', 'Path(Path.cwd().name.rsplit("-", 1)[-1].lower() + ".txt")'
        ), encoding="utf-8")
        # Keep a P0 open so neither part's merge can refresh the other's activity.
        land.reviews({"exit": 0, "report": report(finding("P0", "Saving a change deletes existing records"))})
        _install_multi_gh(land, tmp_path)
        monkeypatch.delenv("FORGE_NO_RUNNER")
        monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
        woke = repo.forge("lanes")
        assert woke.returncode == 0, woke.stdout + woke.stderr
        _wait_for(lambda: _runner_exited(tmp_path), timeout=60, detail=lambda: _runner_log(land))
        log = _runner_log(land)
        assert f"Started {STORY}/TWO" in log, log
        for name in ("ONE", "TWO"):
            assert f"Building {STORY}/{name}." in log, log
        assert not list(repo.bin.glob(f"merged-task-{STORY}-*")), log
