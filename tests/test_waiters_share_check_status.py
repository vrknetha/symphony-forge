"""Waits share reads, preserve pending checks on 304 and respect GitHub's retry times.

Audit: dropping the conditional header, treating 304 as empty, or using a fixed
retry interval breaks this command path. Progress tests lack HTTP headers and
retry times. Only GitHub and elapsed time are faked. No new production seam.
"""
import json
import os
import subprocess
import sys
import time

import pytest

from test_close import GREEN, env  # noqa: F401 -- pytest discovers the imported env fixture.
from test_conflicting_pull_requests_stop_check_waits import client  # noqa: F401
from test_land import ITEM, RUNS, _fix, _queue, _runs
from test_land_waits_for_check_progress import _pending

STORY = "many-land-runs-each-poll-github-for-chec"


@pytest.mark.platform
def test_1_waiters_share_one_status_read_per_minute(client, monkeypatch):
    env, sleeps, _ = client
    _fix(env, "working", worked=True)
    env.checks(_pending(1))
    # This rule needs both commands to reach the status-cache lock. Unknown
    # quota now permits one wait, so supply enough quota for that contention.
    env.gh.respond("api", "rate_limit", stdout=json.dumps({"resources": {
        name: {"remaining": 10000, "reset": int(time.time()) + 3600}
        for name in ("core", "graphql")}}))
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "0")
    clock = sleeps.parent / "sitecustomize.py"
    offset = sleeps.parent / "status-clock"
    clock.write_text(clock.read_text(encoding="utf-8")
                     + f"offset = Path({json.dumps(offset.as_posix())})\n"
                     + f"time.time = lambda: {int(time.time())}\n"
                     + "started = real()\n"
                     + "def monotonic():\n"
                     + "    value, *running = offset.read_text('utf-8').split()\n"
                     + "    return float(value) + (real() - started if running else 0)\n"
                     + "time.monotonic = monotonic\n"
                     + "run = subprocess.run\n"
                     + "def run_command(args, **options):\n"
                     + "    if Path(args[0]).stem == 'gh' and any('/check-runs?' in a for a in args):\n"
                     + "        if monotonic() >= 330:\n"
                     + "            assert options['timeout'] == 60\n"
                     + "            options['timeout'] = 3\n"
                     + "    return run(args, **options)\n"
                     + "subprocess.run = run_command\n",
                     encoding="utf-8")
    stub = env.repo.bin / "gh"
    intercept = r'''
if args[0] == "api" and "/check-runs?" in args[-1] and time.monotonic() < 330:
    at = time.monotonic()
    if at == 180:
        sys.stdout.write("HTTP/2.0 429 Too Many Requests\nRetry-After: 5\r\n\r\n")
        sys.exit(1)
    if at == 185:
        sys.stdout.write("HTTP/2.0 403 Forbidden\nX-RateLimit-Remaining: 0\r\n"
                         f"X-RateLimit-Reset: {int(time.time()) + 10}\r\n\r\n")
        sys.exit(1)
    if 0 < at < 198 and 'If-None-Match: "pending"' in args:
        sys.stdout.write("HTTP/2.0 304 Not Modified\nEtag: \"pending\"\r\n\r\n")
        sys.stderr.write("unexpected end of JSON input\n")
        sys.exit(1)
    sys.stdout.write("HTTP/2.0 200 OK\nEtag: \"pending\"\r\n\r\n" + (first if at < 198 else changed))
    sys.exit(0)
'''
    def lines(runs):
        return "\n".join(json.dumps(run) for run in runs)

    intercept = ("import time\n"
                 f"first = {lines(_pending(1))!r}\nchanged = {lines(_pending(2))!r}\n"
                 + intercept)
    stub.write_text(stub.read_text("utf-8").replace(
        'append_json(here / "gh-calls.jsonl", args)\n',
        'append_json(here / "gh-calls.jsonl", args)\n' + intercept, 1), encoding="utf-8")
    # Quota expires before status. Refreshing either must leave the other intact.
    before = len(env.gh_calls("api", "rate_limit"))
    for elapsed, expected, quota_reads in [
        (0, 1, 1), (59, 1, 2), (60, 2, 2), (179, 2, 3), (180, 3, 3),
        (184, 3, 3), (185, 4, 3), (197, 4, 3), (198, 5, 3),
        (257, 5, 4), (258, 6, 4),
    ]:
        offset.write_text(str(elapsed), encoding="utf-8")
        done = env.repo.forge("land", ITEM)
        assert done.returncode == 1, done.stdout + done.stderr
        if elapsed < 180 or elapsed >= 198:
            assert "tests (windows-latest) is still running" in done.stderr
            assert ("tests (ubuntu-latest) is still running" in done.stderr) == (elapsed < 198)
        else:
            assert "GitHub rate limit reached" in done.stderr
        assert len(env.gh_calls("api", "rate_limit")) - before == quota_reads
        calls = env.gh_calls("api", path="/check-runs?")
        assert len(calls) == expected
        if expected > 1:
            assert 'If-None-Match: "pending"' in calls[-1]

    # Sequential reuse cannot reach contention or a stalled fetch. Because
    # FORGE-RUNNER-1 serializes overlapping land runs on one item, hold the real
    # shared status guard lock in a separate process to test lock contention, then
    # stall only GitHub on a real land run to test the 60-second read timeout.
    stub = env.repo.bin / "gh"
    stub.write_text(stub.read_text(encoding="utf-8").replace(
        "args = sys.argv[1:]",
        "args = sys.argv[1:]\n"
        "import time\n"
        "if args[0] == 'api' and '/check-runs?' in args[-1] and time.monotonic() >= 330:\n"
        "    with (here / 'status-read-starts').open('a') as log: log.write('read\\n')\n"
        "    import threading\n"
        "    threading.Event().wait(10)\n", 1), encoding="utf-8")
    offset.write_text("400 running", encoding="utf-8")
    started = env.repo.bin / "status-read-starts"
    guard = env.repo.path / ".git" / "forge" / "github-watch.guard"
    assert guard.exists()
    holder_code = (
        f"import os, pathlib, threading\n"
        f"f = pathlib.Path({guard.as_posix()!r}).open('a+b')\n"
        "if os.name == 'nt':\n"
        "    import msvcrt; f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)\n"
        "else:\n"
        "    import fcntl; fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "print('LOCKED', flush=True)\n"
        "threading.Event().wait(60)\n"
    )
    holder = subprocess.Popen([sys.executable, "-c", holder_code], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "LOCKED"
        done = env.repo.forge("land", ITEM, timeout=150 if os.name == "nt" else 30)
        assert done.returncode == 1, done.stdout + done.stderr
        assert "Could not get access to the shared check status" in done.stderr
        assert not started.exists()
    finally:
        holder.terminate()
        holder.wait(timeout=10)
    output, error = env.tmp / "status-reader.out", env.tmp / "status-reader.err"
    with output.open("wb") as stdout, error.open("wb") as stderr:
        first = subprocess.Popen([sys.executable, str(env.repo.bin / "forge"), "land", ITEM],
                                 cwd=env.repo.path, stdin=subprocess.DEVNULL,
                                 stdout=stdout, stderr=stderr)
        try:
            deadline = time.monotonic() + (90 if os.name == "nt" else 30)
            while not started.exists() and first.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            assert started.exists(), output.read_text("utf-8") + error.read_text("utf-8")
            first.wait(timeout=90)
            assert started.read_text("utf-8") == "read\n"
        finally:
            if first.poll() is None:
                try:
                    first.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    first.kill()
                    first.wait(timeout=10)
    assert first.returncode == 1, output.read_text("utf-8") + error.read_text("utf-8")
    assert "gh did not answer within 60 seconds" in error.read_text("utf-8")


@pytest.mark.platform
def test_2_land_retries_after_a_saved_throttle_expires_on_reboot(client, monkeypatch):
    """A saved retry survives a reboot only until GitHub's wall-clock deadline."""
    # The shared-read case keeps the same clock epoch. Only a new land process
    # with a reset clock can show whether it acts on an expired saved retry.
    env, sleeps, _ = client
    _fix(env, "working", worked=True)
    env.checks(GREEN)
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "0")

    # Simulate a machine reboot between two real land commands. The first process
    # records a monotonic retry deadline; the second starts a new monotonic epoch
    # after GitHub's Retry-After wall-clock time has passed.
    offset = sleeps.parent / "status-clock"
    wall = sleeps.parent / "wall-clock"
    offset.write_text("500000", encoding="utf-8")
    wall.write_text(str(int(time.time())), encoding="utf-8")
    clock = sleeps.parent / "sitecustomize.py"
    clock.write_text(clock.read_text(encoding="utf-8")
                     + f"offset = Path({json.dumps(offset.as_posix())})\n"
                     + f"wall = Path({json.dumps(wall.as_posix())})\n"
                     + "time.monotonic = lambda: float(offset.read_text('utf-8'))\n"
                     + "time.time = lambda: float(wall.read_text('utf-8'))\n",
                     encoding="utf-8")

    stub = env.repo.bin / "gh"
    intercept = '''if args[0] == "api" and any("/check-runs?" in value for value in args):
    marker = here / "first-throttle"
    if not marker.exists():
        marker.touch()
        sys.stdout.write("HTTP/2.0 429 Too Many Requests\\nRetry-After: 300\\r\\n\\r\\n")
        sys.exit(1)
'''
    stub.write_text(stub.read_text(encoding="utf-8").replace(
        'append_json(here / "gh-calls.jsonl", args)\n',
        'append_json(here / "gh-calls.jsonl", args)\n' + intercept, 1), encoding="utf-8")

    first = env.repo.forge("land", ITEM)
    assert first.returncode == 1, first.stdout + first.stderr
    assert "GitHub rate limit reached." in first.stderr
    reads_before_reboot = env.gh_calls("api", path="/check-runs?")
    assert len(reads_before_reboot) == 1

    offset.write_text("0", encoding="utf-8")
    wall.write_text(str(int(wall.read_text(encoding="utf-8")) + 3600), encoding="utf-8")
    after_reboot = env.repo.forge("land", ITEM)

    assert after_reboot.returncode == 0, after_reboot.stdout + after_reboot.stderr
    assert len(env.gh_calls("api", path="/check-runs?")) > len(reads_before_reboot)


@pytest.mark.platform
def test_5_land_refreshes_checks_at_the_wait_deadline(client, monkeypatch):
    # Audit: the last bounded wait must see a check that turned green after the
    # previous unchanged read. The shared-read test covers cached replies, but
    # no current command case completes a check inside the final backoff window.
    # The real land command and only GitHub's responses are used; no new seam.
    env, _, _ = client
    _fix(env, "working", worked=True)
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "120")
    env.checks(GREEN)
    _queue(env, RUNS, *_runs(_pending(1), _pending(1), GREEN))

    done = env.repo.forge("land", ITEM)

    assert done.returncode == 0, done.stdout + done.stderr
    assert "clean review and green checks" in done.stdout
    assert len(env.gh_calls("api", path="/check-runs?")) >= 3
