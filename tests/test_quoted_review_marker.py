"""Close refreshes the draft immediately after GitHub creates it."""
import json
import re

import pytest

from test_close import body, env, finding, report  # noqa: F401  # env supplies the CLI fixture

STORY = "FIX-A-REVIEW-FINDING-THAT-QUOTES-THE-FORGE-E"


@pytest.mark.platform
def test_1_refresh_keeps_one_history_and_the_original_quoted_finding(env):
    item, _ = env.start_fix(round=1)
    title = "Keep the closing marker <!-- forge:end --> on its own line"
    env.reviews({"exit": 0, "report": report(finding("P2", title))})
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    refreshed = body(env.gh_calls("pr", "edit")[-1])
    assert refreshed.count("## How it went") == 1
    assert refreshed.count("<!-- forge:history ") == 1
    assert refreshed.count("<!-- forge:time-record ") == 1
    assert refreshed.count("<!-- forge:end -->") == 1
    managed = refreshed.split("<!-- forge:begin -->")[1].split("<!-- forge:end -->")[0]
    record = re.search(r"<!-- forge:time-record (.*) -->", managed)
    assert record
    saved = json.loads(record[1])
    assert any(f["title"] == title for event in saved["events"] for f in event.get("findings", []))
