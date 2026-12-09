"""Command proof: only superseded PR runs are cancelled.

Audit: fake GitHub releases checks only after cancellation. Existing queue tests
cover runner delays, not concurrency deadlocks. No production seam is needed.
"""
import json

import pytest

from conftest import patient
from test_close import GREEN, env, run  # noqa: F401
from test_land import BRANCH, ITEM, _fix, land  # noqa: F401
from test_land_waits_for_check_progress import clock  # noqa: F401
from test_ci_waits_for_busy_runners import _client

STORY = "FIX-SUPERSEDED-PR-RUNS"


@pytest.mark.parametrize("history,command,newer,stuck", [
    ("new", "close", False, False), ("new", "doctor", False, False),
    ("new", "doctor", True, False),
    ("new", "close", False, True), ("new", "doctor", False, True)])
@pytest.mark.parametrize("event", ["pull_request", "pull_request_target"])
def test_1_cancel_only_older_runs_of_the_same_pull_request(clock, history, command, newer, stuck, event):
    env = clock
    _client(env, history, "ubuntu-latest")
    where = _fix(env, "working", worked=True)
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    path = ".github/workflows/forge.yml@main" if event == "pull_request_target" else ".github/workflows/forge.yml"
    stuck_state = "queued" if event == "pull_request_target" else "in_progress"
    # An explicit PR number can identify a trusted run using the base branch.
    run_branch = "main" if event == "pull_request_target" else BRANCH
    expected = ["101", "102"] if event == "pull_request_target" else ["101", "102", "109"]
    base = dict(workflow_id=12, path=path, name="forge", event=event, head_branch=run_branch,
                pull_requests=[{"number": 7}], run_number=10,
                head_sha="old-head", check_suite_id=10, status="queued")
    rows = [dict(base, id=101, name="FORGE"), dict(base, id=102, status="in_progress"),
            dict(base, id=103, pull_requests=[{"number": 8}]),
            dict(base, id=104, event="push", pull_requests=[]),
            dict(base, id=105, head_branch="another-branch"),
            dict(base, id=106, workflow_id=99, path=".github/workflows/client.yml"),
            dict(base, id=107, event="pull_request_target" if event == "pull_request" else "pull_request"),
            dict(base, id=108, status="completed"),
            dict(base, id=109, pull_requests=[], head_branch=BRANCH),
            dict(base, id=111, pull_requests=[], head_branch="unknown-branch"),
            # Renaming a workflow changes its concurrency group but retains its ID.
            dict(base, id=110, name="other checks"),
            dict(base, id=201, run_number=21, workflow_id=12 if newer else 99,
                 path=".github/workflows/forge.yml" if newer else ".github/workflows/client.yml"),
            # A second PR shares this commit and reports its own queued suite.
            dict(base, id=300, run_number=30, check_suite_id=88, head_sha=head,
                 pull_requests=[{"number": 8}], head_branch="fix/other-pr"),
            dict(base, id=299, run_number=29, pull_requests=[{"number": 8}], head_branch="fix/other-pr"),
            # A client workflow also reports a queued suite on this same commit.
            dict(base, id=400, run_number=40, check_suite_id=99, head_sha=head,
                 workflow_id=99, path=".github/workflows/client.yml"),
            dict(base, id=399, run_number=39, workflow_id=99, path=".github/workflows/client.yml"),
            dict(base, id=200, run_number=20, check_suite_id=77, head_sha=head,
                 status="pending" if event == "pull_request_target" else "queued")]
    queued = [dict(run("tests", None, "queued"), check_suite={"id": 77}),
              dict(run("other PR", None, "queued"), check_suite={"id": 88}),
              dict(run("client workflow", None, "queued"), check_suite={"id": 99}), run("forge-pr-check")]
    edge = '''
if args[:2] == ["run", "cancel"]:
    with (here / "cancelled").open("a", encoding="utf-8") as log:
        log.write(args[2] + "\\n")
    answer("")
if args[:2] == ["run", "view"]:
    answer(json.dumps({"status": STUCK_STATE if STUCK and args[2] == "101" else "completed"}))
if args and args[0] == "api" and "--jq" in args:
    field = args[args.index("--jq") + 1]
    if field == ".workflow_runs[]":
        answer(ROWS)
    if field == ".check_runs[]":
        cancelled = set((here / "cancelled").read_text().splitlines()) if (here / "cancelled").exists() else set()
        polls = here / "polls"
        count = int(polls.read_text()) + 1 if polls.exists() else 1
        polls.write_text(str(count))
        # A blocker keeps this run queued until cancellation releases it, regardless
        # of history reads before the wait. The command's no-progress limit bounds
        # a missing cancellation; reading the history must not release the queue.
        released = set(NEEDED) <= cancelled and (not STUCK or count >= 3)
        answer(GREEN if released else QUEUED)
if args[:2] == ["pr", "list"] and any(arg.startswith("headRefOid,state") for arg in args):
    answer(PR)
'''.replace("NEEDED", repr(expected)).replace("STUCK_STATE", repr(stuck_state)).replace("STUCK", repr(stuck)).replace("ROWS", repr(json.dumps(rows))).replace("GREEN", repr(json.dumps(GREEN))).replace(
        "QUEUED", repr(json.dumps(queued))).replace("PR)", repr(json.dumps([
            {"state": "OPEN", "headRefOid": head, "number": 7, "headRefName": BRANCH}])) + ")")
    stub = env.repo.bin / "gh"
    patient(lambda: stub.write_text(stub.read_text("utf-8").replace(
        'merged = here / "github-merged"', edge + '\nmerged = here / "github-merged"', 1), encoding="utf-8"))

    done = env.repo.forge(command, *([ITEM] if command == "close" else []), cwd=where)
    output = done.stdout + done.stderr
    cancelled = [call[2] for call in env.gh_calls("run", "cancel")]
    assert cancelled == ([] if newer else expected), output
    if newer:
        assert "Cancelled older run" not in output, output
    else:
        assert "Cancelled older run 102" in output, output
        if "109" in expected:
            assert "Cancelled older run 109" in output, output
        if stuck:
            assert f"Run 101 is still {stuck_state.replace('_', ' ')}" in output, output
            assert "gh api -X POST repos/{owner}/{repo}/actions/runs/101/force-cancel" in output, output
            assert "Cancelled older run 101" not in output, output
        else:
            assert "Cancelled older run 101" in output, output
            assert "force-cancel" not in output, output
        assert env.gh_calls("run", "view"), output
    assert not any(arg == "--force" or "force-cancel" in arg
                   for call in env.gh.calls() for arg in call), env.gh.calls()
    if command == "close":
        assert done.returncode == 0, output
        assert "clean review and green checks" in output, output
        assert len(env.gh_calls("api", "--paginate", "--jq", ".check_runs[]")) >= 2
