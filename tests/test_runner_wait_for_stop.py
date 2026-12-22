from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import contextmanager

import pytest

from conftest import _install
from test_close import env  # noqa: F401
from test_land import URL, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    TWO_PART_PLAN,
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _setup_two_part_story,
    _wait_for,
    runner_cleanup,  # noqa: F401
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier
from test_story import approved_constitution


def assert_unfinished_work_guide(guide: str) -> None:
    """Assert the coordinator guide explains stops, questions, teammate recovery, and merge policy."""
    normalized = " ".join(guide.split())
    assert "Stops save locally (original checkout before a pull request) and share on open pull requests" in normalized
    assert "`forge next`, offline `forge next --wait`, and `forge board`" in normalized
    assert "reclassifies parked work on upgrade, recovers routine stops" in normalized
    assert "lets teammates claim a routine stop on an open pull request's exact tip while offline" in normalized
    assert "Owner questions stay with the assignee or starter" in normalized
    assert "retry failed notices without `--wait` (1-30m for 24h, then on wake)" in normalized
    assert "remind daily until answered" in normalized
    assert '`merge = "human"` still needs a person and polls past 24h' in normalized


STORY = "FORGE-RUNNER-2"


def _start_fix(repo, item):
    started = repo.forge("fix", "start", f"Work on {item}", "--done", "The work is complete",
                         "--kind", "mechanical", "--slug", item)
    assert started.returncode == 0, started.stdout + started.stderr


def _owner_stop(repo, *items):
    path = repo.path / ".git/forge/runner.json"
    current = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"told": {}}
    return repo.write(".git/forge/runner.json", json.dumps({**current, "stopped": items}))


@contextmanager
def _waiting(repo, tmp_path):
    trace = tmp_path / "wait-git.log"
    output = tmp_path / "wait-output.log"
    trace.unlink(missing_ok=True)
    offline = tmp_path / "wait-bin"
    offline.mkdir(exist_ok=True)
    gh_called = offline / "gh-called"
    _install(offline, "gh", f"#!{sys.executable}\nfrom pathlib import Path\n"
             f"Path({gh_called.as_posix()!r}).touch()\nraise SystemExit(1)\n")
    with output.open("w+b") as stream, subprocess.Popen(
        [sys.executable, str(repo.bin / "forge"), "next", "--wait"],
        cwd=repo.path, env={**os.environ, "FORGE_RUNNER_TICK": "0.05",
                            "GIT_TRACE": trace.as_posix(), "PATH": f"{offline}{os.pathsep}{os.environ['PATH']}"},
        stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
    ) as wait:
        def checked_for_notices():
            if wait.poll() is not None:
                raise AssertionError(output.read_text(encoding="utf-8"))
            return trace.exists() and "git rev-parse --verify origin/main" in trace.read_text(encoding="utf-8")

        try:
            _wait_for(checked_for_notices, timeout=20)
            assert output.read_text(encoding="utf-8") == ""
            yield wait, output
        finally:
            if wait.poll() is None:
                wait.kill()
            wait.wait(timeout=10)
    assert not gh_called.exists()
    assert "git fetch" not in trace.read_text(encoding="utf-8")


