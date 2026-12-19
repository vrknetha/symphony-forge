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
    eligibility=single_elig, merge_ready={"a", "b"}, running_ready=set(),
)
# While a (lower priority) is already running_ready, newly ready higher-priority b must wait.
nb2_batch, nb2_wait = runner_batch.select(
    top, "main", local, ["b"], None, [],
    eligibility=single_elig, merge_ready={"a", "b"}, running_ready={"a"},
)
# Once a leaves merge_ready (even if still in running_ready), b is admitted.
nb2_left_batch, nb2_left_wait = runner_batch.select(
    top, "main", local, ["b"], None, [],
    eligibility=single_elig, merge_ready={"b"}, running_ready={"a"},
)
# Once b finishes and leaves merge_ready, a is admitted.
nb3_batch, nb3_wait = runner_batch.select(
    top, "main", local, ["a"], None, [],
    eligibility=single_elig, merge_ready={"a"}, running_ready=set(),
)
# Unavailable higher-priority b (neither running_ready nor in candidates) must not block a.
nb4_batch, nb4_wait = runner_batch.select(
    top, "main", local, ["a"], None, [],
    eligibility=single_elig, merge_ready={"a", "b"}, running_ready=set(),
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
    "nb2_left": [nb2_left_batch is None, sorted(nb2_left_wait)],
    "nb3": [nb3_batch is None, sorted(nb3_wait)],
    "nb4": [nb4_batch is None, sorted(nb4_wait)],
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
    assert data["nb2"] == [True, ["b"]]
    assert data["nb2_left"] == [True, []]
    assert data["nb3"] == [True, []]
    assert data["nb4"] == [True, ["b"]]
    assert data["batch_seen"] == ["b", "a"]
    assert data["batch_members"] == ["b", "a"]
    assert data["batch_wait"] == ["a", "b"]

    # 7. Real runner._loop: (a) preserve running_ready slot when higher-priority b becomes ready;
    #    (b) do not block independent a when higher-priority b overlaps a CI-waiting PR.
    loop_top = tmp_path / "loop-repo"
    loop_top.mkdir()
    _git(loop_top, home, "init", "-b", "main")
    _git(loop_top, home, "remote", "add", "origin", loop_top.as_posix())
    (loop_top / "README.md").write_text("seed\n", encoding="utf-8")
    (loop_top / "shared.py").write_text("seed\n", encoding="utf-8")
    (loop_top / "other.py").write_text("seed\n", encoding="utf-8")
    (loop_top / "forge.toml").write_text("", encoding="utf-8")
    _git(loop_top, home, "add", ".")
    _git(loop_top, home, "commit", "-q", "-m", "seed", date="2025-01-01T00:00:00Z")
    _git(loop_top, home, "update-ref", "refs/remotes/origin/main", "HEAD")

    for name, filename, date in (
        ("a", "other.py", "2025-01-01T01:00:00Z"),
        ("b", "shared.py", "2025-01-01T02:00:00Z"),
        ("w", "shared.py", "2025-01-01T03:00:00Z"),
    ):
        wt = tmp_path / f"wt-{name}"
        _git(loop_top, home, "worktree", "add", "-q", "-b", f"fix/{name}", wt.as_posix(), "main")
        (wt / filename).write_text(f"{name}\n", encoding="utf-8")
        rel = f".factory/fixes/{name}.json"
        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt / rel).write_text('{"status": "review"}\n', encoding="utf-8")
        _git(wt, home, "add", ".")
        _git(wt, home, "commit", "-q", "-m", f"change {name}", date=date)

    loop_script = r"""
import json, os
from pathlib import Path
import forge
from forge import land, machine, repo, runner, runner_batch, runner_events, runner_recovery, task, workqueue
from forge.workqueue import EligibilityPlan, PartEligibility

top = Path.cwd().resolve()
os.environ["FORGE_TEST_ROOT"] = top.parent.as_posix()
wt_a = top.parent / "wt-a"
wt_b = top.parent / "wt-b"
wt_w = top.parent / "wt-w"
(top / "forge.toml").write_text(f'version = "{forge.__version__}"\n', encoding="utf-8")
machine.remember(top)

elig = EligibilityPlan(parts=(PartEligibility(
    item="S/C1", story="S", part="C1", blockers=("b",),
    assignee=None, who="anyone", can_start_manually=True,
    can_start_automatically=False, hold=None, plan_wait=None, approver_wait=False,
),))

runner_batch.enabled = lambda *_: False
workqueue.start_eligibility = lambda *a, **k: elig
task._merged = lambda *a, **k: False
land.needs_build = lambda *a, **k: False
runner_recovery.scan_repo = lambda *a, **k: (
    [("a", "fix/a", wt_a, {"status": "review"}),
     ("b", "fix/b", wt_b, {"status": "review"}),
     ("w", "fix/w", wt_w, {"status": "review"})],
    {}, set(), set(), set(), False, False,
)
runner_events.EventWaiter.watch_child = lambda *a, **k: None
runner_events.EventWaiter.arm_runner = lambda *a, **k: None
runner._write_json = lambda *a, **k: None
runner._collect_output = lambda *a, **k: []

def run_scenario(phases):
    state = {"idx": 0, "spawned": [], "procs": {}}
    class FakeProc:
        def __init__(self, item):
            self.item = item
            self.returncode = None
        def poll(self):
            return self.returncode
    def fake_ready(*a, **k):
        return set(phases[state["idx"]]["ready"])
    def fake_spawn(repo_top, item, **kw):
        p = FakeProc(item)
        state["procs"][item] = p
        state["spawned"].append((state["idx"], item))
        out = top.parent / f"out-{item}.log"
        out.write_text("", encoding="utf-8")
        return p, out
    def fake_begin(self):
        return {("repo", top)} if state["idx"] > 0 else set()
    def fake_wait(self, deadline=None):
        phase = phases[state["idx"]]
        if phase.get("after"):
            phase["after"](state)
        state["idx"] += 1
        if state["idx"] >= len(phases):
            raise StopIteration
    land.ready_items = fake_ready
    runner._spawn = fake_spawn
    runner_events.EventWaiter.begin_pass = fake_begin
    runner_events.EventWaiter.wait = fake_wait
    wake = top.parent / "runner.wake"
    wake.write_text("", encoding="utf-8")
    try:
        runner._loop(wake, top.parent / "runner.json", {"pid": 1})
    except StopIteration:
        pass
    return state["spawned"]

# Scenario A (Finding 1): a starts alone; while a is still running, higher-priority b becomes ready.
# b must wait until a finishes and leaves merge_ready.
def release_a(state):
    if "a" in state["procs"]:
        state["procs"]["a"].returncode = 0

s1 = run_scenario([
    {"ready": {"a"}},
    {"ready": {"a", "b"}, "after": release_a},
    {"ready": {"b"}},
])

# Scenario B (Finding 2): w waits on CI touching shared.py; higher-priority b overlaps shared.py;
# independent lower-priority a touches other.py and must still be spawned immediately.
forge_dir = repo.forge_dir(top)
land.checks.github._write_ci_pool(forge_dir, "w-wait", "w", set(), set(), False, waiting=True)
try:
    s2 = run_scenario([{"ready": {"a", "b"}}])
finally:
    land.checks.github._write_ci_pool(forge_dir, "w-wait", "w", set(), set(), False, waiting=False)

print(json.dumps({"s1": s1, "s2": s2}))
"""
    loop_data = _run_py(loop_script, loop_top, home)
    assert loop_data["s1"] == [[0, "a"], [2, "b"]]
    assert loop_data["s2"] == [[0, "a"]]


