"""Land keeps text from a malformed finding and retries bodies with no text."""
import json

import pytest

from test_close import env, finding  # noqa: F401
from test_close_backup_reviewer import _config, _settings
from test_close_recovers_unreadable_antigravity_reviews import rejected_review  # noqa: F401
from test_land import ITEM, _fix, _land, land  # noqa: F401
from test_run_records import records

STORY = "two-invalid-finding-bodies-from-antigrav"


@pytest.mark.parametrize("body", [
    ["The greeting is missing a word.", "The new output omits the reader."],
    "The greeting is missing a word. " + "More context. " * 150 + "The new output omits the reader.",
], ids=["text-list", "long-text"])
def test_1_land_keeps_raw_finding_text(land, rejected_review, monkeypatch, body):
    where = _fix(land, "working", worked=True, worker="claude")
    _reply(monkeypatch, body)

    result = _land(land)

    output = result.stdout + result.stderr
    assert "The greeting is incomplete" in output
    state = json.loads((where / ".factory" / "fixes" / f"{ITEM}.json").read_text("utf-8"))
    [issue] = state["review"]["findings"]
    assert issue["body"] == ("\n".join(body) if isinstance(body, list) else body)
    assert _review_families(land) == ["antigravity"]


def test_2_land_switches_once_after_two_invalid_bodies(land, rejected_review, monkeypatch):
    _settings(land, _config(land) + 'review_backup = "codex"\n')
    _fix(land, "working", worked=True, worker="claude")
    _reply(monkeypatch, None)

    result = _land(land)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _review_families(land) == ["antigravity", "antigravity", "codex"]


def _reply(monkeypatch, body):
    issue = finding("P1", "The greeting is incomplete")
    issue["code_location"].pop("column")
    issue["body"] = body
    monkeypatch.setenv("STUB_AGY_REVIEW", json.dumps({
        "review_completion": "complete", "findings": [issue],
        "overall_correctness": "patch is incorrect",
        "overall_explanation": "The greeting is incomplete.", "overall_confidence": 1,
    }))


def _review_families(env):
    return [row["family"] for row in records(env.repo, "events.jsonl")
            if row["item"] == ITEM and row["event"] == "run end" and row["kind"] == "review"]
