"""forge land retries a cancelled second workflow attempt once and waits for its result.

Audit: protects the command boundary for cancelled attempt two, the third-attempt
limit and ordinary failures. The closest test is
test_close_reruns_cancelled_ci.py::test_6_land_reads_fresh_checks_after_the_rerun_so_a_passed_retry_counts;
it covers only a first-attempt cancellation. No production seam is needed.
"""
import json
import sys
from pathlib import Path

import pytest

from conftest import _install
from test_close import CLEAN, env, run  # noqa: F401
from test_land import ITEM, RUNS, _agent, _fix, _land, _queue, _runs, _workers, land  # noqa: F401
from test_close_reruns_cancelled_ci import RUN_LIST, _check, _workflow
from test_land_waits_for_check_progress import clock  # noqa: F401
from test_readloop_rounds import _no_claude

STORY = "FORGE-RUNNER-3"


def _local_check_removal(env) -> str:
    """Set up a local repo whose settings-only removal still runs the shared check waiter."""
    path = env.repo.path / "forge.toml"
    settings = path.read_text("utf-8").replace(
        'checks = ["tests", "forge-pr-check"]',
        'checks = ["tests", "forge-pr-check", "unused-check"]')
    settings += 'test_place = "local"\n'
    env.commit(env.repo.path, "forge.toml", settings, "Run tests locally")
    env.repo.git("push", "-q", "origin", "main")
    return settings


def _fix_for_place(env, place: str):
    if place == "ci":
        return _fix(env, "working", worked=True)
    settings = _local_check_removal(env)
    changed = settings.replace(
        'checks = ["tests", "forge-pr-check", "unused-check"]',
        'checks = ["tests", "forge-pr-check"]')
    return _fix(env, "working", worked=True, changes={"forge.toml": changed},
                done_when="forge.toml removes an unused check")


@pytest.mark.parametrize("place", ["ci", "local"])
@pytest.mark.parametrize("result", ["second-pass", "third-cancelled", "failed"])
def test_1_cancelled_checks_wait_after_the_limit_and_other_failures_stay_red(
        clock, monkeypatch, place, result):
    _agent(clock)
    _fix_for_place(clock, place)

    if result == "second-pass":
        cancelled = [_check("tests", "cancelled"), _check("forge-pr-check", "success", suite=6)]
        green = [run("tests"), run("forge-pr-check")]
        _queue(clock, RUNS, *_runs(cancelled, cancelled, green))
        _queue(clock, RUN_LIST, _workflow(5, 77, attempt=2),
               _workflow(5, 77, None, "in_progress", attempt=3))
        _queue(clock, ["run", "view", "77", "--json", "jobs"],
               json.dumps({"jobs": [{"name": "tests", "conclusion": "cancelled",
                                      "databaseId": 701}]}))
        _queue(clock, ["run", "view", "77", "--job", "701", "--log"], "")
        _queue(clock, ["run", "rerun"], "")
        _queue(clock, ["run", "view", "77", "--json", "attempt"],
               '{"attempt": 2}', '{"attempt": 3}')
        monkeypatch.setenv("FORGE_CHECKS_WAIT", "600")
    elif result == "third-cancelled":
        _queue(clock, RUNS, *_runs([_check("tests", "cancelled"), _check("forge-pr-check", "success", suite=6)]))
        _queue(clock, RUN_LIST, _workflow(5, 77, attempt=3))
        clock.gh.respond("run", "view", "77", "--json", "jobs", "--attempt", "3",
                         stdout=json.dumps({"jobs": [
                             {"name": "tests", "conclusion": "cancelled", "databaseId": 701}]}))
        clock.gh.respond("run", "view", "77", "--job", "701", "--log",
                         stderr="log not found" if place == "local" else "",
                         exit=int(place == "local"))
    else:
        _queue(clock, RUNS, *_runs([_check("tests", "failure")]))

    done = _land(clock)

    if result == "second-pass":
        assert done.returncode == 0, done.stdout + done.stderr
        assert clock.gh_calls("run", "rerun") == [["run", "rerun", "77", "--failed"]], (
            done.stdout + done.stderr + repr(clock.gh_calls("run", "rerun")))
        assert len(clock.gh_calls("run", "view", "77", "--json", "attempt")) >= 2
    elif result == "third-cancelled":
        assert done.returncode == 1, done.stdout + done.stderr
        assert "Evidence is pending: fresh GitHub checks for this revision are missing." in done.stderr
        assert f"Next: forge land {ITEM}" in done.stderr
        assert not _workers(clock)
        assert not clock.gh_calls("run", "rerun")
    else:
        assert done.returncode == 1, done.stdout + done.stderr
        assert "Checks failed on the pull request: tests." in done.stderr
        assert not clock.gh_calls("run", "rerun")


