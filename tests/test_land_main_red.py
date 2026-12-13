STORY = "FORGE-CIBASE-1"

import json
import sys

import pytest

from conftest import _install, idle_land_children
from test_land_checks import (FIX_ROUND, GREEN, ITEM, LINK, PASSING, RED, RUNS, _agent, _failing, _fix,
                              _queue, _red_then_green, _runs, _workers, env, land)  # noqa: F401

pytestmark = pytest.mark.platform
FIRST = "tests/test_x.py::test_1[new client]"
SECOND = "tests/test_y.py::test_2"
OTHER = "second-change"
SETTINGS = PASSING.replace('test = "true"', 'test = "pytest tests -q -o x=y"', 1)


def _report(*ids):
    return "\n".join(["Failed tests:", *(f"- {node}" for node in ids), "Full test log: x"])


def _pytest(env, failures, *, unnamed=False):
    _install(env.repo.bin, "pytest", f"""#!{sys.executable}
import os
import pathlib
import subprocess
import sys
args = sys.argv[1:]
assert args[:3] == ["-q", "-o", "x=y"], args
assert not subprocess.check_output(["git", "branch", "--show-current"]).strip()
head, default = subprocess.check_output(["git", "rev-parse", "HEAD", "origin/main"]).splitlines()
assert head == default
with pathlib.Path({str(env.repo.bin / "pytest-calls.jsonl")!r}).open("a", encoding="utf-8") as log:
    log.write(__import__("json").dumps(args[3:]) + "\\n")
failed = [node for node in args[3:] if node in {failures!r}]
pathlib.Path(os.environ["FORGE_TEST_RESULTS"]).write_text(
    "".join("failed " + node + "\\n" for node in failed), encoding="utf-8")
sys.exit(bool(failed) or {unnamed!r})
""")


def _state(tree, item):
    return json.loads((tree / f".factory/fixes/{item}.json").read_text("utf-8"))


def _shared(env, *, human_merges=False):
    _agent(env, SETTINGS.replace('merge = "agent"', 'merge = "human"') if human_merges else SETTINGS)
    first = _fix(env, "waiting for checks", worked=True)
    second = env.tmp / "second"
    env.repo.git("worktree", "add", "-q", "-b", f"fix/{OTHER}", str(second))
    state = {**_state(first, ITEM), "branch": f"fix/{OTHER}", "why": "Add a second greeting"}
    env.commit(second, f".factory/fixes/{OTHER}.json", json.dumps(state), "Start second fix")
    env.commit(second, "second.py", "x = 2\n", "Build second fix\n\nProof list:\n"
               f"- Done when: check: {state['done_when']}")
    env.gh.respond(*RUNS, stdout=_runs(RED)[0])
    _pytest(env, [FIRST, SECOND])
    timestamp = "2026-11-29T09:00:00.0000000Z "
    _failing(env, ("tests", LINK.format(9), timestamp + "Process exited with code 1"),
             ("test group 1 of 2", LINK.format(10), "\n".join(
                 "test group 1 of 2\tRun tests\t" + timestamp + line for line in _report(FIRST).splitlines())),
             ("test group 2 of 2", LINK.format(11), ""), attempts=(), unavailable_logs={"11"})
    _queue(env, ["run", "view", "5", "--json", "attempt"], '{"attempt": 1}', '{"attempt": 2}')
    env.gh.respond("api", "repos/{owner}/{repo}/actions/jobs/11/logs", stdout="\n".join(
        timestamp + line for line in _report(SECOND).splitlines()))
    idle_land_children(env.repo)
    done = env.repo.forge("land", "--all")
    assert done.returncode == 0, done.stdout + done.stderr
    return first, second, done.stdout


def test_1_two_branches_wait_for_one_default_branch_fix(land):
    first, second, output = _shared(land)
    assert "waits for" in output, output
    fix = _state(first, ITEM)["main_red_fix"]
    assert _state(second, OTHER)["main_red_fix"] == fix
    fixes = [line for line in land.repo.git("branch", "--list", "fix/*", "--format=%(refname:short)").splitlines()
             if line not in (f"fix/{ITEM}", f"fix/{OTHER}")]
    assert fixes == [f"fix/{fix}"]
    why = json.loads(land.repo.git("show", f"fix/{fix}:.factory/fixes/{fix}.json"))["why"]
    assert FIRST in why and SECOND in why
    for item in (ITEM, OTHER):
        assert f"{item}: it waits for the fix {fix}" in output
    assert "its builder has the round" not in output
    assert not _workers(land)


