"""Command proof: conflicts end CI waiting; land retries close's real default merge.

Audit: a missing mergeability check waits to timeout, and a dropped land retry never
merges the advanced default. Existing tests cover conflicts present before close,
not a default update during CI. Only GitHub and elapsed time are faked.
Includes src/forge/migration_warnings.py so related runs cover snapshot reuse across close retries.
"""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from conftest import GH_STUB, ROOT, _install
from test_close import GREEN, env  # noqa: F401
from test_land import BRANCH, GH, ITEM, RUNS, URL, _fix, _queue, _runs
from test_setup import _fresh_client

STORY = "conflicting-pr-check-waits"


@pytest.fixture(params=["new"])
def client(env, request, monkeypatch):
    repo = env.repo
    config = (repo.path / "forge.toml").read_text(encoding="utf-8")
    if request.param == "new":
        path, made = _fresh_client(repo, env.gh, env.tmp)
        assert made.returncode == 0, made.stderr
        repo.path = path
        repo.git("switch", "-qc", "fix/upgrade-client")
    else:
        repo.git("switch", "-qc", "fix/upgrade-client")
        shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", repo.path,
                        dirs_exist_ok=True)
        repo.git("add", "-A")
        repo.git("commit", "-qm", "Adopt the earlier release")
    repo.write(".factory/fixes/upgrade-client.json", json.dumps({
        "kind": "fix", "branch": "fix/upgrade-client", "status": "working",
        "why": "Refresh client guidance", "done_when": "Guidance uses this release"}))
    env.commit(repo.path, "forge.toml", config)
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stderr
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Refresh client guidance", "--allow-empty")
    remote = Path(repo.git("remote", "get-url", "origin")).as_posix()
    _publish_default(repo, remote)
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", "fix/upgrade-client")
    _install(repo.bin, "gh", GH.format(python=sys.executable, remote=remote, url=URL)
             + GH_STUB.format(python=sys.executable).split("\n", 1)[1])
    env.checks(GREEN)
    # No real sleeps. Check lookups prove there is no repeated CI polling; other
    # command steps may legitimately sleep while cleaning up a reviewer process.
    folder = env.tmp / "clock"
    folder.mkdir()
    (folder / "sitecustomize.py").write_text(
        "import subprocess, sys, threading, time\nfrom pathlib import Path\nfrom types import SimpleNamespace\n"
        "# Bind subprocess deadlines before faking Forge's clock; keep its polling real too.\n"
        "subprocess.time = SimpleNamespace(sleep=time.sleep)\n"
        f"log = Path({json.dumps((folder / 'sleeps').as_posix())})\n"
        "real = time.monotonic\nelapsed = 0\n"
        "def sleep(seconds):\n"
        "    global elapsed\n    elapsed += seconds\n"
        "    with log.open('a') as file: file.write(str(seconds) + '\\n')\n"
        "wait = threading.Condition.wait\n"
        "def condition_wait(self, timeout=None):\n"
        "    if timeout and sys._getframe(1).f_code.co_filename.endswith('runner_events.py'):\n"
        "        if wait(self, min(0.02, timeout)):\n"
        "            return True\n"
        "        sleep(timeout)\n"
        "        return False\n"
        "    return wait(self, timeout)\n"
        "threading.Condition.wait = condition_wait\n"
        "time.sleep = sleep\ntime.monotonic = lambda: real() + elapsed\n",
        encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(folder) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "60")
    monkeypatch.setenv("FORGE_CHECKS_POLL", "60")
    return env, folder / "sleeps", remote


def _publish_default(repo, remote):
    repo.git("push", "-q", "origin", "HEAD:refs/heads/prepared")
    repo.git("update-ref", "refs/heads/main", repo.git("rev-parse", "HEAD"), cwd=remote)
    repo.git("fetch", "-q", "origin", "main")


