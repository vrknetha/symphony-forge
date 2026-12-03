"""Land recovers a review left on disk when Git could not stage it."""

import json
import os
from pathlib import Path

from test_close import env  # noqa: F401
from test_land import BRANCH, ITEM, RUNS, _fix, _land, land  # noqa: F401

STORY = "a-failed-git-staging-step-can-leave-a-re"


def test_1_land_publishes_a_saved_review_before_waiting_for_checks(land):
    where = _fix(land, "working", worked=True)
    repo = land.repo
    record = f".factory/fixes/{ITEM}.json"
    lock = Path(repo.git("rev-parse", "--path-format=absolute", "--git-path", "index.lock", cwd=where))
    helper = Path(os.environ["AUTOREVIEW"])
    script = helper.read_text("utf-8")
    helper.write_text(script.replace("sys.exit(answer", f"Path({str(lock)!r}).touch()\nsys.exit(answer"), "utf-8")
    try:
        stopped = _land(land)
    finally:
        lock.unlink(missing_ok=True)
        helper.write_text(script, "utf-8")
    assert stopped.returncode == 1, stopped.stdout + stopped.stderr
    assert json.loads((where / record).read_text("utf-8"))["review"]["status"] == "clean"
    assert "review" not in json.loads(repo.git("show", f"HEAD:{record}", cwd=where))

    resumed = _land(land)

    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    head = repo.git("ls-remote", "origin", f"refs/heads/{BRANCH}").split()[0]
    assert f"/commits/{head}/" in land.gh_calls(*RUNS)[-1][-1]
    checked = repo.forge("hook", "pr-check", "--base", "origin/main", "--head", head,
                         "--branch", BRANCH, cwd=where)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert len(land.review_calls()) == 1
    assert f"Next: forge close {ITEM}" in stopped.stderr
