from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from conftest import ROOT
from test_close import env, finding, report  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (  # noqa: F401
    TWO_PART_PLAN, _approve, _human_merge, _install_multi_gh, _lock_is_free,
    _runner_exited, _runner_lock, _runner_log, _setup_two_part_story, _wait_for, runner_cleanup,
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices
from test_runner_wait_for_stop import _owner_stop
from test_worker import calls

STORY = "FORGE-RUNNER-2"


@pytest.mark.platform
def test_9_runner_finishes_its_wait_for_review_evidence_without_opening_a_stop(
        land, tmp_path, monkeypatch, fake_clock):
    # The queue test cannot catch the background runner recording an owner stop.
    monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    _install_multi_gh(land, tmp_path)
    item = "greet-readers"
    started = land.repo.forge("fix", "start", "Greet readers", "--done", "Greet readers",
                              "--slug", item)
    assert started.returncode == 0, started.stdout + started.stderr
    unavailable = {"exit": 3, "report": None, "say": "connection reset by peer"}
    land.reviews(*([unavailable] * 16))
    monkeypatch.delenv("FORGE_NO_RUNNER")

    assert land.repo.forge("lanes").returncode == 0
    def log():
        return _runner_log(land)

    def exhausted():
        return log().count("Evidence is pending:") >= 3 and len(land.review_calls()) >= 12

    _wait_for(exhausted, timeout=90, detail=log)

    calls = land.review_calls()
    assert "Evidence is pending: the review from Codex is missing." in log(), log()
    assert len(calls) >= 12, calls
    assert len({call["head"] for call in calls}) == 1, calls
    assert f"[stop {item} " not in log()
    assert "Fix round " not in log()

    notice = land.repo.forge("next", "--wait", timeout=30)
    assert notice.returncode == 0, notice.stdout + notice.stderr
    assert "Evidence is pending: the review from Codex is missing." in notice.stdout, notice.stdout
    assert f"Next: forge land {item}" in notice.stdout, notice.stdout


@pytest.mark.platform
@pytest.mark.parametrize("case", [
    "recent_story", "older_active_story", "recent_fix", "idle_story", "idle_fix",
    "dropped_fix_retained_checkout",
])
def test_1_runner_takes_recent_work(case, land, tmp_path, monkeypatch, claude_payload, fake_clock):
    _install_multi_gh(land, tmp_path)
    _agent(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    now = datetime.now(timezone.utc)
    # Give each case its own remote because the GitHub stub shares a PR number.
    if case == "dropped_fix_retained_checkout":
        assert land.repo.forge("fix", "start", "Dropped fix", "--done", "Stays dropped",
                               "--slug", "dropped-fix").returncode == 0
        checkout = tmp_path / "repo-fix-dropped-fix"
        land.commit(checkout, ".gitignore", "local-data/\n", "Ignore local data")
        (checkout / "local-data").mkdir()
        (checkout / "local-data" / "notes.txt").write_text("keep locally\n", encoding="utf-8")
        dropped = land.repo.forge("fix", "drop", "dropped-fix", "--because", "Pause this fix")
        assert dropped.returncode == 0, dropped.stdout + dropped.stderr
        assert checkout.exists()
        monkeypatch.delenv("FORGE_NO_RUNNER")
        assert land.repo.forge("lanes").returncode == 0
        _wait_for(lambda: _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
        assert checkout.exists()
        assert not calls(land.repo.bin / "claude-sdk-calls.jsonl")
        assert not (land.repo.bin / "merged-fix-dropped-fix").exists()
        return
    if case in ("recent_fix", "idle_fix"):
        slug = "idle-fix" if case == "idle_fix" else "recent-fix"
        age_days = 8 if case == "idle_fix" else 3
        monkeypatch.setenv("FORGE_NOW", (now - timedelta(days=age_days)).isoformat())
        assert land.repo.forge("fix", "start", f"Fix {slug}", "--done", f"Build {slug}",
                               "--slug", slug).returncode == 0
        merged = f"merged-fix-{slug}"
    else:
        folder = _setup_two_part_story(land, key=STORY)
        approval_days = 8 if case in ("older_active_story", "idle_story") else 3
        monkeypatch.setenv("FORGE_NOW", (now - timedelta(days=approval_days)).isoformat())
        _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
        # Approval runs in the native Claude host. The setup build and runner use
        # the local SDK worker stub under the normal fake coordinator.
        monkeypatch.delenv("CLAUDECODE", raising=False)
        monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
        if case == "older_active_story":
            monkeypatch.setenv("FORGE_NOW", (now - timedelta(days=1)).isoformat())
            assert land.repo.forge("task", "start", f"{STORY}/ONE").returncode == 0
            assert land.repo.forge("land", f"{STORY}/ONE").returncode == 0
        merged = f"merged-task-{STORY}-TWO"
    monkeypatch.delenv("FORGE_NOW")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0

    _wait_for(lambda: _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
    assert (land.repo.bin / merged).exists(), _runner_log(land)


def _check_for_work_and_reload(land, tmp_path, monkeypatch, claude_payload):
    source = tmp_path / "source"
    shutil.copytree(ROOT / "src" / "forge", source / "forge", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / ".codex" / "skills" / "test-audit",
                    tmp_path / ".codex" / "skills" / "test-audit")
    _install_multi_gh(land, tmp_path, source=source)
    _agent(land, 'merge = "human"\n')
    monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    folder = _setup_two_part_story(land, key=STORY)
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    assert land.repo.forge("fix", "start", "Owner stop", "--done", "Owner resumes",
                           "--slug", "owner-stop").returncode == 0
    _owner_stop(land.repo, "owner-stop")
    # Simulate an existing install so the old runner reaches the polling gap.
    legacy = tmp_path / "config" / "forge" / "runner-installed-at"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    stamp = "2020-01-01T00:00:00+00:00\n"
    legacy.write_text(stamp, encoding="utf-8")

    monkeypatch.delenv("FORGE_NO_RUNNER")
    code = (f"import sys; sys.path.insert(0, {source.as_posix()!r}); "
            "from forge.cli import main; raise SystemExit(main())")
    command = subprocess.run([sys.executable, "-c", code, "lanes"], cwd=land.repo.path,
                             capture_output=True, text=True, timeout=30)
    assert command.returncode == 0, command.stderr

    def log():
        return _runner_log(land)

    _wait_for(lambda: f"{STORY}/ONE is ready; a human merges" in log(), detail=log)
    _human_merge(land, tmp_path, f"task/{STORY}-ONE")
    _wait_for(lambda: f"{STORY}/TWO is ready; a human merges" in log(), timeout=20, detail=log)

    info = tmp_path / "config" / "forge" / "runner.json"
    old_pid = json.loads(info.read_text("utf-8"))["pid"]
    code_file = source / "forge" / "runner.py"
    modified = max(path.stat().st_mtime for path in (source / "forge").rglob("*.py")) + 5
    os.utime(code_file, (modified, modified))

    def replaced():
        try:
            pid = json.loads(info.read_text("utf-8"))["pid"]
        except (OSError, ValueError):
            return False
        return pid != old_pid and not _lock_is_free(_runner_lock(tmp_path))

    _wait_for(replaced, timeout=15, detail=log)
    _human_merge(land, tmp_path, f"task/{STORY}-TWO")
    _wait_for(lambda: _runner_exited(tmp_path))
    assert (tmp_path / "repo-fix-owner-stop").exists()
    assert legacy.read_text("utf-8") == stamp


def _repo_retry_failure_is_reported_once(land, tmp_path, monkeypatch, claude_payload):
    # Test-audit: a continuing fetch outage must publish one terminal result, not wake each later wait.
    # Closest coverage is test_2's runner lifecycle cases, which do not read terminal repo failures.
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.05")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    _install_multi_gh(land, tmp_path)
    _agent(land, 'merge = "human"\n')
    folder = _setup_two_part_story(land, key=STORY)
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)

    def log():
        return _runner_log(land)

    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0
    item = f"{STORY}/ONE"
    _wait_for(lambda: f"{item} is ready; a human merges" in log(), timeout=90, detail=log)
    initial = land.repo.forge("next", "--wait", timeout=30)
    assert initial.returncode == 0, initial.stdout + initial.stderr
    assert f"{item} needs you:" in initial.stdout
    origin = land.repo.git("remote", "get-url", "origin")
    unavailable = (tmp_path / "unavailable-remote.git").as_posix()
    land.repo.git("remote", "set-url", "origin", unavailable)

    first = land.repo.forge("next", "--wait", timeout=90)
    assert first.returncode == 0, first.stdout + first.stderr
    assert first.stdout.count("Forge stopped retrying.") == 1, first.stdout
    assert "Forge could not fetch changes from the remote repository." in first.stdout

    output = tmp_path / "second-wait.log"
    fetch_failures = "git fetch failed:"
    with output.open("w+b") as stream, subprocess.Popen(
        [sys.executable, str(land.repo.bin / "forge"), "next", "--wait"],
        cwd=land.repo.path,
        env={**os.environ, "FORGE_NO_RUNNER": "1"},
        stdin=subprocess.DEVNULL,
        stdout=stream,
        stderr=subprocess.STDOUT,
    ) as wait:
        try:
            _wait_for(lambda: log().count(fetch_failures) >= 9, timeout=30, detail=log)
            assert wait.poll() is None, output.read_text(encoding="utf-8")
        finally:
            if wait.poll() is None:
                wait.kill()
            wait.wait(timeout=10)

    fetch_head = land.repo.path / ".git" / "FETCH_HEAD"
    previous_fetch = fetch_head.stat().st_mtime_ns if fetch_head.exists() else 0
    land.repo.git("remote", "set-url", "origin", origin)
    _wait_for(lambda: fetch_head.exists() and fetch_head.stat().st_mtime_ns > previous_fetch,
              timeout=30, detail=log)
    land.repo.git("remote", "set-url", "origin", unavailable)
    repeated = land.repo.forge("next", "--wait", timeout=90)
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert repeated.stdout.count("Forge stopped retrying.") == 1, repeated.stdout


def _pr_identity_ignores_older_and_production_merges(land, tmp_path, monkeypatch):
    # Test-audit: resuming multiple parked human merge waits with a stale OPEN pull:state entry
    # or stateless check entry for an earlier merged PR #5 (or production PR #6) must resolve
    # unpinned branches authoritatively instead of batching #5 and marking the open PR merged.
    monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.2")
    _install_multi_gh(land, tmp_path)
    _agent(land, 'merge = "human"\nrelease_branch = "production"\n')
    for slug, file_name in (("open-fix", "open.txt"), ("sibling-fix", "sibling.txt")):
        assert land.repo.forge("fix", "start", f"Ship {slug}", "--done", f"Ship {slug}", "--slug", slug).returncode == 0
        tree = tmp_path / f"repo-fix-{slug}"
        land.commit(tree, file_name, f"{slug}\n", f"Add {file_name}\n\nProof list:\n- Done when: check: read {file_name}")
        closed = land.close(slug)
        assert closed.returncode == 0, closed.stdout + closed.stderr
    branch, sibling = "fix/open-fix", "fix/sibling-fix"

    def log():
        return _runner_log(land)

    # First runner parks both fixes as ready for human merge; then stop it to test resuming both waits.
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: "open-fix is ready; a human merges" in log()
              and "sibling-fix is ready; a human merges" in log(), timeout=60, detail=log)
    info = tmp_path / "config" / "forge" / "runner.json"
    _wait_for(lambda: info.exists(), timeout=15, detail=log)
    pid = json.loads(info.read_text("utf-8"))["pid"]
    os.kill(pid, 9 if os.name != "nt" else 15)
    _wait_for(lambda: _lock_is_free(_runner_lock(tmp_path)), timeout=30, detail=log)
    info.unlink(missing_ok=True)

    # Seed an earlier merged PR #5 on main and a merged PR #6 on production in gh, plus BOTH a
    # stale OPEN pull:state entry for #5 and a stateless check entry for #5 alongside sibling #8.
    earlier = {"number": 5, "state": "MERGED", "headRefName": branch, "baseRefName": "main",
               "headRefOid": "1" * 40, "mergeable": "MERGEABLE"}
    prod = {"number": 6, "state": "MERGED", "headRefName": branch, "baseRefName": "production",
            "headRefOid": "2" * 40, "mergeable": "MERGEABLE"}
    (land.repo.bin / "extra-prs-fix-open-fix.json").write_text(json.dumps([earlier, prod]), encoding="utf-8")
    watch_file = land.repo.path / ".git" / "forge" / "github-watch.json"
    watch_file.parent.mkdir(parents=True, exist_ok=True)
    watch_file.write_text(json.dumps({"targets": {
        json.dumps([branch, "old-head"]): {"pull": {
            "at": time.monotonic(), "due": time.monotonic() + 3600.0, "delay": 60.0,
            "body": {"number": 5, "headRefName": branch, "headRefOid": "1" * 40, "mergeable": "MERGEABLE"},
            "etag": None, "error": "", "connection": False,
        }},
        json.dumps([branch, ""]): {"pull:state": {
            "at": 1.0, "due": 0.0, "delay": 60.0,
            "body": {**earlier, "state": "OPEN"},
            "etag": None, "error": "", "connection": False,
        }},
        json.dumps([sibling, ""]): {"pull:state": {
            "at": 1.0, "due": 0.0, "delay": 60.0,
            "body": {"number": 8, "state": "OPEN", "headRefName": sibling, "baseRefName": "main",
                     "headRefOid": "3" * 40, "mergeable": "MERGEABLE"},
            "etag": None, "error": "", "connection": False,
        }},
    }}), encoding="utf-8")
    (land.repo.bin / "gh-calls.jsonl").unlink(missing_ok=True)

    # Second runner resumes both parked waits unpinned; it must never batch or view #5/#6.
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: sum(1 for c in land.gh_calls()
                          if c[:2] == ["pr", "list"] and "--head" in c and branch in c
                          and "--state" in c) >= 3,
              timeout=30, detail=log)
    calls = land.gh_calls()
    assert not any(c[:3] in (["pr", "view", "5"], ["pr", "view", "6"]) for c in calls), calls
    assert not any("pullRequest(number:5)" in " ".join(c) or "pullRequest(number:6)" in " ".join(c)
                   for c in calls), calls
    assert not _runner_exited(tmp_path), log()
    assert (tmp_path / "repo-fix-open-fix").exists()
    # Now merge both actual open PRs; the runner records both merges, tidies worktrees, and exits.
    _human_merge(land, tmp_path, branch)
    _human_merge(land, tmp_path, sibling)
    _wait_for(lambda: not (tmp_path / "repo-fix-open-fix").exists()
              and not (tmp_path / "repo-fix-sibling-fix").exists()
              and _runner_exited(tmp_path),
              timeout=60, detail=log)


def _closed_dependency_pr_replaces_and_wakes_dependent(land, tmp_path, monkeypatch):
    # Test-audit: a closed dependency PR must not permanently stop receiving updates;
    # a replacement PR merging on that branch must still wake and merge the stacked dependent.
    monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.2")
    _install_multi_gh(land, tmp_path)
    _agent(land, 'merge = "agent"\n')
    teammate = tmp_path / "teammate"
    land.repo.git("clone", "-q", land.repo.git("remote", "get-url", "origin"), str(teammate))
    land.repo.git("switch", "-c", "fix/dep-base", cwd=teammate)
    land.commit(teammate, ".factory/fixes/dep-base.json",
                json.dumps({"branch": "fix/dep-base", "status": "working", "kind": "fix",
                            "why": "Base fix", "done_when": "Base change"}), "Start dep-base")
    land.commit(teammate, "base.txt", "base\n", "Add base")
    land.repo.git("push", "-q", "origin", "fix/dep-base", cwd=teammate)
    land.repo.git("fetch", "-q", "origin")
    # Publish an initial open PR #7 for dep-base (so dep-child gets #8 without colliding).
    base_pr_data = {
        "number": 7, "state": "OPEN", "body": "", "headRefName": "fix/dep-base",
        "baseRefName": "main", "mergedAt": None, "mergeCommit": None, "mergedBy": None,
    }
    base_pr = land.repo.bin / "pr-fix-dep-base.json"
    base_pr.write_text(json.dumps(base_pr_data), encoding="utf-8")

    assert land.repo.forge("fix", "start", "Child fix", "--done", "Child change", "--slug", "dep-child").returncode == 0
    child_tree = tmp_path / "repo-fix-dep-child"
    state_file = child_tree / ".factory" / "fixes" / "dep-child.json"
    state = json.loads(state_file.read_text("utf-8"))
    state["stacked_on"] = "dep-base"
    land.commit(child_tree, ".factory/fixes/dep-child.json", json.dumps(state), "Stack on dep-base")

    def log():
        return _runner_log(land)

    def dep_list_calls():
        return sum(1 for c in land.gh_calls()
                   if c[:2] == ["pr", "list"] and "--head" in c and "fix/dep-base" in c and "--state" in c)

    lock_base = land.repo.path / ".git" / "forge" / "land-dep-base.lock"
    lock_base.parent.mkdir(parents=True, exist_ok=True)
    lock_base.touch()
    holder = subprocess.Popen([sys.executable, "-c", QUEUE_HOLDER, lock_base.as_posix()],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "LOCKED"
        monkeypatch.delenv("FORGE_NO_RUNNER")
        assert land.repo.forge("lanes").returncode == 0
        # Wait until the runner watches dep-base for dep-child's dependency wait.
        _wait_for(lambda: dep_list_calls() >= 1, timeout=60, detail=log)
        # Close PR #7; the watcher must keep polling for a reopened or replacement PR.
        closed_data = json.loads(base_pr.read_text("utf-8"))
        closed_data["state"] = "CLOSED"
        base_pr.write_text(json.dumps(closed_data), encoding="utf-8")
        before_closed = dep_list_calls()
        _wait_for(lambda: dep_list_calls() >= before_closed + 2, timeout=30, detail=log)
        assert not (land.repo.bin / "merged-fix-dep-child").exists(), log()
        # Replace with a new PR #9 and merge fix/dep-base; dep-child must wake and merge.
        base_pr.write_text(json.dumps({**closed_data, "number": 9, "state": "OPEN"}), encoding="utf-8")
        _human_merge(land, tmp_path, "fix/dep-base")
        _wait_for(lambda: (land.repo.bin / "merged-fix-dep-child").exists(), timeout=60, detail=log)
    finally:
        holder.stdin.close()
        holder.wait(timeout=10)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60, detail=log)


@pytest.mark.platform
@pytest.mark.parametrize("wait", ["reload", "owner", "merge_after_24h", "owner_stops_merge", "start_refused",
                                  "full_run_agent", "full_run_human", "full_run_merge", "full_run_behind",
                                  "full_run_parked", "full_run_parked_all", "repo_retry",
                                  "pr_identity", "closed_dependency"])
def test_2_runner_checks_for_work_and_reloads_changed_code(wait, land, tmp_path, monkeypatch, claude_payload, request):
    if wait == "pr_identity":
        _pr_identity_ignores_older_and_production_merges(land, tmp_path, monkeypatch)
        return
    if wait == "closed_dependency":
        _closed_dependency_pr_replaces_and_wakes_dependent(land, tmp_path, monkeypatch)
        return
    if wait == "repo_retry":
        _repo_retry_failure_is_reported_once(land, tmp_path, monkeypatch, claude_payload)
        return
    if wait == "reload":
        _check_for_work_and_reload(land, tmp_path, monkeypatch, claude_payload)
        return
    if wait in ("full_run_merge", "full_run_behind"):
        _merge_wakes_the_runner_and_land_all_keeps_its_parts(land, tmp_path, monkeypatch, claude_payload,
                                                             behind=wait == "full_run_behind")
        return
    if wait in ("full_run_parked", "full_run_parked_all"):
        _merge_after_exhausted_retries_carries_on(land, tmp_path, monkeypatch, claude_payload,
                                                  command=("land", "--all") if wait.endswith("_all") else ("merge",))
        return
    if wait.startswith("full_run_"):
        _held_work_carries_on_when_the_full_run_passes(wait.removeprefix("full_run_"), land, tmp_path,
                                                       monkeypatch, claude_payload)
        return
    if wait == "merge_after_24h":
        request.getfixturevalue("fake_clock")
        monkeypatch.setenv("FORGE_CHECKS_WAIT", "999999999")
        monkeypatch.setenv("FORGE_RUNNER_TICK", "7200")
    else:
        monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
        monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    _install_multi_gh(land, tmp_path)
    _agent(land, 'merge = "human"\ntask_review_rounds = 1\n')
    notices = _install_notifier(land)
    folder = _setup_two_part_story(land, key=STORY)
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    if wait == "owner":
        # The owner decides only if a serious issue stays open after repair.
        p0 = finding("P0", "Saving a change deletes existing records", file="work-1.txt")
        land.reviews({"exit": 0, "report": report(p0)})
    elif wait == "start_refused":
        path = tmp_path / f"repo-{STORY}-ONE"
        path.mkdir()
        (path / "keep.txt").write_text("Owner's file\n", encoding="utf-8")

    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0

    if wait == "merge_after_24h":
        poll = land.repo.bin / "poll-reads.jsonl"
        _wait_for(lambda: poll.exists(), timeout=60, detail=lambda: _runner_log(land))
        calls = land.repo.bin / "gh-calls.jsonl"

        def inventory_reads():
            return sum((args[:2] == ["pr", "list"] and "--head" not in args)
                       or args[:2] == ["api", "graphql"]
                       for args in map(json.loads, calls.read_text("utf-8").splitlines()))

        reads_before = inventory_reads()
        def past_24h():
            polls = [json.loads(line)["elapsed"] for line in poll.read_text("utf-8").splitlines()]
            return len(polls) >= 4 and polls[-1] - polls[0] >= 25 * 3600

        _wait_for(past_24h, timeout=60, detail=lambda: _runner_log(land))
        assert inventory_reads() == reads_before
        assert not _runner_exited(tmp_path), _runner_log(land)
        # Closing the PR ends the poll, records a concrete stop for the open branch, and exits cleanly.
        pr_path = land.repo.bin / f"pr-task-{STORY}-ONE.json"
        pr_data = json.loads(pr_path.read_text("utf-8"))
        pr_data["state"] = "CLOSED"
        pr_path.write_text(json.dumps(pr_data), "utf-8")
        _wait_for(lambda: _runner_exited(tmp_path), timeout=60, detail=lambda: _runner_log(land))
        assert inventory_reads() == reads_before
        saved = json.loads((land.repo.path / ".git/forge/runner.json").read_text("utf-8"))
        stop = saved.get("runner_stops", {}).get(f"{STORY}/ONE", {})
        assert "closed without merging" in stop.get("reason", ""), saved
        assert f"forge land {STORY}/ONE" in stop.get("next_step", ""), saved
    else:
        if wait == "owner_stops_merge":
            # The merge notice follows entry into the poll. The child's ready line comes first.
            _wait_for(lambda: f"[stop {STORY}/ONE " in _runner_log(land),
                      timeout=45, detail=lambda: _runner_log(land))
            stopped = land.repo.forge("stop", f"{STORY}/ONE")
            assert stopped.returncode == 0, stopped.stdout + stopped.stderr
            assert "Stopped the run." in stopped.stdout
        _wait_for(lambda: _runner_exited(tmp_path), timeout=45 if wait == "owner" else 15,
                  detail=lambda: _runner_log(land))
    assert not (tmp_path / f"repo-{STORY}-TWO").exists()
    if wait == "owner":
        assert f"Stopped: {STORY}/ONE needs you." in _runner_log(land)
        if os.name != "nt":
            summary = [" ".join(args) for args in _notices(notices) if any("Forge runner done" in x for x in args)]
            assert len(summary) == 1 and f"Waiting for you: {STORY}/ONE." in summary[0], summary
    if wait == "start_refused":
        log = _runner_log(land)
        assert log.count(f"[task start {STORY}/ONE]") == 1 and "already exists" in log, log


FULL_RUNS = "repos/{owner}/{repo}/actions/workflows/forge.yml/runs"


def _full_runs(land, *runs: dict) -> None:
    for event in ("schedule", "workflow_dispatch"):
        land.gh.respond("api", FULL_RUNS, "--method", "GET", "--raw-field", f"event={event}",
                        stdout=json.dumps({"workflow_runs": [run for run in runs if run["event"] == event]}))


def _held_work_carries_on_when_the_full_run_passes(merger, land, tmp_path, monkeypatch, claude_payload):
    # Test-audit: the runner must wait on a failed full run, not stop for the owner, and resume
    # the ready part once a newer full run passes. Before this change the hold refusal recorded
    # an owner stop and the part stayed held after the pass. Only GitHub is faked.
    monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    _install_multi_gh(land, tmp_path)
    _agent(land, f'merge = "{merger}"\nfull_suite_workflow = "forge.yml"\n')
    folder = _setup_two_part_story(land, key=STORY)
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    failed = {"id": 1, "event": "schedule", "conclusion": "failure", "head_branch": "main",
              "created_at": "2026-12-01T01:00:00Z", "display_title": "Main branch suite"}
    _full_runs(land, failed)
    item = f"{STORY}/ONE"

    def log():
        return _runner_log(land)

    def reads():
        return len(land.gh.calls("api", path=FULL_RUNS))

    if merger == "human":
        # A person's own land run hits the hold with no runner alive; the refusal must start one.
        monkeypatch.delenv("CLAUDECODE", raising=False)
        monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
        assert land.repo.forge("task", "start", item).returncode == 0
        first = land.repo.forge("land", item)
        assert first.returncode == 1, first.stdout + first.stderr
        monkeypatch.delenv("FORGE_NO_RUNNER")
        held = land.repo.forge("land", item)
        assert held.returncode == 1 and "Forge starts the full suite" in held.stderr, held.stderr
    else:
        monkeypatch.delenv("FORGE_NO_RUNNER")
        assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: f"[{item}] The full run Main branch suite failed. Hold this task." in log(),
              timeout=60, detail=log)
    # A queued recovery and then a failed recovery keep the hold in place.
    queued = {"id": 2, "event": "workflow_dispatch", "status": "queued", "conclusion": None,
              "head_branch": "main", "created_at": "2026-12-01T02:00:00Z"}
    for runs in ((queued, failed), ({**queued, "id": 3, "status": "completed", "conclusion": "failure",
                                     "display_title": "Recovery suite"}, failed)):
        _full_runs(land, *runs)
        seen = reads()
        _wait_for(lambda: reads() >= seen + 4, timeout=30, detail=log)
    assert f"{item} is ready; a human merges" not in log()
    assert not (land.repo.bin / f"merged-task-{STORY}-ONE").exists()
    # Checked before the pass: the human-merge handoff after it records its own notice.
    assert f"[stop {item} " not in log()

    _full_runs(land, {**queued, "id": 4, "status": "completed", "conclusion": "success"}, failed)
    if merger == "agent":
        _wait_for(lambda: (land.repo.bin / f"merged-task-{STORY}-ONE").exists(), timeout=60, detail=log)
        _wait_for(lambda: _runner_exited(tmp_path), timeout=60, detail=log)
        notice = land.repo.forge("next", "--wait", timeout=15)
        assert notice.returncode == 0, notice.stderr
        assert notice.stdout.count("The full run Main branch suite failed.") == 1
        idle = land.repo.forge("next", "--wait", timeout=15)
        assert idle.stdout.strip() == "No work is left."
    else:
        _wait_for(lambda: f"{item} is ready; a human merges" in log(), timeout=60, detail=log)
    # One build in all: the runner's own (agent) or the person's land run (human), never a repeat.
    assert log().count(f"[{item}] Building {item}.") == (1 if merger == "agent" else 0), log()