def _review_with_failures(land, case, *, second_error="autoreview: invalid body"):
    if case == "explicit":
        _agent(land, 'reviews = "codex"\n')
    if case == "local-override":
        (land.repo.path / "forge.local.toml").write_text('reviews = "codex"\n', "utf-8")
    if case != "unavailable":
        reply = '{"loggedIn":false}' if case == "signed-out" else '{"loggedIn":true}'
        _install(land.repo.bin, "claude", f"#!{sys.executable}\nprint({reply!r})\n")
    # Keep availability independent of any Antigravity CLI on the test machine.
    _install(land.repo.bin, "agy", f"#!{sys.executable}\nraise SystemExit(1)\n")
    worker = {"builder": "claude", "explicit": "", "local-override": ""}.get(case, "codex")
    _fix(land, "working", worked=True, worker=worker)
    bad = {"exit": 3, "report": None, "say": "autoreview: invalid body"}
    if case == "second-error":
        bad = {**bad, "say": "autoreview: output could not be read"}
    last = {"exit": 3, "report": {"failure": "fallback failed"}, "say": "fallback failed"}
    land.reviews(bad, {**bad, "say": second_error}, last if case == "fallback-fails" else CLEAN)
    done = _land(land)
    calls = [call["args"] for call in land.review_calls()]
    assert calls, done.stdout + done.stderr
    return done, [args[args.index("--engine") + 1] for args in calls]


@pytest.mark.parametrize("case", ["recovered", "unavailable", "signed-out", "explicit", "local-override",
                                  "builder", "fallback-fails"])
def test_2_unreadable_review_can_use_an_independent_family(land, case, monkeypatch, tmp_path):
    if case == "unavailable":
        _no_claude(land.repo, monkeypatch, tmp_path)
    done, engines = _review_with_failures(land, case)
    switched = case in ("recovered", "fallback-fails")
    assert engines == ["codex", "codex"] + (["claude"] if switched else [])
    if case == "recovered":
        assert done.returncode == 0, done.stdout + done.stderr
        assert "is ready; a human merges" in done.stdout
    else:
        assert done.returncode == 1, done.stdout + done.stderr
        assert "Autoreview did not finish a review twice in a row" in done.stderr
        if case == "fallback-fails":
            raw = done.stderr.split("Raw Autoreview output: ", 1)[1].splitlines()[0]
            assert "fallback failed" in Path(raw).read_text("utf-8")


@pytest.mark.parametrize("reason, switched", [("finding 1 has invalid body", True),
                                               ("output could not be read", False)])
def test_3_review_fallback_requires_the_helpers_invalid_body_reason(land, reason, switched):
    done, engines = _review_with_failures(land, "second-error", second_error=reason)
    assert engines == ["codex", "codex"] + (["claude"] if switched else [])
    assert done.returncode == (0 if switched else 1), done.stdout + done.stderr
    if not switched:
        assert f"Autoreview did not finish a review twice in a row: {reason}" in done.stderr


def test_4_land_all_reports_exhausted_reviewer_retries_as_waiting(land, fake_clock, monkeypatch, tmp_path):
    # The single-land fallback tests cannot catch a queue turning pending evidence into an owner stop.
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    # The queue starts inline Python, so it does not get the test launcher's idle load reading.
    with (tmp_path / "clock" / "sitecustomize.py").open("a", encoding="utf-8") as startup:
        startup.write("\nos.getloadavg = lambda: (0.0, 0.0, 0.0)\n")
    _fix(land, "reviewing", worked=True)
    unavailable = {"exit": 3, "report": None, "say": "connection reset by peer"}
    land.reviews(*([unavailable] * 16))

    done = land.repo.forge("land", "--all")

    output = done.stdout + done.stderr
    assert f"Waiting (1): {ITEM}" in output and "Needs you (0): none" in output, output
    assert f"Next: forge land {ITEM}" in output
    assert "Fix round " not in output
