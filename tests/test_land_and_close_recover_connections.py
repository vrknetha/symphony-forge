"""Land and close recover when remote connections return."""

import json
import shutil
import sys

import pytest

from conftest import _install
from test_close import env  # noqa: F401
from test_land import _fix, _land, land  # noqa: F401

STORY = "FIX-A-BRIEF-OUTAGE-CAN-STOP-LAND-OR-CLOSE-MA"

GIT = '''#!{python}
import json, pathlib, subprocess, sys, time
if sys.argv[1:] == ["fetch", "-q", "origin", "main"]:
    log = pathlib.Path({log!r})
    times = json.loads(log.read_text("utf-8")) if log.exists() else []
    log.write_text(json.dumps([*times, time.monotonic()]), "utf-8")
    if len(times) < 2:
        sys.exit("fatal: Could not resolve host: github.com")
sys.exit(subprocess.call([{real!r}, *sys.argv[1:]]))
'''


@pytest.mark.parametrize("command", ["land", "close"])
def test_1_land_and_close_retry_a_failed_default_branch_fetch(land, fake_clock, command):
    # Queued land can relaunch a child. A named command has no such parent.
    _fix(land, "working", worked=True)
    log = land.tmp / "fetch-times.json"
    _install(land.repo.bin, "git", GIT.format(
        python=sys.executable, log=log.as_posix(), real=shutil.which("git")))
    done = _land(land) if command == "land" else land.close("tidy-readme")
    assert done.returncode == 0, done.stdout + done.stderr
    first, second, third, *_ = json.loads(log.read_text("utf-8"))
    assert 1 <= second - first < third - second


@pytest.mark.parametrize("failures", [2, 4])
def test_2_close_retries_only_within_the_connection_window(env, fake_clock, failures):
    # The dial failure must reach the publication check before the next write.
    item, _ = env.start_fix()
    lookup = ("pr", "list", "--head", f"fix/{item}", "--base", "main")
    env.gh.respond(*lookup, stdout="[]")
    gh = env.repo.bin / "gh"
    source = gh.read_text("utf-8").replace('responses = here / "gh-responses.json"', f'''
if args[:2] == ["pr", "create"]:
    import time
    log = here / "create-times.json"
    times = json.loads(log.read_text("utf-8")) if log.exists() else []
    log.write_text(json.dumps([*times, time.monotonic()]), "utf-8")
    if len(times) < {failures}:
        sys.exit('pull request create failed: Post "https://api.github.com/graphql": '
                 'dial tcp: lookup api.github.com: no such host')
responses = here / "gh-responses.json"
''')
    gh.write_text(source, "utf-8")

    done = env.close(item)
    times = json.loads((env.repo.bin / "create-times.json").read_text("utf-8"))
    calls = [call[:2] for call in env.gh_calls()
             if call[:2] == ["pr", "create"] or call[:len(lookup)] == list(lookup)]
    if failures == 2:
        assert done.returncode == 0, done.stdout + done.stderr
        assert "Opened the pull request" in done.stdout
        assert len(times) == 3
        assert calls == [["pr", "create"], ["pr", "list"]] * 2 + [["pr", "create"]]
        assert 1 <= times[1] - times[0] < times[2] - times[1]
    else:
        assert done.returncode == 1, done.stdout + done.stderr
        assert "Evidence is pending: confirmation of the pull request update is missing." in done.stderr
        assert f"Next: forge close {item}" in done.stderr
        assert len(times) == 4
        assert calls == [["pr", "create"], ["pr", "list"]] * 4
