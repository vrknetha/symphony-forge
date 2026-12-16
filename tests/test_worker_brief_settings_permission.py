"""The worker prompt must agree with the settings permission on the task."""
import pytest

from test_task import DOC, story
from test_worker import calls, install_claude
from test_workers_leave_settings_to_coordinator import client  # noqa: F401

STORY = "workers-are-told-to-skip-settings-edits"


@pytest.mark.parametrize("covered", [True, False])
def test_1_worker_brief_follows_the_tasks_covered_settings_permission(client, covered):
    log = install_claude(client)
    number = 1 if covered else 2
    doc = DOC + f"\n## For the builders\n\n### Done-when details\n\n{number}. Set fast_test in forge.toml.\n"
    story(client, doc=doc, approved=doc)
    started = client.forge("task", "start", "BOARD/API")
    assert started.returncode == 0, started.stdout + started.stderr
    worked = client.forge("work", "BOARD/API")
    assert worked.returncode == 0, worked.stdout + worked.stderr
    brief = " ".join(calls(log)[-1]["brief"].split())
    assert ("Edit only the named settings in `forge.toml`" in brief) == covered
    assert ("Never edit it even temporarily." in brief) != covered
    assert "never on a story part" not in brief