def _advance_during_ci(env, remote, conflict, *, during_merge=False):
    repo = env.repo
    repo.git("switch", "fix/upgrade-client")
    env.commit(repo.path, "app.py", "print('base')\n")
    guide = (repo.path / "AGENTS.md").read_text(encoding="utf-8")
    env.commit(repo.path, "AGENTS.md", guide.replace("Working here with Forge", "Old guide", 1))
    _publish_default(repo, remote)
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", "fix/upgrade-client")
    where = _fix(env, "working", worked=True)
    env.commit(where, "AGENTS.md", guide)
    before = repo.git("rev-parse", "HEAD", cwd=where)
    repo.git("switch", "-qc", "fix/default-update")
    repo.write(".factory/fixes/default-update.json", json.dumps({
        "kind": "fix", "branch": "fix/default-update", "status": "working",
        "why": "Update the default", "done_when": "Default is updated"}))
    env.commit(repo.path, "app.py" if conflict else "default.txt",
               "print('default')\n" if conflict else "Default update\n")
    env.commit(repo.path, "AGENTS.md", guide.replace("Working here with Forge", "Default guide", 1))
    moved = repo.git("rev-parse", "HEAD")
    repo.git("push", "-q", "origin", "HEAD:refs/heads/default-update")
    # GitHub's first CI read races a default-branch update after close fetched it.
    # Subsequent responses follow the real remote heads, so only a real close
    # merge and push can restore checks.
    stub = repo.bin / "gh"
    script = '''
if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:
    if {during_merge} and not (here / "first-green").exists():
        (here / "first-green").touch()
        answer({green})
    subprocess.run(["git", "update-ref", "refs/heads/main", {moved}], cwd=remote, check=True)
    refs = heads()
    head = refs.get("refs/heads/" + {branch}, "")
    clean = subprocess.run(["git", "merge-tree", "--write-tree", refs["refs/heads/main"], head],
                           cwd=remote, capture_output=True).returncode == 0
    answer({green})
if args[:2] == ["pr", "view"] and "--json" in args and "mergeable" in args[args.index("--json") + 1]:
    refs = heads()
    head = refs.get("refs/heads/" + args[2], "")
    clean = subprocess.run(["git", "merge-tree", "--write-tree", refs["refs/heads/main"], head],
                           cwd=remote, capture_output=True).returncode == 0
    answer(json.dumps({{"mergeable": "MERGEABLE" if clean else "CONFLICTING", "headRefOid": head}}))
'''.format(moved=repr(moved), branch=repr(BRANCH), green=repr(_runs(GREEN)[0]),
           during_merge=repr(during_merge))
    stub.write_text(stub.read_text(encoding="utf-8").replace(
        'merged = here / "github-merged"', script + '\nmerged = here / "github-merged"'),
        encoding="utf-8")
    return where, before, moved


@pytest.mark.parametrize("mode", ["conflict", "unknown-once", "unknown-always", "merge-conflict",
                                  "lookup-error", "lookup-unreadable", "lookup-wrong-shape"])
def test_1_close_and_merge_check_clashes_before_green_checks(client, monkeypatch, mode):
    env, _, remote = client
    repo = env.repo
    if mode.startswith("lookup-"):
        _fix(env, "working", worked=True)
        response = {"lookup-error": ("", 1), "lookup-unreadable": ("not JSON", 0),
                    "lookup-wrong-shape": ("[]", 0)}[mode]
        script = '''
if args[:2] == ["pr", "view"] and "--json" in args and "mergeable" in args[args.index("--json") + 1]:
    answer(RESPONSE, CODE)
'''.replace("RESPONSE", repr(response[0])).replace("CODE", str(response[1]))
        stub = repo.bin / "gh"
        stub.write_text(stub.read_text(encoding="utf-8").replace(
            'merged = here / "github-merged"', script + '\nmerged = here / "github-merged"'),
            encoding="utf-8")
        monkeypatch.setenv("FORGE_CHECKS_WAIT", "0")
        done = repo.forge("close", ITEM)
        assert done.returncode == 1, done.stdout + done.stderr
        assert "not green yet" in done.stderr and "GitHub did not answer" in done.stderr
        assert "Ready:" not in done.stdout
        assert len(env.gh_calls(*RUNS)) == 1
        assert not env.gh_calls("pr", "ready")
        return
    if mode == "merge-conflict":
        repo.git("switch", "fix/upgrade-client")
        env.commit(repo.path, "forge.toml", (repo.path / "forge.toml").read_text(encoding="utf-8")
                   + 'merge = "agent"\n')
        _publish_default(repo, remote)
        repo.git("switch", "main")
        repo.git("merge", "--ff-only", "fix/upgrade-client")
        _advance_during_ci(env, remote, conflict=False, during_merge=True)
        closed = repo.forge("close", ITEM)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        done = repo.forge("merge", ITEM)
        assert done.returncode == 0, done.stdout + done.stderr
        assert len(env.gh_calls("pr", "merge")) == 1
        assert repo.git("show", "origin/main:default.txt") == "Default update"
        return
    if mode.startswith("unknown"):
        _fix(env, "working", worked=True)
        script = '''
if args[:2] == ["pr", "view"] and "--json" in args and "mergeable" in args[args.index("--json") + 1]:
    marker = here / "mergeability-look"
    state = "UNKNOWN" if not marker.exists() or ALWAYS else "MERGEABLE"
    marker.touch()
    answer(json.dumps({"mergeable": state, "headRefOid": heads()["refs/heads/" + args[2]]}))
'''.replace("ALWAYS", repr(mode == "unknown-always"))
        stub = repo.bin / "gh"
        stub.write_text(stub.read_text(encoding="utf-8").replace(
            'merged = here / "github-merged"', script + '\nmerged = here / "github-merged"'),
            encoding="utf-8")
        monkeypatch.setenv("FORGE_CHECKS_WAIT", "0" if mode == "unknown-always" else "120")
        done = repo.forge("close", ITEM)
        if mode == "unknown-always":
            assert done.returncode == 1, done.stdout + done.stderr
            assert "not green yet" in done.stderr and "Ready:" not in done.stdout
            assert len(env.gh_calls(*RUNS)) == 1
        else:
            assert done.returncode == 0, done.stdout + done.stderr
            assert "Ready:" in done.stdout
            assert len(env.gh_calls(*RUNS)) == 2
        return
    _advance_during_ci(env, remote, conflict=True)
    done = env.repo.forge("close", ITEM)
    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stderr.endswith(
        "GitHub reports this pull request clashes with the default branch, so it runs no checks on it.\n"
        f"Next: forge close {ITEM}, which brings the default branch in\n")
    assert "has not reported" not in done.stderr
    assert len(env.gh_calls(*RUNS)) == 1


