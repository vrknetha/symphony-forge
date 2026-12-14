"""Only a cleared revision can start pull request CI."""
import pytest

from test_close import CLEAN, GREEN, STORY_DOC, blocked, body, env, run  # noqa: F401  # pytest needs env for land
from test_land import BLOCKER, _land, _red_checks, _workers, land  # noqa: F401  # pytest discovers land here

STORY = "forge-pushes-branches-and-opens-or-updat"


@pytest.mark.platform
@pytest.mark.parametrize("existing", [False, True], ids=["new", "open"])
def test_1_close_keeps_blockers_local_and_land_publishes_the_repair(land, existing):
    # The existing land round tests observe the builder but miss premature Git and PR writes.
    # Observe the real remote and GitHub edge before the repair, then require CI on the repair.
    item, where = land.start_approved_task(STORY_DOC)
    branch = "task/SHOP-T1"
    before = land.repo.git("ls-remote", "--heads", "origin", branch)
    if existing:
        land.open_pr("Previous change")
    land.reviews(blocked(BLOCKER), CLEAN)
    closed = land.close(item)
    assert closed.returncode == 1 and "Saving drops the greeting" in closed.stderr
    assert land.repo.git("ls-remote", "--heads", "origin", branch) == before
    for action in ("create", "edit", "ready"):
        assert not land.gh_calls("pr", action)

    land.checks([run("tests", "failure"), run("forge-pr-check")])
    _red_checks(land)
    repaired = _land(land, item)
    [worker] = _workers(land)
    assert "Saving drops the greeting" in worker["brief"]
    assert repaired.returncode == 1 and f"Next: forge work {item}" in repaired.stderr
    assert "Checks failed on the pull request: tests" in repaired.stderr
    assert bool(land.gh_calls("pr", "create")) is not existing
    published = body(land.gh_calls("pr", "edit")[-1])
    assert "Review: clean" in published
    head = land.repo.git("ls-remote", "--heads", "origin", branch).split()[0]
    assert head == land.repo.git("rev-parse", "HEAD", cwd=where)
    assert land.gh_calls("api", path=f"/commits/{head}/check-runs")

    land.open_pr(published, draft=True)
    land.checks(GREEN)
    land.gh.log.write_text("", encoding="utf-8")
    ready = land.close(item)
    assert ready.returncode == 0, ready.stderr
    assert f"Ready: {item} has a clean review and green checks." in ready.stdout
    assert len(land.review_calls()) == 2
    check_reads = land.gh_calls("api", path=f"/commits/{head}/check-runs?")
    status_reads = land.gh_calls("api", path=f"/commits/{head}/status?")
    assert check_reads and status_reads
    calls = land.gh.calls()
    promoted = calls.index(["pr", "ready", "7"])
    assert calls.index(check_reads[0]) < promoted and calls.index(status_reads[0]) < promoted
    assert "CI failed, then passed" in body(land.gh_calls("pr", "edit")[-1])
