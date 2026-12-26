"""File queue ordering: declared vs actual paths, unknown scope, priority, and dispatch checks."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import _install
from test_close import env  # noqa: F401 -- pytest fixture import
from test_start_sorts_ideas import _back, _fix, _offer, _signed_off, intake, land  # noqa: F401 -- pytest fixture imports
from test_task import story

STORY = "FORGE-FILEQUEUE-1"
pytestmark = pytest.mark.platform


def _configure(repo, extra: str = ""):
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\n{extra}')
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


def test_4_fix_without_known_scope_does_not_block_unrelated_work_until_it_edits_a_shared_file(repo):
    from test_worker import calls, install_claude

    log = install_claude(repo)
    _configure(
        repo,
        'workers = "claude"\n'
        'models.build = { model = "sonnet", effort = "medium" }\n'
        'models.lite = { model = "sonnet", effort = "medium" }\n',
    )
    doc = _single_task_doc("Task A", "A", "`app.py`")
    story(repo, doc=doc, approved=doc, key="STORA")
    _set_story_approval_time(repo, "STORA", "2026-01-01T09:00:00+00:00")

    started_a = repo.forge("task", "start", "STORA/A")
    assert started_a.returncode == 0, started_a.stdout + started_a.stderr

    # A fix with no declared scope or edits yet does not wait on unknown files.
    fix_res = repo.forge("fix", "start", "Check unknown scope", "--done", "Fixed it")
    assert fix_res.returncode == 0, fix_res.stdout + fix_res.stderr
    assert "unknown files" not in fix_res.stdout + fix_res.stderr
    assert repo.git("branch", "--list", "fix/check-unknown-scope")
    fix_tree = Path(fix_res.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    # Mark the local fix as stalled in working (no code edits yet) and also add a
    # remote-only teammate split fix with no code edits yet on origin.
    fix_state = fix_tree / ".factory/fixes/check-unknown-scope.json"
    state_data = json.loads(fix_state.read_text(encoding="utf-8"))
    state_data["status"] = "working"
    fix_state.write_text(json.dumps(state_data, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", ".factory/fixes/check-unknown-scope.json"], cwd=fix_tree, check=True)
    subprocess.run(["git", "commit", "-qm", "Stall local fix without edits"], cwd=fix_tree, check=True)

    remote_fix = repo.forge("fix", "start", "Teammate split fix", "--done", "Split follow-up")
    assert remote_fix.returncode == 0, remote_fix.stdout + remote_fix.stderr
    assert "waiting for" not in remote_fix.stdout + remote_fix.stderr
    remote_tree = Path(remote_fix.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    subprocess.run(["git", "push", "-q", "origin", "fix/teammate-split-fix"], cwd=remote_tree, check=True)
    repo.git("worktree", "remove", "--force", str(remote_tree))
    repo.git("branch", "-D", "fix/teammate-split-fix")

    # After STORA/A merges, neither the stalled local fix nor the remote-only fix
    # blocks reporting, starting, or dispatching an unrelated approved story task.
    repo.git("merge", "-q", "--no-ff", "-m", "Merge STORA/A", "task/STORA-A")
    repo.git("push", "-q", "origin", "main")

    doc_b = _single_task_doc("Task B", "B", "`other.py`")
    story(repo, doc=doc_b, approved=doc_b, key="STORB")
    _set_story_approval_time(repo, "STORB", "2099-01-01T12:00:00+00:00")

    shown = repo.forge("next")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    assert "unknown files" not in shown.stdout

    started_b = repo.forge("task", "start", "STORB/B")
    assert started_b.returncode == 0, started_b.stdout + started_b.stderr
    assert "unknown files" not in started_b.stdout + started_b.stderr
    assert repo.git("branch", "--list", "task/STORB-B")
    tree_b = Path(started_b.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    work_b = repo.forge("work", "STORB/B", cwd=tree_b)
    assert work_b.returncode == 0, work_b.stdout + work_b.stderr
    assert "unknown files" not in work_b.stdout + work_b.stderr
    assert any(Path(call["cwd"]).resolve() == tree_b.resolve() for call in calls(log))

    # A fix with a declared scope blocks overlapping later work even before code edits.
    state_data["scope"] = ["declared_only.py"]
    fix_state.write_text(json.dumps(state_data, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", ".factory/fixes/check-unknown-scope.json"], cwd=fix_tree, check=True)
    subprocess.run(["git", "commit", "-qm", "Declare scope on fix"], cwd=fix_tree, check=True)

    doc_d = _single_task_doc("Task D", "D", "`declared_only.py`")
    story(repo, doc=doc_d, approved=doc_d, key="STORD")
    _set_story_approval_time(repo, "STORD", "2099-01-01T12:30:00+00:00")
    started_d = repo.forge("task", "start", "STORD/D")
    assert started_d.returncode == 1, started_d.stdout + started_d.stderr
    assert "STORD/D is waiting for check-unknown-scope on declared_only.py." in started_d.stderr

    # Once the local fix actually edits a file, actual paths block overlapping later work.
    (fix_tree / "shared.py").write_text("FIXED = True\n", encoding="utf-8")
    subprocess.run(["git", "add", "shared.py"], cwd=fix_tree, check=True)
    subprocess.run(["git", "commit", "-qm", "Edit shared.py"], cwd=fix_tree, check=True)

    doc_c = _single_task_doc("Task C", "C", "`shared.py`")
    story(repo, doc=doc_c, approved=doc_c, key="STORC")
    _set_story_approval_time(repo, "STORC", "2099-01-01T13:00:00+00:00")
    started_c = repo.forge("task", "start", "STORC/C")
    assert started_c.returncode == 1, started_c.stdout + started_c.stderr
    assert "STORC/C is waiting for check-unknown-scope on shared.py." in started_c.stderr


def _prepare_story_approval(repo, key: str, doc: str, *, when: str | None = None) -> Path:
    story(repo, doc=doc, approved=None, key=key)
    repo.git("checkout", "-q", f"story/{key}")
    blob = repo.git("rev-parse", f"HEAD:plans/{key}.md")
    repo.write(
        f"plans/{key}.read.md",
        f"---\nread_hash: {blob}\nround: 1\npassed: true\n---\n## Round 1\n\nNo findings.\n",
    )
    repo.git("add", f"plans/{key}.read.md")
    repo.git("commit", "-qm", "Cold read passes")
    repo.git("push", "-q", "origin", f"story/{key}")
    story_tree = repo.path.parent / f"story-{key}"
    repo.git("checkout", "-q", "main")
    repo.git("worktree", "add", "-q", str(story_tree), f"story/{key}")
    return story_tree


def _approve_via_hook(repo, story_tree: Path, doc: str, event_id: str, monkeypatch=None, when: str | None = None):
    if monkeypatch is not None and when is not None:
        monkeypatch.setenv("FORGE_NOW", when)
    payload = {
        "hook_event_name": "PostToolUse",
        "tool_name": "ExitPlanMode",
        "session_id": f"sess-{event_id}",
        "tool_use_id": event_id,
        "cwd": str(story_tree),
        "tool_input": {"plan": doc},
        "tool_response": {"status": "completed", "plan": doc, "isAgent": False},
    }
    return repo.forge("hook", "approval", input=json.dumps(payload), cwd=story_tree)


def test_5_approval_records_wait_without_blocking_approval(repo):
    _configure(repo)
    doc_a = _single_task_doc("Task A", "A", "`shared.py`")
    story(repo, doc=doc_a, approved=doc_a, key="STORA")
    assert repo.forge("task", "start", "STORA/A").returncode == 0

    doc_b = _single_task_doc("Task B", "B", "`shared.py`")
    story_tree = _prepare_story_approval(repo, "STORB", doc_b)
    approved = _approve_via_hook(repo, story_tree, doc_b, "evt-1")
    assert approved.returncode == 0, approved.stdout + approved.stderr
    assert "Recorded the approval of Task B." in approved.stdout
    assert "STORB/B is waiting for STORA/A on shared.py." in approved.stdout
    state = json.loads((story_tree / ".factory/stories/STORB/story.json").read_text(encoding="utf-8"))
    assert state["status"] == "approved"


def test_6_fix_recorded_scope_compares_against_actual_paths(intake):
    repo, top, *_ = intake
    _signed_off(intake)
    doc = _single_task_doc("Task A", "A", "`declared.py`")
    parts = dict(re.findall(r"^## ([^\n]+)\n(.*?)(?=^## |\Z)", doc, re.M | re.S))
    both = f"{parts['What changes for you'].strip()}\n{parts['Done when'].strip()}"
    state = {"status": "approved", "approval": {
        "by": "Ravi", "at": "2026-09-25T10:00:00+00:00",
        "hash": hashlib.sha256(both.encode("utf-8")).hexdigest()}}
    subprocess.run(["git", "checkout", "-qb", "story/STORA"], cwd=top, check=True)
    (top / "plans").mkdir(parents=True, exist_ok=True)
    (top / "plans/STORA.md").write_text(doc, encoding="utf-8")
    state_path = top / ".factory/stories/STORA/story.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=top, check=True)
    subprocess.run(["git", "commit", "-qm", "Approve STORA"], cwd=top, check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "story/STORA"], cwd=top, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=top, check=True)

    started = repo.forge("task", "start", "STORA/A", cwd=top)
    assert started.returncode == 0, started.stdout + started.stderr
    tree_a = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    # Change actual.py only, leaving declared.py untouched.
    _commit_file(tree_a, "actual.py", "ACTUAL = 1\n")

    overlapping = _back(intake, _offer(intake, "Touch actual file"), _fix("Touch actual file") + "\nFile: actual.py")
    assert overlapping.returncode == 0, overlapping.stdout + overlapping.stderr
    assert "touch-actual-file is waiting for STORA/A on actual.py." in overlapping.stdout

    unused = _back(intake, _offer(intake, "Touch unused declared"), _fix("Touch unused declared") + "\nFile: declared.py")
    assert unused.returncode == 0, unused.stdout + unused.stderr
    assert "waiting for" not in unused.stdout

    disjoint = _back(intake, _offer(intake, "Touch disjoint file"), _fix("Touch disjoint file") + "\nFile: other.py")
    assert disjoint.returncode == 0, disjoint.stdout + disjoint.stderr
    assert "waiting for" not in disjoint.stdout


def test_7_unstarted_approved_stories_and_siblings_order_at_approval(repo, monkeypatch):
    _configure(repo)
    doc_first = _single_task_doc("First story", "ONE", "`shared.py`")
    first_tree = _prepare_story_approval(repo, "FIRST", doc_first)
    res_first = _approve_via_hook(repo, first_tree, doc_first, "evt-first", monkeypatch, "2026-01-01T10:00:00+00:00")
    assert res_first.returncode == 0, res_first.stdout + res_first.stderr
    assert "waiting for" not in res_first.stdout

    doc_second = (
        "# Second story\n\n"
        "## What changes for you\n\n"
        "Second story ships.\n\n"
        "Design: none (no screen)\n\n"
        "## Why\n\n"
        "Need second story.\n\n"
        "## Done when\n\n"
        "1. First part works.\n"
        "2. Second part works.\n\n"
        "## Tasks\n\n"
        "| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |\n"
        "|---|---|---|---|---|---|---|---|\n"
        "| ONE | First part | First part | 1 | `shared.py` | none | none | no |\n"
        "| TWO | Second part | Second part | 2 | `sibling.py` | none | ONE | no |\n"
        "| THREE | Third part | Third part | 2 | `sibling.py` | none | TWO | no |\n\n"
        "New moving parts: none\n\n"
        "## Risks\n\n"
        "Risks: none\n"
    )
    second_tree = _prepare_story_approval(repo, "SECOND", doc_second)
    res_second = _approve_via_hook(repo, second_tree, doc_second, "evt-second", monkeypatch, "2026-01-01T10:05:00+00:00")
    assert res_second.returncode == 0, res_second.stdout + res_second.stderr
    assert "SECOND/ONE is waiting for FIRST/ONE on shared.py." in res_second.stdout
    assert "SECOND/THREE is waiting for SECOND/TWO on sibling.py." in res_second.stdout

    # Starting SECOND/ONE before unstarted approved FIRST/ONE must wait and name forge task start (not close).
    blocked = repo.forge("task", "start", "SECOND/ONE")
    assert blocked.returncode == 1, blocked.stdout + blocked.stderr
    assert "SECOND/ONE is waiting for FIRST/ONE on shared.py." in blocked.stderr
    assert "Next: forge task start FIRST/ONE" in blocked.stderr
    assert "forge close FIRST/ONE" not in blocked.stderr

    # Unstarted fix blocker (no story slash) falls back to forge next rather than forge task start or close.
    source = Path(__file__).resolve().parents[1] / "src"
    probe = subprocess.run(
        [sys.executable, "-c",
         "from forge import file_queue; "
         "assert file_queue.next_step(file_queue.QueueWait('SECOND/ONE', 'unstarted-fix', 'shared.py', 'waiting', blocker_started=False)) == 'forge next'"],
        env={**__import__("os").environ, "PYTHONPATH": str(source)}, capture_output=True, text=True, timeout=15,
    )
    assert probe.returncode == 0, probe.stderr

    # Moving SECOND/ONE ahead of unstarted FIRST/ONE via forge next --move unblocks it across next, start, and work.
    moved = repo.forge("next", "--move", "SECOND/ONE", "--before", "FIRST/ONE")
    assert moved.returncode == 0, moved.stdout + moved.stderr
    assert "Waiting." not in moved.stdout, moved.stdout
    queue = repo.forge("next", "--queue")
    assert queue.returncode == 0, queue.stdout + queue.stderr
    second_line = next(line for line in queue.stdout.splitlines() if "[SECOND/ONE]" in line)
    first_line = next(line for line in queue.stdout.splitlines() if "[FIRST/ONE]" in line)
    assert "Can start now" in second_line, queue.stdout
    assert "Waiting" in first_line, queue.stdout

    started = repo.forge("task", "start", "SECOND/ONE")
    assert started.returncode == 0, started.stdout + started.stderr
    second_tree = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    from test_worker import calls, install_claude
    log = install_claude(repo)
    _configure(
        repo,
        'workers = "claude"\n'
        'models.build = { model = "sonnet", effort = "medium" }\n'
        'models.lite = { model = "sonnet", effort = "medium" }\n',
    )

    # Moving unstarted FIRST/ONE back ahead while SECOND/ONE has no changes refuses forge work with forge task start.
    moved_first = repo.forge("next", "--move", "FIRST/ONE", "--before", "SECOND/ONE")
    assert moved_first.returncode == 0, moved_first.stdout + moved_first.stderr
    work_blocked = repo.forge("work", "SECOND/ONE", cwd=second_tree)
    assert work_blocked.returncode == 1, work_blocked.stdout + work_blocked.stderr
    assert "SECOND/ONE is waiting for FIRST/ONE on shared.py." in work_blocked.stderr
    assert "Next: forge task start FIRST/ONE" in work_blocked.stderr
    assert "forge close FIRST/ONE" not in work_blocked.stderr

    # Move SECOND/ONE ahead, mark it actively building (status = working) with zero code changes,
    # then move unstarted FIRST/ONE ahead of it: both forge next --move and forge task start must
    # keep FIRST/ONE blocked behind the building item.
    moved_ahead = repo.forge("next", "--move", "SECOND/ONE", "--before", "FIRST/ONE")
    assert moved_ahead.returncode == 0, moved_ahead.stdout + moved_ahead.stderr
    second_state_path = second_tree / ".factory/stories/SECOND/tasks/ONE.json"
    orig_state = json.loads(second_state_path.read_text(encoding="utf-8"))
    second_state_path.write_text(json.dumps({**orig_state, "status": "working"}, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", ".factory/stories/SECOND/tasks/ONE.json"], cwd=second_tree, check=True)
    subprocess.run(["git", "commit", "-qm", "Mark SECOND/ONE building without edits"], cwd=second_tree, check=True)
    moved_while_building = repo.forge("next", "--move", "FIRST/ONE", "--before", "SECOND/ONE")
    assert moved_while_building.returncode == 0, moved_while_building.stdout + moved_while_building.stderr
    assert "Waiting." in moved_while_building.stdout, moved_while_building.stdout
    queue_building = repo.forge("next", "--queue")
    assert queue_building.returncode == 0, queue_building.stdout + queue_building.stderr
    first_building_line = next(line for line in queue_building.stdout.splitlines() if "[FIRST/ONE]" in line)
    assert "Waiting" in first_building_line, queue_building.stdout
    blocked_by_building = repo.forge("task", "start", "FIRST/ONE")
    assert blocked_by_building.returncode == 1, blocked_by_building.stdout + blocked_by_building.stderr
    assert "FIRST/ONE is waiting for SECOND/ONE on shared.py." in blocked_by_building.stderr
    assert "Next: forge close SECOND/ONE" in blocked_by_building.stderr

    # Restore SECOND/ONE to started, move it back ahead of FIRST/ONE, and verify forge work dispatches.
    second_state_path.write_text(json.dumps(orig_state, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", ".factory/stories/SECOND/tasks/ONE.json"], cwd=second_tree, check=True)
    subprocess.run(["git", "commit", "-qm", "Restore SECOND/ONE to started"], cwd=second_tree, check=True)
    moved_again = repo.forge("next", "--move", "SECOND/ONE", "--before", "FIRST/ONE")
    assert moved_again.returncode == 0, moved_again.stdout + moved_again.stderr
    work_second = repo.forge("work", "SECOND/ONE", cwd=second_tree)
    assert work_second.returncode == 0, work_second.stdout + work_second.stderr
    assert any(Path(call["cwd"]).resolve() == second_tree.resolve() for call in calls(log))

    # Once SECOND/ONE has real code changes, moving unstarted FIRST/ONE ahead cannot cut in front,
    # and the refusal suggests forge close SECOND/ONE because SECOND/ONE is now started.
    _commit_file(second_tree, "shared.py", "SECOND = 1\n", "Edit shared.py in SECOND/ONE")
    moved_back = repo.forge("next", "--move", "FIRST/ONE", "--before", "SECOND/ONE")
    assert moved_back.returncode == 0, moved_back.stdout + moved_back.stderr
    still_blocked = repo.forge("task", "start", "FIRST/ONE")
    assert still_blocked.returncode == 1, still_blocked.stdout + still_blocked.stderr
    assert "FIRST/ONE is waiting for SECOND/ONE on shared.py." in still_blocked.stderr
    assert "Next: forge close SECOND/ONE" in still_blocked.stderr


def test_8_stacked_child_dispatch_allows_parent_and_blocks_unrelated(env):
    from test_stack_start import configured, reviewed, start

    repo = configured(env)
    reviewed(env)
    child_tree, started = start(repo, "C")
    assert "on top of STACK/A" in started.stdout

    # Dispatch check must honor the validated saved stack relationship with STACK/A.
    work_on_parent = repo.forge("work", "STACK/C", cwd=child_tree)
    assert "waiting for STACK/A" not in work_on_parent.stderr

    # An unrelated overlapping fix that already changed app.py still blocks dispatch.
    fix_res = repo.forge("fix", "start", "Unrelated app fix", "--done", "Fixed app")
    assert fix_res.returncode == 0, fix_res.stdout + fix_res.stderr
    fix_line = next(line for line in fix_res.stdout.splitlines() if line.startswith("Started fix "))
    fix_tree = Path(fix_line.rsplit(" in ", 1)[1])
    _commit_file(fix_tree, "app.py", "FIX = 1\n")

    work_blocked = repo.forge("work", "STACK/C", cwd=child_tree)
    assert work_blocked.returncode == 1, work_blocked.stdout + work_blocked.stderr
    assert "STACK/C is waiting for unrelated-app-fix on app.py." in work_blocked.stderr


def test_9_unregistered_fix_branch_does_not_block_queue(repo):
    _configure(repo)
    repo.git("checkout", "-qb", "fix/login")
    _commit_file(repo.path, "app.py", "LOGIN = 1\n", "Unregistered branch change")
    repo.git("push", "-q", "origin", "fix/login")
    repo.git("checkout", "-q", "main")

    doc = _single_task_doc("Task A", "A", "`app.py`")
    story(repo, doc=doc, approved=doc, key="STORA")
    started = repo.forge("task", "start", "STORA/A")
    assert started.returncode == 0, started.stdout + started.stderr
    tree_a = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    work_res = repo.forge("work", "STORA/A", cwd=tree_a)
    assert "waiting for login" not in work_res.stderr


def test_10_merging_main_excludes_unrelated_changes_from_task_scope(repo):
    _configure(repo)
    doc_a = _single_task_doc("First task", "ONE", "`declared.py`")
    doc_b = _single_task_doc("Second task", "TWO", "`unrelated.py`")
    doc_c = _single_task_doc("Third task", "THREE", "`declared.py`")
    story(repo, doc=doc_a, approved=doc_a, key="FIRST")
    story(repo, doc=doc_b, approved=doc_b, key="SECOND")
    story(repo, doc=doc_c, approved=doc_c, key="THIRD")
    _set_story_approval_time(repo, "FIRST", "2026-01-01T09:00:00+00:00")
    _set_story_approval_time(repo, "SECOND", "2026-01-01T10:00:00+00:00")
    _set_story_approval_time(repo, "THIRD", "2026-01-01T11:00:00+00:00")

    started_a = repo.forge("task", "start", "FIRST/ONE")
    assert started_a.returncode == 0, started_a.stdout + started_a.stderr
    tree_a = Path(started_a.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    # Another change lands on main touching unrelated.py, and FIRST/ONE merges main.
    _commit_file(repo.path, "unrelated.py", "OTHER = 1\n", "Land unrelated change")
    repo.git("push", "-q", "origin", "main")
    subprocess.run(["git", "fetch", "-q", "origin", "main"], cwd=tree_a, check=True)
    subprocess.run(["git", "merge", "-q", "--no-edit", "origin/main"], cwd=tree_a, check=True)

    # Merged main's unrelated.py must NOT block SECOND/TWO.
    started_b = repo.forge("task", "start", "SECOND/TWO")
    assert started_b.returncode == 0, started_b.stdout + started_b.stderr

    # And merged main must NOT replace FIRST/ONE's declared.py scope.
    blocked_c = repo.forge("task", "start", "THIRD/THREE")
    assert blocked_c.returncode == 1, blocked_c.stdout + blocked_c.stderr
    assert "THIRD/THREE is waiting for FIRST/ONE on declared.py." in blocked_c.stderr


def test_11_failed_origin_refresh_holds_dispatch(repo, gh, monkeypatch):
    gh.respond("pr", "list", stdout="[]")
    _configure(repo)
    doc = _single_task_doc("Task A", "A", "`app.py`")
    story(repo, doc=doc, approved=doc, key="STORA")
    started = repo.forge("task", "start", "STORA/A")
    assert started.returncode == 0, started.stdout + started.stderr
    tree_a = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    # Fail only the dispatch `git fetch -q origin` refresh after task.require_active's earlier fetch passes.
    real_git = shutil.which("git")
    assert real_git is not None
    counter = repo.path.parent / "fetch-count"
    counter.write_text("0", encoding="utf-8")
    fail_at = repo.path.parent / "fetch-fail-at"
    fail_at.write_text("1", encoding="utf-8")
    _install(
        repo.bin,
        "git",
        f"#!{sys.executable}\n"
        "import os, pathlib, sys\n"
        "args = sys.argv[1:]\n"
        'if args == ["fetch", "-q", "origin"]:\n'
        f"    count_file = pathlib.Path({str(counter)!r})\n"
        f"    limit = int(pathlib.Path({str(fail_at)!r}).read_text(encoding='utf-8'))\n"
        '    n = int(count_file.read_text(encoding="utf-8"))\n'
        '    count_file.write_text(str(n + 1), encoding="utf-8")\n'
        "    if n >= limit:\n"
        '        sys.stderr.write("fatal: origin unreachable\\n")\n'
        "        sys.exit(128)\n"
        f"os.execv({real_git!r}, [{real_git!r}, *args])\n",
    )

    work_res = repo.forge("work", "STORA/A", cwd=tree_a)
    assert work_res.returncode == 1, work_res.stdout + work_res.stderr
    assert "Forge could not refresh origin before starting STORA/A" in work_res.stderr
    assert "fatal: origin unreachable" in work_res.stderr

    counter.write_text("0", encoding="utf-8")
    fail_at.write_text("2", encoding="utf-8")
    result_file = repo.path.parent / "land-refresh.result"
    monkeypatch.setenv("FORGE_RUNNER", "1")
    monkeypatch.setenv("_FORGE_LAND_RESULT", json.dumps([str(result_file), "STORA/A"]))
    land_res = repo.forge("land", "STORA/A", cwd=tree_a)
    assert land_res.returncode == 0, land_res.stdout + land_res.stderr
    assert "Forge could not refresh origin before starting STORA/A" in land_res.stdout
    outcome = json.loads(result_file.read_text(encoding="utf-8"))
    assert outcome[2] == "wait" and outcome[3] == "network"


def test_12_removed_story_part_branch_does_not_block_queue(repo, gh):
    from test_worker import calls, install_claude

    gh.respond("pr", "list", stdout="[]")
    log = install_claude(repo)
    _configure(
        repo,
        'workers = "claude"\n'
        'models.build = { model = "sonnet", effort = "medium" }\n'
        'models.lite = { model = "sonnet", effort = "medium" }\n',
    )
    story_doc = (
        "# Two parts\n\n"
        "## What changes for you\n\n"
        "Two parts ship.\n\n"
        "Design: none (no screen)\n\n"
        "## Why\n\n"
        "Need this change.\n\n"
        "## Done when\n\n"
        "1. Kept part works.\n"
        "2. Removed part works.\n\n"
        "## Tasks\n\n"
        "| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |\n"
        "|---|---|---|---|---|---|---|---|\n"
        "| KEEP | Kept part | Kept part | 1 | `keep.py` | none | none | no |\n"
        "| GONE | Removed part | Removed part | 2 | `gone.py` | none | none | no |\n\n"
        "New moving parts: none\n\n"
        "## Risks\n\n"
        "Risks: none\n"
    )
    story(repo, doc=story_doc, approved=story_doc, key="STORA")
    started = repo.forge("task", "start", "STORA/GONE")
    assert started.returncode == 0, started.stdout + started.stderr
    gone_tree = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    # Update the authoritative story plan so GONE is removed from its Tasks table.
    updated_doc = _single_task_doc("Two parts", "KEEP", "`keep.py`")
    repo.git("checkout", "-q", "story/STORA")
    repo.write("plans/STORA.md", updated_doc)
    state_rel = ".factory/stories/STORA/story.json"
    state = json.loads((repo.path / state_rel).read_text(encoding="utf-8"))
    parts = dict(re.findall(r"^## ([^\n]+)\n(.*?)(?=^## |\Z)", updated_doc, re.M | re.S))
    both = f"{parts['What changes for you'].strip()}\n{parts['Done when'].strip()}"
    state["approval"]["hash"] = hashlib.sha256(both.encode("utf-8")).hexdigest()
    repo.write(state_rel, json.dumps(state, indent=2) + "\n")
    repo.git("add", "plans/STORA.md", state_rel)
    repo.git("commit", "-qm", "Remove GONE from STORA")
    repo.git("push", "-q", "origin", "story/STORA")
    repo.git("checkout", "-q", "main")

    # 1. Retained empty branch/worktree for the removed part must not block fix start or dispatch.
    fix_res = repo.forge("fix", "start", "Fix after removed part", "--done", "Fixed it")
    assert fix_res.returncode == 0, fix_res.stdout + fix_res.stderr
    assert "waiting for STORA/GONE" not in fix_res.stdout + fix_res.stderr
    fix_line = next(line for line in fix_res.stdout.splitlines() if line.startswith("Started fix "))
    fix_slug = fix_line.split()[2]
    fix_tree = Path(fix_line.rsplit(" in ", 1)[1])
    # Touch gone.py (the removed part's declared scope, disjoint from STORA/KEEP's keep.py)
    # so dispatch tests whether STORA/GONE still blocks it rather than unstarted STORA/KEEP.
    _commit_file(fix_tree, "gone.py", "FIXED = 1\n", "Fix gone.py")
    work_fix = repo.forge("work", fix_slug, cwd=fix_tree)
    assert work_fix.returncode == 0, work_fix.stdout + work_fix.stderr
    assert "waiting for STORA/GONE" not in work_fix.stdout + work_fix.stderr
    assert any(Path(call["cwd"]).resolve() == fix_tree.resolve() for call in calls(log))

    # Drop the fix so scenario 2 tests only the removed part with committed edits.
    dropped = repo.forge("fix", "drop", fix_slug, "--because", "Isolate scenario 2")
    assert dropped.returncode == 0, dropped.stdout + dropped.stderr

    # 2. Retained branch/worktree with committed edits for the removed part must also not block.
    _commit_file(gone_tree, "shared.py", "GONE = 1\n", "Obsolete edit on removed part")
    subprocess.run(["git", "push", "-q", "origin", "task/STORA-GONE"], cwd=gone_tree, check=True)
    doc_c = _single_task_doc("Task C", "C", "`shared.py`")
    story(repo, doc=doc_c, approved=doc_c, key="STORC")
    started_c = repo.forge("task", "start", "STORC/C")
    assert started_c.returncode == 0, started_c.stdout + started_c.stderr
    assert "waiting for STORA/GONE" not in started_c.stdout + started_c.stderr
    tree_c = Path(started_c.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    work_c = repo.forge("work", "STORC/C", cwd=tree_c)
    assert work_c.returncode == 0, work_c.stdout + work_c.stderr
    assert "waiting for STORA/GONE" not in work_c.stdout + work_c.stderr
    assert any(Path(call["cwd"]).resolve() == tree_c.resolve() for call in calls(log))


def test_13_main_red_repair_fix_is_not_blocked_by_overlapping_item(repo):
    from test_worker import calls, install_claude

    log = install_claude(repo)
    _configure(
        repo,
        'workers = "claude"\n'
        'models.build = { model = "sonnet", effort = "medium" }\n'
        'models.lite = { model = "sonnet", effort = "medium" }\n',
    )
    blocker = repo.forge("fix", "start", "Earlier overlapping fix", "--done", "Fixed earlier")
    assert blocker.returncode == 0, blocker.stdout + blocker.stderr
    blocker_line = next(line for line in blocker.stdout.splitlines() if line.startswith("Started fix "))
    blocker_tree = Path(blocker_line.rsplit(" in ", 1)[1])
    (blocker_tree / "shared.py").write_text("BLOCKER = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "shared.py"], cwd=blocker_tree, check=True)
    subprocess.run(["git", "commit", "-qm", "Edit shared.py in earlier fix"], cwd=blocker_tree, check=True)

    repair_why = "The default branch fails these tests: tests/test_broken.py::test_example"
    repair = repo.forge("fix", "start", repair_why, "--done", "These tests pass on the default branch")
    assert repair.returncode == 0, repair.stdout + repair.stderr
    assert "waiting for earlier-overlapping-fix" not in repair.stdout + repair.stderr
    repair_line = next(line for line in repair.stdout.splitlines() if line.startswith("Started fix "))
    repair_slug = repair_line.split()[2]
    repair_tree = Path(repair_line.rsplit(" in ", 1)[1])
    (repair_tree / "shared.py").write_text("REPAIR = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "shared.py"], cwd=repair_tree, check=True)
    subprocess.run(["git", "commit", "-qm", "Edit shared.py in main-red repair"], cwd=repair_tree, check=True)

    work_res = repo.forge("work", repair_slug, cwd=repair_tree)
    assert work_res.returncode == 0, work_res.stdout + work_res.stderr
    assert "waiting for earlier-overlapping-fix" not in work_res.stdout + work_res.stderr
    assert any(Path(call["cwd"]).resolve() == repair_tree.resolve() for call in calls(log))


def test_14_start_commit_with_source_edit_still_blocks_overlap(repo):
    _configure(repo)
    repo.write("app.py", "APP = 1\n")
    repo.git("add", "app.py")
    repo.git("commit", "-qm", "Seed app.py")
    repo.git("push", "-q", "origin", "main")

    doc_a = _single_task_doc("Task A", "A", "`declared.py`")
    doc_b = _single_task_doc("Task B", "B", "`app.py`")
    story(repo, doc=doc_a, approved=doc_a, key="STORA")
    story(repo, doc=doc_b, approved=doc_b, key="STORB")
    _set_story_approval_time(repo, "STORA", "2026-01-01T09:00:00+00:00")
    _set_story_approval_time(repo, "STORB", "2026-01-01T10:00:00+00:00")

    started_a = repo.forge("task", "start", "STORA/A")
    assert started_a.returncode == 0, started_a.stdout + started_a.stderr
    tree_a = Path(started_a.stdout.splitlines()[0].rsplit(" in ", 1)[1])

    # Amend the start commit so it both creates the state record and modifies app.py.
    (tree_a / "app.py").write_text("APP = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tree_a, check=True)
    subprocess.run(["git", "commit", "--amend", "--no-edit", "-q"], cwd=tree_a, check=True)
    subprocess.run(["git", "push", "--force-with-lease", "-q", "origin", "task/STORA-A"], cwd=tree_a, check=True)

    blocked_b = repo.forge("task", "start", "STORB/B")
    assert blocked_b.returncode == 1, blocked_b.stdout + blocked_b.stderr
    assert "STORB/B is waiting for STORA/A on app.py." in blocked_b.stderr


def test_15_branch_without_merge_base_still_blocks_overlap(repo):
    _configure(repo)
    doc_a = _single_task_doc("Task A", "A", "`declared.py`")
    doc_b = _single_task_doc("Task B", "B", "`shared.py`")
    story(repo, doc=doc_a, approved=doc_a, key="STORA")
    story(repo, doc=doc_b, approved=doc_b, key="STORB")
    _set_story_approval_time(repo, "STORA", "2026-01-01T09:00:00+00:00")
    _set_story_approval_time(repo, "STORB", "2026-01-01T10:00:00+00:00")

    # Create an unrelated root (no merge-base with main) for task/STORA-A that changes shared.py.
    orphan = repo.path.parent / "orphan-task-a"
    repo.git("worktree", "add", "--detach", "-q", str(orphan))
    subprocess.run(["git", "checkout", "--orphan", "task/STORA-A"], cwd=orphan, check=True)
    subprocess.run(["git", "rm", "-rfq", "."], cwd=orphan, check=True)
    state_rel = orphan / ".factory/stories/STORA/tasks/A.json"
    state_rel.parent.mkdir(parents=True, exist_ok=True)
    state_rel.write_text(json.dumps({"branch": "task/STORA-A", "status": "working", "round": 1}), encoding="utf-8")
    (orphan / "shared.py").write_text("SHARED = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=orphan, check=True)
    subprocess.run(["git", "commit", "-qm", "Orphan start changing shared.py"], cwd=orphan, check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "task/STORA-A"], cwd=orphan, check=True)

    blocked_b = repo.forge("task", "start", "STORB/B")
    assert blocked_b.returncode == 1, blocked_b.stdout + blocked_b.stderr
    assert "STORB/B is waiting for STORA/A on shared.py." in blocked_b.stderr
