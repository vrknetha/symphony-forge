"""Only verified queue time counts toward an item's wait.

Test-audit: keep the measured time for admitted and cancelled lanes and leave
the time after an unmatched legacy join unmeasured. An unrelated later event
cannot prove that the wait continued up to that event.
Plain-text history is the accounting input; only GitHub is faked, and no
production seam supplies the expected durations.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from test_board_dependency_timelines import _client
from test_close import env  # noqa: F401
from test_item_time_history import row

STORY = "FIX-DEAD-RUN-WAIT-ENDS"


@pytest.mark.parametrize("history", ["new"])
@pytest.mark.parametrize("status", ["working", "done"])
def test_1_legacy_line_wait_without_a_verified_end_is_unmeasured(env, tmp_path, monkeypatch, history, status):
    _client(env.repo, env.gh, tmp_path, history)
    began = datetime(2026, 1, 1, tzinfo=timezone.utc)
    at = lambda seconds: (began + timedelta(seconds=seconds)).isoformat()
    item, _ = env.start_fix(status=status, round=1, steps=[{"step": "start", "at": at(0)}])
    # Old accounting counted an unmatched join through the next item event.
    # Only the two matched joins have verifiable durations.
    events = [
        {"event": "lane joined", "lane_id": "abandoned", "at": at(0)},
        {"event": "work phase", "item": "other-item", "phase": "building", "at": at(5)},
        {"event": "work phase", "phase": "building", "at": at(10)},
        {"event": "lane joined", "lane_id": "admitted", "at": at(20)},
        {"event": "work phase", "phase": "building", "at": at(25)},
        {"event": "lane admitted", "lane_id": "admitted", "at": at(40)},
        {"event": "lane joined", "lane_id": "cancelled", "at": at(50)},
        {"event": "work phase", "phase": "building", "at": at(55)},
        {"event": "lane left", "lane_id": "cancelled", "at": at(60)},
        {"event": "lane joined", "lane_id": "abandoned-again", "at": at(70)},
        {"event": "work phase", "phase": "building", "at": at(80)},
        {"event": "item finished", "at": at(100)},
    ]
    env.repo.write(".git/forge/events.jsonl", "".join(
        json.dumps({"item": item, "id": f"event-{index}", "round": 1, **event}) + "\n"
        for index, event in enumerate(events)))
    monkeypatch.setenv("FORGE_NOW", at(100))
    current = row(env.repo, item)
    assert current["total_seconds"] == 100
    assert current["time_breakdown"]["waiting_in_line"] == 30
    assert current["time_breakdown"]["nothing_running"] is None
    assert current["unknown_seconds"] == 70
    assert current["rounds"][0]["seconds"] is None
    assert "in line 30 seconds" in current["rounds"][0]["line"]
