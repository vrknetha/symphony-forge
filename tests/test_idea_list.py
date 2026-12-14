"""The open idea list follows the records in a new repo and in Git."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from test_close import env  # noqa: F401
from test_land import land  # noqa: F401
from test_start_sorts_ideas import (
    _back,
    _checkout,
    _fix,
    _offer,
    _plan,
    _signed_off,
    _started,
    intake,
)
from test_story import approved_constitution

STORY = "FORGE-IDEATRACK-1"


def _publish_default(repo, top: Path, *refs: str) -> None:
    # The owner has already merged these fixture records through a pull request.
    no_hooks = top.parent / "idea-list-no-hooks"
    repo.git("-c", f"core.hooksPath={no_hooks}", "push", "-q", "origin", "main", *refs, cwd=top)


def _commit(repo, cwd: Path, message: str, *, when: str | None = None,
            force_paths: tuple[str, ...] = ()) -> None:
    no_hooks = cwd.parent / "idea-list-no-hooks"
    no_hooks.mkdir(exist_ok=True)
    repo.git("add", "-A", cwd=cwd)
    if force_paths:
        repo.git("add", "-f", *force_paths, cwd=cwd)
    env = os.environ.copy()
    if when:
        env.update(GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
    done = subprocess.run(["git", "-c", f"core.hooksPath={no_hooks}", "commit", "-q", "-m", message],
                          cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
                          stdin=subprocess.DEVNULL, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr


def _plan_doc(title: str, task_ids: tuple[str, ...]) -> str:
    rows = []
    previous = ""
    for task_id in task_ids:
        rows.append(f"| {task_id} | {task_id} part | Change {task_id} | 1 | `file-{task_id}.txt` | none | "
                    f"{previous} | no | |")
        previous = task_id
    return (f"# {title}\n\n## What changes for you\n\n- The work is delivered.\n\n"
            "Design: none (no screen)\n\n## Why\n\nThe work is needed.\n\n"
            "## Done when\n\n1. The work is done.\n\n## For the builders\n\n## Tasks\n\n"
            "| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
            + "\n".join(rows) + "\n\nNew moving parts: none\n\n## Risks\n\nNone.\n")


def _write(repo, cwd: Path, rel: str, text: str) -> None:
    path = cwd / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _story(repo, cwd: Path, key: str, title: str, tasks: tuple[str, ...], *, status: str = "approved",
           approval: str | None = None, drop_later: bool = False) -> None:
    state = {"key": key, "title": title, "status": status, "branch": f"story/{key}"}
    if approval:
        state["approval"] = {"at": approval}
    if drop_later:
        state["drop"] = {"later": True, "at": approval or "2026-11-30T12:00:00+00:00"}
    _write(repo, cwd, f".factory/stories/{key}/story.json", json.dumps(state))
    _write(repo, cwd, f"plans/{key}.md", _plan_doc(title, tasks))


def _merged_part(repo, cwd: Path, key: str, task_id: str, when: str | None = None) -> None:
    _write(repo, cwd, f".factory/stories/{key}/tasks/{task_id}.json",
           json.dumps({"status": "merged", "branch": f"task/{key}-{task_id}"}))
    _commit(repo, cwd, f"Merge {key}/{task_id}", when=when)


def _next(repo, cwd: Path) -> str:
    done = repo.forge("next", cwd=cwd)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def test_1_discovery_answers_and_carried_ideas_stay_on_the_open_list(intake):
    repo, top, *_ = intake
    _signed_off(intake)
    approved_constitution(repo, where=top)

    waiting_idea = "Make it wonderful"
    offered = _offer(intake, waiting_idea)
    discovery = _back(intake, offered, "Lane: discovery\nReason: The problem is unclear.\n"
                      "Question: What problem should this solve?")
    assert discovery.returncode == 0, discovery.stdout + discovery.stderr
    assert discovery.stdout.splitlines() == [
        "Forge chose discovery: The problem is unclear.",
        "Ask the human: What problem should this solve?",
        'Next: forge start "<the idea with the human\'s answer>"',
    ]

    waiting = (top / "plans/ideas.md").read_text("utf-8").splitlines()[0]
    assert waiting.endswith("Waiting for an answer: Make it wonderful (question: What problem should this solve?)")
    carried = _started(intake, "Add dark mode", _fix("Add dark mode"))
    carry_fix = carried.stdout.splitlines()[-1].removeprefix("Next: forge land ")
    assert not (top / "plans/ideas.md").exists()
    before_answer = _next(repo, top)
    assert "Make it wonderful is waiting for your answer." in before_answer
    assert before_answer.count("Make it wonderful is waiting for your answer.") == 1

    refused = _offer(intake, "Make it wonderful for the shop")
    failed = _back(intake, refused, _fix("Find the problem to solve"))
    assert failed.returncode == 1
    assert "Nothing started." in failed.stdout + failed.stderr
    assert "Make it wonderful is waiting for your answer." in _next(repo, top)

    answered = _started(intake, "Make it wonderful for the shop", _fix("Make the welcome wonderful"))
    answer_fix = answered.stdout.splitlines()[-1].removeprefix("Next: forge land ")
    answered_line = f"Answered: {waiting_idea}"
    answer_branch = repo.git("show", f"fix/{answer_fix}:plans/ideas.md", cwd=top)
    assert any(answered_line in line for line in answer_branch.splitlines())
    open_after_answer = _next(repo, top)
    assert "Make it wonderful is waiting for your answer." not in open_after_answer
    assert "Make the welcome wonderful is in progress." in open_after_answer

    # The same line is visible while a new branch carries it and once after that branch merges.
    _started(intake, "Do this later: add a colour picker", "Lane: later\nReason: The owner asked to wait.")
    later_idea = "Do this later: add a colour picker"
    later_line = f"{later_idea} is saved for later."
    carried_later = _started(intake, "Add a colour picker", _fix("Add a colour picker"))
    branch = carried_later.stdout.splitlines()[-1].removeprefix("Next: forge land ")
    in_branch = _next(repo, top)
    assert in_branch.count(later_line) == 1, in_branch
    repo.git("merge", "--no-ff", "--no-edit", f"fix/{branch}", cwd=top)
    _publish_default(repo, top)
    after_merge = _next(repo, top)
    assert after_merge.count(later_line) == 1, after_merge

    # A key-led line folds only into an open held story. It remains visible for shipped work.
    held_key = "HELD-IDEA-1"
    _started(intake, "Put this story aside", _plan(held_key))
    held_branch = _checkout(repo, top, f"story/{held_key}")
    held_line = f"- 2026-11-30: {held_key}: Keep this story for later\n"
    with (held_branch / "plans/ideas.md").open("a", encoding="utf-8") as file:
        file.write(held_line)
    _commit(repo, held_branch, "Save the held story idea", force_paths=("plans/ideas.md",))
    held = repo.forge("story", "drop", held_key, "--later", cwd=top)
    assert held.returncode == 0, held.stdout + held.stderr
    held_next = _next(repo, top)
    assert held_next.count("Keep baskets for later is held for later.") == 1, held_next
    assert f"{held_key}: Keep this story for later is saved for later." not in held_next

    dropped_key = "DROP-IDEA-1"
    _started(intake, "Drop the other story", _plan(dropped_key).replace("Keep baskets for later", "The other story"))
    assert "The other story is planned." in _next(repo, top)
    dropped = repo.forge("story", "drop", dropped_key, "--because", "The owner stopped this idea", cwd=top)
    assert dropped.returncode == 0, dropped.stdout + dropped.stderr

    dropped_fix = repo.forge("fix", "drop", carry_fix, "--because", "The owner wants it later", cwd=top)
    assert dropped_fix.returncode == 0, dropped_fix.stdout + dropped_fix.stderr
    deferred_fix = f"Do this later: Add dark mode (kept on fix {carry_fix})"
    _started(intake, deferred_fix, "Lane: later\nReason: The owner asked to wait.")
    final = _next(repo, top)
    assert "The other story is planned." not in final
    assert deferred_fix + " is saved for later." in final
    context = repo.forge("hook", "context", cwd=top)
    assert context.returncode == 0, context.stdout + context.stderr
    assert "Held: Keep baskets for later." in context.stdout
    assert "waiting for your answer" not in context.stdout


def test_2_git_merges_and_release_tags_set_idea_states(intake, tmp_path):
    repo, top, *_ = intake
    _signed_off(intake)
    settings = top / "forge.toml"
    settings.write_text('merge = "human"\n' + settings.read_text("utf-8"), "utf-8")
    _write(repo, top, "plans/roadmap.json", json.dumps({"items": [
        {"key": "ROADMAP-PENDING", "title": "Pending roadmap idea", "status": "pending", "order": 1},
        {"key": "ROADMAP-BARE", "title": "Statusless roadmap idea", "order": 2},
    ]}))
    _commit(repo, top, "Add roadmap states")

    # This story branch is deleted after merge. Its merged task record and release tag keep it shipped.
    key = "SHIPPED-1"
    repo.git("checkout", "-q", "-b", f"story/{key}", cwd=top)
    _story(repo, top, key, "Story shipped before the tag", ("ONE",))
    _commit(repo, top, "Approve shipped story")
    repo.git("checkout", "-q", "main", cwd=top)
    repo.git("merge", "--no-ff", "--no-edit", f"story/{key}", cwd=top)
    repo.git("branch", "-D", f"story/{key}", cwd=top)
    _merged_part(repo, top, key, "ONE")
    repo.git("tag", "-a", "v1.0.0", "-m", "Release before new work", cwd=top)
    _publish_default(repo, top, "--tags")

    _story(repo, top, "MERGED-1", "Story merged after the tag", ("ONE",))
    _commit(repo, top, "Add story after release")
    _merged_part(repo, top, "MERGED-1", "ONE")
    _story(repo, top, "PARTIAL-1", "Story with one merged part", ("ONE", "TWO"))
    _commit(repo, top, "Add partial story")
    _merged_part(repo, top, "PARTIAL-1", "ONE")
    _write(repo, top, ".factory/fixes/fix-after-tag.json", json.dumps({
        "kind": "fix", "why": "Fix merged after the tag", "done_when": "The fix is present",
        "branch": "fix/fix-after-tag", "status": "started",
    }))
    _commit(repo, top, "Merge fix after release")
    _publish_default(repo, top)

    shown = _next(repo, top)
    for line in (
        "Story with one merged part is in progress (1 of 2 parts merged).",
        "Pending roadmap idea is on the roadmap, not started.",
        "Statusless roadmap idea is on the roadmap, not started.",
    ):
        assert line in shown, shown
    assert "SHIPPED-1: Keep the shipped idea visible is saved for later." not in shown
    merged_line = next((line for line in shown.splitlines()
                        if line.startswith("Merged and waiting for a release:")), "")
    assert "Story merged after the tag" in merged_line
    assert "Fix merged after the tag" in merged_line

    # A key-led note for a shipped story is ordinary saved intent, not a duplicate story row.
    ideas = top / "plans/ideas.md"
    ideas.parent.mkdir(parents=True, exist_ok=True)
    ideas.write_text("- 2026-11-30: SHIPPED-1: Keep the shipped idea visible\n", encoding="utf-8")
    shown = _next(repo, top)
    assert "SHIPPED-1: Keep the shipped idea visible is saved for later." in shown

    peer = tmp_path / "idea-list-old-checkout"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin", cwd=top), str(peer), cwd=top)
    _write(repo, peer, "plans/roadmap.json", json.dumps({"items": []}))
    old_checkout = _next(repo, peer)
    for line in (
        "Pending roadmap idea is on the roadmap, not started.",
        "Statusless roadmap idea is on the roadmap, not started.",
        "Merged and waiting for a release:",
    ):
        assert line in old_checkout, old_checkout

    fix = _started(intake, "Add and retire a roadmap idea", _fix("Add and retire a roadmap idea"))
    name = fix.stdout.splitlines()[-1].removeprefix("Next: forge land ")
    work = _checkout(repo, top, f"fix/{name}")
    body = "\n# Idea tracking\n\n## Roadmap\n\n- NEWROAD-1: A new roadmap idea\n"
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    _write(repo, work, "docs/specs/idea-tracking.md", f"---\nstatus: confirmed\nconfirmed_hash: {digest}\n---\n{body}")
    added = repo.forge("roadmap", "add", "idea-tracking", cwd=work)
    assert added.returncode == 0, added.stdout + added.stderr
    roadmap = work / "plans/roadmap.json"
    assert next(item for item in json.loads(roadmap.read_text("utf-8"))["items"]
                if item["key"] == "NEWROAD-1").get("status") is None
    retired = repo.forge("roadmap", "retire", "NEWROAD-1", "--by", "idea-tracking", cwd=work)
    assert retired.returncode == 0, retired.stdout + retired.stderr
    assert "NEWROAD-1 is retired" in retired.stdout


@pytest.mark.platform
def test_3_session_and_next_report_stale_git_work_without_changing_it(
        intake, monkeypatch, tmp_path, claude_payload):
    repo, top, *_ = intake
    now = "2026-11-30T12:00:00+00:00"
    old = "2026-11-26T12:00:00+00:00"
    older = "2026-11-25T12:00:00+00:00"
    recent = "2026-11-29T12:00:00+00:00"
    monkeypatch.setenv("FORGE_NOW", now)

    stories = (
        ("OLD-ONE", "Four day approved story", ("ONE",), "2026-11-24T12:00:00+00:00"),
        ("OLD-TWO", "Another old approved story", ("ONE",), "2026-11-24T12:00:00+00:00"),
        ("RECENT-ONE", "Recent approved story", ("ONE",), "2026-11-29T12:00:00+00:00"),
        ("UNDATED-ONE", "Undated approved story", ("ONE",), None),
        ("DEFAULT-ONLY", "Story with a default branch update", ("ONE",), "2026-11-24T12:00:00+00:00"),
        ("PARTIAL-ONE", "Partly merged story", ("ONE", "TWO"), "2026-11-24T12:00:00+00:00"),
        ("MERGED-OLD", "Completed story waiting for a release", ("ONE",), "2026-11-24T12:00:00+00:00"),
    )
    for key, title, parts, approval in stories:
        _story(repo, top, key, title, parts, approval=approval)
    _story(repo, top, "HELD-ONE", "Held story", ("ONE",), status="dropped",
           approval="2026-11-20T12:00:00+00:00", drop_later=True)
    story_paths = tuple(f".factory/stories/{key}/story.json"
                        for key, *_ in (*stories, ("HELD-ONE", "Held story", ("ONE",), "")))
    _commit(repo, top, "Add stale idea list stories", force_paths=story_paths)

    no_hooks = top.parent / "idea-list-no-hooks"
    _merged_part(repo, top, "MERGED-OLD", "ONE")
    _publish_default(repo, top)

    def add_story_activity(key: str, when: str) -> None:
        repo.git("checkout", "-q", "-b", f"story/{key}", cwd=top)
        _write(repo, top, f"plans/{key}.md", _plan_doc(key, ("ONE",)) + "\nRecent branch work.\n")
        _commit(repo, top, f"Update {key}", when=when)
        repo.git("checkout", "-q", "main", cwd=top)

    add_story_activity("OLD-ONE", old)
    add_story_activity("OLD-TWO", old)
    add_story_activity("RECENT-ONE", recent)
    add_story_activity("DEFAULT-ONLY", older)

    # A default branch merge does not make old story work look recent.
    _write(repo, top, "default-branch-update.txt", "Default branch work\n")
    _commit(repo, top, "Update the default branch", when=now)
    _publish_default(repo, top)
    repo.git("fetch", "-q", "origin", cwd=top)
    repo.git("checkout", "-q", "story/DEFAULT-ONLY", cwd=top)
    repo.git("-c", f"core.hooksPath={no_hooks}", "merge", "--no-ff", "--no-edit", "origin/main", cwd=top)
    repo.git("checkout", "-q", "main", cwd=top)

    _merged_part(repo, top, "PARTIAL-ONE", "ONE", when=old)
    _write(repo, top, ".factory/fixes/old-fix.json", json.dumps({
        "kind": "fix", "why": "Fix an older issue", "done_when": "The issue is fixed",
        "branch": "fix/old-fix", "status": "started",
        "steps": [{"step": "start", "at": older}],
    }))
    repo.git("checkout", "-q", "-b", "fix/old-fix", cwd=top)
    _commit(repo, top, "Start the older fix", when=older,
            force_paths=(".factory/fixes/old-fix.json",))
    repo.git("checkout", "-q", "main", cwd=top)
    recent_fix = "2026-11-30T06:00:00+00:00"
    _write(repo, top, ".factory/fixes/recent-fix.json", json.dumps({
        "kind": "fix", "why": "Fix a recent issue", "done_when": "The recent issue is fixed",
        "branch": "fix/recent-fix", "status": "started",
        "steps": [{"step": "start", "at": recent_fix}],
    }))
    repo.git("checkout", "-q", "-b", "fix/recent-fix", cwd=top)
    _commit(repo, top, "Start the recent fix", when=recent_fix,
            force_paths=(".factory/fixes/recent-fix.json",))
    repo.git("checkout", "-q", "main", cwd=top)
    _publish_default(repo, top)

    real_git = shutil.which("git")
    assert real_git
    git_log = tmp_path / "git-processes.jsonl"
    if os.name == "nt":
        # Trace2 counts native Git starts without a .cmd shim changing Git's arguments.
        monkeypatch.setenv("GIT_TRACE2_EVENT", git_log.as_posix())
        monkeypatch.delenv("GIT_TRACE2_PARENT_SID", raising=False)

        def git_count() -> int:
            events = [json.loads(line) for line in git_log.read_text("utf-8").splitlines()] if git_log.exists() else []
            return sum(event.get("event") == "start" and "/" not in event.get("sid", "")
                       for event in events)
    else:
        shim = tmp_path / "git-shim"
        shim.mkdir()
        shim_git = shim / "git"
        shim_git.write_text(
            f"#!{sys.executable}\n"
            "import json, pathlib, subprocess, sys\n"
            f"log = pathlib.Path({json.dumps(git_log.as_posix())})\n"
            "with log.open('a', encoding='utf-8') as calls:\n"
            "    calls.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            f"sys.exit(subprocess.run([{json.dumps(real_git)}, *sys.argv[1:]]).returncode)\n",
            encoding="utf-8")
        shim_git.chmod(0o755)
        monkeypatch.setenv("PATH", os.pathsep.join((str(shim), os.environ["PATH"])))

        def git_count() -> int:
            return len(git_log.read_text("utf-8").splitlines()) if git_log.exists() else 0

    def state_snapshot() -> tuple[str, str, dict[str, bytes]]:
        states = top / ".factory"
        files = {path.relative_to(top).as_posix(): path.read_bytes()
                 for path in states.rglob("*") if path.is_file()}
        ideas = top / "plans/ideas.md"
        if ideas.is_file():
            files["plans/ideas.md"] = ideas.read_bytes()
        return (repo.git("status", "--porcelain", cwd=top),
                repo.git("for-each-ref", "--format=%(refname) %(objectname)", cwd=top), files)

    gh_log = repo.bin / "gh-calls.jsonl"

    def context() -> tuple[subprocess.CompletedProcess[str], int]:
        git_log.unlink(missing_ok=True)
        gh_log.unlink(missing_ok=True)
        result = repo.forge("hook", "context", cwd=top,
                            input=json.dumps(claude_payload("SessionStart", cwd=top)))
        return result, git_count()

    before = state_snapshot()
    hook, first_count = context()
    assert hook.returncode == 0, hook.stdout + hook.stderr
    assert first_count > 0
    assert not gh_log.exists() or not gh_log.read_text("utf-8").strip()
    lines = hook.stdout.splitlines()
    assert len(lines) <= 6, hook.stdout
    stale_lines = [line for line in lines if " has not moved for " in line]
    assert len(stale_lines) == 3, hook.stdout
    assert "2 more. Run forge next for the list." in lines, hook.stdout
    assert lines[0].startswith("Ideas: ") and lines[-1] == "Run forge next for the full picture.", hook.stdout
    stale_names = {line.split(" has not moved for ", 1)[0] for line in stale_lines}
    assert stale_names <= {
        "Four day approved story", "Another old approved story",
        "Story with a default branch update", "Partly merged story", "Fix an older issue",
    }
    assert "Recent approved story" not in "\n".join(stale_lines)
    assert "Fix a recent issue" not in "\n".join(stale_lines)
    assert "Held story" not in "\n".join(stale_lines)
    assert state_snapshot() == before

    shown = _next(repo, top)
    shown_lines = shown.splitlines()
    assert "Recent approved story is approved. Idle for 1 day." in shown_lines, shown
    assert "Fix a recent issue is in progress. Idle for 6 hours." in shown_lines, shown
    assert "Undated approved story is approved." in shown_lines, shown
    assert "Four day approved story is approved." in shown_lines, shown
    assert "Four day approved story has not moved for 4 days." in shown_lines, shown
    assert "Fix an older issue is in progress." in shown_lines, shown
    assert "Fix an older issue has not moved for 5 days." in shown_lines, shown
    assert "Held story is held for later." in shown_lines, shown
    assert ("Ask the owner: start, hold or drop? Start: forge task start OLD-ONE/ONE. "
            "Hold: forge story drop OLD-ONE --later. "
            'Drop: forge story drop OLD-ONE --because "<reason>".') in shown, shown
    partial_ask = next(line for line in shown.splitlines()
                       if line.startswith("Ask the owner:") and "PARTIAL-ONE" in line)
    assert 'Drop: forge story drop PARTIAL-ONE --because "<reason>".' in partial_ask
    assert "Merged and waiting for a release: Completed story waiting for a release." in shown, shown
    fix_ask = next(line for line in shown.splitlines()
                   if line.startswith("Ask the owner:") and "old-fix" in line)
    assert "Start: forge land old-fix." in fix_ask
    assert 'Hold: forge fix drop old-fix --because "The owner wants it later" then forge start ' in fix_ask
    assert 'Drop: forge fix drop old-fix --because "<reason>".' in fix_ask
    assert state_snapshot() == before

    finished = tuple(f".factory/stories/DONE-{number}/story.json" for number in range(40))
    for number, path in enumerate(finished):
        _write(repo, top, path, json.dumps({"key": f"DONE-{number}", "title": f"Finished {number}",
                                           "status": "done"}))
    _commit(repo, top, "Add finished stories", force_paths=finished)
    _publish_default(repo, top)
    after_finished = state_snapshot()
    hook_with_finished, second_count = context()
    assert hook_with_finished.returncode == 0, hook_with_finished.stdout + hook_with_finished.stderr
    assert second_count == first_count
    assert state_snapshot() == after_finished