# Done-when 2: a wait is quiet with a known stop and returns for a new stop or the end of work.
@pytest.mark.platform
@pytest.mark.parametrize("finish", [False, True], ids=["new-stop", "no-work"])
def test_5_wait_returns_on_first_new_stop(land, tmp_path, monkeypatch, finish):
    repo = land.repo
    _install_multi_gh(land, tmp_path)
    _install_notifier(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.05")
    _start_fix(repo, "first-fix")
    if not finish:
        _start_fix(repo, "second-fix")
        # Declare disjoint scopes so file-queue ordering lets second-fix run while first-fix is stopped.
        for slug in ("first-fix", "second-fix"):
            record = repo.path.parent / f"{repo.path.name}-fix-{slug}" / f".factory/fixes/{slug}.json"
            record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{slug}.txt"]}), "utf-8")
    _owner_stop(repo, "first-fix")
    registry = tmp_path / "config" / "forge" / "repos"
    spawns = tmp_path / "runner-spawns.jsonl"
    with monkeypatch.context() as passive:
        passive.delenv("FORGE_NO_RUNNER")
        initial = repo.forge("next", "--wait", timeout=15)
    assert initial.returncode == 0, initial.stderr
    assert "first-fix needs you:" in initial.stdout
    assert not registry.exists()
    assert not spawns.exists()
    assert not (repo.bin / "claude-sdk-calls.jsonl").exists()
    assert not (repo.bin / "codex-calls.jsonl").exists()

    if finish:
        with monkeypatch.context() as passive:
            passive.delenv("FORGE_NO_RUNNER")
            with _waiting(repo, tmp_path) as (wait, output):
                with pytest.raises(subprocess.TimeoutExpired):
                    wait.wait(timeout=2)
                trace = (tmp_path / "wait-git.log").read_text(encoding="utf-8")
                assert trace.count("git worktree list") == 1
                assert output.read_text(encoding="utf-8") == ""
                with monkeypatch.context() as writer:
                    writer.setenv("FORGE_NO_RUNNER", "1")
                    dropped = repo.forge("fix", "drop", "first-fix", "--because", "Work is no longer needed")
                assert dropped.returncode == 0, dropped.stdout + dropped.stderr
                assert wait.wait(timeout=15) == 0
                assert output.read_text(encoding="utf-8") == "No work is left.\n"
            assert not registry.exists()
            assert not spawns.exists()
            assert not (repo.bin / "claude-sdk-calls.jsonl").exists()
            assert not (repo.bin / "codex-calls.jsonl").exists()
            assert repo.forge("next").returncode == 0
        assert registry.is_file()
        assert spawns.is_file()
        _wait_for(lambda: _runner_exited(tmp_path), timeout=45, detail=lambda: _runner_log(land))
        return

    question = "Question: Which label should the fix use?"
    sdk = repo.bin / "claude_agent_sdk" / "__init__.py"
    original = sdk.read_text(encoding="utf-8")
    before_commit = '    if options.permission_mode != "plan" and not int('
    assert before_commit in original
    sdk.write_text(original.replace(before_commit,
        '    if options.permission_mode != "plan" and os.environ.get("STUB_WAIT_QUESTION"):\n'
        '        yield ResultMessage(session_id=session, result=os.environ["STUB_WAIT_QUESTION"])\n'
        '        return\n' + before_commit, 1), encoding="utf-8")

    with _waiting(repo, tmp_path) as (wait, output):
        with monkeypatch.context() as start:
            start.delenv("FORGE_NO_RUNNER")
            start.setenv("STUB_WAIT_QUESTION", question)
            assert repo.forge("lanes").returncode == 0
        assert wait.wait(timeout=90) == 0
        assert output.read_text(encoding="utf-8").splitlines() == [
            "second-fix needs you:",
            question,
            'Next: forge work second-fix --note "<answer>"',
        ]
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45, detail=lambda: _runner_log(land))

    with _waiting(repo, tmp_path) as (wait, output):
        changed = "Question: Where should that label go?"
        with monkeypatch.context() as answer:
            answer.setenv("STUB_WAIT_QUESTION", changed)
            answered = repo.forge("work", "second-fix", "--note", "Use the short label.")
            assert answered.returncode == 0 and changed in answered.stdout, answered.stdout + answered.stderr
        with monkeypatch.context() as start:
            start.delenv("FORGE_NO_RUNNER")
            assert repo.forge("lanes").returncode == 0
        assert wait.wait(timeout=90) == 0
        assert changed in output.read_text(encoding="utf-8")
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45, detail=lambda: _runner_log(land))

    with _waiting(repo, tmp_path) as (wait, output):
        with monkeypatch.context() as answer:
            answer.setenv("STUB_WAIT_QUESTION", question)
            repeated = repo.forge("work", "second-fix", "--note", "Put it in the heading.")
            assert repeated.returncode == 0 and question in repeated.stdout, repeated.stdout + repeated.stderr
        with monkeypatch.context() as start:
            start.delenv("FORGE_NO_RUNNER")
            assert repo.forge("lanes").returncode == 0
        assert wait.wait(timeout=90) == 0
        assert question in output.read_text(encoding="utf-8")
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45, detail=lambda: _runner_log(land))

    with _waiting(repo, tmp_path) as (wait, output):
        answered = repo.forge("work", "second-fix", "--note", "Use the short label.")
        assert answered.returncode == 0, answered.stdout + answered.stderr
        with monkeypatch.context() as start:
            start.delenv("FORGE_NO_RUNNER")
            assert repo.forge("lanes").returncode == 0
        assert wait.wait(timeout=90) == 0
        assert output.read_text(encoding="utf-8").splitlines() == [
            "second-fix needs you:",
            f"second-fix is ready; a human merges its pull request: {URL}",
            f"Next: merge {URL}",
        ]
    stopped = repo.forge("stop", "second-fix")
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45, detail=lambda: _runner_log(land))


