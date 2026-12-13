"""Normal commands limit shared history without losing live work."""
import json
import os
import subprocess
import sys

import pytest

from test_codex_worker import NOW, _codex_repo, _lines, _sent
from test_close import env  # noqa: F401  # Fixture for land.
from test_land import land  # noqa: F401  # Isolated runner repository.
from test_lanes_agents import make_work
from test_runner_recovers_by_itself import _runner, _runner_exited, _wait_for, runner_cleanup  # noqa: F401  # Stop children.

pytestmark = pytest.mark.platform
STORY = "FORGE-LOCAL-RETENTION-1"
MIB = 1024 * 1024


def _fill_runner(folder, index):
    path = folder / "runner.log"
    with path.open("ab") as log:
        log.write(b"discard\n" + b"x" * (4 * MIB) + b"\n")
        log.write(f"recent {index}\nlatest {index}\npartial".encode())
    return path


def test_1_next_rotates_event_and_thread_history_twice_and_keeps_board_and_resume(
        repo, monkeypatch, sdk_data, claude_session, gh):
    checkout, calls = _codex_repo(repo, monkeypatch, sdk_data)
    built = repo.forge("work", "BOARD/PAGE")
    assert built.returncode == 0, built.stdout + built.stderr
    folder = repo.path / ".git" / "forge"
    history = folder / "events.jsonl"
    threads = folder / "threads"
    thread_logs = [
        (threads / "read" / "OLD.log", {"conversation": "thr-old-read"}),
        (threads / "story" / "OLD-STORY.log", {"claude": {"id": "thr-old-story", "checkout": str(checkout)}}),
        (threads / "fix" / "idle-fix.log", {"conversation": "thr-idle-fix"}),
    ]
    for path, record in thread_logs:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_suffix(".json").write_text(json.dumps(record), encoding="utf-8")
    old_output = folder / "review-old-review.log"
    old_output.write_text("Finished before upgrade", encoding="utf-8")
    keep = [folder / "review-unowned.log", folder / "review-earlier.log", folder / "work-OLD-PART-ONE.log",
            folder / "work-missing.log", folder / "events.guard"]
    for path in keep:
        path.touch()

    def event(name, identity, **fields):
        return json.dumps({"event": name, "id": identity, "item": "BOARD/PAGE",
                           "at": NOW, "round": 1, "kind": "review", **fields},
                          separators=(",", ":")) + "\n"

    with subprocess.Popen([sys.executable, "-c", "pass"]) as exited:
        assert exited.wait(timeout=30) == 0
    with history.open("a", encoding="utf-8") as out:
        out.write(event("run start", "old-review", item="old-fix"))
        out.write(event("run end", "old-end", item="old-fix", run_id="old-review"))
        out.write(event("owner wait start", "old-merge-wait", item="old-fix", reason="merge"))
        out.write(event("item finished", "done", item="old-fix"))
        out.write(event("item finished", "part", item="OLD/PART-ONE"))
        out.write(event("note", "other-part", item="OLD-PART/ONE"))
        out.write(event("run start", "earlier", item="still-open"))
        out.write(event("run end", "earlier-end", item="still-open", run_id="earlier", outcome="completed"))
        out.write(event("owner wait start", "open-merge-wait", item="still-open", reason="merge"))
        out.write(event("run start", "gone", process={"pid": exited.pid}))
        out.write(event("run start", "live", process={"pid": os.getpid()}))
        out.write(event("worker question", "asked", item="other", question="Continue?"))
    progress = folder / "progress" / "live.json"
    progress.parent.mkdir(exist_ok=True)
    # Repeat with small compact rows so even one missed recovery record can overflow the limit.
    for index, width in enumerate((65536, 160)):
        run = f"run-{index}"
        event_padding = "x" * width
        sample = event("note", f"old-{index}-00000", item="older", text=event_padding)
        note_count = 16 * MIB // len(sample.encode("utf-8")) + 1
        with history.open("a", encoding="utf-8") as out:
            out.write(event("run start", run, kind="work"))
            for n in range(note_count):
                out.write(event("note", f"old-{index}-{n:05d}", item="older",
                                text=event_padding))
        if not index:
            update = json.loads(event("progress", "step", kind="progress", run_id="live",
                                      step="reviewing", text="p" * 300, _position=[history.stat().st_size, 1]))
            progress.write_text(json.dumps({"round": 1, "progress": update}), encoding="utf-8")
        with history.open("a", encoding="utf-8") as out:
            out.write(event("run end", f"end-{index}", kind="work", run_id=run, outcome="completed"))
            out.write('{"partial":')
        for path, record in thread_logs:
            with path.open("a", encoding="utf-8") as out:
                for n in range(65):
                    out.write(json.dumps({**record, "turn": f"{index}-{n}", "text": "x" * 65536}) + "\n")
        runner = _fill_runner(folder, index)
        result = repo.forge("next", "--offline", cwd=checkout)
        assert result.returncode == 0, result.stdout + result.stderr
        assert runner.read_bytes() == f"recent {index}\nlatest {index}\n".encode()
        assert not list(folder.glob("runner.log.*"))
        assert not old_output.exists()
        assert all(path.exists() for path in keep)
        assert history.stat().st_size <= 16 * MIB
        for path, record in thread_logs:
            assert path.stat().st_size <= 4 * MIB
            latest = _lines(path)[-1]
            assert latest["turn"] == f"{index}-64"
            assert {key: latest[key] for key in record} == record
            assert json.loads(path.with_suffix(".json").read_text(encoding="utf-8")) == record
        rows = _lines(history)
        ids = [row["id"] for row in rows]
        assert "asked" in ids and "gone" in ids
        assert "old-merge-wait" not in ids and "open-merge-wait" in ids
        assert ids.index("earlier") < ids.index("earlier-end")
        assert ids.index("live") < ids.index("step") < ids.index(f"end-{index}")
        assert ids.index(run) < ids.index(f"end-{index}")
        assert f"old-{index}-{note_count - 1:05d}" in ids
        assert f"old-{index}-00000" not in ids

    gh.respond("pr", "list", stdout="[]")
    board = repo.forge("board", "--json")
    assert board.returncode == 0, board.stderr
    activity = [e["line"] for e in json.loads(board.stdout)["events"] if e["item"] == "BOARD/PAGE"]
    assert "Worker started" in activity and "Worker finished" in activity
    assert not any(e.get("run_id") == "live" and e["event"] == "run end" for e in _lines(history))
    with history.open("a", encoding="utf-8") as out:
        out.write(event("run end", "last", run_id="live", outcome="completed"))
    progress.unlink()
    resumed = repo.forge("work", "BOARD/PAGE")
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert _sent(calls, "thread/resume")[-1]["threadId"] == "thr-stub-1"
    again = repo.forge("board", "--json")
    assert again.returncode == 0, again.stderr
    ends = [row for row in _lines(history) if row["event"] == "run end"]
    assert [row["outcome"] for row in ends if row.get("run_id") == "gone"] == ["interrupted"]
    assert [row["outcome"] for row in ends if row.get("run_id") == "live"] == ["completed"]
    assert not list(folder.glob("events.jsonl.*"))
    assert all(not list(path.parent.glob(f"{path.stem}.log.*")) for path, _ in thread_logs)