# Holds the lock that a running forge land --all holds, until its input closes.
QUEUE_HOLDER = (
    "import pathlib, sys\n"
    "f = pathlib.Path(sys.argv[1]).open('ab')\n"
    "if sys.platform == 'win32':\n"
    "    import msvcrt; f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)\n"
    "else:\n"
    "    import fcntl; fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
    "print('LOCKED', flush=True)\n"
    "sys.stdin.read()\n"
)


def _merge_wakes_the_runner_and_land_all_keeps_its_parts(land, tmp_path, monkeypatch, claude_payload, behind=False):
    # Test-audit: a person's forge merge on a held part must start the runner (before, only forge land
    # did), and while forge land --all holds its lock the runner must leave the parts in close to it
    # (before, it took a part's land lock from the queue, which then gave lock advice). TWO, not built
    # yet, is outside the queue: the runner starting it proves the runner made its pass. Only GitHub is faked.
    # behind: ONE's local checkout still records it as started while its pushed branch is in close, as after a
    # teammate's close; the queue reads the pushed state, so the runner must too (before, it read the local one).
    monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    _install_multi_gh(land, tmp_path)
    _agent(land, 'merge = "agent"\nfull_suite_workflow = "forge.yml"\n')
    plan = TWO_PART_PLAN.replace("| none | ONE |", "| none | |")
    folder = _setup_two_part_story(land, key=STORY, plan=plan)
    _approve(land, folder, plan, claude_payload, monkeypatch)
    failed = {"id": 1, "event": "schedule", "conclusion": "failure", "head_branch": "main",
              "created_at": "2026-12-01T01:00:00Z", "display_title": "Main branch suite"}
    _full_runs(land, failed)
    one, two = f"{STORY}/ONE", f"{STORY}/TWO"
    hold = "The full run Main branch suite failed. Hold this task."

    def log():
        return _runner_log(land)

    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    assert land.repo.forge("task", "start", one).returncode == 0
    # The stub builder writes work-<n>.txt; ONE's extra file keeps the two parts' changes apart.
    land.commit(land.tmp / f"repo-{STORY}-ONE", "work-0.txt", "first part\n", "First part")
    first = land.repo.forge("land", one)
    assert first.returncode == 1 and hold in first.stderr, first.stdout + first.stderr
    lock_all = land.repo.path / ".git" / "forge" / "land-all.lock"
    lock_all.parent.mkdir(parents=True, exist_ok=True)
    lock_all.touch()
    holder = subprocess.Popen([sys.executable, "-c", QUEUE_HOLDER, lock_all.as_posix()],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "LOCKED"
        if behind:
            tree = land.tmp / f"repo-{STORY}-ONE"
            started = land.repo.git("log", "-1", "--format=%H", f"--grep=^Start {one}$", cwd=tree)
            land.repo.git("reset", "-q", "--hard", started, cwd=tree)
            state = json.loads((tree / ".factory" / "stories" / STORY / "tasks" / "ONE.json").read_text("utf-8"))
            assert state["status"] == "started", state
        monkeypatch.delenv("FORGE_NO_RUNNER")
        if behind:
            assert land.repo.forge("lanes").returncode == 0
        else:
            merged = land.repo.forge("merge", one)
            assert merged.returncode == 1 and "Forge starts the full suite" in merged.stderr, merged.stderr
        _wait_for(lambda: f"[{two}] {hold}" in log(), timeout=90, detail=log)
        assert f"[{one}] " not in log(), log()
    finally:
        holder.stdin.close()
        holder.wait(timeout=10)
    if behind:
        return
    _wait_for(lambda: f"[{one}] {hold}" in log(), timeout=60, detail=log)
    assert f"[stop {one} " not in log() and f"[stop {two} " not in log(), log()
    _full_runs(land, {"id": 2, "event": "workflow_dispatch", "status": "completed", "conclusion": "success",
                      "head_branch": "main", "created_at": "2026-12-01T02:00:00Z"}, failed)
    _wait_for(lambda: (land.repo.bin / f"merged-task-{STORY}-ONE").exists(), timeout=60, detail=log)


def _merge_after_exhausted_retries_carries_on(land, tmp_path, monkeypatch, claude_payload, command):
    # Test-audit: the runner parks a ready part after GitHub fails its merge three times. A person's later
    # forge merge hits the full-run hold; the runner must then wait for the suite and merge the part
    # (before, the old notice kept the part parked, so a passing suite never resumed it). Only GitHub is faked.
    # command: forge merge <part>, or forge land --all, whose queued land child also hits the hold.
    monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    _install_multi_gh(land, tmp_path)
    _agent(land, 'merge = "agent"\nfull_suite_workflow = "forge.yml"\n')
    folder = _setup_two_part_story(land, key=STORY)
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    passed = {"id": 1, "event": "schedule", "status": "completed", "conclusion": "success",
              "head_branch": "main", "created_at": "2026-12-01T01:00:00Z"}
    _full_runs(land, passed)
    item = f"{STORY}/ONE"
    no_merge = land.repo.bin / "gh-fail-pr-merge"
    no_merge.write_text("", "utf-8")

    def log():
        return _runner_log(land)

    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: f"[stop {item} " in log() and _runner_exited(tmp_path), timeout=120, detail=log)
    no_merge.unlink()
    failed = {"id": 2, "event": "schedule", "status": "completed", "conclusion": "failure", "head_branch": "main",
              "created_at": "2026-12-01T02:00:00Z", "display_title": "Main branch suite"}
    _full_runs(land, failed, passed)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    merged = land.repo.forge(*command, *(() if "--all" in command else (item,)))
    assert merged.returncode == 1 and "Forge starts the full suite" in merged.stdout + merged.stderr, (
        merged.stdout + merged.stderr)
    _wait_for(lambda: f"[{item}] The full run Main branch suite failed. Hold this task." in log(),
              timeout=60, detail=log)
    _full_runs(land, {"id": 3, "event": "workflow_dispatch", "status": "completed", "conclusion": "success",
                      "head_branch": "main", "created_at": "2026-12-01T03:00:00Z"}, failed, passed)
    _wait_for(lambda: (land.repo.bin / f"merged-task-{STORY}-ONE").exists(), timeout=60, detail=log)
    assert log().count(f"[{item}] Building {item}.") == 1, log()


