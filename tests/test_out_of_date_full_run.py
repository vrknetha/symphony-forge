"""A full run that stops before tests start cannot hold a ready task."""
import pytest

from test_close import env  # noqa: F401
from test_failed_full_run_needs_you import Clock, answer, run
from test_merge_command import _merge_at_github
from test_nightly_result_controls_merges import _ready_task

STORY = "the-merge-gate-treats-an-out-of-date-ful"


@pytest.mark.platform
@pytest.mark.parametrize(("replacement", "report_step"), [
    pytest.param(None, "Report full test result", id="dispatch"),
    pytest.param(None, "UNKNOWN STEP", id="dispatch-with-unlabelled-log"),
    pytest.param("queued", None, id="queued"),
    pytest.param("in_progress", None, id="running"),
])
def test_1_out_of_date_full_run_restarts_without_holding_ready_tasks(env, monkeypatch, replacement, report_step):
    clock = Clock(monkeypatch)
    item = _ready_task(env)
    stale = run(41, event="workflow_dispatch")
    answer(env.gh, manual=[stale])
    failure_log = (
        "Full test suite (1)\tRun forge test --full\t2030-01-01T17:01:00Z "
        "The full run must use the latest commit on main. Next: git switch main && git pull, "
        "then forge test --full.\n"
        "Full test suite (1)\tRun forge test --full\t2030-01-01T17:01:00Z "
        "##[error]Process completed with exit code 1.\n")
    if report_step:
        # The generated result job reports the suite's failure and then exits with failure itself.
        result = f"full-suite-result\t{report_step}\t2030-01-01T17:02:00Z "
        failure_log += (
            f'{result}test "$state" = success\n'
            f"{result}  FULL_RESULT: failure\n"
            f"{result}##[error]Process completed with exit code 1.\n")
    env.gh.respond("run", "view", "41", "--log-failed", stdout=failure_log)
    dispatch = ("workflow", "run", "forge.yml", "--ref", "main")
    env.gh.respond(*dispatch, stdout="https://github.com/acme/shop/actions/runs/42")

    if replacement == "queued":
        answer(env.gh, schedule=[{**run(42, conclusion=None), "status": replacement}], manual=[stale])
    if replacement == "in_progress":
        # Another checkout starts the replacement after this checkout read its queue.
        queue = env.repo.forge("next", "--queue")
        assert queue.returncode == 0, queue.stdout + queue.stderr
        pending = {**run(42, conclusion=None, event="workflow_dispatch"), "status": replacement}
        answer(env.gh, manual=[pending, stale])

    first = env.repo.forge("next")
    assert first.returncode == 0, first.stdout + first.stderr
    assert "The full run on main is out of date." in first.stdout
    assert 'forge fix start "The manual forge (forge.yml) run fails on main"' not in first.stdout
    if replacement:
        assert env.gh_calls("workflow", "run") == []
        assert "A replacement full run is already queued or running on main." in first.stdout
    else:
        assert "Forge requested a replacement full run on main." in first.stdout
        assert env.gh_calls("workflow", "run") == [list(dispatch)]

        # GitHub can take time to list the replacement.
        clock.tick()
        again = env.repo.forge("next")
        assert again.returncode == 0, again.stdout + again.stderr
        assert env.gh_calls("workflow", "run") == [list(dispatch)]

        pending = {**run(42, conclusion=None, event="workflow_dispatch"), "status": "queued"}
        answer(env.gh, manual=[pending, stale])
    _merge_at_github(env, branch=f"task/SHOP-{item.split('/', 1)[-1]}")
    merged = env.repo.forge("merge", item)
    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert env.gh_calls("pr", "merge")