def test_2_legacy_exports_resolve_to_owners(tmp_path: Path) -> None:
    # Test-audit:
    # 1. Protects legacy public names moved between modules (publish_owner_stop on
    #    forge.runner_claim, blocked_story and story_blockers on forge.work_queue) and
    #    identity of shared state, locks, exceptions, and helpers on those shims.
    # 2. Regression: aliasing sys.modules['forge.runner_claim'] and
    #    sys.modules['forge.work_queue'] directly to their new modules dropped those
    #    re-exported names.
    # 3. Closest existing test: tests/test_runner_batch_order.py::test_1_ready_merges_and_batches_order_by_owner_unblocks_and_age,
    #    which runs subprocess Python checks against moved workflow shims via _run_py;
    #    new test function keeps batch ordering separate from legacy export compatibility.
    # 4. No production seam needed; imports the public root shims and canonical owners.
    home = tmp_path / "home"
    home.mkdir()
    script = r"""
import json
from forge import runner_claim, work_queue
from forge.runner_claim import publish_owner_stop
from forge.work_queue import blocked_story, story_blockers
from forge.workflows import runner_claim as wf_runner_claim
from forge.workflows import runner_recovery as wf_runner_recovery
from forge.workflows import work_queue as wf_work_queue
from forge.workflows import workqueue as wf_workqueue

assert publish_owner_stop is wf_runner_recovery.publish_owner_stop
assert blocked_story is wf_workqueue.blocked_story
assert story_blockers is wf_workqueue.story_blockers
assert "publish_owner_stop" in dir(runner_claim)
assert "blocked_story" in dir(work_queue)
assert "story_blockers" in dir(work_queue)
for name in ("Claim", "ClaimLost", "acquire"):
    assert getattr(runner_claim, name) is getattr(wf_runner_claim, name), name
for name in (
    "_GIT_CACHE",
    "_GIT_CACHE_LOCK",
    "invalidate_git_cache",
    "read_ref_snapshot",
    "landed_history_facts",
    "eligibility_history",
):
    assert getattr(work_queue, name) is getattr(wf_work_queue, name), name
    assert getattr(wf_workqueue, name) is getattr(wf_work_queue, name), name
print(json.dumps({"ok": True}))
"""
    assert _run_py(script, tmp_path, home) == {"ok": True}