def test_2_running_runner_limits_all_histories_without_another_command(land, tmp_path, monkeypatch):
    item, name = make_work(land.repo, "Hold pass")
    (tmp_path / name / "unfinished.txt").write_text("work in progress", encoding="utf-8")
    folder = land.repo.path / ".git/forge"
    gate = tmp_path / "hold"
    _runner(land, tmp_path, monkeypatch, f"""
if _s.argv[1:] == ['land', {item!r}] and _o.environ.get('FORGE_RUNNER'):
    gate = _p.Path({gate.as_posix()!r})
    gate.touch()
    deadline = _t.monotonic() + 90
    while gate.exists() and _t.monotonic() < deadline:
        _t.sleep(0.05)
""")
    _wait_for(gate.exists)
    thread = folder / "threads/read/OLD.log"
    thread.parent.mkdir(parents=True, exist_ok=True)
    events = folder / "events.jsonl"
    try:
        for index in range(2):
            for path, limit in ((thread, 4), (events, 16)):
                with path.open("ab") as out:
                    out.write(b'{"event":"note","text":"' + b"x" * (limit * MIB) + b'"}\n')
                    out.write(json.dumps({"event": "note", "id": f"latest-{index}"}).encode() + b"\n")
            runner = _fill_runner(folder, index)
            _wait_for(lambda: runner.stat().st_size <= 4 * MIB and thread.stat().st_size <= 4 * MIB
                      and events.stat().st_size <= 16 * MIB)
            assert f"latest {index}" in runner.read_text("utf-8")
            for path in (thread, events):
                assert any(row.get("id") == f"latest-{index}" for row in _lines(path))
    finally:
        gate.unlink(missing_ok=True)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)
