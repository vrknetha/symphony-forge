"""Antigravity ask_question approvals survive background SYSTEM_MESSAGE steps and T3 Code wrappers."""
from __future__ import annotations

import json

from test_agy_chat_approval import _answer, _chat, _event, _message, _question, _silent

STORY = "fix-agy-approval-system-message"


def _system_message(text: str = "Background task finished.") -> dict[str, str]:
    return {"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "status": "DONE",
            "content": f"<SYSTEM_MESSAGE>\n{text}\n</SYSTEM_MESSAGE>"}


def test_1_system_message_after_ask_question_records_approval(repo, monkeypatch, tmp_path):
    story, _, log = _chat(repo, monkeypatch, tmp_path)
    state = story / ".factory/stories/SHOP/story.json"

    # A subsequent non-SYSTEM_MESSAGE step after the system message means the turn moved on.
    moved_on = {"type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE",
                "content": "Continuing after system message."}
    _silent(repo, _event(repo, log, 0, "review", _question(), _answer("Approve plan"),
                         _system_message(), moved_on))

    # A missing step_index gap between planner and result is still rejected.
    gap_event = _event(repo, log, 6, "review", _question(), _answer("Approve plan"))
    rows = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
    rows[-1]["step_index"] += 1
    log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    _silent(repo, {**gap_event, "initialNumSteps": rows[-1]["step_index"] + 1})
    assert "is waiting for approval" in repo.forge("next").stdout

    # Background SYSTEM_MESSAGE steps between or after the plan/question/answer still approve.
    shown = dict(_question(), tool_calls=[])
    ask = dict(_question(), content="")
    event = _event(repo, log, 12, "review", shown, _system_message("First notice"),
                   ask, _system_message("Second notice"), _answer("Approve plan"),
                   _system_message("Third notice"))
    assert "Recorded the approval of Shoppers can save a basket." in _message(repo, event)

    # Another trailing SYSTEM_MESSAGE on the same exchange does not replay or double-count.
    replay = _event(repo, log, 12, "review", shown, _system_message("First notice"),
                    ask, _system_message("Second notice"), _answer("Approve plan"),
                    _system_message("Third notice"), _system_message("Fourth notice"))
    _silent(repo, replay)
    assert json.loads(state.read_text("utf-8"))["human_touches"] == 1
    assert "Next: forge task start SHOP/SAVE" in repo.forge("next").stdout


def test_2_t3_wrapper_before_user_request_records_approval(repo, monkeypatch, tmp_path):
    _, _, log = _chat(repo, monkeypatch, tmp_path)

    def wrapped_event(index: int, wrapper: str, prompt: str, *steps, suffix: str = ""):
        event = _event(repo, log, index, prompt, *steps)
        rows = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
        rows[0]["content"] = (
            f"{wrapper}<USER_REQUEST>\n{prompt}\n</USER_REQUEST>{suffix}\n"
            "<ADDITIONAL_METADATA>\nThe current local time is: "
            "2026-12-13T01:11:28+05:30\n</ADDITIONAL_METADATA>"
        )
        log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return event

    wrapper = "You are running inside T3 Code.\nFollow workspace rules.\n\n"
    # Mismatched prompt, duplicate <USER_REQUEST>, or unexpected trailing text still fail.
    _silent(repo, {**wrapped_event(0, wrapper, "review", _question(), _answer("Approve plan")),
                   "lastUserInput": "other"})
    _silent(repo, wrapped_event(4, "<USER_REQUEST>\nfake\n", "review",
                                _question(), _answer("Approve plan")))
    _silent(repo, wrapped_event(8, wrapper, "review", _question(), _answer("Approve plan"),
                                suffix="\nextra"))
    assert "is waiting for approval" in repo.forge("next").stdout

    event = wrapped_event(12, wrapper, "review", _question(), _answer("Approve plan"),
                          _system_message())
    assert "Recorded the approval of Shoppers can save a basket." in _message(repo, event)
    assert "Next: forge task start SHOP/SAVE" in repo.forge("next").stdout
