"""One real queue is shared by `forge next --queue` and the live Now page.

Test-audit:
1. The terminal and board show each queued item once, in the same order, with its current reason.
   The board keeps the original places when filtered and opens details from the keyboard.
2. An older roadmap can change places, a generic stop can hide the owner's next step, the
   manual stacking rule can misstate readiness, and the legacy draft's review guard can hide
   the shared check. The Me view can expose a teammate's row or make its own rows hard to open.
3. Extend `test_1_views_share_the_work_queue`. Its earlier fixture had one roadmap, lacked a
   parked merge and a reviewed dependency, and used a draft without its failing review guard.
   Its browser journey did not exercise Me or details from the queue.
4. No test-only production seam is needed; the existing GitHub command boundary is the only fake.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import FORGE_SHIM, REAL_UV, _install, machine_cores
from test_board_server import client, live, snapshot
from installed_release import installed_target_release, uv_no_index_config  # noqa: F401 -- pytest fixture import
from test_close import Forge, STORY_DOC, approve_story, env  # noqa: F401  # required by the land fixture
from test_land import _agent, land
from test_runner_moves_approved_work_to_merge import (
    TWO_PART_PLAN, _approve, _install_multi_gh, _install_process_tracker, _runner_exited, _runner_log,
    _setup_two_part_story, _wait_for, runner_cleanup,
)
from test_worker import calls, install_claude

STORY = "FORGE-WORKQUEUE-1"


@pytest.mark.platform
@pytest.mark.timeout(600)
def test_3_restart_picks_eligible_work_in_saved_order(land, tmp_path, monkeypatch, claude_payload, runner_cleanup):
    """Launching in order alone would let the prerequisite jump ahead when the slot opens.

    Test-audit:
    1. Protect shared eligibility across `forge next`, `forge next --queue`, `board --json` and
       the background runner under one identity: saved order, same-story and cross-story
       dependencies, overlapping scope with remote work, holds, teammate assignments, changed
       approval, and pending reread.
    2. Reintroducing separate eligibility logic or report parsing in the runner or `nextstep`
       would let blocked, held, teammate-assigned, or unapproved parts start or diverge from
       `forge next` and the queue.
    3. Extend `test_3_restart_picks_eligible_work_in_saved_order` with mixed blockers and
       `forge next` comparison; it already owns the real runner saved-order restart boundary.
    4. No test-only production seam; uses real CLI commands and the existing `gh`/agent fakes.
    """
    repo = land.repo
    _install_multi_gh(land, tmp_path)
    land.gh.respond("api", "user", stdout="alice\n")
    machine_cores(repo, 2)
    _agent(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    with monkeypatch.context() as start:
        start.delenv("FORGE_NO_RUNNER")
        assert repo.forge("lanes").returncode == 0
        _wait_for(lambda: _runner_exited(tmp_path))

    # Another story has a part already started on another machine (remote branch only, no local worktree).
    other_plan = (
        TWO_PART_PLAN
        .replace("# Two-part story", "# Remote story")
        .replace("| ONE | First part | First change | 1 | `one.txt` | none | | no | |",
                 "| REMOTE | Remote work | Started elsewhere | 1 | `shared.txt` | none | | no | |")
        .replace("| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no |\n", "")
        .replace("| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |\n", "")
    )
    other_folder = _setup_two_part_story(land, key="OTHER-1", plan=other_plan, fresh=True)
    _approve(land, other_folder, other_plan, claude_payload, monkeypatch)
    remote_tree = tmp_path / "remote-other"
    repo.git("worktree", "add", "-q", "-b", "task/OTHER-1-REMOTE", str(remote_tree), "origin/story/OTHER-1")
    remote_state = remote_tree / ".factory/stories/OTHER-1/tasks/REMOTE.json"
    remote_state.parent.mkdir(parents=True, exist_ok=True)
    remote_state.write_text(json.dumps({
        "branch": "task/OTHER-1-REMOTE", "status": "working", "round": 1,
    }), encoding="utf-8")
    repo.git("add", "-A", cwd=remote_tree)
    repo.git("commit", "-qm", "Start OTHER-1/REMOTE elsewhere", cwd=remote_tree)
    repo.git("push", "-q", "-u", "origin", "task/OTHER-1-REMOTE", cwd=remote_tree)
    repo.git("worktree", "remove", "--force", str(remote_tree))
    repo.git("branch", "-D", "task/OTHER-1-REMOTE")

    # One approved story has a changed approval, and another has a pending cold-read round.
    changed_plan = TWO_PART_PLAN.replace("# Two-part story", "# Changed approval story")
    changed_folder = _setup_two_part_story(land, key="CHANGED-1", plan=changed_plan, fresh=False)
    _approve(land, changed_folder, changed_plan, claude_payload, monkeypatch)
    (changed_folder / "plans/CHANGED-1.md").write_text(
        changed_plan.replace("First part lands", "Changed scope lands"), encoding="utf-8")
    repo.git("add", "plans/CHANGED-1.md", cwd=changed_folder)
    repo.git("commit", "-qm", "Edit approved section", cwd=changed_folder)
    repo.git("push", "-q", "origin", "story/CHANGED-1", cwd=changed_folder)
    repo.git("worktree", "remove", "--force", str(changed_folder))
    repo.git("branch", "-D", "story/CHANGED-1")

    reread_plan = TWO_PART_PLAN.replace("# Two-part story", "# Pending reread story")
    reread_folder = _setup_two_part_story(land, key="REREAD-1", plan=reread_plan, fresh=False)
    _approve(land, reread_folder, reread_plan, claude_payload, monkeypatch)
    (reread_folder / "plans/REREAD-1.read.md").write_text(
        "---\nround: 1\nread_hash: 0\n---\n\n"
        "## Round 1\n\n1. **P1** Blocking finding without disposition.\n",
        encoding="utf-8",
    )
    repo.git("add", "plans/REREAD-1.read.md", cwd=reread_folder)
    repo.git("commit", "-qm", "Add open cold-read finding", cwd=reread_folder)
    repo.git("push", "-q", "origin", "story/REREAD-1", cwd=reread_folder)
    repo.git("worktree", "remove", "--force", str(reread_folder))
    repo.git("branch", "-D", "story/REREAD-1")

    two_row = "| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |"
    mixed_plan = TWO_PART_PLAN.replace(
        two_row,
        "\n".join([
            two_row,
            "| CROSS | Cross-story wait | Waits on remote story | 2 | `cross.txt` | none | OTHER-1/REMOTE | no | |",
            "| OVERLAP | Overlapping files | Touches shared file | 2 | `shared.txt` | none | | no | |",
            "| HELD | Held part | Paused by owner | 2 | `held.txt` | none | | no | |",
            "| OTHERDEV | Teammate part | Owned by teammate | 2 | `dev.txt` | none | | no | teammate |",
        ]),
    )
    folder = _setup_two_part_story(land, plan=mixed_plan, fresh=False)
    _approve(land, folder, mixed_plan, claude_payload, monkeypatch)
    fix, first, blocked = "queue-fix", "SHOP-1/ONE", "SHOP-1/TWO"
    non_startable = (
        "SHOP-1/CROSS", "SHOP-1/OVERLAP", "SHOP-1/HELD", "SHOP-1/OTHERDEV",
        "CHANGED-1/ONE", "REREAD-1/ONE",
    )
    repo.write(".git/forge/runner.json", json.dumps({"stopped": ["OTHER-1/REMOTE", "SHOP-1/HELD"], "told": {}}))
    started = repo.forge("fix", "start", "Check the basket", "--done", "The basket works", "--slug", fix)
    assert started.returncode == 0, started.stderr
    # Declare a unique scope so file-queue ordering lets queue-fix run beside OTHER-1/REMOTE.
    queue_fix_tree = repo.path.parent / f"{repo.path.name}-fix-{fix}"
    queue_fix_record = queue_fix_tree / f".factory/fixes/{fix}.json"
    queue_fix_record.write_text(json.dumps({**json.loads(queue_fix_record.read_text("utf-8")), "scope": [f"{fix}.txt"]}), "utf-8")
    with live(repo) as url:
        rows = snapshot(url)["queue"]
        keys = [row["key"] for row in rows]
        assert keys.index(first) < keys.index(blocked) < keys.index(fix)
        moved = repo.forge("next", "--move", first, "--after", fix)
        assert moved.returncode == 0, moved.stderr
    with live(repo) as url:
        rows = snapshot(url)["queue"]
        by_key = {row["key"]: row for row in rows}
        keys = [row["key"] for row in rows]
        assert keys.index(blocked) < keys.index(fix) < keys.index(first)
        assert by_key[blocked]["state"] == "Waiting" and "First part" in by_key[blocked]["action"]
        assert by_key["SHOP-1/CROSS"]["state"] == "Waiting" and "Remote work" in by_key["SHOP-1/CROSS"]["action"]
        assert by_key["SHOP-1/OVERLAP"]["state"] == "Waiting" and "shared.txt" in by_key["SHOP-1/OVERLAP"]["action"]
        assert by_key["SHOP-1/HELD"]["state"] == "Held"
        assert by_key["REREAD-1/ONE"]["state"] == "Waiting"
        assert "CHANGED-1/ONE" not in by_key
        shown = repo.forge("next", "--queue")
        assert shown.stdout.splitlines() == _terminal_rows(rows), shown.stdout + shown.stderr
        preview = repo.forge("next")
        assert preview.returncode == 0, preview.stdout + preview.stderr
        assert f"Next: forge task start {first}" in preview.stdout, preview.stdout
        for item in (blocked, *non_startable):
            assert f"Next: forge task start {item}" not in preview.stdout, preview.stdout
        assert f"Runner's next action: build {fix}." in preview.stdout, preview.stdout + preview.stderr

    # Keep the only place busy until both workers are queued. A real lane holder
    # releases it on EOF so the scheduler decides which worker starts.
    holder = subprocess.Popen([sys.executable, "-c", """
