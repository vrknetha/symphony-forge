"""Batch land closes completed Claude handbacks and reports unfinished fixes."""

import re

from test_close import env  # noqa: F401
from test_queue_land_all import _fix, _reviews, _settings, client  # noqa: F401
from test_tools_session_hold import Session

STORY = "batch-land-checks-the-item-s-status-but"


def test_1_batch_closes_both_claude_handbacks_and_reports_one_left_out(client, monkeypatch, tmp_path):
    _settings(client, tools="claude", workers="claude", merge="human")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    data = tmp_path / "no-sdk"
    data.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    _fix(client, monkeypatch, "unfinished", 1, {}, status="started", scope=["unfinished.py"])
    host = Session(client.repo, tmp_path / "host", "claude-session")
    try:
        for day, item in enumerate(("first", "second"), 2):
            where = _fix(client, monkeypatch, item, day, {}, status="started", scope=[f"{item}.py"])
            started = host.forge("work", item)
            assert started.returncode == 0, started.stdout + started.stderr
            round_number = re.search(r"--round (\d+)", started.stdout)
            assert round_number, started.stdout + started.stderr
            client.commit(where, f"{item}.py", "value = 1\n", f"Complete {item}")
            handed = host.forge("handback", item, "--round", round_number[1], "--subagent", f"worker-{item}",
                                input="Report: The fix is complete.")
            assert handed.returncode == 0, handed.stdout + handed.stderr
        done = host.forge("land", "first", "second", "unfinished")
    finally:
        host.close()
    assert done.returncode == 0, done.stdout + done.stderr
    lines = done.stdout.splitlines()
    for item in ("first", "second"):
        assert f"{item}: Closing {item}." in lines, done.stdout
        assert _reviews(client, item) == 1, done.stdout
    assert "Left out unfinished: its builder is not done yet." in lines, done.stdout
    assert "Ready to merge (2)" in lines[-1] and lines[-1].endswith("Left out (1): unfinished"), done.stdout
