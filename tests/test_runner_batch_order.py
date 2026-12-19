"""Ready merge and batch ordering by explicit owner order, unblocked children, and age."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

STORY = "FORGE-THROUGHPUT-1"


def _run_py(code: str, cwd: Path, home: Path) -> dict:
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd, env=env, check=True, capture_output=True, text=True,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


def _git(cwd: Path, home: Path, *args: str, date: str | None = None) -> str:
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    if date is not None:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True,
    ).stdout.strip()


def test_1_ready_merges_and_batches_order_by_owner_unblocks_and_age(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    top = tmp_path / "repo"
    top.mkdir()
    _git(top, home, "init", "-b", "main")
    _git(top, home, "remote", "add", "origin", top.as_posix())
    (top / "README.md").write_text("seed\n", encoding="utf-8")
    _git(top, home, "add", "README.md")
    _git(top, home, "commit", "-q", "-m", "seed", date="2025-01-01T00:00:00Z")
    _git(top, home, "update-ref", "refs/remotes/origin/main", "HEAD")

    items = [
        ("a", "2025-01-01T01:00:00Z"),
        ("c", "2025-01-01T02:00:00Z"),
        ("b", "2025-01-01T03:00:00Z"),
        ("d", "2025-01-01T04:00:00Z"),
        ("e", "2025-01-01T04:00:00Z"),
    ]
    for item, date in items:
        rel = f".factory/fixes/{item}.json"
        path = top / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"status": "review"}\n', encoding="utf-8")
        _git(top, home, "add", rel)
        _git(top, home, "commit", "-q", "-m", f"add {item}", date=date)

    script = r"""
import json
from pathlib import Path
from forge import runner_batch, workqueue
from forge.workqueue import EligibilityPlan, PartEligibility

top = Path.cwd()
local = {item: (f"fix/{item}", top, {"status": "review"}) for item in ("a", "b", "c", "d", "e")}

def part(item, blockers, *, hold=None, plan_wait=None, approver_wait=False):
    return PartEligibility(
        item=item, story="S", part=item.split("/", 1)[1], blockers=blockers,
        assignee=None, who="anyone", can_start_manually=True,
        can_start_automatically=hold is None and plan_wait is None and not blockers,
        hold=hold, plan_wait=plan_wait, approver_wait=approver_wait,
    )

eligibility = EligibilityPlan(parts=(
    part("S/C1", ("b",)),
    part("S/C2", ("b",), approver_wait=True),
    part("S/C3", ("a",), hold=("Held", "You paused this work.")),
    part("S/C4", ("a",), plan_wait=("Waiting", "Blocked story.")),
    part("S/C5", ("a", "c")),
    part("S/C6", ("c",)),
))

# 1. No queue order: unblock count desc (b=2, c=1, a=d=e=0), then age/name asc.
no_queue = runner_batch.order_ready(top, ["d", "e", "a", "b", "c"], local, eligibility)

# 2. Unstarred-only queue order is ignored; falls back to unblock count then age.
workqueue.repo.git("config", "--local", "forge.queueOrder", "e d c a b", cwd=top)
unstarred = runner_batch.order_ready(top, ["d", "e", "a", "b", "c"], local, eligibility)

# 3. Real workqueue.move(a after b) saves "b *a c": b stays before a and only a is starred.
workqueue.repo.git("config", "--local", "--unset", "forge.queueOrder", cwd=top)
queue = [
    {"key": "a", "title": "Fix a", "place": 1, "state": "Can start now", "action": "go"},
    {"key": "b", "title": "Fix b", "place": 2, "state": "Can start now", "action": "go"},
    {"key": "c", "title": "Fix c", "place": 3, "state": "Can start now", "action": "go"},
]
workqueue.move(top, queue, "a", "b", after=True)
saved = list(workqueue._saved(top).items())
moved = runner_batch.order_ready(top, ["d", "e", "a", "b", "c"], local, eligibility)

# 4. Omitting eligibility calls workqueue.start_eligibility cleanly and falls back to age (a < c < b).
workqueue.repo.git("config", "--local", "--unset", "forge.queueOrder", cwd=top)
omitted = runner_batch.order_ready(top, ["b", "a", "c"], local)

# 5. Non-batch admission: serialize so higher-priority b (slow check) wins over older a (fast check).
single_elig = EligibilityPlan(parts=(part("S/C1", ("b",)),))
runner_batch.enabled = lambda *_: False
nb1_batch, nb1_wait = runner_batch.select(
    top, "main", local, ["a", "b"], None, [],
    eligibility=single_elig, merge_ready={"a", "b"},
)
# While b is running_ready (absent from candidates), a still waits.
nb2_batch, nb2_wait = runner_batch.select(
    top, "main", local, ["a"], None, [],
    eligibility=single_elig, merge_ready={"a", "b"},
)
# Once b leaves merge_ready, a is admitted.
nb3_batch, nb3_wait = runner_batch.select(
    top, "main", local, ["a"], None, [],
    eligibility=single_elig, merge_ready={"a"},
)

# 6. Batch mode orders candidates using order_ready (b before a), not age-only (a before b).
runner_batch.enabled = lambda *_: True
seen = []
runner_batch._head = lambda _t, _d, item, _b: (seen.append(item), f"sha-{item}")[1]
runner_batch.merge_batch.combine = lambda _t, _target, heads: f"combined-{len(heads)}"
b_batch, b_wait = runner_batch.select(
    top, "main", local, ["a", "b"], None, [],
    eligibility=single_elig, merge_ready={"a", "b"},
)

print(json.dumps({
    "no_queue": no_queue,
    "unstarred": unstarred,
    "saved": saved,
    "moved": moved,
    "omitted": omitted,
    "nb1": [nb1_batch is None, sorted(nb1_wait)],
    "nb2": [nb2_batch is None, sorted(nb2_wait)],
    "nb3": [nb3_batch is None, sorted(nb3_wait)],
    "batch_seen": seen,
    "batch_members": list(b_batch.members) if b_batch else None,
    "batch_wait": sorted(b_wait),
}))
"""
    data = _run_py(script, top, home)
    assert data["no_queue"] == ["b", "c", "a", "d", "e"]
    assert data["unstarred"] == ["b", "c", "a", "d", "e"]
    assert data["saved"] == [["b", False], ["a", True], ["c", False]]
    assert data["moved"] == ["b", "a", "c", "d", "e"]
    assert data["omitted"] == ["a", "c", "b"]
    assert data["nb1"] == [True, ["a"]]
    assert data["nb2"] == [True, ["a"]]
    assert data["nb3"] == [True, []]
    assert data["batch_seen"] == ["b", "a"]
    assert data["batch_members"] == ["b", "a"]
    assert data["batch_wait"] == ["a", "b"]