from pathlib import Path
import sys
from forge import machine
run = machine.join("ask", Path.cwd(), None, None, None)
sys.stdin.read()
machine.leave(run)
"""], cwd=repo.path, stdin=subprocess.PIPE)
    path = tmp_path / "config/forge/agent-runs.json"

    def runs():
        return json.loads(path.read_text("utf-8")) if path.exists() else []

    log = repo.bin / "claude-sdk-calls.jsonl"
    try:
        _wait_for(lambda: any(r.get("admitted") and r["kind"] == "ask" for r in runs()))
        monkeypatch.delenv("FORGE_NO_RUNNER")
        assert repo.forge("lanes").returncode == 0
        _wait_for(lambda: {r["item"] for r in runs() if r["kind"] == "work" and not r.get("admitted")}
                  == {fix, first}, timeout=90, detail=lambda: _runner_log(land))
        assert not calls(log) and not (tmp_path / "repo-SHOP-1-TWO").exists()
    finally:
        holder.stdin.close()
        assert holder.wait(timeout=30) == 0
    _wait_for(lambda: (repo.bin / "merged-task-SHOP-1-TWO").exists() and _runner_exited(tmp_path),
              timeout=180, detail=lambda: _runner_log(land))
    folders = [Path(call["cwd"]).name for call in calls(log)]
    assert folders.index("repo-fix-queue-fix") < folders.index("repo-SHOP-1-ONE")
    report = _runner_log(land)
    assert report.index(f"Merged {first}") < report.index(f"Started {blocked}"), report
    for item in non_startable:
        assert f"Started {item}" not in report, report


@pytest.mark.platform
@pytest.mark.timeout(600)
def test_4_setup_ships_the_work_queue(repo, gh, tmp_path, monkeypatch, installed_target_release, runner_cleanup):
    """Fresh init and adoption dispatch saved queue order with installed hooks active.

    Test-audit:
    1. Both setup paths start eligible parts in saved order and skip a held part with hooks active.
    2. Starting in plan order, ignoring the hold, or an installed hook blocking checkout fails.
    3. Extend this setup test. It only observed one start and had disabled Git hooks for dispatch.
    4. Use the packaged command and real runner with the existing GitHub and Claude stubs.
    """
    from test_live_adopt import ANSWERS, _live_app
    from test_setup import _fresh_client, _hooks_folder

    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE", "CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("UV_CONFIG_FILE", uv_no_index_config(tmp_path))
    monkeypatch.setenv("UV_FIND_LINKS", str(installed_target_release["feed"]))
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    _install(repo.bin, "forge", FORGE_SHIM.format(
        python=sys.executable, src=installed_target_release["site"].as_posix()))
    _install_process_tracker(Forge(repo, gh, tmp_path), tmp_path, installed_target_release["site"])
    plan = STORY_DOC.replace("| T1 | yes |", "| — | yes |").replace(
        "\n\nNew moving parts: none",
        "\n| HELD | Keep a basket note | Notes stay with the basket | 1 | `note.py` | none | — | no |"
        "\n\nNew moving parts: none",
    )
    first, held, last = "SHOP/T2", "SHOP/HELD", "SHOP/T1"

    def exercise(root: Path) -> None:
        for slug in ("setup-first", "setup-second"):
            started = repo.forge("fix", "start", f"Set up {slug}", "--done", f"{slug} is set up",
                                 "--slug", slug, "--kind", "mechanical", cwd=root)
            assert started.returncode == 0, started.stdout + started.stderr
            # Declare disjoint scopes so file-queue ordering lets SHOP parts start beside these fixes.
            record = root.parent / f"{root.name}-fix-{slug}" / f".factory/fixes/{slug}.json"
            record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{slug}.txt"]}), "utf-8")

        shown = repo.forge("next", "--queue", cwd=root)
        assert shown.returncode == 0, shown.stdout + shown.stderr
        assert shown.stdout.index("[setup-first]") < shown.stdout.index("[setup-second]"), shown.stdout

        moved = repo.forge("next", "--move", "setup-second", "--before", "setup-first", cwd=root)
        assert moved.returncode == 0, moved.stdout + moved.stderr
        reordered = repo.forge("next", "--queue", cwd=root)
        assert reordered.returncode == 0, reordered.stdout + reordered.stderr
        assert reordered.stdout.index("[setup-second]") < reordered.stdout.index("[setup-first]"), reordered.stdout

        for host in (".claude", ".codex"):
            guide = (root / host / "skills/forge/SKILL.md").read_text(encoding="utf-8")
            assert "forge next --queue" in guide
            assert "forge next --move ITEM --before OTHER" in guide
            assert "forge next --move ITEM --after OTHER" in guide

        checkout = repo.at(root)
        # Seed the signed-off client and approved story without committing through main's guard.
        with monkeypatch.context() as seed:
            seed.setenv("GIT_CONFIG_COUNT", "1")
            seed.setenv("GIT_CONFIG_KEY_0", "core.hooksPath")
            seed.setenv("GIT_CONFIG_VALUE_0", (tmp_path / "no-hooks").as_posix())
            approve_story(checkout, plan)
        hooks = _hooks_folder(root)
        assert (hooks / "pre-commit").is_file() and (hooks / "pre-push").is_file(), hooks

        for item, other in ((held, last), (first, held)):
            moved = checkout.forge("next", "--move", item, "--before", other)
            assert moved.returncode == 0, moved.stdout + moved.stderr
        checkout.write(".git/forge/runner.json", json.dumps({"stopped": [held], "told": {}}))
        install_claude(checkout)
        log = root / ".git/forge/runner.log"

        def report():
            return log.read_text("utf-8") if log.exists() else ""

        with monkeypatch.context() as run:
            run.delenv("FORGE_NO_RUNNER")
            started = checkout.forge("lanes")
            assert started.returncode == 0, started.stdout + started.stderr
            _wait_for(lambda: all(f"Started {item} on " in report() for item in (first, last)),
                      timeout=90, detail=report)
            _wait_for(lambda: _runner_exited(tmp_path), timeout=90, detail=report)
        dispatched = report()
        assert dispatched.index(f"Started {first} on ") < dispatched.index(f"Started {last} on "), dispatched
        assert checkout.git("branch", "--list", "task/SHOP-HELD") == "", dispatched

    fresh_home = tmp_path / "fresh"
    fresh_home.mkdir()
    fresh, initialized = _fresh_client(repo, gh, fresh_home)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    gh.respond("pr", "list", stdout="[]")
    gh.respond("api", "graphql", stdout=json.dumps({
        "data": {"repository": {"pullRequests": {"nodes": []}}}}))
    exercise(fresh)

    _live_app(repo)
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    adopted = repo.forge("init", *ANSWERS)
    assert adopted.returncode == 0, adopted.stdout + adopted.stderr
    # The server accepts the adoption pull request before the team starts its fixes.
    repo.git("fetch", repo.path.as_posix(), "refs/heads/fix/adopt-forge:refs/heads/main",
             cwd=tmp_path / "remote.git")
    repo.git("pull", "--ff-only", "origin", "main")
    exercise(repo.path)


@pytest.fixture
def mixed_queue(client, gh, monkeypatch):
    client.git("config", "core.hooksPath", (client.path.parent / "no-hooks").as_posix())
    gh.respond("api", "user", "--jq", ".login", stdout="queue-user")
    merged_key, merged_branch = "QUEUE-DONE/MERGED", "task/QUEUE-DONE-MERGED"
    merged_title = "Keep merged work until cleanup"
    # The approved plan combines local and published records, work that needs a person,
    # and a part Forge must wait to start even though a person could start it now.
    names = {
        "PICK": "Build the first useful part",
        "LOCAL": "Keep the local and published part once",
        "REMOTE": "Show work without a local checkout",
        "HELD": "Wait for the default branch run",
        "ASK": "Show the worker question",
        "STALE": "Wait for current checks",
        "PAUSED": "Leave the paused part in place",
        "PARENT": "Keep the reviewed parent for its human merge",
        "DEPENDENT": "Wait for the reviewed parent",
    }
    doc = f"""# One work queue

