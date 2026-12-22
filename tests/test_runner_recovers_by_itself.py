import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from conftest import machine_cores
from test_close import env  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_lanes_agents import make_work
from test_runner_moves_approved_work_to_merge import (
    TWO_PART_PLAN, _approve, _install_multi_gh, _runner_exited, _runner_log, _setup_two_part_story,
    _wait_for, runner_cleanup,  # noqa: F401 -- pytest fixture
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices
from test_runner_wait_for_stop import _owner_stop, _waiting
from test_worker_runs_wait_for_machine_load import BUSY, stub_load

STORY = "FORGE-RUNNER-3"
pytestmark = pytest.mark.platform
MIB = 1024 * 1024


def _runner(land, tmp_path, monkeypatch, code, *, clock=False, new_pr=False, install_gh=True,
            pass_interval="0.5"):
    if install_gh:
        _install_multi_gh(land, tmp_path)
    if new_pr:
        gh = land.repo.bin / "gh"
        source = gh.read_text("utf-8")
        hook = """
created = here / "created-recovery-pr"
if "--head" in args and args[args.index("--head") + 1] == "fix/recover-fix":
    if args[:2] == ["pr", "create"]:
        with created.open("a", encoding="utf-8") as count:
            count.write("created\\n")
        answer("https://github.com/acme/client/pull/7")
    if args[:2] == ["pr", "list"] and not created.exists():
        answer("[]")

"""
        marker = 'fail_list = here / "gh-fail-pr-list"'
        gh.write_text(source.replace(marker, hook + marker), "utf-8")
    notices = _install_notifier(land)
    shim = (tmp_path / "clock" if clock else land.repo.bin) / "sitecustomize.py"
    with shim.open("a", encoding="utf-8") as out:
        out.write("\n" + code + "\n")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "10" if clock else "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "30" if clock else pass_interval)
    monkeypatch.delenv("FORGE_NO_RUNNER")
    result = land.repo.forge("lanes")
    assert result.returncode == 0, result.stderr
    return notices


def test_5_parked_repair_releases_a_branch_waiting_in_the_runner(land, tmp_path, monkeypatch):
    _agent(land)
    held, name = make_work(land.repo, "Held change")
    repair, _ = make_work(land.repo, "Default branch repair")
    tree = tmp_path / name
    path = f".factory/fixes/{held}.json"
    state = json.loads((tree / path).read_text("utf-8"))
    land.commit(tree, path, json.dumps({**state, "main_red_fix": repair}), "Hold for the repair")
    stop_repair = tmp_path / "stop-repair"
    _runner(land, tmp_path, monkeypatch, f"""
if _s.argv[1:] == ['land', {repair!r}] and _o.environ.get('FORGE_RUNNER'):
    stop_repair = _p.Path({stop_repair.as_posix()!r})
    deadline = _t.monotonic() + 120
    while not stop_repair.exists():
        if _t.monotonic() >= deadline:
            print('Timed out waiting for the test to stop the repair.', flush=True)
            _o._exit(1)
        _t.sleep(0.05)
    print('Stopped: {repair} needs you.', flush=True)
    _o._exit(1)
""")

    def log():
        return _runner_log(land)

    # Only signal the stop after the runner has collected the held branch's wait.
    _wait_for(lambda: f"{held} waits for {repair}:" in log(), timeout=90, detail=log)
    stop_repair.touch()
    stopped = f"[{repair}] Stopped: {repair} needs you."
    release = f"{held}: the fix {repair} was dropped or stopped; the branch goes back to its builder."
    _wait_for(lambda: release in log(), timeout=90, detail=log)
    assert stopped in log()


def _fail_land(land, message, failures):
    return f"""
if _s.argv[1:] == ['land', 'recover-fix'] and _o.environ.get('FORGE_RUNNER'):
    path = _p.Path({(land.repo.bin / "fault-attempts").as_posix()!r})
    attempts = path.read_text('utf-8').splitlines() if path.exists() else []
    with path.open('a', encoding='utf-8') as out:
        out.write(str(_t.monotonic()) + '\\n')
    if len(attempts) < {failures}:
        print({message!r}, flush=True)
        _o._exit(1)
"""


def _legacy_park(land, item, tree, reason):
    head = land.repo.git("rev-parse", "HEAD", cwd=tree)
    state = (tree / f".factory/fixes/{item}.json").read_text("utf-8")
    signature = hashlib.sha256(json.dumps([head, state, ""], sort_keys=True).encode()).hexdigest()
    folder = land.repo.path / ".git/forge"
    (folder / "runner.json").write_text(json.dumps({"told": {item: signature}}), "utf-8")
    (folder / "runner.log").write_text(f"[stop {item} {signature}] {json.dumps(reason)}\n", "utf-8")
    return folder / "runner.json"


def test_14_runner_recovers_legacy_park_and_keeps_manual_stop(request, tmp_path, monkeypatch):
    # Done when 1. The previous release stored the automatic park as a signature and log line.
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    land = request.getfixturevalue("land")
    _agent(land)
    monkeypatch.setenv("FORGE_NOW", (datetime.now(timezone.utc) - timedelta(days=8)).isoformat())
    item, name = make_work(land.repo, "Recover fix")
    monkeypatch.delenv("FORGE_NOW")
    manual, _ = make_work(land.repo, "Manual fix")
    saved_path = _legacy_park(land, item, tmp_path / name,
                              "This fix pins Forge v1.2.1, but the default branch pins Forge v1.2.2.")
    _owner_stop(land.repo, manual)
    log = saved_path.with_suffix(".log")
    with log.open("ab") as out:
        out.write(b"x" * (5 * MIB) + b"\n")
    assert land.repo.forge("next", "--offline").returncode == 0
    assert log.stat().st_size <= 4 * MIB
    land.commit(land.repo.path, "default-update.txt", "An incoming change", "Update the default branch")
    base = land.repo.git("rev-parse", "HEAD")
    land.repo.git("push", "origin", "main")

    # The fake clock advances during real Git operations, triggering repeated scans
    # while land removes its checkout. Use real time and scale only the retry delay.
    retry_wait = 1
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", str(retry_wait))
    attempt_log = land.repo.bin / "fault-attempts"
    fetch_result = land.repo.bin / "recovery-fetch-result"
    # Let land run normally. Only the first fetch in each of its first two runs gets a server error.
    _runner(land, tmp_path, monkeypatch, f"""
if _s.argv[1:] == ['land', {item!r}] and _o.environ.get('FORGE_RUNNER'):
    from pathlib import Path
    import subprocess
    run = subprocess.run
    attempted = False
    def fetch(command, *args, **kwargs):
        global attempted
        if not attempted and Path(command[0]).stem == 'git' and command[1:] == ['fetch', '-q', 'origin', 'main']:
            attempted = True
            path = Path({attempt_log.as_posix()!r})
            previous = path.read_text('utf-8').splitlines() if path.exists() else []
            with path.open('a', encoding='utf-8') as log:
                log.write(str(_t.monotonic()) + '\\n')
            if len(previous) < 2:
                return subprocess.CompletedProcess(command, 128, b'', b'The requested URL returned error: 503')
            result = run(command, *args, **kwargs)
            Path({fetch_result.as_posix()!r}).write_text(str(result.returncode), encoding='utf-8')
            return result
        return run(command, *args, **kwargs)
    subprocess.run = fetch
""", pass_interval="30")
    merged = land.repo.bin / f"merged-fix-{item}"

    def recovery_saved():
        if not merged.exists():
            return False
        saved = json.loads(saved_path.read_text("utf-8"))
        stops = saved.get("runner_stops", {})
        return item not in saved["told"] and item not in stops and manual in stops

    def recovery_detail():
        attempts = attempt_log.read_text("utf-8").splitlines() if attempt_log.exists() else []
        fetch_status = fetch_result.read_text("utf-8") if fetch_result.exists() else "unrecorded"
        return (f"Fetch attempts: {attempts}. Real fetch exit code: {fetch_status}. "
                f"Merge recorded: {merged.exists()}. Recovery saved: {recovery_saved()}. "
                f"Runner exited: {_runner_exited(tmp_path)}.\n{_runner_log(land)}")

    _wait_for(lambda: recovery_saved() and _runner_exited(tmp_path), timeout=90, detail=recovery_detail)
    attempts = list(map(float, attempt_log.read_text("utf-8").splitlines()))
    assert "git fetch failed: The requested URL returned error: 503" in _runner_log(land)
    assert fetch_result.read_text("utf-8") == "0"
    assert attempts[1] - attempts[0] >= retry_wait
    assert attempts[2] - attempts[1] >= 3 * retry_wait
    assert base in land.repo.git("rev-list", merged.read_text("utf-8")).splitlines()
    saved = json.loads(saved_path.read_text("utf-8"))
    assert item not in saved["told"] and item not in saved["runner_stops"]
    assert saved["runner_stops"][manual]["kind"] == "manual"
    assert not (land.repo.bin / f"merged-fix-{manual}").exists()


@pytest.mark.parametrize("case", ["ready", "unbuilt", "conflicted"])
def test_15_runner_saves_stops_without_changing_the_branch_or_index(land, tmp_path, monkeypatch, case):
    # Done when 1. Body-only publication preserves the Ready receipt, even
    # when the checkout cannot be used to build or close.
    _install_multi_gh(land, tmp_path)
    path = "conflicting.txt"
    if case == "conflicted":
        land.commit(land.repo.path, path, "Original\n")
        land.repo.git("push", "origin", "main")
    item, name = make_work(land.repo, "Parked fix")
    tree = tmp_path / name
    pr_path = land.repo.bin / f"pr-fix-{item}.json"
    if case == "ready":
        ready = land.repo.forge("land", item)
        assert ready.returncode == 0 and "is ready; a human merges" in ready.stdout, ready.stdout + ready.stderr
        pr = json.loads(pr_path.read_text("utf-8"))
        assert '<!-- forge:time-record ' in pr["body"]
        head = land.repo.git("rev-parse", f"origin/fix/{item}")
        pr_path.write_text(json.dumps({**pr, "headRefOid": head}), "utf-8")
    elif case == "conflicted":
        land.commit(tree, path, "Work branch\n")
        land.commit(land.repo.path, path, "Default branch\n")
        conflict = subprocess.run(["git", "merge", "main"], cwd=tree, capture_output=True)
        assert conflict.returncode == 1 and land.repo.git("ls-files", "-u", cwd=tree)
    head_before = land.repo.git("rev-parse", "HEAD", cwd=tree)
    index_before = land.repo.git("ls-files", "--stage", cwd=tree)
    if case == "conflicted":
        saved_path = _legacy_park(land, item, tree, "Merging main into the work branch conflicts in conflicting.txt.")
    else:
        _owner_stop(land.repo, item)
        saved_path = land.repo.path / ".git/forge/runner.json"

    _runner(land, tmp_path, monkeypatch, "", install_gh=False)

    def stop_saved():
        saved = json.loads(saved_path.read_text("utf-8"))
        if item not in saved.get("runner_stops", {}):
            return False
        return case != "ready" or "<!-- forge:runner-stop " in pr_path.read_text("utf-8")

    _wait_for(lambda: stop_saved() and _runner_exited(tmp_path),
              timeout=90, detail=lambda: _runner_log(land))
    record = json.loads(saved_path.read_text("utf-8"))["runner_stops"][item]
    assert record["kind"] == ("conflict" if case == "conflicted" else "manual")
    assert record["head"] == land.repo.git("rev-parse", "HEAD", cwd=tree) == head_before
    assert land.repo.git("ls-files", "--stage", cwd=tree) == index_before
    if case == "ready":
        updated = json.loads(pr_path.read_text("utf-8"))
        stop = re.search(r"<!-- forge:runner-stop (\{[^\n]*\}) -->\n", updated["body"])
        assert stop is not None and json.loads(stop[1])["head"] == head
        assert updated["body"].replace(stop[0], "") == pr["body"]
        assert updated["state"] == pr["state"] == "OPEN"
        assert land.repo.git("ls-remote", "origin", f"refs/heads/fix/{item}").split()[0] == head
    else:
        assert not pr_path.exists()


def test_16_oversized_runner_log_keeps_the_latest_stop_and_bounded_memory(land, tmp_path):
    # Local retention, done when 2. Measure each real command in a fresh interpreter.
    repo = land.repo
    item, name = make_work(repo, "Bounded stop")
    manual, _ = make_work(repo, "Manual stop")
    state = _legacy_park(land, item, tmp_path / name, "Old reason.")
    signature = json.loads(state.read_text("utf-8"))["told"][item]
    _owner_stop(repo, manual)
    log = state.with_suffix(".log")
    log.unlink()
    missing = repo.forge("next", "--offline")
    assert f"{item} needs you.\nNext: forge next" in missing.stdout
    assert f"You stopped this item.\nNext: forge land {manual}" in missing.stdout

    selected = f"Resolve the conflict.\nNext: forge land {item}"
    prefix = f"[stop {item} {signature}] "
    measured = """
import atexit, os, runpy, sys, tracemalloc
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
tracemalloc.start()
atexit.register(lambda: print("FORGE_PEAK=", tracemalloc.get_traced_memory()[1]))
runpy.run_path(sys.argv[0], run_name="__main__")
"""

    def peak_for(mib):
        with log.open("w", encoding="utf-8") as out:
            out.write(prefix + '"Old reason."\n')
            out.write(prefix + json.dumps(selected) + "\n")
            out.write(f'[stop {item}-other {signature}] "Wrong item."\n')
            out.write(f'[stop {item} changed] "Wrong signature."\n')
            out.write(prefix + '42\n')
            for _ in range(mib):
                out.write("x" * MIB)
            out.write("\n" + prefix + '"broken')
        result = subprocess.run(
            [sys.executable, "-c", measured, str(repo.bin / "forge"), "next", "--offline"],
            cwd=repo.path, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert selected in result.stdout, result.stdout
        return int(result.stdout.split("FORGE_PEAK=")[-1])

    small, large = peak_for(8), peak_for(48)
    assert large - small <= 4 * MIB, (small, large)
    assert log.stat().st_size <= 4 * MIB
    notice = repo.forge("next", "--wait", timeout=20)
    assert selected in notice.stdout, notice.stdout + notice.stderr
    with _waiting(repo, tmp_path):
        pass


@pytest.mark.parametrize("expires", [False, True], ids=["published", "expired"])
def test_6_runner_waits_for_an_unpublished_pin(land, tmp_path, monkeypatch, fake_clock, expires):
    _agent(land)
    item, _ = make_work(land.repo, "Recover fix")
    failure = "Because there is no version of symphony-forge==1.2.99, the requirements cannot be satisfied."
    code = _fail_land(land, failure, 4 if expires else 2)
    if expires:
        # Advance between passes. A jump in the fourth child can race the runner's clock read.
        code += f"""
if any('forge.runner' in arg for arg in _s.orig_argv):
    _log = _p.Path({(land.repo.path / ".git/forge/runner.log").as_posix()!r})
    _sleep = _t.sleep
    def _expire_pin(seconds):
        if _log.exists() and _log.read_text('utf-8').count({failure!r}) >= 3:
            _t.sleep = _sleep
            seconds = 24 * 3600
        _sleep(seconds)
    _t.sleep = _expire_pin
"""
    notices = _runner(land, tmp_path, monkeypatch, code, clock=True)

    def log():
        return _runner_log(land)

    _wait_for(lambda: failure in log() and _runner_exited(tmp_path), timeout=45, detail=log)
    attempts = list(map(float, (land.repo.bin / "fault-attempts").read_text("utf-8").splitlines()))
    assert attempts[1] - attempts[0] >= 60 and attempts[2] - attempts[1] >= 120, attempts
    assert (land.repo.bin / f"merged-fix-{item}").exists() is not expires, log()
    if expires:
        assert len(attempts) == 4
        assert attempts[3] - attempts[0] >= 24 * 3600, attempts
        assert float((tmp_path / "clock/elapsed").read_text("utf-8")) >= 24 * 3600
        assert f"[stop {item} " in log()
    if os.name != "nt":
        assert sum(f"{item} waits for Forge 1.2.99 to be published" in a for a in _notices(notices)) == 1


@pytest.mark.parametrize("fault", ["none", "child", "runner"])
def test_7_runner_retries_a_full_disk_without_repeating_work(land, tmp_path, monkeypatch, fake_clock, fault):
    _agent(land)
    item, _ = make_work(land.repo, "Recover fix")
    code = _fail_land(land, "No space left on device", int(fault == "child"))
    failed_write = tmp_path / "failed-runner-write"
    if fault == "runner":
        code += f"""
if any('forge.runner' in arg for arg in _s.orig_argv):
    import errno as _errno
    _write_text = _p.Path.write_text
    def _fail_runner_write(path, *args, **kwargs):
        marker = _p.Path({failed_write.as_posix()!r})
        if path.name == 'runner.tmp' and not marker.exists():
            marker.write_text(str(_t.monotonic()), 'utf-8')
            raise OSError(_errno.ENOSPC, 'No space left on device')
        return _write_text(path, *args, **kwargs)
    _p.Path.write_text = _fail_runner_write
"""
    notices = _runner(land, tmp_path, monkeypatch, code, clock=True, new_pr=True)
    merged = land.repo.bin / f"merged-fix-{item}"
    _wait_for(lambda: merged.exists() and _runner_exited(tmp_path), timeout=45, detail=lambda: _runner_log(land))
    attempts = list(map(float, (land.repo.bin / "fault-attempts").read_text("utf-8").splitlines()))
    assert len(attempts) == 1 + int(fault == "child"), attempts
    if fault == "child":
        assert attempts[1] - attempts[0] >= 300, attempts
    if fault == "runner":
        assert attempts[0] - float(failed_write.read_text("utf-8")) >= 300
    head = merged.read_text("utf-8")
    assert land.repo.git("rev-list", "--count", head, "--", "work-1.txt") == "1"
    assert not land.repo.git("log", head, "--format=%s", "--", "work-2.txt")
    assert (land.repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines() == [json.dumps(f"fix/{item}")]
    assert (land.repo.bin / "created-recovery-pr").read_text("utf-8").splitlines() == ["created"]
    if os.name != "nt":
        assert sum("The disk is full; Forge waits" in a for a in _notices(notices)) == int(fault != "none")


@pytest.mark.parametrize("seconds, memory", [(2, False), (320, False), (320, True)],
                         ids=["short-load", "long-load", "long-memory"])
def test_8_long_machine_pressure_sends_wait_and_admission_notices(land, fake_clock, seconds, memory):
    machine_cores(land.repo, 4, system_count=64)
    item, _ = make_work(land.repo, "Busy fix")
    notices = _install_notifier(land)
    code = f"import os, time\nstart = time.monotonic()\nwaiting = lambda: time.monotonic() - start < {seconds}\n"
    if memory:
        code += ("from forge import machine\nos.getloadavg = lambda: (0.0,) * 3\n"
                 "machine.memory = lambda: dict(total_bytes=16_000_000_000,"
                 " available_bytes=0 if waiting() else 8_000_000_000)")
    else:
        code += "os.getloadavg = lambda: (6.0 if waiting() else 0.0,) * 3"
    stub_load(land.repo, code)
    done = land.repo.forge("work", item)
    assert done.returncode == 0, done.stdout + done.stderr
    assert ("memory" if memory else BUSY) in done.stdout
    if os.name != "nt":
        sent = _notices(notices)
        assert len(sent) == (2 if seconds > 300 else 0), sent
        if sent:
            assert any("waits for the machine load to fall" in text for text in sent[0])
            assert any("starts" in text for text in sent[1])


@pytest.mark.parametrize("fault", ["partial_write", "partial_commit", "child_error"])
def test_17_full_disk_pauses_only_affected_work_and_resumes_partial_checkout(
        land, tmp_path, monkeypatch, fake_clock, claude_payload, fault):
    # Done when 3: isolate disk errors per item/repo, show local blocker, and safely finish partial task starts.
    _agent(land)
    sibling, _ = make_work(land.repo, "Sibling fix")
    other_path = tmp_path / "other-repo"
    origin_url = land.repo.git("remote", "get-url", "origin")
    subprocess.run(["git", "clone", "-q", origin_url, str(other_path)], check=True)
    other = land.repo.at(other_path)
    other.forge("sync")
    other_item, _ = make_work(other, "Other repo fix")
    assert other.forge("lanes").returncode == 0

    if fault == "child_error":
        affected, _ = make_work(land.repo, "Disk child fix")
        branch = f"fix/{affected}"
    else:
        plan = TWO_PART_PLAN.replace("| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |\n", "")
        folder = _setup_two_part_story(land, key="DISK-1", plan=plan)
        _approve(land, folder, plan, claude_payload, monkeypatch)
        affected, branch = "DISK-1/ONE", "task/DISK-1-ONE"

    attempts_path = land.repo.bin / "disk-attempts"
    sibling_merged = land.repo.bin / f"merged-fix-{sibling}"
    other_merged = land.repo.bin / f"merged-fix-{other_item}"
    affected_merged = land.repo.bin / ("merged-" + branch.replace("/", "-"))
    release_clock = tmp_path / "release-disk-clock"

    # Hold the fake clock below 300s until independent work merges and we observe the queue wait.
    code = f"""
if any('forge.runner' in arg for arg in _s.orig_argv):
    _orig_sleep = _t.sleep
    def _gated_sleep(seconds):
        gate = _p.Path({release_clock.as_posix()!r})
        if seconds >= 50 and not gate.exists():
            _orig_sleep(0.05)
            return
        _orig_sleep(seconds)
    _t.sleep = _gated_sleep
"""
    if fault == "child_error":
        code += f"""
if _s.argv[1:] == ['land', {affected!r}] and _o.environ.get('FORGE_RUNNER'):
    p = _p.Path({attempts_path.as_posix()!r})
    seen = p.read_text('utf-8').splitlines() if p.exists() else []
    with p.open('a', encoding='utf-8') as out:
        out.write(str(_t.monotonic()) + '\\n')
    if not seen:
        print('No space left on device', flush=True)
        _o._exit(1)
"""
    else:
        if fault == "partial_write":
            code += f"""
if _s.argv[1:] == ['task', 'start', {affected!r}] and _o.environ.get('FORGE_RUNNER'):
    import errno as _errno
    p = _p.Path({attempts_path.as_posix()!r})
    seen = p.read_text('utf-8').splitlines() if p.exists() else []
    with p.open('a', encoding='utf-8') as out:
        out.write(str(_t.monotonic()) + '\\n')
    if not seen:
        _orig_wb = _p.Path.write_bytes
        def _fail_tmp_write(self, data):
            if self.name == 'ONE.tmp':
                _orig_wb(self, data[:16])
                raise OSError(_errno.ENOSPC, 'No space left on device')
            return _orig_wb(self, data)
        _p.Path.write_bytes = _fail_tmp_write
"""
        else:
            code += f"""
if _s.argv[1:] == ['task', 'start', {affected!r}] and _o.environ.get('FORGE_RUNNER'):
    import errno as _errno
    from forge.workflows import repo_runtime as _repo
    p = _p.Path({attempts_path.as_posix()!r})
    seen = p.read_text('utf-8').splitlines() if p.exists() else []
    with p.open('a', encoding='utf-8') as out:
        out.write(str(_t.monotonic()) + '\\n')
    if not seen:
        _orig = _repo.commit_state
        def _fail_enospc(*args, **kwargs):
            if args and str(args[0]).startswith('Start '):
                raise OSError(_errno.ENOSPC, 'No space left on device')
            return _orig(*args, **kwargs)
        _repo.commit_state = _fail_enospc
"""
    _runner(land, tmp_path, monkeypatch, code, clock=True)

    _wait_for(
        lambda: (
            attempts_path.exists()
            and sibling_merged.exists()
            and other_merged.exists()
            and f"[{affected}] · Waiting · Wait for this laptop (local disk is full)."
            in land.repo.forge("next", "--queue").stdout
        ),
        timeout=90,
        detail=lambda: f"attempts={attempts_path.exists()} sibling={sibling_merged.exists()} other={other_merged.exists()}\n{_runner_log(land)}",
    )
    assert not affected_merged.exists()
    if fault != "child_error":
        # Partial checkout exists on disk with the created branch but no committed task state.
        partial_tree = tmp_path / "repo-DISK-1-ONE"
        assert partial_tree.is_dir()
        if fault == "partial_write":
            assert (partial_tree / ".factory/stories/DISK-1/tasks/ONE.tmp").is_file()
        assert land.repo.git("branch", "--list", branch)
        assert subprocess.run(
            ["git", "show", f"{branch}:.factory/stories/DISK-1/tasks/ONE.json"],
            cwd=land.repo.path, capture_output=True,
        ).returncode != 0

    queue_out = land.repo.forge("next", "--queue")
    assert queue_out.returncode == 0, queue_out.stdout + queue_out.stderr
    assert f"[{affected}] · Waiting · Wait for this laptop (local disk is full)." in queue_out.stdout, queue_out.stdout

    release_clock.touch()
    _wait_for(lambda: affected_merged.exists() and _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
    attempts = list(map(float, attempts_path.read_text("utf-8").splitlines()))
    assert len(attempts) == 2 and attempts[1] - attempts[0] >= 300, attempts
    head = affected_merged.read_text("utf-8")
    assert land.repo.git("rev-list", "--count", head, "--", "work-1.txt") == "1"
    if fault != "child_error":
        starts = land.repo.git("log", head, "--grep=^Start DISK-1/ONE$", "--format=%H").splitlines()
        assert len(starts) == 1, starts


def test_18_partial_checkout_recovery_never_discards_existing_work(land, tmp_path, monkeypatch, claude_payload):
    # Done when 3: never discard existing user commits or local work on an already-used task branch.
    _agent(land)
    plan = TWO_PART_PLAN.replace("| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |",
                                 "| TWO | Second part | Second change | 2 | `two.txt` | none | | no | |")
    folder = _setup_two_part_story(land, key="KEEP-1", plan=plan)
    _approve(land, folder, plan, claude_payload, monkeypatch)

    # 1. Existing branch with a user commit beyond base (no committed task state).
    tree_one = tmp_path / "repo-KEEP-1-ONE"
    land.repo.git("worktree", "add", "-q", "-b", "task/KEEP-1-ONE", str(tree_one), "origin/main")
    land.commit(tree_one, "user-work.txt", "keep this commit\n", "User WIP commit")
    user_head = land.repo.git("rev-parse", "task/KEEP-1-ONE")
    refused_commit = land.repo.forge("task", "start", "KEEP-1/ONE")
    assert refused_commit.returncode != 0
    assert "already has commits beyond its base" in refused_commit.stderr
    assert land.repo.git("rev-parse", "task/KEEP-1-ONE") == user_head
    assert (tree_one / "user-work.txt").read_text("utf-8") == "keep this commit\n"

    # 2. Existing checkout at base with an untracked user file.
    tree_two = tmp_path / "repo-KEEP-1-TWO"
    land.repo.git("worktree", "add", "-q", "-b", "task/KEEP-1-TWO", str(tree_two), "origin/main")
    (tree_two / "notes.txt").write_text("keep this file\n", encoding="utf-8")
    refused_dirty = land.repo.forge("task", "start", "KEEP-1/TWO")
    assert refused_dirty.returncode != 0
    assert "already has local changes (notes.txt)" in refused_dirty.stderr
    assert (tree_two / "notes.txt").read_text("utf-8") == "keep this file\n"

    # 3. Carry active (base is main, plan lives on story/KEEP-2): local edits to carried plan or roadmap are refused.
    plan2 = TWO_PART_PLAN.replace(
        "| ONE | First part | First change | 1 | `one.txt` | none | | no | |",
        "| ONE | First part | First change | 1 | `one.txt` | none | KEEP-1/ONE | no | |",
    ).replace(
        "| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |",
        "| TWO | Second part | Second change | 2 | `keep2-two.txt` | none | KEEP-1/ONE | no | |",
    )
    folder2 = _setup_two_part_story(land, key="KEEP-2", plan=plan2)
    _approve(land, folder2, plan2, claude_payload, monkeypatch)
    # Mark KEEP-1/ONE merged on origin/main so KEEP-2/ONE and KEEP-2/TWO base on origin/main and carry story/KEEP-2.
    land.commit(land.repo.path, ".factory/stories/KEEP-1/tasks/ONE.json", json.dumps({"status": "merged"}), "Merge KEEP-1/ONE")
    land.repo.git("push", "-q", "origin", "main")

    tree_carry = tmp_path / "repo-KEEP-2-ONE"
    land.repo.git("worktree", "add", "-q", "-b", "task/KEEP-2-ONE", str(tree_carry), "origin/main")
    edited_plan = plan2 + "\n<!-- local plan edit -->\n"
    (tree_carry / "plans/KEEP-2.md").write_text(edited_plan, encoding="utf-8")
    refused_plan = land.repo.forge("task", "start", "KEEP-2/ONE")
    assert refused_plan.returncode != 0 and "plans/KEEP-2.md" in refused_plan.stderr
    assert (tree_carry / "plans/KEEP-2.md").read_text("utf-8") == edited_plan

    (tree_carry / "plans/KEEP-2.md").write_text(plan2, encoding="utf-8")
    edited_roadmap = json.dumps({"items": [{"key": "KEEP-2", "title": "Edited locally"}]}, indent=2) + "\n"
    (tree_carry / "plans/roadmap.json").write_text(edited_roadmap, encoding="utf-8")
    refused_roadmap = land.repo.forge("task", "start", "KEEP-2/ONE")
    assert refused_roadmap.returncode != 0 and "plans/roadmap.json" in refused_roadmap.stderr
    assert (tree_carry / "plans/roadmap.json").read_text("utf-8") == edited_roadmap

    # 3b. Ignored local copy of a carried plan file is invisible to git status but still refused intact.
    land.repo.git("checkout", "--", "plans/roadmap.json", cwd=tree_carry)
    exclude = land.repo.path / ".git/info/exclude"
    saved_exclude = exclude.read_text("utf-8")
    exclude.write_text(saved_exclude + "\nplans/KEEP-2.md\n", encoding="utf-8")
    (tree_carry / "plans/KEEP-2.md").write_text(edited_plan, encoding="utf-8")
    assert land.repo.git("status", "--porcelain", "--untracked-files=all", cwd=tree_carry) == ""
    refused_ignored = land.repo.forge("task", "start", "KEEP-2/ONE")
    exclude.write_text(saved_exclude, encoding="utf-8")
    assert refused_ignored.returncode != 0 and "plans/KEEP-2.md" in refused_ignored.stderr
    assert (tree_carry / "plans/KEEP-2.md").read_text("utf-8") == edited_plan

    # 4. Amended single commit reusing the carry subject with extra user work is refused intact.
    tree_amended = tmp_path / "repo-KEEP-2-TWO"
    land.repo.git("worktree", "add", "-q", "-b", "task/KEEP-2-TWO", str(tree_amended), "origin/main")
    (tree_amended / "plans/KEEP-2.md").write_text(plan2, encoding="utf-8")
    (tree_amended / "amended-work.txt").write_text("user code\n", encoding="utf-8")
    land.repo.git("add", "plans/KEEP-2.md", "amended-work.txt", cwd=tree_amended)
    land.repo.git("commit", "-q", "--no-verify", "-m", "Bring in the approved plan from story/KEEP-2", cwd=tree_amended)
    amended_head = land.repo.git("rev-parse", "task/KEEP-2-TWO")
    refused_amended = land.repo.forge("task", "start", "KEEP-2/TWO")
    assert refused_amended.returncode != 0 and "already has commits beyond its base" in refused_amended.stderr
    assert land.repo.git("rev-parse", "task/KEEP-2-TWO") == amended_head
    assert (tree_amended / "amended-work.txt").read_text("utf-8") == "user code\n"


@pytest.mark.parametrize("case", ["collect_and_republish", "refused_after_disk", "pin_replaces_disk"])
def test_19_runner_disk_recovery_keeps_completed_child_republishes_wait_and_clears_refusal(
        land, tmp_path, monkeypatch, fake_clock, claude_payload, case):
    # Done when 3: retain completed child across ENOSPC, retry runner.json sync, and clear stale disk waits.
    release_clock = tmp_path / "release-clock"
    gate_sleep = f"""
if any('forge.runner' in arg for arg in _s.orig_argv):
    _orig_sleep = _t.sleep
    def _gated_sleep(seconds):
        gate = _p.Path({release_clock.as_posix()!r})
        if seconds >= 50 and not gate.exists():
            _orig_sleep(0.05)
            return
        _orig_sleep(seconds)
    _t.sleep = _gated_sleep
"""
    if case == "collect_and_republish":
        item, _ = make_work(land.repo, "Collect fix")
        land_runs = land.repo.bin / "collect-land-runs"
        collect_failed = tmp_path / "collect-failed"
        sync_failed = tmp_path / "sync-failed"
        code = gate_sleep + f"""
if _s.argv[1:] == ['land', {item!r}] and _o.environ.get('FORGE_RUNNER'):
    with _p.Path({land_runs.as_posix()!r}).open('a', encoding='utf-8') as out:
        out.write('run\\n')
if any('forge.runner' in arg for arg in _s.orig_argv):
    import errno as _errno
    _orig_read = _p.Path.read_text
    _orig_write = _p.Path.write_text
    def _fail_collect(self, *args, **kwargs):
        marker = _p.Path({collect_failed.as_posix()!r})
        if self.name.startswith('land-{item}-') and self.suffix == '.log' and not marker.exists():
            marker.write_text('1', 'utf-8')
            raise OSError(_errno.ENOSPC, 'No space left on device')
        return _orig_read(self, *args, **kwargs)
    def _fail_sync(self, *args, **kwargs):
        c_marker = _p.Path({collect_failed.as_posix()!r})
        s_marker = _p.Path({sync_failed.as_posix()!r})
        if self.name == 'runner.tmp' and c_marker.exists() and not s_marker.exists():
            s_marker.write_text('1', 'utf-8')
            raise OSError(_errno.ENOSPC, 'No space left on device')
        return _orig_write(self, *args, **kwargs)
    _p.Path.read_text = _fail_collect
    _p.Path.write_text = _fail_sync
"""
        _runner(land, tmp_path, monkeypatch, code, clock=True)
        _wait_for(lambda: collect_failed.exists() and sync_failed.exists(), timeout=90, detail=lambda: _runner_log(land))
        # Trigger another pass so DiskWaits.sync retries publishing runner.json now that ENOSPC cleared for runner.tmp.
        assert land.repo.forge("lanes").returncode == 0

        def queue_shows_disk():
            q = land.repo.forge("next", "--queue")
            return q.returncode == 0 and f"[{item}] · Waiting · Wait for this laptop (local disk is full)." in q.stdout

        _wait_for(queue_shows_disk, timeout=45, detail=lambda: land.repo.forge("next", "--queue").stdout)
        release_clock.touch()
        _wait_for(
            lambda: f"{item} is ready; a human merges its pull request:" in _runner_log(land),
            timeout=90, detail=lambda: _runner_log(land),
        )
        assert len(land_runs.read_text("utf-8").splitlines()) == 1
        final_q = land.repo.forge("next", "--queue")
        assert "local disk is full" not in final_q.stdout, final_q.stdout
        assert f"[{item}] · Needs you · Merge the pull request." in final_q.stdout, final_q.stdout
    elif case == "refused_after_disk":
        _agent(land)
        plan = TWO_PART_PLAN.replace("| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |\n", "")
        folder = _setup_two_part_story(land, key="REFUSE-1", plan=plan)
        _approve(land, folder, plan, claude_payload, monkeypatch)
        affected = "REFUSE-1/ONE"
        failed = tmp_path / "start-enospc"
        code = gate_sleep + f"""
if _s.argv[1:] == ['task', 'start', {affected!r}] and _o.environ.get('FORGE_RUNNER'):
    import errno as _errno
    from forge.workflows import repo_runtime as _repo
    marker = _p.Path({failed.as_posix()!r})
    if not marker.exists():
        marker.write_text('1', 'utf-8')
        def _fail(*args, **kwargs):
            raise OSError(_errno.ENOSPC, 'No space left on device')
        _repo.write_state = _fail
"""
        _runner(land, tmp_path, monkeypatch, code, clock=True)
        _wait_for(
            lambda: f"[{affected}] · Waiting · Wait for this laptop (local disk is full)." in land.repo.forge("next", "--queue").stdout,
            timeout=60, detail=lambda: land.repo.forge("next", "--queue").stdout + "\n" + _runner_log(land),
        )
        partial_tree = tmp_path / "repo-REFUSE-1-ONE"
        (partial_tree / "local-edit.txt").write_text("keep user work\n", encoding="utf-8")
        release_clock.touch()
        _wait_for(lambda: _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
        assert (partial_tree / "local-edit.txt").read_text("utf-8") == "keep user work\n"
        q_after = land.repo.forge("next", "--queue")
        assert "local disk is full" not in q_after.stdout, q_after.stdout
        assert f"[{affected}] · Needs you ·" in q_after.stdout and "local-edit.txt" in q_after.stdout, q_after.stdout
    else:  # pin_replaces_disk
        _agent(land)
        item, _ = make_work(land.repo, "Switch wait fix")
        attempts = land.repo.bin / "switch-attempts"
        release_pin = tmp_path / "release-pin"
        pin_msg = "Because there is no version of symphony-forge==1.2.99, the requirements cannot be satisfied."
        code = f"""
if any('forge.runner' in arg for arg in _s.orig_argv):
    _orig_sleep = _t.sleep
    def _gated_sleep(seconds):
        if seconds >= 200 and not _p.Path({release_clock.as_posix()!r}).exists():
            _orig_sleep(0.05)
            return
        if 50 <= seconds < 200 and not _p.Path({release_pin.as_posix()!r}).exists():
            _orig_sleep(0.05)
            return
        _orig_sleep(seconds)
    _t.sleep = _gated_sleep
if _s.argv[1:] == ['land', {item!r}] and _o.environ.get('FORGE_RUNNER'):
    p = _p.Path({attempts.as_posix()!r})
    seen = p.read_text('utf-8').splitlines() if p.exists() else []
    with p.open('a', encoding='utf-8') as out:
        out.write('1\\n')
    if len(seen) == 0:
        print('No space left on device', flush=True)
        _o._exit(1)
    if len(seen) == 1:
        print({pin_msg!r}, flush=True)
        _o._exit(1)
"""
        _runner(land, tmp_path, monkeypatch, code, clock=True)
        _wait_for(
            lambda: f"[{item}] · Waiting · Wait for this laptop (local disk is full)." in land.repo.forge("next", "--queue").stdout,
            timeout=60, detail=lambda: land.repo.forge("next", "--queue").stdout + "\n" + _runner_log(land),
        )
        release_clock.touch()
        _wait_for(lambda: pin_msg in _runner_log(land), timeout=90, detail=lambda: _runner_log(land))
        assert not _runner_exited(tmp_path)
        assert "local disk is full" not in land.repo.forge("next", "--queue").stdout
        release_pin.touch()
        _wait_for(lambda: (land.repo.bin / f"merged-fix-{item}").exists() and _runner_exited(tmp_path),
                  timeout=90, detail=lambda: _runner_log(land))
