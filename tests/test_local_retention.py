"""Normal commands limit shared history without losing live work."""
import json
import os
import subprocess
import sys

import pytest

from test_codex_worker import NOW, _codex_repo, _lines, _sent

pytestmark = pytest.mark.platform
STORY = "FORGE-LOCAL-RETENTION-1"
MIB = 1024 * 1024


def test_1_next_rotates_event_and_thread_history_twice_and_keeps_board_and_resume(
        repo, monkeypatch, sdk_data, claude_session, gh):
    checkout, calls = _codex_repo(repo, monkeypatch, sdk_data)
    built = repo.forge("work", "BOARD/PAGE")
    assert built.returncode == 0, built.stdout + built.stderr
    folder = repo.path / ".git" / "forge"
    history = folder / "events.jsonl"
    turns = folder / "threads" / "read" / "OLD.log"
    turns.parent.mkdir(exist_ok=True)
    old_output = folder / "review-old-review.log"
    old_output.write_text("Finished before upgrade", encoding="utf-8")
    keep = [folder / "review-unowned.log", folder / "work-OLD-PART-ONE.log",
            folder / "work-missing.log", folder / "events.guard"]
    for path in keep:
        path.touch()

    def event(name, identity, **fields):
        return json.dumps({"event": name, "id": identity, "item": "BOARD/PAGE",
                           "at": NOW, "round": 1, "kind": "review", **fields}) + "\n"

    with subprocess.Popen([sys.executable, "-c", "pass"]) as exited:
        assert exited.wait(timeout=30) == 0
    with history.open("a", encoding="utf-8") as out:
        out.write(event("run start", "old-review", item="old-fix"))
        out.write(event("run end", "old-end", item="old-fix", run_id="old-review"))
        out.write(event("item finished", "done", item="old-fix"))
        out.write(event("item finished", "part", item="OLD/PART-ONE"))
        out.write(event("note", "other-part", item="OLD-PART/ONE"))
        out.write(event("run start", "gone", process={"pid": exited.pid}))
        out.write(event("run start", "live", process={"pid": os.getpid()}))
        out.write(event("worker question", "asked", item="other", question="Continue?"))
    progress = folder / "progress" / "live.json"
    progress.parent.mkdir(exist_ok=True)
    padding = "x" * 65536
    for index in range(2):
        run = f"run-{index}"
        with history.open("a", encoding="utf-8") as out:
            out.write(event("run start", run, kind="work"))
            for n in range(257):
                out.write(event("note", f"old-{index}-{n}", item="older", text=padding))
        if not index:
            update = json.loads(event("progress", "step", kind="progress", run_id="live",
                                      step="reviewing", _position=[history.stat().st_size, 1]))
            progress.write_text(json.dumps({"round": 1, "progress": update}), encoding="utf-8")
        with history.open("a", encoding="utf-8") as out:
            out.write(event("run end", f"end-{index}", kind="work", run_id=run, outcome="completed"))
            out.write('{"partial":')
        with turns.open("a", encoding="utf-8") as out:
            for n in range(65):
                out.write(json.dumps({"turn": f"{index}-{n}", "text": padding}) + "\n")
        result = repo.forge("next", "--offline", cwd=checkout)
        assert result.returncode == 0, result.stdout + result.stderr
        assert not old_output.exists()
        assert all(path.exists() for path in keep)
        assert history.stat().st_size <= 16 * MIB
        assert turns.stat().st_size <= 4 * MIB
        assert _lines(turns)[-1]["turn"] == f"{index}-64"
        rows = _lines(history)
        ids = [row["id"] for row in rows]
        assert "asked" in ids and "gone" in ids
        assert ids.index("live") < ids.index("step") < ids.index(f"end-{index}")
        assert ids.index(run) < ids.index(f"end-{index}")
        assert f"old-{index}-256" in ids and f"old-{index}-0" not in ids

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
    assert not list(folder.glob("events.jsonl.*")) and not list(turns.parent.glob("OLD.log.*"))