## What changes for you

See each approved part and started fix once, in order, with its next step.

## Why

The team needs one ordered view of its work.

## Done when

1. The command and board show the same queue.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
""" + "\n".join(
        f"| {part} | {title} | The part is clear | 1 | `queue/{part.lower()}.txt` | `tests/test_work_queue.py` | "
        f"{'PARENT' if part == 'DEPENDENT' else 'none'} | no | "
        f"{'queue-user' if part == 'DEPENDENT' else ''} |"
        for part, title in names.items()
    ) + "\n\nNew moving parts: none\n\n## Risks\n\nRisks: none\n"

    client.write(f"plans/{STORY}.md", doc)
    # Record the current viewer as approver so the unassigned PICK part stays Can start now
    # under the queue's approver visibility guard.
    client.write(f".factory/stories/{STORY}/story.json", json.dumps({
        "doc": f"plans/{STORY}.md", "title": "One work queue", "status": "approved",
        "approval": {"login": "queue-user"},
    }))
    client.write("plans/roadmap.json", json.dumps({"items": [
        {"key": STORY, "title": "One work queue"},
        {"key": "QUEUE-DONE", "title": "Completed story"},
        {"key": "QUEUE-UNAPPROVED", "title": "Planning stays outside"},
        {"key": "QUEUE-LATER", "title": "Held for later stays outside"},
    ]}))
    client.write("plans/QUEUE-DONE.md", _small_plan("Completed story", "MERGED", merged_title))
    client.write("plans/QUEUE-UNAPPROVED.md", _small_plan("Planning stays outside"))
    client.write(".factory/stories/QUEUE-UNAPPROVED/story.json", json.dumps({
        "doc": "plans/QUEUE-UNAPPROVED.md", "title": "Planning stays outside", "status": "planning"}))
    client.write("plans/QUEUE-LATER.md", _small_plan("Held for later stays outside"))
    client.write(".factory/stories/QUEUE-LATER/story.json", json.dumps({
        "doc": "plans/QUEUE-LATER.md", "title": "Held for later stays outside", "status": "approved"}))
    client.git("add", "-A")
    client.git("commit", "-qm", "Add the approved queue plan")
    client.git("push", "-q", "origin", "main")

    # Save-for-later goes through the real command and publishes the held story record.
    held_later = client.forge("story", "drop", "QUEUE-LATER", "--later")
    assert held_later.returncode == 0, held_later.stdout + held_later.stderr

    worktrees: dict[str, Path] = {}

    def branch(branch_name: str, state_path: str, state: dict, *, local: bool = True,
               marker: str | None = None, reviewed: bool = False) -> str:
        folder = client.path.parent / f"queue-{branch_name.replace('/', '-')}-{len(worktrees)}"
        client.git("worktree", "add", "-q", "-b", branch_name, str(folder), "main")
        worktrees[branch_name] = folder
        target = folder / state_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(state), encoding="utf-8")
        label = branch_name.removeprefix("fix/") if branch_name.startswith("fix/") else branch_name.rsplit("-", 1)[-1]
        change = folder / "queue" / f"{label.lower()}.txt"
        change.parent.mkdir(parents=True, exist_ok=True)
        change.write_text(branch_name + "\n", encoding="utf-8")
        client.git("add", "-A", cwd=folder)
        client.git("commit", "-qm", "Save queue work", cwd=folder)
        if reviewed:
            saved = client.git("rev-parse", "HEAD", cwd=folder)
            path = change.relative_to(folder).as_posix()
            blob = client.git("rev-parse", f"{saved}:{path}", cwd=folder)
            entry = json.dumps({"key": STORY, "title": "One work queue"}, sort_keys=True)
            # A review made on this branch covers its one changed file and the approved plan.
            digest = hashlib.sha256(f"{path}\0{blob}\0{doc}\0{entry}\0".encode()).hexdigest()
            state["review"] = {"status": "clean", "commit": saved, "changed": digest}
            target.write_text(json.dumps(state), encoding="utf-8")
            client.git("add", state_path, cwd=folder)
            client.git("commit", "-qm", "Record the parent review", cwd=folder)
        head = client.git("rev-parse", "HEAD", cwd=folder)
        client.git("push", "-q", "-u", "origin", branch_name, cwd=folder)
        if marker:
            (folder / marker).write_text("keep until cleanup\n", encoding="utf-8")
        if not local:
            client.git("worktree", "remove", "--force", str(folder))
            del worktrees[branch_name]
        return head

    heads: dict[str, str] = {}
    for part, status in (("LOCAL", "waiting for checks"), ("HELD", "ready"),
                         ("ASK", "started"), ("STALE", "waiting for checks"),
                         ("PARENT", "ready")):
        branch_name = f"task/{STORY}-{part}"
        heads[branch_name] = branch(branch_name, f".factory/stories/{STORY}/tasks/{part}.json",
                                    {"branch": branch_name, "status": status, "round": 1},
                                    reviewed=part == "PARENT")
    remote_branch = f"task/{STORY}-REMOTE"
    heads[remote_branch] = branch(
        remote_branch, f".factory/stories/{STORY}/tasks/REMOTE.json",
        {"branch": remote_branch, "status": "reviewing", "round": 1}, local=False)

    # One started fix has its own published record and active checks with LOCAL.
    fix_branch = "fix/queue-fix"
    heads[fix_branch] = branch(fix_branch, ".factory/fixes/queue-fix.json", {
        "kind": "fix", "branch": fix_branch, "title": "Fix the shared queue issue",
        "why": "Fix the shared queue issue", "done_when": "The queue issue is fixed",
        "status": "waiting for checks", "round": 1,
    })
    parked_key, parked_title = "parked-fix", "Wait for a person to merge"
    parked_branch, parked_path = f"fix/{parked_key}", f".factory/fixes/{parked_key}.json"
    heads[parked_branch] = branch(parked_branch, parked_path, {
        "kind": "fix", "branch": parked_branch, "title": parked_title,
        "why": parked_title, "done_when": "A person merges", "status": "ready", "round": 1,
    })
    merged_path = ".factory/stories/QUEUE-DONE/tasks/MERGED.json"
    merged_state = {"branch": merged_branch, "status": "merged", "round": 1}
    merged_head = branch(merged_branch, merged_path, merged_state, marker="keep-until-cleanup.txt")
    client.write(merged_path, json.dumps(merged_state))
    client.write(".factory/stories/QUEUE-DONE/story.json", json.dumps({
        "doc": "plans/QUEUE-DONE.md", "title": "Completed story", "status": "done",
        "finished": "2026-11-27T10:00:00Z"}))
    client.git("add", "-A")
    client.git("commit", "-qm", "Record the completed story")
    client.git("push", "-q", "origin", "main")
    client.write(".git/forge/events.jsonl", json.dumps({
        "id": "queue-question", "item": f"{STORY}/ASK", "event": "worker question",
        "question": "Which option should the worker use?", "at": "2026-12-07T08:00:00Z"}) + "\n")
    # A still-current runner notice is kept in the shared Git work records.
    parked_record = (worktrees[parked_branch] / parked_path).read_text(encoding="utf-8")
    signature = hashlib.sha256(json.dumps([heads[parked_branch], parked_record, ""]).encode()).hexdigest()
    merge_url = f"https://example.test/{parked_branch}"
    notice = f"{parked_key} is ready; a human merges it: {merge_url}\nNext: merge {merge_url}"
    client.write(".git/forge/runner.json", json.dumps({"stopped": [f"{STORY}/PAUSED"],
                                                      "told": {parked_key: signature}}))
    client.write(".git/forge/runner.log", f"[stop {parked_key} {signature}] {json.dumps(notice)}\n")
    ready_dir = client.path / ".git" / "forge" / "ready" / STORY
    ready_dir.mkdir(parents=True, exist_ok=True)
    for part in ("HELD", "PARENT"):
        (ready_dir / f"{part}.json").write_text(
            json.dumps({"commit": heads[f"task/{STORY}-{part}"], "review": "clean"}), encoding="utf-8")

    # Both active group members and the deliberately stale member use bulk GraphQL check data.
    active_group = "forge-merge-train/aaaaaaaaaaaa"
    group_head = "a" * 40
    check = {"__typename": "CheckRun", "name": "tests", "status": "IN_PROGRESS",
             "conclusion": None, "startedAt": "2026-12-07T08:00:00Z", "completedAt": None}
    good_prs = []
    for branch_name, head in heads.items():
        if branch_name in (f"task/{STORY}-HELD", f"task/{STORY}-PARENT"):
            continue
        label = "queue-fix" if branch_name == fix_branch else branch_name.rsplit("-", 1)[-1]
        good_prs.append(_open_pr(branch_name, head, title=names.get(label, label)))
    group_pr = _open_pr(active_group, group_head, title=f"Forge merge train: {STORY}/LOCAL, queue-fix (do not merge)", draft=True)
    stale_group = "forge-merge-train/000000000000"
    stale_group_pr = _open_pr(
        stale_group, "c" * 40,
        title=f"Forge merge train: {STORY}/STALE, {STORY}/LOCAL (do not merge)", draft=True)
    all_prs = [*good_prs, stale_group_pr, group_pr]
    # The fix and LOCAL have a running current-head check; STALE has an old commit in the same bulk response.
    graphql = [_graphql_pr(pr, check if pr["headRefName"] in
                           (f"task/{STORY}-LOCAL", "fix/queue-fix", f"task/{STORY}-STALE", active_group)
                           else _passed_check(),
                           commit_oid=("b" * 40 if pr["headRefName"] in
                                       (f"task/{STORY}-STALE", stale_group) else pr["headRefOid"]))
               for pr in all_prs]
    current_train = next(pr for pr in graphql if pr["headRefName"] == active_group)
    train_checks = current_train["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
    train_checks.extend([
        {"__typename": "StatusContext", "context": "forge-pr-check", "state": "FAILURE",
         "createdAt": "2026-12-07T08:00:00Z"},
        {"__typename": "CheckRun", "name": "Review pull request", "status": "COMPLETED",
         "conclusion": "FAILURE", "checkSuite": {"workflowRun": {"workflow": {"name": "Forge"}}}},
    ])

    # The already merged item has a current merged pull request and still has an untracked file.
    merged = {"headRefName": merged_branch, "headRefOid": merged_head,
              "state": "MERGED", "title": merged_title, "mergedAt": "2026-11-27T10:00:00Z",
              "number": 81, "body": "", "files": []}
    opened_inventory = [{k: pr[k] for k in ("headRefName", "headRefOid", "body", "url", "isDraft")}
                        for pr in all_prs]
    gh.respond("pr", "list", "--state", "open", stdout=json.dumps(opened_inventory))
    gh.respond("pr", "list", "--state", "merged", stdout=json.dumps([merged]))
    gh.respond("api", "graphql", "-F", "query=@-",
               stdout=json.dumps(_cleanup_response(worktrees, merged, ("story/QUEUE-LATER",))))
    gh.respond("api", "graphql", "-F", "owner={owner}", "-F", "name={repo}",
               stdout=json.dumps({"data": {"repository": {"pullRequests": {"nodes": graphql}}}}))
    gh.respond("pr", "edit", "81", stdout="")

    failure = {"id": 41, "workflow_id": 1, "name": "Forge", "event": "schedule",
               "conclusion": "failure", "run_attempt": 1, "head_branch": "main",
               "path": ".github/workflows/forge.yml", "created_at": "2026-12-07T03:00:00Z",
               "html_url": "https://example.test/run/41"}
    runs = json.dumps({"workflow_runs": [failure]})
    gh.respond("api", "repos/{owner}/{repo}/actions/workflows/forge.yml/runs", stdout=runs)
    gh.respond("api", "repos/{owner}/{repo}/actions/runs", stdout=runs)
    gh.respond("run", "view", "41", "--log-failed", stdout="")
    monkeypatch.setenv("FORGE_NOW", "2026-12-08T09:00:00Z")

    # Linked worktrees have different roadmaps. Before the first move, key order now
    # replaces roadmap and plan order for both views.
    roadmap_path = client.path / "plans" / "roadmap.json"
    roadmap = json.loads(roadmap_path.read_text(encoding="utf-8"))
    roadmap["items"] = [roadmap["items"][1], roadmap["items"][0], *roadmap["items"][2:]]
    roadmap_path.write_text(json.dumps(roadmap), encoding="utf-8")

    expected = [
        _row(1, f"{STORY}/ASK", names["ASK"], "Story part", "Needs you",
             "Answer the worker’s question."),
        _row(2, f"{STORY}/DEPENDENT", names["DEPENDENT"], "Story part", "Waiting",
             f"Wait for “{names['PARENT']}” to merge."),
        _row(3, f"{STORY}/HELD", names["HELD"], "Story part", "Held",
             "Wait for the full test run to pass on the default branch."),
        _row(4, f"{STORY}/LOCAL", names["LOCAL"], "Story part", "Testing together",
             "Wait for the shared checks to finish.", "A"),
        _row(5, f"{STORY}/PARENT", names["PARENT"], "Story part", "Held",
             "Wait for the full test run to pass on the default branch."),
        _row(6, f"{STORY}/PAUSED", names["PAUSED"], "Story part", "Held", "You paused this work."),
        _row(7, f"{STORY}/PICK", names["PICK"], "Story part", "Can start now", "Start building."),
        _row(8, f"{STORY}/REMOTE", names["REMOTE"], "Story part", "In review",
             "Act on the review when it finishes."),
        _row(9, f"{STORY}/STALE", names["STALE"], "Story part", "Waiting",
             "Wait for the checks to finish."),
        _row(10, merged_key, merged_title, "Story part", "Merged",
             "Remove its finished work folder."),
        _row(11, parked_key, parked_title, "Fix", "Needs you", "Merge the pull request."),
        _row(12, "queue-fix", "Fix the shared queue issue", "Fix", "Testing together",
             "Wait for the shared checks to finish.", "A"),
    ]
    return expected, worktrees


@pytest.mark.timeout(600)
def test_1_views_share_the_work_queue(client, mixed_queue):
    """The command and live board expose one ordered queue to the person using Forge."""
    expected, worktrees = mixed_queue
    merged_key, merged_branch = "QUEUE-DONE/MERGED", "task/QUEUE-DONE-MERGED"
    shown = client.forge("next", "--queue")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    assert shown.stdout.splitlines() == _terminal_rows(expected), shown.stdout
    older_queue = client.forge("next", "--queue", cwd=worktrees[f"task/{STORY}-LOCAL"])
    assert older_queue.returncode == 0, older_queue.stdout + older_queue.stderr
    assert older_queue.stdout.splitlines() == _terminal_rows(expected), older_queue.stdout

    refused = client.forge("next", "--queue", "--wait")
    assert refused.returncode != 0
    assert "Use --queue on its own. Remove --wait or --offline" in refused.stderr

    machine = client.forge("board", "--json")
    assert machine.returncode == 0, machine.stdout + machine.stderr
    assert json.loads(machine.stdout)["queue"] == expected

    # Lock the merged worktree so preview keeps it in the queue until cleanup is unlocked.
    folder = worktrees[merged_branch]
    client.git("worktree", "lock", str(folder))
    preview = client.forge("next")
    assert preview.returncode == 0, preview.stdout + preview.stderr
    assert any(line.startswith(f"Next: forge task start {STORY}/DEPENDENT ") and f"on top of {STORY}/PARENT" in line
               for line in preview.stdout.splitlines()), preview.stdout
    preview_lines = _terminal_rows(expected[:5], count=len(expected))
    for line in preview_lines:
        assert line in preview.stdout.splitlines(), preview.stdout
    assert f"forge next --queue shows all {len(expected)}." in preview.stdout

    with live(client) as url:
        board = snapshot(url)
        assert board["queue"] == expected
        fallback_key = f"{STORY}/PICK"
        assert board["viewer"] == "queue-user"
        _browser(_BROWSER, url, json.dumps(expected), fallback_key)

        # The queue leaves even an unlocked merged worktree for the ordinary cleanup path.
        assert (folder / "keep-until-cleanup.txt").exists()
        client.git("worktree", "unlock", str(folder))
        retained = client.forge("next", "--queue")
        assert retained.returncode == 0, retained.stdout + retained.stderr
        assert merged_key in retained.stdout

        # Ordinary `forge next` then removes the merged worktree. Both views omit that row.
        ordinary = client.forge("next")
        assert ordinary.returncode == 0, ordinary.stdout + ordinary.stderr
        assert not folder.exists(), ordinary.stdout + ordinary.stderr
        after_queue = client.forge("next", "--queue")
        assert after_queue.returncode == 0, after_queue.stderr
        assert merged_key not in after_queue.stdout
        assert merged_key not in {row["key"] for row in snapshot(url)["queue"]}


@pytest.mark.timeout(600)
def test_2_move_saves_only_the_order(client, mixed_queue):
    """Moves change the live order across checkouts without touching work, even when a target is held."""
    expected, trees = mixed_queue
    held, pick, blocked = (f"{STORY}/{part}" for part in ("HELD", "PICK", "DEPENDENT"))
    keys = [row["key"] for row in expected]

    def contents():
        files = {path: path.read_bytes() for tree in (client.path, *trees.values())
                 for path in tree.rglob("*") if path.is_file() and ".git" not in path.parts}
        return client.git("show-ref"), client.git("worktree", "list", "--porcelain"), files

    with live(client) as url:
        assert snapshot(url)["queue"] == expected
        before = contents()
        moves = []
        for key, direction, tree in [(pick, "--before", trees["fix/queue-fix"]),
                                     (blocked, "--after", trees[f"task/{STORY}-LOCAL"])]:
            old = keys.index(key) + 1
            keys.remove(key)
            keys.insert(keys.index(held) + int(direction == "--after"), key)
            moves.append([tree.as_posix(), key, direction, held, old, keys.index(key) + 1, keys.copy()])
        _browser(_MOVES, url, sys.executable, str(client.bin / "forge"), json.dumps(moves))
        assert contents() == before
        rows = snapshot(url)["queue"]
        assert [row["key"] for row in rows] == keys
        assert {row["key"] for row in rows if row.get("moved")} == {pick, blocked}
        assert next(row for row in rows if row["key"] == held)["state"] == "Held"

    saved = client.git("config", "--local", "--get", "forge.queueOrder")
    valid = ("--move", held, "--before", pick)
    for args, reason in [
        (("--move",), "expected one argument"), (("--move", held, "--after"), "expected one argument"),
        (("--move", held), "Use --move"), (("--before", pick), "Use --move"),
        (("--move", "missing", "--before", held), "No item in the queue"),
        (("--move", held, "--after", "missing"), "No item in the queue"),
        (("--move", held, "--after", held), "Choose two different items"),
        *((valid + extra, "Use --move") for extra in [
            ("--after", blocked), ("--before", blocked), ("--move", pick), ("--queue",), ("--wait",), ("--offline",)]),
    ]:
        refused = client.forge("next", *args)
        assert refused.returncode and reason in refused.stderr, refused
        assert client.git("config", "--local", "--get", "forge.queueOrder") == saved

    # A new key sorts first alphabetically among the fixes, but follows all saved work.
    new = client.forge("fix", "start", "Add a receipt", "--done", "The receipt prints",
                       "--slug", "add-receipt", "--kind", "backend")
    assert new.returncode == 0, new.stderr
    keys.append("add-receipt")
    path = trees["fix/parked-fix"] / ".factory/fixes/parked-fix.json"
    original = path.read_bytes()
    path.write_text(json.dumps({**json.loads(original), "status": "dropped"}), encoding="utf-8")
    hidden = client.forge("board", "--json")
    assert [row["key"] for row in json.loads(hidden.stdout)["queue"]] == [k for k in keys if k != "parked-fix"]
    moved = client.forge("next", "--move", blocked, "--before", pick)
    assert moved.returncode == 0, moved.stderr
    keys.remove(blocked)
    keys.insert(keys.index(pick), blocked)
    path.write_bytes(original)
    returned = client.forge("board", "--json")
    assert [row["key"] for row in json.loads(returned.stdout)["queue"]] == keys


_MOVES = r"""
import json, subprocess, sys
from playwright.sync_api import expect, sync_playwright
url, python, forge, moves = sys.argv[1:]
with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', executable_path=__import__('os').environ.get('PLAYWRIGHT_CHROME_EXECUTABLE_PATH'),
                                headless=True, args=['--no-sandbox'])
    try:
        page = browser.new_page()
        page.goto(url + '#queue')
        queue = page.get_by_role('region', name='Queue')
        expect(queue).to_contain_text('forge next --move <item> --before <other>', timeout=60000)
        entries = queue.get_by_role('listitem')
        moved = set()
        for cwd, key, direction, held, old, new, keys in json.loads(moves):
            done = subprocess.run([python, forge, 'next', '--move', key, direction, held], cwd=cwd,
                                  capture_output=True, text=True, encoding='utf-8', timeout=120)
            assert done.returncode == 0 and f'from {old} to {new}.' in done.stdout, done
            assert 'is next: "Build the first useful part"' in done.stdout, done
            if direction == '--after':
                assert 'Wait for “Keep the reviewed parent for its human merge” to merge.' in done.stdout, done
            moved.add(key)
            expect(entries.nth(new - 1)).to_contain_text('Moved by you', timeout=60000)
            for i, item in enumerate(keys):
                expect(entries.nth(i).get_by_text('Moved by you')).to_have_count(int(item in moved))
        page.emulate_media(color_scheme='dark')
        page.set_viewport_size({'width': 375, 'height': 812})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    finally:
        browser.close()
