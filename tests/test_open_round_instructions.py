"""Command output recovers an open build and explains an edited plan's next read."""

import re
from pathlib import Path

import pytest

from test_builders_edits_need_no_new_read import BUILT, _passed
from test_tools_session_hold import Session
from test_workers_leave_settings_to_coordinator import client  # noqa: F401

pytestmark = pytest.mark.platform
STORY = "FIX-A-RETRY-REPORTS-THE-CLAUDE-PROCESS-BUT-H"


def test_1_retry_shows_the_open_round_brief_and_handback(client, monkeypatch, tmp_path):
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "without-claude-sdk"))
    item = "correct-spelling"
    made = client.forge("fix", "start", "Correct spelling", "--done", "Correct spelling",
                        "--kind", "mechanical")
    assert made.returncode == 0, made.stdout + made.stderr
    host = Session(client, tmp_path / "host", "claude-session")
    try:
        given = host.forge("work", item)
        assert given.returncode == 0, given.stdout + given.stderr
        brief = Path(re.search(r"Read (.+\.fresh\.md) and follow it", given.stdout)[1])
        handback = re.search(rf"(forge handback {item} --round (\d+))", given.stdout)
        assert brief.is_file()

        retry = host.forge("work", item)
        assert retry.returncode == 1 and "already running" in retry.stderr
        assert brief.as_posix() in retry.stderr
        assert f"{handback[1]} --subagent" in retry.stderr

        ended = host.forge("handback", item, "--round", handback[2], "--subagent", "builder",
                           input="Report: Corrected the spelling.")
        assert ended.returncode == 0, ended.stdout + ended.stderr
    finally:
        host.close()


def test_2_edit_explains_why_another_cold_read_starts(repo):
    _, doc = _passed(repo)
    doc.write_text(BUILT.replace("come back to it later.", "come back to it within a week."),
                   encoding="utf-8")

    read = repo.forge("read", "SHOP")
    assert read.returncode == 0, read.stdout + read.stderr
    notice = "plans/SHOP.md changed. It needs another cold read."
    assert notice in read.stdout, read.stdout
    assert read.stdout.index(notice) < read.stdout.index("SDK worker output")
