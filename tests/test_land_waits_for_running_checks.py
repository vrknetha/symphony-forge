"""Land waits for checks to finish, with a no-progress limit for missing checks.

Audit: exercise finite running and queued checks across new and upgraded repos,
plus the no-progress limit when GitHub has not reported checks. Fake only GitHub
and elapsed time.
"""
import pytest

from test_close import GREEN, env, run  # noqa: F401
from test_ci_waits_for_busy_runners import _client
from test_close_overlaps_review_and_ci import _clock
from test_item_time_history import records, row
from test_land import ITEM, RUNS, _fix, _queue, _red_checks, _runs, land  # noqa: F401  # pytest discovers land here

STORY = "FIX-LAND-WAITS-FOR-RUNNING-TESTS"


@pytest.mark.parametrize("history", ["new"])
@pytest.mark.parametrize("fake_clock", [600], indirect=True)
def test_1_land_waits_for_running_checks_then_reports_missing_checks(
        land, fake_clock, monkeypatch, history):
    env = land
    monkeypatch.delenv("FORGE_CHECKS_WAIT", raising=False)
    _client(env, history, "ubuntu-latest")
    _fix(env, "working", worked=True)
    running = [run("tests", None, "in_progress"), run("forge-pr-check")]
    # An unchanged running group must count even alongside a queued group.
    mixed = running + [run("test group 2 of 2", None, "queued")]
    _queue(env, RUNS, *_runs(*([running] * 5), mixed, GREEN))
    done = env.repo.forge("land", ITEM)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "clean review and green checks" in done.stdout

    (env.repo.bin / "gh-queues.json").write_text("[]", encoding="utf-8")
    _queue(env, RUNS, *_runs([]))
    done = env.repo.forge("land", ITEM)
    output = done.stdout + done.stderr
    assert done.returncode == 1, output
    assert "no check progress for 30 minutes" in output
    assert "forge-pr-check has not reported" in output
    assert "No decision is needed" in output
    assert "needs you" not in output


def test_3_land_counts_failed_check_recovery_until_the_next_build(land):
    env = land
    clock, at = _clock(env)
    _fix(env, "working", worked=True, accounting_since=at(0))
    failed = {**run("tests", "failure"), "id": 9, "started_at": at(0), "completed_at": at(7)}
    _queue(env, RUNS, *_runs([failed, run("forge-pr-check")], GREEN))
    _red_checks(env)
    # GitHub reports the failure at 10 and returns its log at 20.
    gh = env.repo.bin / "gh"
    gh.write_text(gh.read_text("utf-8").replace("args = sys.argv[1:]", f'''args = sys.argv[1:]
clock = pathlib.Path({clock.as_posix()!r})
if args[:4] == {RUNS!r} and clock.read_text("utf-8") == {at(0)!r}:
    clock.write_text({at(10)!r}, encoding="utf-8")
if args[:3] == ["run", "view", "--job"]:
    clock.write_text({at(20)!r}, encoding="utf-8")''', 1), encoding="utf-8")

    done = env.repo.forge("land", ITEM)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Fix round 1 of 1: the worker fixes the failing checks." in done.stdout
    events = records(env.repo, "events.jsonl")
    worker = next(e for e in events if e.get("kind") == "worker" and e["event"] == "run start")
    assert worker["at"] == at(20)
    seconds = row(env.repo, ITEM)["item_time"]["seconds"]
    assert seconds["waiting_for_ci"] == 7
    assert seconds["building"] == 13
