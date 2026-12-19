import json
import os
import shlex
import subprocess
import sys
import uuid
from contextlib import contextmanager

import pytest

from test_close import env
from test_doctor_fix import _pr_page, _prs

pytestmark = pytest.mark.platform

STORY = "FIX-TEST-OUTPUT-GROWS-WITHOUT-A-SIZE-LIMIT-A"


def _command(env, script):
    repo = env.repo
    command = subprocess.list2cmdline([sys.executable, "run_tests.py"]) if sys.platform == "win32" else (
        shlex.join([sys.executable, "run_tests.py"])
    )
    repo.write("run_tests.py", script)
    path = repo.path / "forge.toml"
    repo.write("forge.toml", path.read_text("utf-8") + f"\nfast_test = {json.dumps(command)}\n")
    repo.git("add", "forge.toml", "run_tests.py")
    repo.git("commit", "-m", "Set the test command")
    repo.git("push", "origin", "main")


@contextmanager
def _held_guard(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as guard:
        if os.name == "nt":
            import msvcrt

            guard.seek(0, 2)
            if guard.tell() == 0:
                guard.write(b"\0")
                guard.flush()
            guard.seek(0)
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                yield
            finally:
                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(guard, fcntl.LOCK_UN)


def test_1_noisy_run_keeps_a_bounded_log_tail_while_running(env):
    repo = env.repo
    _command(env, """
import subprocess
import time
from pathlib import Path

folder = Path(subprocess.check_output(["git", "rev-parse", "--git-common-dir"],
                                     text=True).strip()) / "forge"
print("start of noisy run")
for _ in range(8192):
    print("x " * 384)
print("end of noisy run", flush=True)
deadline = time.monotonic() + 30
while time.monotonic() < deadline:
    log = next(folder.glob("test-*.log"))
    with log.open("rb") as stream:
        stream.seek(-64, 2)
        if b"end of noisy run" in stream.read():
            Path("live-log-size").write_text(str(stream.tell()))
            raise SystemExit(1)
raise SystemExit("Forge did not write the tail during the run")
""")
    result = repo.forge("test")
    log, = (repo.path / ".git" / "forge").glob("test-*.log")
    assert result.returncode == 1 and "end of noisy run" in result.stdout
    assert int((repo.path / "live-log-size").read_text()) <= 4 * 1024 * 1024
    assert b"start of noisy run" not in log.read_bytes()


@pytest.mark.parametrize("finish", ["confirmed merge", "removed worktree", "removed cached worktree"])
def test_2_finished_item_loses_its_test_logs_and_results(env, gh, monkeypatch, finish):
    repo = env.repo
    _command(env, 'print("test output")\n')
    folder = repo.path / ".git" / "forge"
    assert repo.forge("test").returncode == 0
    default_log, = folder.glob("test-*.log")
    item, checkout = env.start_fix()
    for _ in range(2):
        result = repo.forge("test", cwd=checkout)
        assert result.returncode == 0, result.stdout + result.stderr
    logs = set(folder.glob("test-*.log")) - {default_log}
    assert len(logs) == 2
    results = folder / f"test-results-{item}.txt"
    assert results.is_file()
    kept_results = None

    if finish == "removed cached worktree":
        monkeypatch.setenv("FORGE_GROUPS", "1")
        passed = repo.forge("test", "--change", cwd=checkout)
        assert passed.returncode == 0, passed.stdout + passed.stderr
        kept_results = results
        logs_before = set(folder.glob("test-*.log"))
        item, checkout = env.start("cached", "fix/cached", ".factory/fixes/cached.json",
                                   {"kind": "fix", "done_when": "The readme opens with a greeting"},
                                   {"app.py": "print('hello')\n"})
        cached = repo.forge("test", "--change", cwd=checkout)
        assert cached.returncode == 0, cached.stdout + cached.stderr
        assert "already passed on this machine" in cached.stdout
        assert set(folder.glob("test-*.log")) == logs_before
        logs = set()
        results = folder / f"test-results-{item}.txt"
        assert results.is_file()

    replay = folder / f"replay-results-{item}.txt"
    if finish != "removed cached worktree":
        # A prior close left this result after replaying the tests on the old code.
        replay.write_text("failed tests/test_greeting.py::test_greeting\n", encoding="utf-8")

    if finish == "confirmed merge":
        (checkout / "notes.md").write_text("Keep these notes\n", encoding="utf-8")
        page = _pr_page((f"fix/{item}", repo.git("rev-parse", "HEAD", cwd=checkout), "MERGED"))
        _prs(gh, stdout=page.replace('""', json.dumps("<!-- forge:begin -->\n<!-- forge:end -->")))
        draft = folder / f"pr-body-{item}.md"
        worktree_guard = folder / f"worktree-{item.casefold()}.guard"
        draft.write_text("old pull request draft\n", encoding="utf-8")
        worktree_guard.write_text("idle guard\n", encoding="utf-8")
    else:
        repo.git("worktree", "remove", str(checkout))
    result = repo.forge("next")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not results.exists()
    assert not replay.exists()
    assert all(not log.exists() for log in logs)
    assert default_log.exists()
    if kept_results is not None:
        assert kept_results.is_file()
    if finish == "confirmed merge":
        # Confirmed merges save verified local files under .git/forge/recovery/ and remove the worktree.
        assert not checkout.exists()
        copies = list((folder / "recovery" / item).glob("saved-*"))
        assert len(copies) == 1
        repo.git("fetch", "-q", str(copies[0] / "snapshot.bundle"), "refs/recovery/worktree")
        assert repo.git("show", "FETCH_HEAD:notes.md") == "Keep these notes"
        assert env.gh_calls("pr", "edit", "7", "--body-file")
        assert not draft.exists()
        assert not worktree_guard.exists()


def test_3_finished_story_part_cleanup_keeps_active_work_and_retries_a_held_guard(env, gh):
    repo = env.repo
    item, checkout = env.start_task()
    active, active_checkout = env.start(
        "active-fix", "fix/active-fix", ".factory/fixes/active-fix.json",
        {"kind": "fix", "why": "Keep active work", "done_when": "The active work remains"},
        {"active.py": "print('active')\n"},
    )
    folder = repo.path / ".git" / "forge"

    def artifacts(name):
        flattened = name.replace("/", "-")
        if "/" in name:
            family, key = "task", name.split("/", 1)
            thread = folder / "threads" / family / key[0] / key[1]
        else:
            thread = folder / "threads" / "fix" / name
        run_id = str(uuid.uuid4())
        conversation = f"thread-{flattened}"
        paths = [
            folder / f"work-{flattened}.log",
            folder / f"pr-body-{flattened}.md",
            folder / f"review-{flattened}.json",
            folder / f"review-{run_id}.log",
            thread.with_suffix(".json"),
            thread.with_suffix(".log"),
            thread.with_suffix(".lock"),
            thread.with_suffix(".guard"),
        ]
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix == ".json":
                path.write_text("{}\n", encoding="utf-8")
            elif path.suffix == ".log" and path.name == thread.with_suffix(".log").name:
                path.write_text(json.dumps({"conversation": conversation, "turn": "turn-1"}) + "\n",
                                encoding="utf-8")
            elif path.suffix == ".lock" and name == item:
                with subprocess.Popen([sys.executable, "-c", "pass"]) as dead:
                    assert dead.wait(timeout=10) == 0
                path.write_text(json.dumps({"pid": dead.pid}) + "\n", encoding="utf-8")
            elif path.suffix == ".lock":
                path.write_text("{}\n", encoding="utf-8")
            else:
                path.write_text("unused item data\n", encoding="utf-8")
        history = folder / "events.jsonl"
        with history.open("a", encoding="utf-8") as events:
            events.write(json.dumps({"id": run_id, "item": name, "event": "run start",
                                     "kind": "review", "at": "2026-10-04T08:59:00Z"}) + "\n")
            events.write(json.dumps({"id": str(uuid.uuid4()), "item": name, "event": "run end",
                                     "run_id": run_id, "kind": "review",
                                     "at": "2026-10-04T09:00:00Z"}) + "\n")
        worktree_guard = folder / f"worktree-{flattened.casefold()}.guard"
        worktree_guard.write_text("idle guard\n", encoding="utf-8")
        paths.extend((worktree_guard, folder / f"test-results-{flattened}.txt"))
        paths[-1].write_text("test results\n", encoding="utf-8")
        return (paths, thread.with_suffix(".guard"), thread.with_suffix(".json"),
                thread.with_suffix(".log"), thread.with_suffix(".lock"))

    finished_paths, finished_guard, finished_record, finished_thread_log, finished_lock = artifacts(item)
    active_paths, active_guard, _, _, _ = artifacts(active)
    old_work = folder / "work-old-fix.log"
    old_work.touch()
    old_guard = folder / "worktree-old-fix.guard"
    old_guard.touch()
    lease = folder / "worktree-old-fix.1234.checkout.use"
    with (folder / "events.jsonl").open("a", encoding="utf-8") as events:
        events.write(json.dumps({"id": str(uuid.uuid4()), "item": "old-fix", "event": "item finished",
                                 "at": "2026-10-04T09:01:00Z"}) + "\n")
    head = repo.git("rev-parse", f"task/{item.replace('/', '-')}")
    _prs(gh, (f"task/{item.replace('/', '-')}", head, "MERGED"),
         (f"fix/{active}", repo.git("rev-parse", "HEAD", cwd=active_checkout), "OPEN"))
    repo.git("worktree", "lock", str(checkout))
    try:
        with _held_guard(finished_guard), _held_guard(lease):
            deferred = repo.forge("next", timeout=30)
            assert lease.exists() and old_guard.exists() and old_work.exists()

        assert deferred.returncode == 0, deferred.stdout + deferred.stderr
        assert all(path.is_file() for path in (finished_guard, finished_lock, finished_thread_log))
        assert finished_record.is_file()
        assert all(not path.exists() for path in finished_paths
                   if path not in (finished_guard, finished_lock, finished_record, finished_thread_log))
        assert all(path.is_file() for path in active_paths)
        assert active_guard.is_file()
        assert active_checkout.is_dir()

        retried = repo.forge("next", timeout=30)
        assert retried.returncode == 0, retried.stdout + retried.stderr
        assert not lease.exists() and not old_guard.exists() and not old_work.exists()
        assert not finished_guard.exists()
        assert not finished_lock.exists()
        assert not finished_thread_log.exists()
        assert finished_record.is_file()
        assert all(not path.exists() for path in finished_paths
                   if path not in (finished_record, finished_guard, finished_thread_log, finished_lock))
        assert all(path.is_file() for path in active_paths)
        assert active_checkout.is_dir()
    finally:
        repo.git("worktree", "unlock", str(checkout))

    cleaned = repo.forge("next", timeout=30)

    assert cleaned.returncode == 0, cleaned.stdout + cleaned.stderr
    assert not checkout.exists()
    assert finished_record.is_file()
    assert all(path.is_file() for path in active_paths)
    assert active_checkout.is_dir()
