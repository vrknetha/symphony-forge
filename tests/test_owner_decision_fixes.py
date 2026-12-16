"""Owner decisions can reach the default branch through the normal fix gates.

The closest test refuses interrupted fixes but has no named owner decision.
An overbroad bookkeeping refusal blocks these real land commands. Only GitHub
and the model reviewer are faked, using the existing command fixtures.
"""
import json

import pytest

from test_close import env  # noqa: F401
from test_land import ITEM, _agent, _fix, _land, land  # noqa: F401

STORY = "FIX-OWNER-DECISION-FIXES"
RECORD = ".factory/stories/SHOP/story.json"


@pytest.mark.parametrize("done_when,path,record", [
    ("Record the story outcome in " + RECORD, RECORD,
     {"status": "done", "outcome": "Orders can be saved."}),
    ("Hold the story in " + RECORD, RECORD,
     {"status": "dropped", "drop": {"because": "Later", "later": True}}),
    ("Drop the story in " + RECORD, RECORD,
     {"status": "dropped", "drop": {"because": "No longer needed"}}),
    ("Remove the dark mode idea from plans/ideas.md", "plans/ideas.md", "# Ideas\n"),
], ids=["outcome", "hold", "drop", "ideas"])
def test_1_named_owner_decision_goes_through_review_and_merges(land, done_when, path, record):
    before = ({"status": "done", "outcome": "Earlier outcome"} if "outcome" in done_when
              else {"status": "approved"})
    land.commit(land.repo.path, RECORD, json.dumps(before))
    land.commit(land.repo.path, "plans/ideas.md", "# Ideas\n\n- Dark mode\n")
    _agent(land)
    content = json.dumps(record) if isinstance(record, dict) else record
    _fix(land, changes={path: content}, done_when=done_when)

    result = _land(land)

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Building {ITEM}." not in result.stdout
    assert len(land.review_calls()) == 1
    assert land.repo.git("show", f"origin/main:{path}") == content.strip()