@pytest.mark.parametrize("case", ["passes", "unnamed", "local-unnamed", "not-pytest", "mixed", "other-check"])
def test_2_unexplained_checks_go_to_the_builder(land, case):
    _red_then_green(land, PASSING if case == "not-pytest" else SETTINGS)
    _pytest(land, [] if case in ("passes", "local-unnamed") else [FIRST], unnamed=case == "local-unnamed")
    report = "collection failed" if case == "unnamed" else _report(FIRST, SECOND) if case == "mixed" else _report(FIRST)
    checks = [("tests", LINK.format(9), report)]
    if case == "other-check":
        checks.append(("lint", LINK.format(10), "lint failed"))
    _failing(land, *checks, attempts=('{"attempt": 2}',))
    done = land.repo.forge("land", ITEM)
    assert done.returncode == 0, done.stdout + done.stderr
    assert FIX_ROUND in done.stdout
    assert len(_workers(land)) == 1
    assert not land.repo.git("branch", "--list", "fix/the-default-branch-*")
    calls = land.repo.bin / "pytest-calls.jsonl"
    if case in ("passes", "local-unnamed", "mixed"):
        assert json.loads(calls.read_text("utf-8")) == ([FIRST, SECOND] if case == "mixed" else [FIRST])
    else:
        assert not calls.exists()


def test_3_waiting_branches_merge_the_repaired_default(land):
    first, second, _ = _shared(land, human_merges=True)
    fix = _state(first, ITEM)["main_red_fix"]
    land.repo.git("merge", "--ff-only", f"fix/{fix}")
    land.commit(land.repo.path, "repaired.py", "x = 1\n")
    repaired = land.repo.git("rev-parse", "HEAD")
    land.repo.git("push", str(land.tmp / "remote.git"), "main")
    _queue(land, RUNS, *_runs(GREEN, GREEN, GREEN, GREEN))
    for item, tree in ((ITEM, first), (OTHER, second)):
        done = land.repo.forge("land", item)
        assert done.returncode == 0, done.stdout + done.stderr
        branch = f"origin/fix/{item}"
        assert land.repo.git("merge-base", repaired, branch, cwd=tree) == repaired
        checked = {arg.split("/commits/")[1].split("/")[0]
                   for call in land.gh_calls("api", path="/check-runs?") for arg in call if "/commits/" in arg}
        new_heads = set(land.repo.git("rev-list", f"{repaired}..{branch}", "--ancestry-path", cwd=tree).splitlines())
        assert checked & new_heads
        assert "main_red_fix" not in _state(tree, item)
        assert f"{item} is ready; a human merges" in done.stdout
    assert not _workers(land)


def test_4_dropped_repair_releases_the_branch_once(land):
    first, _, _ = _shared(land, human_merges=True)
    fix = _state(first, ITEM)["main_red_fix"]
    branch = f"fix/{ITEM}"
    red_head = land.repo.git("rev-parse", f"origin/{branch}")
    # GitHub reuses the failure for a records-only push, but the new job has no pytest log.
    reused = json.dumps([{"name": "tests", "bucket": "fail", "link": LINK.format(12)}])
    gh = land.repo.bin / "gh"
    _install(land.repo.bin, "gh", gh.read_text("utf-8").replace(
        'queues = here / "gh-queues.json"', f"""
if args[:3] == ["pr", "checks", {branch!r}] and heads().get("refs/heads/" + args[2]) != {red_head!r}:
    answer({reused!r}, 1)
if args[:len({RUNS!r})] == {RUNS!r}:
    sha = args[-1].split("/commits/")[1].split("/")[0]
    built = subprocess.run(["git", "--git-dir", remote, "cat-file", "-e", sha + ":work-1.txt"],
                           capture_output=True, timeout=60).returncode == 0
    answer({_runs(GREEN)[0]!r} if built else {_runs(RED)[0]!r})
queues = here / "gh-queues.json"
""", 1))
    land.gh.respond("run", "view", "--job", "12", stdout="Process exited with code 1\n")
    done = land.repo.forge("fix", "drop", fix, "--because", "Use a different repair")
    assert done.returncode == 0, done.stdout + done.stderr
    done = land.repo.forge("land", ITEM)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "was dropped or stopped; the branch goes back to its builder." in done.stdout
    assert FIX_ROUND in done.stdout
    worker, = _workers(land)
    checks = worker["prompt"].partition("### Failing checks\n")[2].split("\n## ", 1)[0]
    assert FIRST in checks and SECOND in checks
    again = land.repo.forge("land", ITEM)
    assert again.returncode == 0, again.stdout + again.stderr
    assert "was dropped or stopped" not in again.stdout
    assert len(_workers(land)) == 1
