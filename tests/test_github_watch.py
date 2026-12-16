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
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "360")
    clock = env.tmp / "clock"
    offset = clock / "elapsed"
    (clock / "sitecustomize.py").write_text(f'''import sys, threading, time
from pathlib import Path
offset = Path({offset.as_posix()!r})
time.monotonic = lambda: float(offset.read_text(encoding="utf-8"))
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
    if timeout and sys._getframe(1).f_code.co_filename.endswith("runner_events.py"):
        return wait(self, min(timeout, 0.05))
    return wait(self, timeout)
threading.Condition.wait = advance_on_clock_change
time.sleep = wait_for_clock
''', encoding="utf-8")

    def advance(seconds):
        temp = clock / "next"
        temp.write_text(str(seconds), encoding="utf-8")
        patient(lambda: temp.replace(offset))

    script = r'''
import re
if args[:2] == ["pr", "view"] and args[-1] == "mergeable,headRefOid,number,headRefName":
    found = pr(args[2])
    answer(json.dumps({name: found[name] for name in args[-1].split(",")}))
if args[:2] == ["api", "graphql"]:
    numbers = re.findall(r"pullRequest\(number:(\d+)\)", field("query") or "")
    if numbers:
        answer(json.dumps({"data": {"repository": {"p" + number: pr(number) for number in numbers}}}))
if args[0] == "api" and "/check-runs?" in args[-1]:
    sha = args[-1].split("/commits/")[1].split("/")[0]
    first = sha == heads().get("refs/heads/fix/build-0")
    at = time.monotonic()
    if at >= (60 if first else 120):
        rows = GREEN
    elif at >= 60:
        rows = [{**PENDING[0], "started_at": "2026-12-15T00:00:00Z"}, *PENDING[1:]]
    else:
        rows = PENDING
    answer("".join(json.dumps(row) + "\n" for row in rows))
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
            until(lambda: all("Waiting: tests is still running" in p.read_text(encoding="utf-8")
                              for p in outputs))
            final_head = env.repo.git("rev-parse", "HEAD", cwd=places[1])
            statuses = f"/commits/{final_head}/status?"
            status_reads = len(env.gh_calls("api", path=statuses))
            advance(65)
            processes[0].wait(timeout=45)
            assert processes[0].returncode == 0, errors[0].read_text(encoding="utf-8")
            assert "Ready:" in outputs[0].read_text(encoding="utf-8")
            assert processes[1].poll() is None
            assert len(env.gh_calls("pr", "ready")) == 1
            calls = env.gh_calls("api", "graphql", query="pullRequest(number:")
            pulls = sorted(int(json.loads(p.read_text(encoding="utf-8"))["number"])
                           for p in env.repo.bin.glob("pr-*.json"))
            assert len(pulls) == 2
            assert len(calls) == 1 and all(f"pullRequest(number:{number})" in " ".join(calls[0])
                                           for number in pulls)
            until(lambda: len(env.gh_calls("api", path=statuses)) > status_reads)
            status_reads = len(env.gh_calls("api", path=statuses))

            # Only the job changed at 65, so its next read is due before the PR's.
            # A new push in that interval must prevent green on the old head.
            remote = Path(env.repo.git("remote", "get-url", "origin"))
            new_head = env.repo.git("rev-parse", "main")
            env.repo.git("update-ref", "refs/heads/fix/build-1", new_head, cwd=remote)
            advance(130)
            processes[1].wait(timeout=45)
            assert processes[1].returncode == 1, outputs[1].read_text(encoding="utf-8")
            error = errors[1].read_text(encoding="utf-8")
            assert "The pull request has a new commit" in error and "forge close build-1" in error
            assert len(env.gh_calls("api", path=statuses)) > status_reads
            assert len(env.gh_calls("pr", "ready")) == 1
            assert env.gh_calls("api", "graphql", query="pullRequest(number:") == calls
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=10)