@pytest.mark.parametrize("conflict", [False, True], ids=["merges-default", "needs-person"])
def test_2_land_retries_close_to_merge_default_or_report_its_conflict(client, conflict):
    env, _, remote = client
    where, before, moved = _advance_during_ci(env, remote, conflict)
    done = env.repo.forge("land", ITEM)
    assert len(env.gh_calls(*RUNS)) == (1 if conflict else 2)
    if conflict:
        assert done.returncode == 1, done.stdout + done.stderr
        assert f"Stopped: {ITEM} needs you." in done.stdout
        assert "Merging main into fix/tidy-readme conflicts in AGENTS.md, app.py." in done.stderr
        assert f"Next: forge work {ITEM} to merge the default branch and continue this work" in done.stderr
        assert "has not reported" not in done.stderr
        assert not env.gh_calls("pr", "merge")
        assert env.repo.git("status", "--porcelain", cwd=where) == ""
    else:
        assert done.returncode == 0, done.stdout + done.stderr
        assert "clean review and green checks" in done.stdout
        env.repo.git("merge-base", "--is-ancestor", moved, "HEAD", cwd=where)
        env.repo.git("merge-base", "--is-ancestor", before, "HEAD", cwd=where)
        assert (where / "default.txt").read_text(encoding="utf-8") == "Default update\n"


@pytest.mark.parametrize("command", ["close", "land"])
def test_3_clean_pull_request_keeps_normal_waiting(client, command, monkeypatch):
    env, sleeps, _ = client
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "120")  # allow the full default poll before the deadline
    _fix(env, "working", worked=True)
    stub = env.repo.bin / "gh"
    stub.write_text(stub.read_text(encoding="utf-8").replace(
        'if args[:2] == ["pr", "view"]:',
        'if args[:2] == ["pr", "view"] and "--json" in args and '
        '"mergeable" in args[args.index("--json") + 1]:\n'
        '    answer(json.dumps({"mergeable": "MERGEABLE", '
        '"headRefOid": heads()["refs/heads/" + args[2]]}))\n'
        'if args[:2] == ["pr", "view"]:'), encoding="utf-8")
    _queue(env, RUNS, *_runs([], GREEN))
    done = env.repo.forge(command, ITEM)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "clean review and green checks" in done.stdout
    assert len(env.gh_calls(*RUNS)) == 2
    assert sum(float(value) for value in sleeps.read_text(encoding="utf-8").splitlines()) == pytest.approx(
        60, abs=2)


def test_4_land_recovers_a_conflict_during_merge_check_revalidation(client):
    env, _, remote = client
    repo = env.repo
    repo.git("switch", "fix/upgrade-client")
    env.commit(repo.path, "forge.toml", (repo.path / "forge.toml").read_text(encoding="utf-8")
               + 'merge = "agent"\n')
    _publish_default(repo, remote)
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", "fix/upgrade-client")
    _advance_during_ci(env, remote, conflict=False, during_merge=True)
    done = repo.forge("land", ITEM)
    assert done.returncode == 0, done.stdout + done.stderr
    # Merge now owns this retry; land need not start a second outer close step.
    assert "Forge will run close again, then retry the merge." in done.stdout
    assert len(env.review_calls()) == 2
    assert len(env.gh_calls("pr", "merge")) == 1
    assert repo.git("show", "origin/main:default.txt") == "Default update"
    assert len(env.gh_calls(*RUNS)) == 4


def test_5_land_stops_if_github_still_reports_a_conflict_after_close(client):
    env, _, _ = client
    _fix(env, "working", worked=True)
    env.checks([])
    stub = env.repo.bin / "gh"
    stub.write_text(stub.read_text(encoding="utf-8").replace(
        'if args[:2] == ["pr", "view"]:',
        'if args[:2] == ["pr", "view"] and "--json" in args and '
        '"mergeable" in args[args.index("--json") + 1]:\n'
        '    answer(json.dumps({"mergeable": "CONFLICTING", '
        '"headRefOid": heads()["refs/heads/" + args[2]]}))\n'
        'if args[:2] == ["pr", "view"]:'), encoding="utf-8")
    done = env.repo.forge("land", ITEM)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "GitHub reports this pull request clashes with the default branch" in done.stderr
    assert done.stdout.count(f"Closing {ITEM}.") == 2
    assert len(env.gh_calls(*RUNS)) == 2
