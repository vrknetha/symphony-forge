"""File queue ordering: declared vs actual paths, unknown scope, priority, and dispatch checks."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from test_task import story

STORY = "FORGE-FILEQUEUE-1"


def _configure(repo):
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\n')
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Configure current release")
    repo.git("push", "-q", "origin", "main")


def _commit_file(folder: Path, rel: str, content: str, message: str = "Change file") -> None:
    path = folder / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", rel], cwd=folder, check=True)
    subprocess.run(["git", "commit", "-qm", message], cwd=folder, check=True)


def _single_task_doc(title: str, task_id: str, scope: str, after: str = "none") -> str:
    return (
        f"# {title}\n\n"
        "## What changes for you\n\n"
        f"{title} ships.\n\n"
        "Design: none (no screen)\n\n"
        "## Why\n\n"
        "Need this change.\n\n"
        "## Done when\n\n"
        "1. The change works.\n\n"
        "## Tasks\n\n"
        "| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |\n"
        "|---|---|---|---|---|---|---|---|\n"
        f"| {task_id} | {title} | {title} | 1 | {scope} | none | {after} | no |\n\n"
        "New moving parts: none\n\n"
        "## Risks\n\n"
        "Risks: none\n"
    )


def _set_story_approval_time(repo, key: str, when: str) -> None:
    rel = f".factory/stories/{key}/story.json"
    repo.git("checkout", "-q", f"story/{key}")
    state = json.loads((repo.path / rel).read_text(encoding="utf-8"))
    state["approval"]["at"] = when
    (repo.path / rel).write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    repo.git("add", rel)
    repo.git("commit", "-qm", f"Set approval time for {key}")
    repo.git("push", "-q", "origin", f"story/{key}")
    repo.git("checkout", "-q", "main")


def test_1_unused_declared_path_stops_blocking_and_actual_path_starts_blocking(repo):
    _configure(repo)
    first_doc = _single_task_doc("First task", "ONE", "`shared.py`, `only_a.py`")
    second_doc = _single_task_doc("Second task", "TWO", "`shared.py`")
    story(repo, doc=first_doc, approved=first_doc, key="FIRST")
    story(repo, doc=second_doc, approved=second_doc, key="SECOND")

    started = repo.forge("task", "start", "FIRST/ONE")
    assert started.returncode == 0, started.stdout + started.stderr
    first_tree = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    # Before FIRST/ONE makes changes, its declared scope blocks SECOND/TWO.
    blocked = repo.forge("task", "start", "SECOND/TWO")
    assert blocked.returncode == 1, blocked.stdout + blocked.stderr
    assert "SECOND/TWO is waiting for FIRST/ONE on shared.py." in blocked.stderr

    # Once FIRST/ONE actually changes only only_a.py, unused shared.py stops blocking.
    _commit_file(first_tree, "only_a.py", "A = 1\n")
    unblocked = repo.forge("task", "start", "SECOND/TWO")
    assert unblocked.returncode == 0, unblocked.stdout + unblocked.stderr
    second_tree = Path(unblocked.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    # Third task declaring other.py is blocked as soon as SECOND/TWO actually touches other.py.
    third_doc = _single_task_doc("Third task", "THREE", "`other.py`")
    story(repo, doc=third_doc, approved=third_doc, key="THIRD")
    _commit_file(second_tree, "other.py", "O = 1\n")
    now_blocked = repo.forge("task", "start", "THIRD/THREE")
    assert now_blocked.returncode == 1, now_blocked.stdout + now_blocked.stderr
    assert "THIRD/THREE is waiting for SECOND/TWO on other.py." in now_blocked.stderr


def test_2_worktree_edits_renames_deletes_new_files_and_test_file_overlap(repo):
    _configure(repo)
    repo.write("old.py", "OLD = 1\n")
    repo.write("del.py", "DEL = 1\n")
    repo.write("tests/test_shared.py", "def test_ok(): pass\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Seed files")
    repo.git("push", "-q", "origin", "main")

    doc_a = _single_task_doc("Task A", "A", "`unrelated_a.py`")
    doc_b = _single_task_doc("Task B", "B", "`unrelated_b.py`")
    doc_c = _single_task_doc("Task C", "C", "`old.py`")
    doc_d = _single_task_doc("Task D", "D", "`new.py`")
    doc_e = _single_task_doc("Task E", "E", "`del.py`")
    doc_f = _single_task_doc("Task F", "F", "`fresh.py`")
    story(repo, doc=doc_a, approved=doc_a, key="STORA")
    story(repo, doc=doc_b, approved=doc_b, key="STORB")
    for key, doc in (("STORC", doc_c), ("STORD", doc_d), ("STORE", doc_e), ("STORF", doc_f)):
        story(repo, doc=doc, approved=doc, key=key)

    a_start = repo.forge("task", "start", "STORA/A")
    b_start = repo.forge("task", "start", "STORB/B")
    assert a_start.returncode == 0 and b_start.returncode == 0
    tree_a = Path(a_start.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    tree_b = Path(b_start.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    # Staged rename (both sides), unstaged delete, new untracked file, shared test file, excluded plan file.
    subprocess.run(["git", "mv", "old.py", "new.py"], cwd=tree_a, check=True)
    (tree_a / "del.py").unlink()
    (tree_a / "fresh.py").write_text("FRESH = 1\n", encoding="utf-8")
    (tree_a / "tests/test_shared.py").write_text("def test_ok(): assert 1\n", encoding="utf-8")
    (tree_a / "plans/ignored.md").write_text("plan\n", encoding="utf-8")
    (tree_b / "tests/test_shared.py").write_text("def test_ok(): assert 2\n", encoding="utf-8")

    # Both items modifying the same test file blocks STORB/B at dispatch.
    wait_b = repo.forge("work", "STORB/B", cwd=tree_b)
    assert wait_b.returncode == 1, wait_b.stdout + wait_b.stderr
    assert "STORB/B is waiting for STORA/A on tests/test_shared.py." in wait_b.stderr

    # Both sides of rename, delete, and new untracked file block new overlapping starts.
    for key, task_id, path in (
        ("STORC", "C", "old.py"),
        ("STORD", "D", "new.py"),
        ("STORE", "E", "del.py"),
        ("STORF", "F", "fresh.py"),
    ):
        res = repo.forge("task", "start", f"{key}/{task_id}")
        assert res.returncode == 1, res.stdout + res.stderr
        assert f"{key}/{task_id} is waiting for STORA/A on {path}." in res.stderr


def test_3_remote_only_branch_overlap_stops_work_and_land_dispatch(repo, gh, monkeypatch):
    gh.respond("pr", "list", stdout="[]")
    _configure(repo)
    doc_a = _single_task_doc("Task A", "A", "`src/shared.py`")
    doc_b = _single_task_doc("Task B", "B", "`src/shared.py`")
    story(repo, doc=doc_a, approved=doc_a, key="ALPHA")
    story(repo, doc=doc_b, approved=doc_b, key="BETA")
    _set_story_approval_time(repo, "ALPHA", "2026-01-01T10:00:00+00:00")
    _set_story_approval_time(repo, "BETA", "2026-01-01T09:00:00+00:00")

    started = repo.forge("task", "start", "BETA/B")
    assert started.returncode == 0, started.stdout + started.stderr
    beta_tree = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    # Publish a remote-only branch ALPHA/A that already changed src/shared.py after BETA/B started.
    other = repo.path.parent / "other-clone"
    repo.git("clone", "-q", str(repo.path.parent / "remote.git"), str(other))
    subprocess.run(["git", "config", "user.email", "other@example.com"], cwd=other, check=True)
    subprocess.run(["git", "config", "user.name", "Other"], cwd=other, check=True)
    subprocess.run(["git", "checkout", "-qb", "task/ALPHA-A", "origin/story/ALPHA"], cwd=other, check=True)
    state_rel = ".factory/stories/ALPHA/tasks/A.json"
    _commit_file(other, state_rel, json.dumps({"status": "started", "branch": "task/ALPHA-A"}), "Start ALPHA/A")
    _commit_file(other, "src/shared.py", "SHARED = 1\n", "Change shared file")
    subprocess.run(["git", "push", "-q", "origin", "task/ALPHA-A"], cwd=other, check=True)

    # forge work must refresh refs and hold dispatch with waiting for ALPHA/A on src/shared.py.
    work_res = repo.forge("work", "BETA/B", cwd=beta_tree)
    assert work_res.returncode == 1, work_res.stdout + work_res.stderr
    assert "BETA/B is waiting for ALPHA/A on src/shared.py." in work_res.stderr

    # forge land must also return the wait before close (and publish wait/dependency under FORGE_RUNNER).
    result_file = repo.path.parent / "land.result"
    monkeypatch.setenv("FORGE_RUNNER", "1")
    monkeypatch.setenv("_FORGE_LAND_RESULT", json.dumps([str(result_file), "BETA/B"]))
    land_res = repo.forge("land", "BETA/B", cwd=beta_tree)
    assert land_res.returncode == 0, land_res.stdout + land_res.stderr
    assert "BETA/B is waiting for ALPHA/A on src/shared.py." in land_res.stdout
    outcome = json.loads(result_file.read_text(encoding="utf-8"))
    assert outcome[2] == "wait" and outcome[3] == "dependency" and outcome[4] == "ALPHA/A"


def test_4_fix_unknown_scope_waits_behind_and_holds_later_work(repo):
    _configure(repo)
    doc = _single_task_doc("Task A", "A", "`app.py`")
    story(repo, doc=doc, approved=doc, key="STORA")
    _set_story_approval_time(repo, "STORA", "2026-01-01T09:00:00+00:00")

    started_a = repo.forge("task", "start", "STORA/A")
    assert started_a.returncode == 0, started_a.stdout + started_a.stderr

    # Register a fix with unknown scope: it is still recorded and prints the wait message.
    fix_res = repo.forge("fix", "start", "Check unknown scope", "--done", "Fixed it")
    assert fix_res.returncode == 0, fix_res.stdout + fix_res.stderr
    assert "waiting for STORA/A on unknown files." in fix_res.stdout
    assert repo.git("branch", "--list", "fix/check-unknown-scope")

    # After STORA/A merges, the unknown-scope fix is at the front and holds later work via forge work.
    repo.git("merge", "-q", "--no-ff", "-m", "Merge STORA/A", "task/STORA-A")
    repo.git("push", "-q", "origin", "main")

    # Start a later task with a different scope and confirm dispatch holds behind the unknown-scope fix.
    doc_b = _single_task_doc("Task B", "B", "`other.py`")
    story(repo, doc=doc_b, approved=doc_b, key="STORB")
    _set_story_approval_time(repo, "STORB", "2099-01-01T12:00:00+00:00")
    started_b = repo.forge("task", "start", "STORB/B")
    assert started_b.returncode == 0, started_b.stdout + started_b.stderr
    tree_b = Path(started_b.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    blocked_b = repo.forge("work", "STORB/B", cwd=tree_b)
    assert blocked_b.returncode == 1, blocked_b.stdout + blocked_b.stderr
    assert "STORB/B is waiting for check-unknown-scope on unknown files." in blocked_b.stderr


def test_5_approval_records_wait_without_blocking_approval(repo):
    _configure(repo)
    doc_a = _single_task_doc("Task A", "A", "`shared.py`")
    story(repo, doc=doc_a, approved=doc_a, key="STORA")
    assert repo.forge("task", "start", "STORA/A").returncode == 0

    doc_b = _single_task_doc("Task B", "B", "`shared.py`")
    story(repo, doc=doc_b, approved=None, key="STORB")
    # Put a passing cold-read note on story/STORB so forge hook approval accepts it.
    repo.git("checkout", "-q", "story/STORB")
    blob = repo.git("rev-parse", "HEAD:plans/STORB.md")
    repo.write(
        "plans/STORB.read.md",
        f"---\nread_hash: {blob}\nround: 1\npassed: true\n---\n## Round 1\n\nNo findings.\n",
    )
    repo.git("add", "plans/STORB.read.md")
    repo.git("commit", "-qm", "Cold read passes")
    repo.git("push", "-q", "origin", "story/STORB")
    story_tree = repo.path.parent / "story-STORB"
    repo.git("checkout", "-q", "main")
    repo.git("worktree", "add", "-q", str(story_tree), "story/STORB")

    payload = {
        "hook_event_name": "PostToolUse",
        "tool_name": "ExitPlanMode",
        "session_id": "sess-1",
        "tool_use_id": "evt-1",
        "cwd": str(story_tree),
        "tool_input": {"plan": doc_b},
        "tool_response": {"status": "completed", "plan": doc_b, "isAgent": False},
    }
    approved = repo.forge("hook", "approval", input=json.dumps(payload), cwd=story_tree)
    assert approved.returncode == 0, approved.stdout + approved.stderr
    assert "Recorded the approval of Task B." in approved.stdout
    assert "STORB/B is waiting for STORA/A on shared.py." in approved.stdout
    state = json.loads((story_tree / ".factory/stories/STORB/story.json").read_text(encoding="utf-8"))
    assert state["status"] == "approved"