"""


def _row(place: int, key: str, title: str, kind: str, state: str, action: str,
         group: str | None = None) -> dict:
    return {"place": place, "key": key, "title": title, "kind": kind,
            "state": state, "action": action, "group": group}


def _terminal_rows(rows: list[dict], *, count: int | None = None) -> list[str]:
    total = count if count is not None else len(rows)
    lines = [f"{total} {'item' if total == 1 else 'items'}"]
    for row in rows:
        group = f" · Group {row['group']}" if row["group"] else ""
        lines.append(f"{row['place']:>2} {row['title']} [{row['key']}] · {row['state']} · {row['action']}{group}")
    return lines


def _cleanup_response(worktrees: dict[str, Path], merged: dict, extra_branches: tuple[str, ...] = ()) -> dict:
    pages = {}
    for branch in (*worktrees, *extra_branches):
        nodes = [merged] if branch == merged["headRefName"] else []
        pages["head_" + branch.encode("utf-8").hex()] = {
            "nodes": nodes, "pageInfo": {"hasNextPage": False, "endCursor": None}}
    return {"data": {"repository": pages}}


_BROWSER = r"""
import json, re, sys
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import expect, sync_playwright

url, rows, missing_key = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3]
with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', executable_path=__import__('os').environ.get('PLAYWRIGHT_CHROME_EXECUTABLE_PATH'),
                                headless=True, args=['--no-sandbox'])
    try:
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.goto(url)
        expect(page.get_by_role('status')).to_have_text('Live', timeout=60000)
        view = page.get_by_role('group', name='View')
        show = page.get_by_role('group', name='Show')
        expect(view.get_by_role('button', name='Stages')).to_have_attribute('aria-pressed', 'true')
        expect(show.get_by_role('button', name='All')).to_have_attribute('aria-pressed', 'true')

        # Tab from Stages reaches Queue in the next keyboard stop, then Enter changes the view.
        stages = view.get_by_role('button', name='Stages')
        stages.focus()
        page.keyboard.press('Tab')
        expect(view.get_by_role('button', name='Queue')).to_be_focused()
        page.keyboard.press('Enter')
        queue = page.get_by_role('region', name='Queue')
        expect(queue).to_be_visible()
        expect(page).to_have_url(re.compile(r'#queue$'))
        entries = page.locator('ol.queue-rows > li.queue-row')
        expect(entries).to_have_count(len(rows))
        for index, row in enumerate(rows):
            entry = entries.nth(index)
            for value in (row['title'], row['state'], row['action']):
                expect(entry).to_contain_text(value)
            expect(entry.locator('.queue-place')).to_have_text(str(row['place']))
            if row['group']:
                expect(entry).to_contain_text(f"Test group {row['group']}")

        # An unassigned plan-only queue item opens a compact fallback with the same next step as its row.
        missing = next(row for row in rows if row['key'] == missing_key)
        missing_button = entries.locator(f'[data-focus="queue:{missing_key}"]')
        missing_button.focus()
        page.keyboard.press('Enter')
        drawer = page.locator('.drawer')
        expect(drawer.get_by_role('heading', name=missing['title'])).to_be_visible()
        action_label = {
            'Needs you': 'Needs you:', 'Held': 'Held:', 'Waiting': 'Blocked:',
        }.get(missing['state'], 'Next:')
        expect(drawer.get_by_text(f"{action_label} {missing['action']}")).to_be_visible()
        expect(drawer.get_by_role('alert')).to_have_count(0)
        drawer.get_by_role('button', name='Close').click()

        # A started item still opens its full detail with the keyboard and Escape restores title focus.
        started = next(row for row in rows if row['key'] == 'queue-fix')
        started_button = entries.locator('[data-focus="queue:queue-fix"]')
        started_button.focus()
        page.keyboard.press('Enter')
        drawer = page.locator('.drawer')
        expect(drawer.get_by_role('heading', name=started['title'])).to_be_visible()
        page.keyboard.press('Escape')
        expect(started_button).to_be_focused()

        # Filters hide rows without changing their saved positions.
        show.get_by_role('button', name='Story parts').click()
        parts = [str(row['place']) for row in rows if row['kind'] == 'Story part']
        expect(entries).to_have_count(len(parts))
        assert entries.locator('.queue-place').all_inner_texts() == parts
        show.get_by_role('button', name='Fixes').click()
        fixes = [str(row['place']) for row in rows if row['kind'] == 'Fix']
        expect(entries).to_have_count(len(fixes))
        assert entries.locator('.queue-place').all_inner_texts() == fixes
        show.get_by_role('button', name='All').click()
        expect(entries).to_have_count(len(rows))

        # The existing stages view remains available from the same switch.
        view.get_by_role('button', name='Stages').click()
        expect(page).to_have_url(re.compile(r'#now$'))
        expect(page.get_by_role('region', name='Planned')).to_be_visible()
        page.go_back()
        expect(page).to_have_url(re.compile(r'#queue$'))
        expect(page.get_by_role('region', name='Queue')).to_be_visible()
        page.go_forward()
        expect(page).to_have_url(re.compile(r'#now$'))
        view.get_by_role('button', name='Queue').click()
        page.get_by_role('group', name='Whose work').get_by_role('button', name='Me').click()
        expect(entries).to_have_count(1)
        expect(entries.first.get_by_role('button', name='Wait for the reviewed parent')).to_be_visible()

        # Reload keeps the queue selection because it is encoded in the page address.
        page.reload()
        expect(page.get_by_role('status')).to_have_text('Live', timeout=60000)
        expect(page.get_by_role('region', name='Queue')).to_be_visible()
        expect(page.get_by_role('group', name='View').get_by_role('button', name='Queue')).to_have_attribute(
            'aria-pressed', 'true')
        violations = Axe().run(page, options={'runOnly': ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']}).response['violations']
        assert not violations, [(v['id'], [n['target'] for n in v['nodes']][:3]) for v in violations]
        page.emulate_media(color_scheme='dark')
        violations = Axe().run(page, options={'runOnly': ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']}).response['violations']
        assert not violations, [(v['id'], [n['target'] for n in v['nodes']][:3]) for v in violations]

        page.set_viewport_size({'width': 390, 'height': 844})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'page scrolls sideways at phone width'
        controls = page.locator('[aria-label="View"] button, [aria-label="Show"] button')
        expect(controls).to_have_count(5)
        assert min(controls.nth(i).bounding_box()['height'] for i in range(5)) >= 40
        expect(page.get_by_role('region', name='Queue')).to_be_visible()
    finally:
        browser.close()
"""


def _browser(script, *args):
    shown = subprocess.run([REAL_UV or "uv", "run", "--no-project", "--python", "3.11", "--with",
                            "playwright==1.55.0", "--with", "axe-playwright-python==0.1.4", "python", "-c",
                            script, *args], capture_output=True, text=True,
                           encoding="utf-8", timeout=300)
    assert shown.returncode == 0, shown.stdout + shown.stderr


def _small_plan(title: str, part: str = "PART", part_title: str = "Do the plan") -> str:
    return f"""# {title}

## What changes for you

The plan stays outside the queue.

## Why

This is not approved work.

## Done when

1. The plan is outside the work queue.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| {part} | {part_title} | The plan works | 1 | none | `tests/test_work_queue.py` | none | no |

New moving parts: none

## Risks

Risks: none
"""


def _open_pr(branch: str, head: str, *, title: str, draft: bool = False) -> dict:
    return {"headRefName": branch, "headRefOid": head, "body": "", "url": f"https://example.test/{branch}",
            "isDraft": draft, "title": title, "number": 99, "state": "OPEN"}


def _passed_check() -> dict:
    return {"__typename": "CheckRun", "name": "tests", "status": "COMPLETED",
            "conclusion": "SUCCESS", "startedAt": "2026-12-07T08:00:00Z",
            "completedAt": "2026-12-07T08:05:00Z"}


def _graphql_pr(pr: dict, check: dict, *, commit_oid: str) -> dict:
    return {**pr, "commits": {"nodes": [{"commit": {
        "oid": commit_oid,
        "statusCheckRollup": {"contexts": {"pageInfo": {"hasNextPage": False}, "nodes": [check]}},
    }}]}}