# Done-when 6: init ships the chat and age rules, and saved stops survive until merge.
def test_6_wait_keeps_saved_stops_on_a_new_repo(repo, gh, tmp_path, monkeypatch):
    client, remote = tmp_path / "client", tmp_path / "client.git"
    repo.git("init", "-q", "--bare", "-b", "main", str(remote))
    repo.git("init", "-q", "-b", "main", str(client))
    repo = repo.at(client)
    repo.git("remote", "add", "origin", str(remote))
    gh.respond("api", stdout="{}")
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    gh.respond("pr", "list", stdout="[]")
    initialized = repo.forge("init", "--actions", "yes")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    for family in ("claude", "codex"):
        path = repo.path / f".{family}/skills/forge/SKILL.md"
        guide = " ".join(path.read_text(encoding="utf-8").split())
        assert "forge next --wait" in guide and "new stops, merges, and failures" in guide
        assert "In Codex, use a short yield and wait on the returned terminal session." in guide
        assert "In Antigravity, use a short async yield in the sandbox and check the command until it exits." in guide
        assert "Restart the wait in the same coordinator chat after handling the results." in guide
        assert "If it says `No work is left.`, wait for new work" in guide
        assert "eligible approved parts and started fixes at any age" in guide
        assert "respecting explicit holds and drops" in guide
        assert "how long pending work has been idle" in guide
        assert "recorded activity in the last seven days" not in guide
        assert_unfinished_work_guide(guide)
    repo.write("docs/decisions/0001-client-signoff.md", "---\nstatus: accepted\n---\n")
    repo.git("add", "docs/decisions/0001-client-signoff.md")
    approved_constitution(repo)
    monkeypatch.setenv("FORGE_NOW", "2026-11-01T00:00:00+00:00")
    _start_fix(repo, "saved-fix")
    monkeypatch.setenv("FORGE_NOW", "2026-11-09T00:00:00+00:00")
    # Eight-day-old started work still keeps forge next --wait open.
    with _waiting(repo, tmp_path):
        pass
    assert repo.forge("story", "new", "HOLD-1", "Hold this story").returncode == 0
    held = repo.forge("story", "drop", "HOLD-1", "--later")
    assert held.returncode == 0, held.stdout + held.stderr
    _start_fix(repo, "drop-fix")
    dropped = repo.forge("fix", "drop", "drop-fix", "--because", "Pause this fix")
    assert dropped.returncode == 0, dropped.stdout + dropped.stderr
    before_sync = repo.forge("next")
    assert before_sync.returncode == 0, before_sync.stdout + before_sync.stderr
    assert "Hold this story is held for later." in before_sync.stdout, before_sync.stdout
    assert "drop-fix" not in before_sync.stdout and "Work on drop-fix" not in before_sync.stdout, before_sync.stdout
    # Independent compatibility fixture: an owner stop saved before --wait existed.
    saved = '{"stopped": ["saved-fix"], "told": {}}'
    record = repo.write(".git/forge/runner.json", saved)
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert record.read_text(encoding="utf-8") == saved
    after_sync = repo.forge("next")
    assert after_sync.returncode == 0, after_sync.stdout + after_sync.stderr
    assert "Hold this story is held for later." in after_sync.stdout, after_sync.stdout
    assert "drop-fix" not in after_sync.stdout and "Work on drop-fix" not in after_sync.stdout, after_sync.stdout
    undone = repo.forge("fix", "drop", "drop-fix", "--undo")
    assert undone.returncode == 0, undone.stdout + undone.stderr
    after_undo = repo.forge("next")
    assert after_undo.returncode == 0, after_undo.stdout + after_undo.stderr
    assert "Work on drop-fix is in progress." in after_undo.stdout, after_undo.stdout
    initial = repo.forge("next", "--wait", timeout=15)
    assert initial.returncode == 0, initial.stderr
    assert "saved-fix needs you:" in initial.stdout
    with _waiting(repo, tmp_path):
        pass
    _start_fix(repo, "next-fix")
    _owner_stop(repo, "saved-fix", "next-fix")
    # Publish the simulated merge to origin and update local origin/main (wait mode stays offline).
    repo.git("fetch", "-q", str(client), "refs/heads/fix/saved-fix:refs/heads/main", cwd=remote)
    repo.git("fetch", "-q", "origin", "main")
    repo.git("worktree", "remove", str(repo.path.with_name(f"{repo.path.name}-fix-saved-fix")))
    batch = repo.forge("next", "--wait", timeout=15)
    assert batch.returncode == 0, batch.stderr
    assert "next-fix needs you:" in batch.stdout and "Merged saved-fix." in batch.stdout
    with _waiting(repo, tmp_path):
        pass
    # An 8-day-old local-only branch without a worktree keeps wait mode open offline.
    monkeypatch.setenv("FORGE_NOW", "2026-11-01T00:00:00+00:00")
    _start_fix(repo, "old-local-branch")
    repo.git("worktree", "remove", str(repo.path.with_name(f"{repo.path.name}-fix-old-local-branch")))
    repo.git("push", "-q", "origin", "--delete", "fix/old-local-branch")
    monkeypatch.setenv("FORGE_NOW", "2026-11-09T00:00:00+00:00")
    repo.git("worktree", "remove", str(repo.path.with_name(f"{repo.path.name}-fix-next-fix")))
    repo.git("branch", "-D", "fix/next-fix")
    repo.git("push", "-q", "origin", "--delete", "fix/next-fix")
    repo.git("branch", "-D", "fix/saved-fix")
    repo.git("push", "-q", "origin", "--delete", "fix/saved-fix")
    repo.git("worktree", "remove", str(repo.path.with_name(f"{repo.path.name}-fix-drop-fix")))
    repo.git("branch", "-D", "fix/drop-fix")
    repo.git("push", "-q", "origin", "--delete", "fix/drop-fix")
    repo.write(".git/forge/runner.json", '{"stopped": [], "told": {}}')
    with _waiting(repo, tmp_path):
        pass
    repo.git("branch", "-D", "fix/old-local-branch")
    # An 8-day-old cached open PR snapshot keeps wait mode open offline without gh or git fetch.
    repo.write(".git/forge/prs-cache.json", json.dumps({
        "open_snapshot": [{"headRefName": "fix/cached-pr", "state": "OPEN", "isCrossRepository": False,
                           "createdAt": "2026-11-01T00:00:00Z", "updatedAt": "2026-11-01T00:00:00Z",
                           "headRefOid": "0" * 40, "url": URL, "body": ""}],
    }))
    with _waiting(repo, tmp_path):
        pass
    # Published stops on an active plan PR and a checked-out branch PR are reported offline by wait mode.
    assert repo.forge("story", "new", "PLAN-1", "Shared plan").returncode == 0
    plan_tree = repo.path.with_name(f"{repo.path.name}-story-PLAN-1")
    plan_head = repo.git("rev-parse", "HEAD", cwd=plan_tree)
    plan_stop = json.dumps({"head": plan_head, "kind": "owner", "reason": "Clarify the plan scope.",
                            "next_step": "Answer the plan question.", "recipient_login": "owner",
                            "question": {"text": "Should PLAN-1 include exports?", "accepted": False}})
    repo.write(".git/forge/prs-cache.json", json.dumps({
        "open_snapshot": [{"headRefName": "story/PLAN-1", "state": "OPEN", "isCrossRepository": False,
                           "headRefOid": plan_head, "url": URL,
                           "body": f"<!-- forge:begin -->\n<!-- forge:runner-stop {plan_stop} -->\n<!-- forge:end -->"}],
    }))
    plan_wait = repo.forge("next", "--wait", timeout=15)
    assert plan_wait.returncode == 0, plan_wait.stderr
    assert "PLAN-1 needs you:\nShould PLAN-1 include exports?\nNext: Answer the plan question." in plan_wait.stdout
    _start_fix(repo, "checked-out-stop")
    co_tree = repo.path.with_name(f"{repo.path.name}-fix-checked-out-stop")
    co_head = repo.git("rev-parse", "HEAD", cwd=co_tree)
    co_stop = json.dumps({"head": co_head, "kind": "conflict", "reason": "Rebase conflict on checked-out branch.",
                          "next_step": "forge work checked-out-stop", "recipient_login": "owner"})
    repo.write(".git/forge/prs-cache.json", json.dumps({
        "open_snapshot": [{"headRefName": "fix/checked-out-stop", "state": "OPEN", "isCrossRepository": False,
                           "headRefOid": co_head, "url": URL,
                           "body": f"<!-- forge:begin -->\n<!-- forge:runner-stop {co_stop} -->\n<!-- forge:end -->"}],
    }))
    co_wait = repo.forge("next", "--wait", timeout=15)
    assert co_wait.returncode == 0, co_wait.stderr
    assert "checked-out-stop needs you:\nRebase conflict on checked-out branch.\nNext: forge work checked-out-stop" in co_wait.stdout
    # A remote-only started branch without a local checkout or open PR surfaces a checkout stop in wait, next, and board.
    repo.write(".git/forge/prs-cache.json", json.dumps({"open_snapshot": []}))
    teammate = tmp_path / "peer-clone"
    repo.git("clone", "-q", str(remote), str(teammate))
    peer = repo.at(teammate)
    peer.git("switch", "-qc", "fix/remote-only")
    peer.write(".factory/fixes/remote-only.json", json.dumps({
        "branch": "fix/remote-only", "status": "started", "why": "Remote only fix",
        "done_when": "Checked out or opened", "kind": "mechanical",
        "steps": [{"step": "start", "at": "2026-11-01T00:00:00+00:00"}],
    }))
    peer.git("add", ".factory/fixes/remote-only.json")
    peer.git("commit", "-qm", "Start remote-only")
    peer.git("push", "-q", "origin", "fix/remote-only")
    repo.git("fetch", "-q", "origin")
    remote_wait = repo.forge("next", "--wait", timeout=15)
    assert remote_wait.returncode == 0, remote_wait.stderr
    assert "remote-only needs you:" in remote_wait.stdout and "Next: forge work remote-only" in remote_wait.stdout
    remote_board = repo.forge("board", "--json")
    assert remote_board.returncode == 0, remote_board.stderr
    board_needs = {entry["id"]: entry for entry in json.loads(remote_board.stdout)["team"]["needs_you"]}
    assert "remote-only" in board_needs and board_needs["remote-only"]["next_step"] == "forge work remote-only", board_needs
    # A stop on an approved story or unstarted approved part stays visible on the board with its reason and next step.
    plan_state = json.loads((plan_tree / ".factory/stories/PLAN-1/story.json").read_text("utf-8"))
    plan_state["status"] = "approved"
    plan_state["approval"] = {"at": "2026-11-01T00:00:00+00:00"}
    (plan_tree / ".factory/stories/PLAN-1/story.json").write_text(json.dumps(plan_state), encoding="utf-8")
    (plan_tree / "plans/PLAN-1.md").write_text(TWO_PART_PLAN.replace("SHOP-1", "PLAN-1"), encoding="utf-8")
    repo.git("add", "-A", cwd=plan_tree)
    repo.git("commit", "-qm", "Approve PLAN-1", cwd=plan_tree)
    repo.write(".git/forge/runner.json", json.dumps({"stopped": ["PLAN-1/ONE"], "told": {}}))
    approved_board = repo.forge("board", "--json")
    assert approved_board.returncode == 0, approved_board.stderr
    approved_needs = {entry["id"]: entry for entry in json.loads(approved_board.stdout)["team"]["needs_you"]}
    assert "PLAN-1/ONE" in approved_needs, approved_needs
    assert approved_needs["PLAN-1/ONE"]["next_step"] == "forge land PLAN-1/ONE", approved_needs["PLAN-1/ONE"]


