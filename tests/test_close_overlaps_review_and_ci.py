"""Close publishes after review and requires both review and CI before Ready."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from test_board_how_it_went import published as publish_to_board
from test_close import CLEAN, blocked, body, env, finding, run  # noqa: F401  # pytest discovers env here
from test_item_time_history import row

STORY = "FIX-FORGE-CLOSE-REVIEWS-FIRST-AND-ONLY-THEN"


def _history(published):
    return json.loads(published.partition("<!-- forge:time-record ")[2].partition(" -->")[0])


@pytest.mark.parametrize("review_clean", [True, False], ids=["clean", "blocked"])
def test_1_close_publishes_after_review_and_ready_needs_both(env, review_clean):
    if not review_clean:
        env.use_local_tests()
    item, where = env.start_task()
    env.reviews(CLEAN if review_clean else blocked(finding("P1", "Greeting is missing")))
    helper = Path(os.environ["AUTOREVIEW"])
    # Observe real Git and the GitHub edge at review launch; the observer does not decide
    # either outcome. The branch and pull request must wait until the review finishes.
    observer = '''
remote = subprocess.run(["git", "ls-remote", {origin!r}, "task/SHOP-T1"],
                        capture_output=True, text=True).stdout.strip()
gh_log = Path({gh_log!r})
Path({observed!r}).write_text(json.dumps({{"remote": remote,
    "github": gh_log.read_text() if gh_log.exists() else ""}}))
'''.format(origin=env.repo.git("remote", "get-url", "origin"),
           gh_log=str(env.repo.bin / "gh-calls.jsonl"), observed=str(env.tmp / "observed.json"))
    helper.write_text(helper.read_text().replace('args = sys.argv[1:]', observer + '\nargs = sys.argv[1:]'))

    # Review once, then let the same head's CI progress from pending through red to green.
    # Every close still uses the real command; no repeated repo/review setup is needed to
    # prove the check gate. The fixture sets FORGE_CHECKS_WAIT=0, so pending looks once.
    for tests in ([None, "failure", "success"] if review_clean else ["success"]):
        env.checks([run("tests", tests, "in_progress" if tests is None else "completed"),
                    run("forge-pr-check")])
        before_commit_reads = env.gh_calls("api", path="/commits/")
        closed = env.close(item)
        assert (closed.returncode == 0) == (review_clean and tests == "success"), closed.stderr
        assert ("Ready:" in closed.stdout) == (review_clean and tests == "success")
        edits = env.gh_calls("pr", "edit")
        assert edits
        published = body(edits[-1])
        assert ("Review: clean" in published) == review_clean
        assert ("The review found serious problems." in published) == (not review_clean)
        if not review_clean or tests != "success":
            events = _history(published)["events"]
            starts = {e["id"] for e in events if e["event"] == "run start" and e.get("phase") == "close"}
            assert starts and starts <= {e["run_id"] for e in events
                                         if e["event"] == "run end" and e["outcome"] == "failed"}
        pushed = env.repo.git("ls-remote", "origin", "task/SHOP-T1").split()[0]
        assert pushed == env.repo.git("rev-parse", "HEAD", cwd=where)
        if review_clean:
            for endpoint in ("check-runs", "status"):
                path = f"/commits/{pushed}/{endpoint}"
                reads_before = sum(call[-1].split("?")[0].endswith(path)
                                   for call in before_commit_reads)
                assert len(env.gh_calls("api", path=path)) > reads_before
        # GitHub remembers the draft created by the first round; later rounds edit it.
        env.open_pr(published, draft=closed.returncode != 0)

    seen = json.loads((env.tmp / "observed.json").read_text())
    assert not seen["remote"], "Close published the branch before saving its review"
    calls = [json.loads(line) for line in seen["github"].splitlines()]
    assert not any(call[:2] == ["pr", "create"] for call in calls)
    assert len(env.review_calls()) == 1


def _clock(env):
    # Let the external tools advance Forge's clock at known boundaries.
    began = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

    def at(seconds):
        return (began + timedelta(seconds=seconds)).isoformat()

    clock = env.repo.bin / "forge-time.txt"
    clock.write_text(at(0), encoding="utf-8")
    startup = env.repo.bin / "sitecustomize.py"
    original = startup.read_text("utf-8") if startup.exists() else ""
    startup.write_text(original + f'''\nimport os
from pathlib import Path
_original_env_get = os.environ.get
_forge_clock = Path({clock.as_posix()!r})
def _forge_env_get(key, default=None):
    if key == "FORGE_NOW":
        return _forge_clock.read_text("utf-8").strip()
    return _original_env_get(key, default)
os.environ.get = _forge_env_get
''', encoding="utf-8")
    return clock, at


def test_3_close_counts_overlapping_review_and_ci_once_through_ready(env):
    clock, at = _clock(env)
    item, _ = env.start_fix(accounting_since=at(0))
    current = [
        {**run("docs-check"), "id": 60_000_000_100, "started_at": at(11), "completed_at": at(12)},
        {**run("test group 1 of 2"), "id": 101, "started_at": at(12), "completed_at": at(13)},
        {**run("tests"), "id": 102, "run_attempt": 2,
         "started_at": at(13), "completed_at": at(14)},
        {**run("lint"), "id": 104, "started_at": at(15), "completed_at": at(19)},
        {**run("tests"), "id": 105, "head_sha": "a" * 40,
         "started_at": at(0), "completed_at": at(19)},
    ]
    # The generated review workflow reports a commit status after the tests finish.
    env.checks(current, statuses=[{"context": "forge-pr-check", "state": "success",
                                   "id": 70_000_000_103, "created_at": at(15)}])
    # The first attempt disappears after the observation at 10. Its nonterminal
    # completion field cannot extend it into the next attempt.
    prior_attempt = {**run("tests", None, "in_progress"), "id": 102, "run_attempt": 1,
                     "started_at": at(4), "completed_at": at(18)}
    env.gh.respond("api", "--paginate", "--method", "GET", "--raw-field", "filter=all",
                   stdout=json.dumps(prior_attempt) + "\n")

    # Review runs from 0 to 10. The live poll observes the terminal results at 20.
    helper = Path(os.environ["AUTOREVIEW"])
    observer = f'Path({clock.as_posix()!r}).write_text({at(10)!r}, encoding="utf-8")\n'
    helper.write_text(helper.read_text("utf-8").replace(
        'args = sys.argv[1:]', observer + '\nargs = sys.argv[1:]'), encoding="utf-8")
    gh = env.repo.bin / "gh"
    gh.write_text(gh.read_text("utf-8").replace(
        '        sys.stdout.write(rule["stdout"])',
        f'''        if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:
            pathlib.Path({clock.as_posix()!r}).write_text({at(20)!r}, encoding="utf-8")
        sys.stdout.write(rule["stdout"])'''), encoding="utf-8")

    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Ready:" in closed.stdout
    item_time = row(env.repo, item)["item_time"]
    assert item_time["total_seconds"] == 20
    assert item_time["seconds"]["waiting_for_ci"] == 10  # 4–10 and 11–15
    assert item_time["seconds"]["reviewing"] == 4
    assert item_time["seconds"]["building"] == 6  # 10–11 and 15–20

    # A fresh clone must read the same times from the PR even with 64-bit GitHub IDs.
    publish_to_board(env, item)
    peer = env.tmp / "peer"
    env.repo.git("clone", "-q", env.repo.git("remote", "get-url", "origin"), str(peer))
    env.repo.path = peer
    assert row(env.repo, item)["item_time"] == item_time
