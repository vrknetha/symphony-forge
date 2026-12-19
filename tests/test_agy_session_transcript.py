"""Antigravity approvals must come from the active app data directory."""
import os

import pytest

from test_agy_chat_approval import _answer, _chat, _event, _message, _question, _silent

STORY = "forge-looks-only-in-the-default-transcri"


@pytest.mark.platform
@pytest.mark.parametrize("configured", [False, True], ids=["default", "configured"])
def test_1_approval_with_duration_requires_the_session_transcript(repo, monkeypatch, tmp_path, configured):
    monkeypatch.delenv("ANTIGRAVITY_APP_DATA_DIR", raising=False)
    _, _, log = _chat(repo, monkeypatch, tmp_path)
    if configured:
        data = tmp_path / "T3 Code"
        monkeypatch.setenv("ANTIGRAVITY_APP_DATA_DIR", str(data))
        # A valid approval in the default directory is no longer authoritative.
        _silent(repo, _event(repo, log, 0, "review", _question(), _answer("Approve plan")))
        log = data / "brain/chat/.system_generated/logs/transcript_full.jsonl"
        log.parent.mkdir(parents=True)

    answer = _answer("Approve plan")
    answer["content"] = answer["content"].replace("A1:", "Duration: 7s\nA1:")
    outside = tmp_path / log.name
    event = _event(repo, outside, 3, "review", _question(), answer)
    _silent(repo, event)
    if os.name == "posix":
        log.symlink_to(outside)
        _silent(repo, dict(event, transcriptPath=log.as_posix()))
        log.unlink()
    extra = dict(answer, content=answer["content"] + "\nA2: Stop")
    _silent(repo, _event(repo, log, 6, "review", _question(), extra))
    assert "is waiting for approval" in repo.forge("next").stdout
    event = _event(repo, log, 9, "review", _question(), answer)
    assert "Recorded the approval of Shoppers can save a basket." in _message(repo, event)
    assert "Next: forge task start SHOP/SAVE" in repo.forge("next").stdout