@pytest.mark.platform
def test_10_runner_questions_preserve_original_signatures(tmp_path):
    """Direct callers of runner_questions.visible and deliver work without callback kwargs."""
    src = str(ROOT / "src")
    script = f"""
import json, os, subprocess, sys, time
from pathlib import Path
from forge.git.item_records import _item_file
from forge.workflows import codex_records, runner_questions as rq, stop_records

tmp = Path({json.dumps(tmp_path.as_posix())})
repo = tmp / "repo"
repo.mkdir()
subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=repo, check=True)
subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
(repo / "forge.toml").write_text('merge = "human"\\n', encoding="utf-8")
subprocess.run(["git", "add", "."], cwd=repo, check=True)
subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
subprocess.run(["git", "checkout", "-q", "-b", "fix/sample"], cwd=repo, check=True)
(repo / ".factory" / "fixes").mkdir(parents=True)
(repo / ".factory" / "fixes" / "sample.json").write_text(
    json.dumps({{"why": "w", "done_when": "d", "status": "working"}}), encoding="utf-8")
subprocess.run(["git", "add", "."], cwd=repo, check=True)
subprocess.run(["git", "commit", "-q", "-m", "fix"], cwd=repo, check=True)

codex_records._record(_item_file(repo, "sample", ".json", "Fix"),
                      question="Which option?", question_id="q1")
sig = stop_records._sig(repo, "sample", repo)
now = time.time()
rec = {{
    "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
    "branch": "fix/sample",
    "kind": "owner",
    "reason": "Which option?",
    "next_step": 'forge work sample --note "<answer>"',
    "recipient_login": None,
    "question": {{
        "id": "q1",
        "text": "Which option?",
        "first_accepted_at": None,
        "next_attempt_at": now,
        "failed_attempts": 0,
        "retry_until": now + 86400,
    }},
}}
stop_records._write(stop_records._path(repo),
                    {{"stopped": [], "told": {{"sample": sig}}, "runner_stops": {{"sample": rec}}}})

vis = rq.visible(repo, {{"fix/sample": "sample"}}, [])
assert vis == {{"sample": {{"text": "Which option?", "accepted": False, "recipient_login": None}}}}, vis

bin_dir = tmp / "bin"
bin_dir.mkdir()
notice_log = tmp / "notices.txt"
for tool in ("osascript", "notify-send"):
    stub = bin_dir / tool
    stub.write_text(
        f"#!{{sys.executable}}\\nimport pathlib, sys\\n"
        f"pathlib.Path({{json.dumps(notice_log.as_posix())}}).write_text(repr(sys.argv[1:]))\\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)
old_path = os.environ.get("PATH", "")
os.environ["PATH"] = str(bin_dir) + os.pathsep + old_path
try:
    updated = rq.deliver(repo, "sample", rec, now, wake=True)
finally:
    os.environ["PATH"] = old_path
assert updated is not None and updated["question"]["first_accepted_at"] == now, updated
assert updated["question"]["next_attempt_at"] == now + 86400, updated
if os.name != "nt":
    assert notice_log.exists() and "Which option?" in notice_log.read_text(encoding="utf-8")
"""
    env = {**os.environ, "PYTHONPATH": src, "HOME": str(tmp_path / "home"),
           "XDG_CONFIG_HOME": str(tmp_path / "cfg")}
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "cfg").mkdir(exist_ok=True)
    checked = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env,
                             capture_output=True, text=True)
    assert checked.returncode == 0, checked.stdout + checked.stderr
