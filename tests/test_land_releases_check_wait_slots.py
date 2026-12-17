"""A saturated land queue lends a running-check wait's place to independent work.

The real commands own admission, close, checks and merges in src/forge/land.py.
GitHub advances main at the first merge, then holds the refreshed close's checks
until an independent change reaches review. This also covers the behind-base
retry in src/forge/merge.py, which must preserve the queue's check-slot handoff.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import _end_left, _install, machine_cores
from test_close import env  # noqa: F401
from test_fix_agent_runs_wait_in_line import _until
from test_queue_land_all import _edit, _fix, _number, client  # noqa: F401
from test_runner_moves_approved_work_to_merge import _idle_macos_memory

pytestmark = pytest.mark.platform

STORY = "land-frees-ci-slots"


HELD_CHECKS = '''behind = here / "base-behind"
original_pr = pr


def pr(key):
    found = original_pr(key)
    if (found and found["headRefName"] == "fix/base" and behind.exists()
            and found["headRefOid"] == behind.read_text("utf-8")):
        return {**found, "mergeStateStatus": "BEHIND"}
    return found


if args[:2] == ["pr", "merge"]:
    found = pr(args[2])
    if found and found["headRefName"] == "fix/base" and not behind.exists():
        before = heads()["refs/heads/main"]
        moved = subprocess.run(["git", "commit-tree", before + "^{tree}", "-p", before,
                                "-m", "Another pull request merged"], cwd=remote,
                               capture_output=True, text=True, check=True).stdout.strip()
        subprocess.run(["git", "update-ref", "refs/heads/main", moved, before],
                       cwd=remote, check=True)
        behind.write_text(found["headRefOid"], encoding="utf-8")
        answer("The base branch is out of date.", 1)
if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:
    branch = subprocess.run(["git", "branch", "--show-current"], capture_output=True,
                            text=True).stdout.strip()
    if branch == "fix/base" and behind.exists():
        history = here / "held-checks.jsonl"
        reviews = here.parent / "review-starts.jsonl"
        released = reviews.exists() and any(
            json.loads(line)["fix"] == "independent" for line in reviews.read_text("utf-8").splitlines())
        status = "completed" if released else "in_progress" if history.exists() else "queued"
        append_json(history, {"state": status, "at": time.time()})
        if released:
            (here / "base-green").touch()
        answer("\\n".join(json.dumps(row) for row in [
            {"name": "tests", "status": status,
             "conclusion": "success" if released else None},
            {"name": "forge-pr-check", "status": "completed", "conclusion": "success"}]))

'''


@pytest.mark.timeout(300)
def test_1_a_check_wait_admits_independent_close_but_keeps_order_and_backpressure(client, monkeypatch):
    env = client
    _idle_macos_memory(env.repo)
    machine_cores(env.repo, 2)  # one place, so a waiting child would fill the queue
    # Queued, running and green now arrive in separate minute-long snapshots.
    # A 45-second progress deadline expires before the next snapshot can refresh.
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "120")
    _fix(env, monkeypatch, "base", 1, {"shared.py": _edit(1, "base")})
    _fix(env, monkeypatch, "child", 2, {"child.py": "CHILD = True\n"}, parent="fix/base")
    _fix(env, monkeypatch, "shared", 3, {"shared.py": _edit(7, "shared")})
    _fix(env, monkeypatch, "independent", 4, {"independent.py": "READY = True\n"})
    # Keep the borrowed place busy until base requests it back. Base must wait for
    # independent to finish, even though its checks are now green.
    (env.tmp / "wait-independent").write_text(
        (env.repo.bin / "base-green").as_posix(), encoding="utf-8")
    # Keep the review barrier alive through the next snapshot, so the original
    # slot-resume assertions still exercise backpressure rather than a timed-out stub.
    reviewer = Path(os.environ["AUTOREVIEW"])
    reviewer.write_text(reviewer.read_text("utf-8").replace(
        "range(600 if _wait.exists() else 0)", "range(1800 if _wait.exists() else 0)"),
        encoding="utf-8")
    gh = env.repo.bin / "gh"
    text = gh.read_text("utf-8")
    gh.write_text(text.replace('if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:',
                               HELD_CHECKS + 'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:',
                               1), encoding="utf-8")
    # Simulate a busy external runner that does NOT reduce half_cores below 1 on 2 cores.
    runner_polls = env.tmp / "land-runner-polls.log"
    land_pid = env.tmp / "land-all.pid"
    if os.name != "nt":
        real_ps = shutil.which("ps")
        _install(env.repo.bin, "ps", f'''#!{sys.executable}
import os, pathlib, subprocess, sys
if sys.argv[1:] == ["-axo", "comm="]:
    pid_file = pathlib.Path({land_pid.as_posix()!r})
    if pid_file.exists() and str(os.getppid()) == pid_file.read_text("utf-8").strip():
        with pathlib.Path({runner_polls.as_posix()!r}).open("a", encoding="utf-8") as out:
            out.write("ps\\n")
    print("Runner.Worker")
else:
    sys.exit(subprocess.call([{real_ps!r}, *sys.argv[1:]]))
''')
    land_waits = env.tmp / "land-queue-waits.log"
    handoff_log = env.tmp / "land-handoff-times.jsonl"
    shim = env.repo.bin / "forge"
    shim.write_text(shim.read_text("utf-8").replace("machine.busy_runners = lambda: 0\n", "").replace("from forge.cli import main",
        "import inspect, json, os, pathlib, threading, time\n"
        f"_handoff = pathlib.Path({handoff_log.as_posix()!r})\n"
        "def _record_handoff(event):\n"
        "    with _handoff.open('a', encoding='utf-8') as out:\n"
        "        out.write(json.dumps({'event': event, 'at': time.monotonic()}) + '\\n')\n"
        "if sys.argv[1:] == ['land', '--all']:\n"
        f"    pathlib.Path({land_pid.as_posix()!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
        f"    _waits = pathlib.Path({land_waits.as_posix()!r})\n"
        "    _real_sleep = time.sleep\n"
        "    _real_cond_wait = threading.Condition.wait\n"
        "    _real_write = sys.stdout.write\n"
        "    def _check_sleep(secs):\n"
        "        frame = inspect.currentframe().f_back\n"
        "        if (threading.current_thread() is threading.main_thread()\n"
        "                and not (frame and os.path.basename(frame.f_code.co_filename) == 'subprocess.py')):\n"
        "            with _waits.open('a', encoding='utf-8') as out:\n"
        "                out.write(f'sleep:{secs}\\n')\n"
        "        return _real_sleep(secs)\n"
        "    def _check_cond_wait(self, timeout=None):\n"
        "        if timeout is not None and threading.current_thread() is threading.main_thread():\n"
        "            with _waits.open('a', encoding='utf-8') as out:\n"
        "                out.write(f'cond_wait:{timeout}\\n')\n"
        "        return _real_cond_wait(self, timeout=timeout)\n"
        "    def _watch_stdout(text):\n"
        "        if 'Starting independent.' in text:\n"
        "            _record_handoff('independent_started')\n"
        "        if 'independent merged.' in text:\n"
        "            _record_handoff('independent_merged')\n"
        "        return _real_write(text)\n"
        "    time.sleep = _check_sleep\n"
        "    threading.Condition.wait = _check_cond_wait\n"
        "    sys.stdout.write = _watch_stdout\n"
        "from forge.cli import main"), encoding="utf-8")
    # Also observe the child's protocol stdout/stdin boundaries inside base's queued subprocess.
    site = env.tmp / "handoff-site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(
        "import json, os, pathlib, sys, time\n"
        "if os.environ.get('FORGE_LAND_QUEUED') == '1' and sys.argv[1:] == ['land', 'base']:\n"
        f"    _handoff = pathlib.Path({handoff_log.as_posix()!r})\n"
        "    def _rec(event):\n"
        "        with _handoff.open('a', encoding='utf-8') as out:\n"
        "            out.write(json.dumps({'event': event, 'at': time.monotonic()}) + '\\n')\n"
        "    _orig_out = sys.stdout.write\n"
        "    def _w(text):\n"
        "        if '::forge-land-wait::' in text:\n"
        "            _rec('base_lent')\n"
        "        return _orig_out(text)\n"
        "    sys.stdout.write = _w\n"
        "    _orig_in = sys.stdin.readline\n"
        "    def _r(*a, **kw):\n"
        "        line = _orig_in(*a, **kw)\n"
        "        if line:\n"
        "            _rec('base_resumed')\n"
        "        return line\n"
        "    sys.stdin.readline = _r\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(site) + os.pathsep + os.environ.get("PYTHONPATH", ""))

    done = env.repo.forge("land", "--all", timeout=240)

    assert done.returncode == 0, done.stdout + done.stderr
    assert not land_waits.exists(), (
        f"land --all used timed waits despite no constraining pressure: {land_waits.read_text('utf-8')}")
    if os.name != "nt":
        polls = len(runner_polls.read_text("utf-8").splitlines()) if runner_polls.exists() else 0
        # Prove busy_runners() actually ran, without 1s timer polling across the 60s+ check wait.
        assert 0 < polls <= 40, f"land --all polled busy_runners() {polls} times while external runner did not constrain admission"
    lines = done.stdout.splitlines()
    assert any("main moved; Forge is merging it into this branch" in line for line in lines), done.stdout
    attempts = env.gh_calls("pr", "merge", _number("fix/base"))
    assert len(attempts) == 2, attempts
    assert attempts[0][-1] != attempts[1][-1], attempts  # refreshed head after main moves
    assert lines.index("Starting independent.") < lines.index("base merged."), done.stdout
    assert lines.index("independent merged.") < lines.index("base merged."), done.stdout
    assert lines.index("base merged.") < lines.index("Starting child."), done.stdout
    assert lines.index("base merged.") < lines.index("Starting shared."), done.stdout
    probes = [json.loads(line) for line in (env.repo.bin / "held-checks.jsonl")
              .read_text("utf-8").splitlines()]
    reviews = [json.loads(line) for line in (env.tmp / "review-starts.jsonl")
               .read_text("utf-8").splitlines()]
    independent = next(row["at"] for row in reviews if row["fix"] == "independent")
    # Queued CI keeps backpressure; running CI frees the place until checks complete.
    assert probes[0]["state"] == "queued", probes
    running = next(row["at"] for row in probes if row["state"] == "in_progress")
    green = next(row["at"] for row in probes if row["state"] == "completed")
    assert running < independent < green, (probes, reviews)
    # Prompt handoff: land --all starts independent promptly after base lends its place, and resumes
    # base promptly after independent finishes (well under the old 0.5s polling loop).
    handoffs = {row["event"]: row["at"] for row in (
        json.loads(line) for line in handoff_log.read_text("utf-8").splitlines())}
    assert {"base_lent", "independent_started", "independent_merged", "base_resumed"} <= handoffs.keys(), handoffs
    lend_delay = handoffs["independent_started"] - handoffs["base_lent"]
    resume_delay = handoffs["base_resumed"] - handoffs["independent_merged"]
    assert 0 <= lend_delay < (2.0 if os.name == "nt" else 1.0), f"lent-slot handoff took {lend_delay:.3f}s ({handoffs})"
    assert 0 <= resume_delay < (1.0 if os.name == "nt" else 0.45), f"resume handoff took {resume_delay:.3f}s ({handoffs})"
    assert "Merged (4):" in done.stdout, done.stdout


@pytest.mark.timeout(180)
def test_2_reduced_limit_retries_only_when_unrestricted_slots_are_free(client, monkeypatch):
    """A reduced external-runner limit polls only once active closes drop below the unrestricted limit."""
    env = client
    _idle_macos_memory(env.repo)
    machine_cores(env.repo, 4)  # 2 unrestricted places; 1 busy external runner reduces limit to 1
    _fix(env, monkeypatch, "one", 1, {"one.py": "ONE = True\n"})
    _fix(env, monkeypatch, "two", 2, {"two.py": "TWO = True\n"})
    _fix(env, monkeypatch, "three", 3, {"three.py": "THREE = True\n"})

    go_one = env.tmp / "go-one"
    go_two = env.tmp / "go-two"
    (env.tmp / "wait-one").write_text(go_one.as_posix(), encoding="utf-8")
    (env.tmp / "wait-two").write_text(go_two.as_posix(), encoding="utf-8")

    runner_busy = env.tmp / "runner-busy"
    runner_polls = env.tmp / "reduced-runner-polls.log"
    land_pid = env.tmp / "reduced-land.pid"
    if os.name == "nt":
        real_tasklist = shutil.which("tasklist")
        _install(env.repo.bin, "tasklist", f'''#!{sys.executable}
import os, pathlib, subprocess, sys
if sys.argv[1:] == ["/FO", "CSV", "/NH"]:
    busy = pathlib.Path({runner_busy.as_posix()!r}).exists()
    pid_file = pathlib.Path({land_pid.as_posix()!r})
    if pid_file.exists() and str(os.getppid()) == pid_file.read_text("utf-8").strip():
        with pathlib.Path({runner_polls.as_posix()!r}).open("a", encoding="utf-8") as out:
            out.write("busy\\n" if busy else "idle\\n")
    if busy:
        print('"Runner.Worker.exe","1","Console","1","1 K"')
else:
    sys.exit(subprocess.call([{real_tasklist!r}, *sys.argv[1:]]))
''')
    else:
        real_ps = shutil.which("ps")
        _install(env.repo.bin, "ps", f'''#!{sys.executable}
import os, pathlib, subprocess, sys
if sys.argv[1:] == ["-axo", "comm="]:
    busy = pathlib.Path({runner_busy.as_posix()!r}).exists()
    pid_file = pathlib.Path({land_pid.as_posix()!r})
    if pid_file.exists() and str(os.getppid()) == pid_file.read_text("utf-8").strip():
        with pathlib.Path({runner_polls.as_posix()!r}).open("a", encoding="utf-8") as out:
            out.write("busy\\n" if busy else "idle\\n")
    if busy:
        print("Runner.Worker")
else:
    sys.exit(subprocess.call([{real_ps!r}, *sys.argv[1:]]))
''')

    land_waits = env.tmp / "reduced-land-waits.log"
    shim = env.repo.bin / "forge"
    shim.write_text(shim.read_text("utf-8").replace("machine.busy_runners = lambda: 0\n", "").replace("from forge.cli import main",
        "import inspect, os, pathlib, threading, time\n"
        "if sys.argv[1:] == ['land', '--all']:\n"
        f"    pathlib.Path({land_pid.as_posix()!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
        f"    _waits = pathlib.Path({land_waits.as_posix()!r})\n"
        f"    _busy = pathlib.Path({runner_busy.as_posix()!r})\n"
        "    _real_sleep = time.sleep\n"
        "    _real_cond_wait = threading.Condition.wait\n"
        "    _real_write = sys.stdout.write\n"
        "    def _check_sleep(secs):\n"
        "        frame = inspect.currentframe().f_back\n"
        "        if (threading.current_thread() is threading.main_thread()\n"
        "                and not (frame and os.path.basename(frame.f_code.co_filename) == 'subprocess.py')):\n"
        "            with _waits.open('a', encoding='utf-8') as out:\n"
        "                out.write(f'sleep:{secs}\\n')\n"
        "        return _real_sleep(secs)\n"
        "    def _check_cond_wait(self, timeout=None):\n"
        "        if timeout is not None and threading.current_thread() is threading.main_thread():\n"
        "            with _waits.open('a', encoding='utf-8') as out:\n"
        "                out.write(f'cond_wait:{timeout}\\n')\n"
        "        return _real_cond_wait(self, timeout=timeout)\n"
        "    def _watch_stdout(text):\n"
        "        if 'Starting two.' in text:\n"
        "            _busy.touch()\n"
        "        return _real_write(text)\n"
        "    time.sleep = _check_sleep\n"
        "    threading.Condition.wait = _check_cond_wait\n"
        "    sys.stdout.write = _watch_stdout\n"
        "from forge.cli import main"), encoding="utf-8")

    output_file = env.tmp / "reduced-land.out"
    reviews_file = env.tmp / "review-starts.jsonl"

    def started_reviews() -> set[str]:
        if not reviews_file.exists():
            return set()
        return {json.loads(line)["fix"] for line in reviews_file.read_text("utf-8").splitlines() if line.strip()}

    with output_file.open("w", encoding="utf-8") as sink:
        proc = subprocess.Popen(
            [sys.executable, str(shim), "land", "--all"],
            cwd=env.repo.path, stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
        )
    try:
        # Both active closes enter review and the external runner reduces the limit from 2 to 1.
        _until(lambda: {"one", "two"} <= started_reviews() or proc.poll() is not None,
               "one and two to enter review")
        assert proc.poll() is None, output_file.read_text("utf-8")
        assert runner_busy.exists()
        assert "Starting three." not in output_file.read_text("utf-8")

        # Require land --all to observe the busy external runner (reducing limit from 2 to 1) while
        # both unrestricted places are still occupied, before measuring the untimed wait.
        _until(
            lambda: runner_polls.exists() and "busy" in runner_polls.read_text("utf-8").splitlines(),
            "land --all to observe the busy external runner while both closes are held",
        )
        assert not go_one.exists() and not go_two.exists()
        assert {"one", "two"} <= started_reviews()
        quiet_deadline = time.monotonic() + 10.0
        def _sizes() -> tuple[int, int]:
            return (
                land_waits.stat().st_size if land_waits.exists() else 0,
                runner_polls.stat().st_size if runner_polls.exists() else 0,
            )
        last_sizes = _sizes()
        quiet_since = time.monotonic()
        while time.monotonic() < quiet_deadline:
            current_sizes = _sizes()
            if current_sizes != last_sizes:
                last_sizes = current_sizes
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since >= 2.5:
                break
            time.sleep(0.05)
        else:
            raise AssertionError(
                "land --all kept polling under a reduced limit while both unrestricted places were full:\n"
                f"waits={land_waits.read_text('utf-8') if land_waits.exists() else ''}\n"
                f"polls={runner_polls.read_text('utf-8') if runner_polls.exists() else ''}")
        assert not land_waits.exists(), (
            f"land --all used timed waits while unrestricted places were full: {land_waits.read_text('utf-8')}")
        assert "Starting three." not in output_file.read_text("utf-8")

        # Release one while the external runner is still busy: now active (1) < unrestricted (2) and
        # limit == 1, so three stays blocked by the external runner until the runner finishes.
        go_one.touch()
        _until(lambda: "one merged." in output_file.read_text("utf-8") or proc.poll() is not None,
               "one to merge")
        assert proc.poll() is None, output_file.read_text("utf-8")
        _until(lambda: land_waits.exists() and "cond_wait:" in land_waits.read_text("utf-8"),
               "capacity retry once active drops below unrestricted limit")
        assert "Starting three." not in output_file.read_text("utf-8")

        # Ending the external runner restores limit to 2 and admits three while two is still held.
        runner_busy.unlink()
        _until(lambda: "three" in started_reviews() or proc.poll() is not None,
               "three to start once external runner finishes")
        assert proc.poll() is None, output_file.read_text("utf-8")
        assert not go_two.exists()

        go_two.touch()
        assert proc.wait(timeout=60) == 0, output_file.read_text("utf-8")
        assert "Merged (3):" in output_file.read_text("utf-8"), output_file.read_text("utf-8")
    finally:
        runner_busy.unlink(missing_ok=True)
        go_one.touch()
        go_two.touch()
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=30)


def _configure_two_pools(env):
    env.repo.git("switch", "-qc", "fix/two-pools")
    env.commit(env.repo.path, ".factory/fixes/two-pools.json", json.dumps({
        "kind": "fix", "branch": "fix/two-pools", "why": "Configure two CI pools",
        "done_when": "Set runner and test_runner in forge.toml", "status": "started"}))
    path = env.repo.path / "forge.toml"
    text = path.read_text("utf-8").rstrip() + '\nrunner = "ubuntu-24.04"\ntest_runner = "gpu"\n'
    env.commit(env.repo.path, "forge.toml", text)
    remote = env.repo.git("remote", "get-url", "origin")
    env.repo.git("push", "-q", "origin", "HEAD:refs/heads/two-pools-setup")
    head = env.repo.git("rev-parse", "HEAD")
    env.repo.git("update-ref", "refs/heads/main", head, cwd=remote)
    env.repo.git("update-ref", "-d", "refs/heads/two-pools-setup", cwd=remote)
    env.repo.git("switch", "-q", "main")
    env.repo.git("fetch", "-q", "origin", "main")
    env.repo.git("merge", "--ff-only", "-q", "origin/main")
    env.repo.git("branch", "-qD", "fix/two-pools")


def _advance_remote_main(env):
    remote = env.repo.git("remote", "get-url", "origin")
    before = env.repo.git("rev-parse", "refs/heads/main", cwd=remote)
    moved = env.repo.git("commit-tree", before + "^{tree}", "-p", before, "-m", "Main moved", cwd=remote)
    env.repo.git("update-ref", "refs/heads/main", moved, before, cwd=remote)


def _docs_fix(env, monkeypatch, name, order, files):
    tree = _fix(env, monkeypatch, name, order, files)
    env.repo.git("commit", "--allow-empty", "-q", "-m",
                 "Add docs proof\n\nProof list:\n- Done when: check: verified the updated docs.", cwd=tree)
    return tree


@pytest.mark.timeout(180)
def test_3_ready_pr_check_wait_yields_merge_priority_and_isolates_ci_pools(client, monkeypatch):
    """A ready PR waiting on a queued GPU pool yields land slot + merge priority to free-pool work,
    names the waiting pool in the work queue, keeps stacking/file conflicts blocked, and resumes
    GPU work automatically once the pool clears."""
    env = client
    _idle_macos_memory(env.repo)
    machine_cores(env.repo, 2)  # 1 land place
    monkeypatch.setenv("FORGE_CHECKS_POLL", "0.05")
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "120")
    _configure_two_pools(env)

    _fix(env, monkeypatch, "base", 1, {"shared.py": _edit(1, "base")})
    assert env.repo.forge("close", "base").returncode == 0
    _advance_remote_main(env)
    _fix(env, monkeypatch, "child", 2, {"child.py": "CHILD = True\n"}, parent="fix/base")
    _fix(env, monkeypatch, "shared", 3, {"shared.py": _edit(7, "shared")})
    _docs_fix(env, monkeypatch, "docs-free", 4, {"docs/guide.md": "Plain docs update.\n"})
    _fix(env, monkeypatch, "code-gpu", 5, {"code.py": "CODE = True\n"})

    docs_merged = env.repo.bin / f"merged-{_number('fix/docs-free')}"
    code_merged = env.repo.bin / f"merged-{_number('fix/code-gpu')}"
    base_waiting = env.tmp / "base-waiting-gpu"
    pool_hook = f'''if args[:3] == ["api", "--jq", ".jobs[]"] and "/actions/runs/901/jobs" in args[-1]:
    answer(json.dumps({{"id": 9001, "name": "tests", "status": "queued", "labels": ["GPU"]}}) + "\\n"
           + json.dumps({{"id": 9002, "name": "Review pull request", "status": "in_progress", "labels": ["ubuntu-24.04"]}}))
if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:
    branch = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
    if branch == "fix/base":
        docs_done = pathlib.Path({docs_merged.as_posix()!r}).exists()
        code_done = pathlib.Path({code_merged.as_posix()!r}).exists()
        pathlib.Path({base_waiting.as_posix()!r}).touch()
        if code_done:
            rows = [{{"name": "tests", "status": "completed", "conclusion": "success"}},
                    {{"name": "forge-pr-check", "status": "completed", "conclusion": "success"}}]
        elif docs_done:
            rows = [{{"name": "tests", "status": "in_progress", "conclusion": None,
                      "details_url": "https://github.com/acme/shop/actions/runs/901/job/9001"}},
                    {{"name": "Review pull request", "status": "in_progress", "conclusion": None,
                      "details_url": "https://github.com/acme/shop/actions/runs/901/job/9002"}}]
        else:
            rows = [{{"name": "tests", "status": "queued", "conclusion": None,
                      "details_url": "https://github.com/acme/shop/actions/runs/901/job/9001"}},
                    {{"name": "Review pull request", "status": "in_progress", "conclusion": None,
                      "details_url": "https://github.com/acme/shop/actions/runs/901/job/9002"}}]
        answer("\\n".join(json.dumps(r) for r in rows))
'''
    gh = env.repo.bin / "gh"
    gh.write_text(gh.read_text("utf-8").replace(
        'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:',
        pool_hook + 'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:', 1), encoding="utf-8")

    go_docs = env.tmp / "go-docs-free"
    (env.tmp / "wait-docs-free").write_text(go_docs.as_posix(), encoding="utf-8")
    out_file = env.tmp / "two-pool-land.out"
    with out_file.open("w", encoding="utf-8") as sink:
        proc = subprocess.Popen(
            [sys.executable, str(env.repo.bin / "forge"), "land", "--all"],
            cwd=env.repo.path, stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
        )
    try:
        # base is ready_to_merge, refreshes, enters queued-on-gpu + running-on-ubuntu wait, and yields priority.
        _until(lambda: base_waiting.exists() and "Starting docs-free." in out_file.read_text("utf-8")
               or proc.poll() is not None, "docs-free to start while base waits on gpu")
        assert proc.poll() is None, out_file.read_text("utf-8")
        # While gpu is queued, code-gpu, child and shared stay blocked, and the work queue names CI pool gpu.
        so_far = out_file.read_text("utf-8")
        assert "Starting code-gpu." not in so_far, so_far
        assert "Starting child." not in so_far and "Starting shared." not in so_far, so_far
        queued_view = env.repo.forge("next", "--queue")
        assert queued_view.returncode == 0, queued_view.stdout + queued_view.stderr
        code_line = next(line for line in queued_view.stdout.splitlines() if "[code-gpu]" in line)
        assert "Waiting" in code_line and "CI pool gpu" in code_line, code_line

        go_docs.touch()
        assert proc.wait(timeout=120) == 0, out_file.read_text("utf-8")
    finally:
        go_docs.touch()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        _end_left(env.tmp)

    output = out_file.read_text("utf-8")
    lines = output.splitlines()
    assert "Merged (5):" in output, output
    assert lines.index("Starting docs-free.") < lines.index("Starting code-gpu."), output
    assert lines.index("docs-free merged.") < lines.index("Starting code-gpu."), output
    assert lines.index("code-gpu merged.") < lines.index("base merged."), output
    assert lines.index("base merged.") < lines.index("Starting child."), output
    assert lines.index("base merged.") < lines.index("Starting shared."), output
    assert lines.count("Starting code-gpu.") == 1, output
