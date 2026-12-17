"""Two linked worktrees share GitHub updates without mixing pull requests.

Audit: the existing land cache test cannot detect one request per active pull
request or delivery to the wrong close. The GitHub boundary and clock are fake.
Git, the linked worktrees, the locks and both CLI commands are real.
"""
import json
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import pytest

from conftest import patient
from test_close import GREEN, env, run  # noqa: F401 -- pytest discovers the imported env fixture
from test_queue_land_all import _fix, client  # noqa: F401 -- pytest discovers the imported client fixture

STORY = "FORGE-RUNNER-EVENTS-1"


@pytest.mark.platform
def test_5_concurrent_waiters_share_updates(client, fake_clock, monkeypatch):
    env = client
    places = [_fix(env, monkeypatch, f"build-{n}", n + 1, {f"build{n}.py": "value = 1\n"})
              for n in range(2)]
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "600")
    clock = env.tmp / "clock"
    offset = clock / "elapsed"
    (clock / "sitecustomize.py").write_text(f'''import os, subprocess, sys, threading, time
from pathlib import Path
subprocess._time = time.monotonic
offset = Path({offset.as_posix()!r})
paused_file = offset.with_name(f"paused-{{os.getpid()}}")
last_paused = [None]
def fake_monotonic():
    return float(offset.read_text(encoding="utf-8"))
time.monotonic = fake_monotonic
wait = threading.Condition.wait
sleep = time.sleep
def wait_for_clock(seconds):
    if sys._getframe(1).f_code.co_filename.endswith("checks.py"):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            sleep(0.05)
    else:
        sleep(seconds)
def advance_on_clock_change(self, timeout=None):
    wait_frame = sys._getframe(1)
    if timeout and wait_frame.f_code.co_filename.endswith("runner_events.py"):
        caller = sys._getframe(2)
        if caller.f_code.co_filename.endswith("github_watch.py") and caller.f_code.co_name == "pause":
            value = wait_frame.f_locals.get("now")
            if value is not None and value != last_paused[0]:
                last_paused[0] = value
                try:
                    paused_file.write_text(str(value), encoding="utf-8")
                except OSError:
                    pass
        return wait(self, min(timeout, 0.05))
    return wait(self, timeout)
threading.Condition.wait = advance_on_clock_change
time.sleep = wait_for_clock
''', encoding="utf-8")

    def paused(pid):
        marker = clock / f"paused-{pid}"
        try:
            return float(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return -1.0

    def advance(seconds):
        temp = clock / "next"
        temp.write_text(str(seconds), encoding="utf-8")
        patient(lambda: temp.replace(offset))

    script = r'''
import re
if args[:2] == ["pr", "view"] and args[-1].startswith("mergeable,headRefOid,number,headRefName"):
    found = pr(args[2])
    answer(json.dumps({name: found[name] for name in args[-1].split(",") if name in found}))
if args[:2] == ["api", "graphql"]:
    numbers = re.findall(r"pullRequest\(number:(\d+)\)", field("query") or "")
    if numbers:
        answer(json.dumps({"data": {"repository": {"p" + number: pr(number) for number in numbers}}}))
if args[0] == "api" and "/check-runs?" in args[-1]:
    sha = args[-1].split("/commits/")[1].split("/")[0]
    first = sha == heads().get("refs/heads/fix/build-0")
    at = time.monotonic()
    inm = next((args[i + 1].split(": ", 1)[1] for i, a in enumerate(args[:-1])
                if a == "-H" and args[i + 1].startswith("If-None-Match: ")), "")
    tag = '"b0-v1"' if first else '"b1-v1"'
    if 185 <= at < 235:
        (here / "throttled").write_text("1", encoding="utf-8")
        answer(f'HTTP/2 429\nRetry-After: {max(1, int(235 - at))}\n\n{{"message":"API rate limit exceeded"}}\n', 1)
    if at >= (240 if first else 310):
        rows = GREEN
        answer('HTTP/2 200\nETag: "green"\n\n' + "".join(json.dumps(row) + "\n" for row in rows))
    elif at >= 240:
        rows = [{**PENDING[0], "started_at": "2026-12-15T00:00:00Z"}, *PENDING[1:]]
        answer('HTTP/2 200\nETag: "b1-v2"\n\n' + "".join(json.dumps(row) + "\n" for row in rows))
    elif inm == tag:
        answer(f"HTTP/2 304\nETag: {tag}\n\n")
    else:
        rows = PENDING
        answer(f"HTTP/2 200\nETag: {tag}\n\n" + "".join(json.dumps(row) + "\n" for row in rows))
'''
    pending = [run("tests", None, "in_progress"), *GREEN[1:]]
    stub = env.repo.bin / "gh"
    stub.write_text(stub.read_text(encoding="utf-8").replace(
        'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:',
        f"GREEN = {GREEN!r}\nPENDING = {pending!r}\n" + script
        + 'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:', 1), encoding="utf-8")

    outputs = [env.tmp / f"build-{n}.out" for n in range(2)]
    errors = [env.tmp / f"build-{n}.err" for n in range(2)]
    processes = []

    def until(condition):
        end = time.monotonic() + 45
        while time.monotonic() < end:
            if condition():
                return
            time.sleep(0.05)
        pytest.fail("\n".join(p.read_text(encoding="utf-8") for p in outputs + errors if p.exists()))

    with ExitStack() as files:
        try:
            for n, where in enumerate(places):
                processes.append(subprocess.Popen(
                    [sys.executable, str(env.repo.bin / "forge"), "close", f"build-{n}"],
                    cwd=where, stdin=subprocess.DEVNULL, stdout=files.enter_context(outputs[n].open("wb")),
                    stderr=files.enter_context(errors[n].open("wb"))))
            until(lambda: (all("Waiting: tests is still running" in p.read_text(encoding="utf-8")
                               for p in outputs)
                           and all(paused(proc.pid) >= 0 for proc in processes)))
            final_head = env.repo.git("rev-parse", "HEAD", cwd=places[1])
            statuses = f"/commits/{final_head}/status?"
            check_path_0 = f"/commits/{env.repo.git('rev-parse', 'HEAD', cwd=places[0])}/check-runs?"

            # Unchanged response sends If-None-Match and 304 retains the result while doubling delay (60 -> 120).
            check_path_1 = f"/commits/{final_head}/check-runs?"
            status_reads = len(env.gh_calls("api", path=statuses))
            advance(65)
            until(lambda: (any('If-None-Match: "b0-v1"' in " ".join(c)
                               for c in env.gh_calls("api", path=check_path_0))
                           and any('If-None-Match: "b1-v1"' in " ".join(c)
                                   for c in env.gh_calls("api", path=check_path_1))
                           and len(env.gh_calls("api", path=statuses)) > status_reads
                           and len(env.gh_calls("api", "graphql", query="pullRequest(number:")) >= 1
                           and all(paused(proc.pid) >= 65 for proc in processes)))
            reads_after_304 = len(env.gh_calls("api", path="/check-runs?"))

            # Before the doubled delay (65 + 120 = 185), both waiters observe t=130 without issuing a request.
            advance(130)
            until(lambda: all(paused(proc.pid) >= 130 for proc in processes))
            assert len(env.gh_calls("api", path="/check-runs?")) == reads_after_304

            # At 190, GitHub returns 429 with Retry-After: 45 (rate-limited until 235).
            advance(190)
            until(lambda: ((env.repo.bin / "throttled").exists()
                           and any("GitHub rate limit reached." in p.read_text(encoding="utf-8")
                                   for p in errors)
                           and all(paused(proc.pid) >= 190 for proc in processes)))
            reads_when_throttled = len(env.gh_calls("api", path="/check-runs?"))
            advance(215)
            until(lambda: all(paused(proc.pid) >= 215 for proc in processes))
            assert len(env.gh_calls("api", path="/check-runs?")) == reads_when_throttled

            status_reads = len(env.gh_calls("api", path=statuses))
            advance(245)
            until(lambda: processes[0].poll() is not None)
            assert processes[0].returncode == 0, errors[0].read_text(encoding="utf-8")
            assert "Ready:" in outputs[0].read_text(encoding="utf-8")
            assert processes[1].poll() is None
            assert len(env.gh_calls("pr", "ready")) == 1
            calls = env.gh_calls("api", "graphql", query="pullRequest(number:")
            pulls = sorted(int(json.loads(p.read_text(encoding="utf-8"))["number"])
                           for p in env.repo.bin.glob("pr-*.json"))
            assert len(pulls) == 2
            assert len(calls) == 2 and all(
                all(f"pullRequest(number:{number})" in " ".join(call) for number in pulls)
                for call in calls)
            until(lambda: (len(env.gh_calls("api", path=statuses)) > status_reads
                           and paused(processes[1].pid) >= 245))
            status_reads = len(env.gh_calls("api", path=statuses))

            # Progress on build-1 at 245 reset its check delay back to 60 (due at 305), before its PR read.
            # A new push in that interval must prevent green on the old head.
            remote = Path(env.repo.git("remote", "get-url", "origin"))
            new_head = env.repo.git("rev-parse", "main")
            env.repo.git("update-ref", "refs/heads/fix/build-1", new_head, cwd=remote)
            advance(315)
            processes[1].wait(timeout=45)
            assert processes[1].returncode == 1, outputs[1].read_text(encoding="utf-8")
            error = errors[1].read_text(encoding="utf-8")
            assert "The pull request has a new commit" in error and "forge close build-1" in error
            assert len(env.gh_calls("api", path=statuses)) > status_reads
            assert len(env.gh_calls("pr", "ready")) == 1
            assert env.gh_calls("api", "graphql", query="pullRequest(number:") == calls

            # After the last subscriber leaves, no tickets remain and no processes are left reading.
            assert all(proc.poll() is not None for proc in processes)
            assert not list((env.repo.path / ".git" / "forge").glob("github-watch-*.sub"))
            total_calls = len(env.gh_calls())
            advance(450)
            assert len(env.gh_calls()) == total_calls
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=10)
