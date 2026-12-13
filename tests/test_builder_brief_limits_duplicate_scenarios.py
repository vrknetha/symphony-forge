"""The worker command sends rules that prevent duplicate and weak tests.

The closest design-context test checks that the audit section arrives, but would
pass if these rules were missing. The SDK stub only records the prompt.
"""

from test_worker import calls, install_claude
from test_workers_leave_settings_to_coordinator import client  # noqa: F401

STORY = "the-brief-leaves-room-for-duplicate-scen"


def test_1_builder_brief_requires_distinct_scenarios_and_observable_results(client):
    log = install_claude(client)
    started = client.forge("fix", "start", "Correct spelling", "--done", "Correct the spelling",
                           "--kind", "mechanical")
    assert started.returncode == 0, started.stdout + started.stderr
    worked = client.forge("work", "correct-spelling")
    assert worked.returncode == 0, worked.stdout + worked.stderr

    brief = " ".join(calls(log)[-1]["brief"].split())
    for rule in (
        "one primary test owner at the strongest boundary",
        "Limit duplicate scenarios",
        "Do not use a test-to-code line ratio",
        "prove that the behaviour occurs",
        "prove that the message was sent",
        "Do not assert exact counts of incidental text",
    ):
        assert rule in brief, rule