# Done-when 7: approval notices distinguish stories and the content the owner approves.
def test_7_wait_reports_approval_per_story_and_plan(land, tmp_path, monkeypatch):
    repo = land.repo
    other = "FORGE-RUNNER-3"
    _install_multi_gh(land, tmp_path)
    _install_notifier(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.05")
    folder = _setup_two_part_story(land, key=STORY)
    _setup_two_part_story(land, key=other)
    reason = "The plan is ready for your approval."

    def run_to_stops(expected):
        with monkeypatch.context() as start:
            start.delenv("FORGE_NO_RUNNER")
            assert repo.forge("lanes").returncode == 0
        _wait_for(lambda: _runner_log(land).count(f"[stop {STORY} ") == expected,
                  timeout=30, detail=lambda: _runner_log(land))
        _wait_for(lambda: _runner_exited(tmp_path), timeout=60, detail=lambda: _runner_log(land))

    run_to_stops(1)
    batch = repo.forge("next", "--wait", timeout=15)
    assert batch.returncode == 0, batch.stderr
    for key in (STORY, other):
        assert f"{key} needs you:\n{reason}" in batch.stdout

    plan = f"plans/{STORY}.md"
    land.commit(folder, plan, TWO_PART_PLAN.replace("First part is done.", "First part can be used."),
                "Revise the first acceptance criterion")
    digest = repo.git("hash-object", plan, cwd=folder)
    land.commit(folder, f"plans/{STORY}.read.md",
                f"---\nround: 1\nread_hash: {digest}\n---\n\n## Round 1\n\nNo findings.\n",
                "Read the revised plan")
    repo.git("push", "-q", "origin", f"story/{STORY}", cwd=folder)
    stopped_part = f"{STORY}/ONE"
    _owner_stop(repo, stopped_part)
    run_to_stops(2)
    revised = repo.forge("next", "--wait", timeout=15)
    assert revised.returncode == 0, revised.stderr
    assert f"{STORY} needs you:\n{reason}" in revised.stdout
    assert f"{stopped_part} needs you:" in revised.stdout
    assert f"{other} needs you:" not in revised.stdout


# Done-when 8: a fresh stop reports again after the owner starts a repair round.
@pytest.mark.platform
def test_8_wait_reports_repeated_failure_after_work(land, tmp_path, monkeypatch):
    repo = land.repo
    _install_multi_gh(land, tmp_path)
    _install_notifier(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")
    item = "repeat-fix"
    _start_fix(repo, item)

    def stopped(times):
        with monkeypatch.context() as start:
            start.delenv("FORGE_NO_RUNNER")
            assert repo.forge("lanes").returncode == 0
        _wait_for(lambda: _runner_log(land).count(f"[stop {item} ") == times
                  and _runner_exited(tmp_path), timeout=60, detail=lambda: _runner_log(land))

    stopped(1)
    first = repo.forge("next", "--wait", timeout=15)
    assert first.returncode == 0, first.stderr
    assert f"Next: forge work {item}" in first.stdout and "exit code 3" in first.stdout, first.stdout
    with _waiting(repo, tmp_path):
        pass
    repaired = repo.forge("work", item)
    assert repaired.returncode != 0 and "exit code 3" in repaired.stderr, repaired.stdout + repaired.stderr
    stopped(2)
    repeated = repo.forge("next", "--wait", timeout=10)
    assert repeated.returncode == 0, repeated.stderr
    assert repeated.stdout == first.stdout
