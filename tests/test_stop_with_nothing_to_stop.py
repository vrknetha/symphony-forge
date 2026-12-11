import json

from test_close import STORY_DOC, env  # noqa: F401
from test_lanes_agents import person  # noqa: F401

STORY = "FORGE-PARTWITHDRAW-1"


def test_4_stop_with_nothing_to_stop_leaves_no_notice(env, person):
    item, _ = env.start_approved_task(STORY_DOC)
    stopped = env.repo.forge("stop", item)
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    assert "There is nothing to stop." in stopped.stdout

    context = env.repo.forge("hook", "context", input=json.dumps({"hook_event_name": "SessionStart"}))
    next_step = env.repo.forge("next", "--offline")
    for startup in (context, next_step):
        assert startup.returncode == 0, startup.stdout + startup.stderr
        assert "You stopped this item." not in startup.stdout, startup.stdout
