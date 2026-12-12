"""A brief Autoreview outage does not spend the review failure allowance.

Test audit: close must recover after up to three connection retries, preserve
two attempts for unreadable genuine reviews, and stop after the retry window.
Two unreadable reviews are covered by
test_close_backup_reviewer.py::test_1_close_uses_the_named_backup_once, but it
cannot expose a transient outage consuming that allowance, so this is new.
No production seam is needed: the test drives real forge close and fakes only
Autoreview responses and the clock.
"""
import pytest

from test_close import CLEAN, env  # noqa: F401
from test_close_backup_reviewer import (
    UNREADABLE,
    _claude,
    _config,
    _engines,
    _settings,
)
from test_codex_capacity_recovery import _clock, _events

STORY = "FIX-A-BRIEF-OUTAGE-CAN-STOP-LAND-OR-CLOSE-MA"
CONNECTION_ERROR = {
    "exit": 3,
    "report": None,
    "say": "error connecting to api.github.com",
}


@pytest.mark.parametrize("outages,recovers", [(3, True), (4, False)],
                         ids=["recovers-within-window", "stops-after-window"])
def test_5_close_retries_connection_errors_without_spending_review_failures(env, outages, recovers):
    _claude(env, True)
    _settings(env, _config(env) + 'reviews = "codex"\nreview_backup = "claude"\n')
    item, _ = env.start_fix()
    env.reviews(*([CONNECTION_ERROR] * outages + [UNREADABLE, UNREADABLE, CLEAN]))
    trace = _clock(env.repo)

    result = env.close(item)

    assert (result.returncode == 0) is recovers, result.stdout + result.stderr
    assert result.stderr.count("Review connection failed. Waiting") == min(outages, 3)
    assert _engines(env) == (["codex"] * (outages + 2) + ["claude"] if recovers else ["codex"] * 4)
    assert _events(trace) == [["wait", delay] for delay in (30, 60, 120)[:min(outages, 3)]]
