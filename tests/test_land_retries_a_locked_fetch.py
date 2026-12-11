"""Land recovers from a shared remote-reference lock or tells the owner how to resume."""

import json
import shutil
import sys

import pytest

from conftest import _install
from test_close import env  # noqa: F401
from test_land import ITEM, _fix, _land, land  # noqa: F401

STORY = "FIX-WHEN-TWO-LAND-RUNS-FETCH-AT-THE-SAME-TIM"

GIT = '''#!{python}
import json, pathlib, subprocess, sys, time
if sys.argv[1:] == ["fetch", "-q", "origin", "main"]:
    log = pathlib.Path({log!r})
    times = json.loads(log.read_text("utf-8")) if log.exists() else []
    log.write_text(json.dumps([*times, time.monotonic()]), "utf-8")
    if len(times) < {failures}:
        sys.exit("error: cannot lock ref 'refs/remotes/origin/main': is at b2 but expected a1")
sys.exit(subprocess.call([{real!r}, *sys.argv[1:]]))
'''


@pytest.mark.parametrize("failures", [1, 2], ids=["lock-clears", "lock-persists"])
def test_1_land_waits_and_retries_or_prints_the_same_command(land, fake_clock, failures):
    _fix(land, "working", worked=True)
    log = land.tmp / "fetch-times.json"
    _install(land.repo.bin, "git", GIT.format(python=sys.executable, log=log.as_posix(),
                                             real=shutil.which("git"), failures=failures))

    done = _land(land)
    output = done.stdout + done.stderr
    if failures == 1:
        assert done.returncode == 0, output
        assert f"{ITEM} is ready; a human merges its pull request:" in done.stdout
    else:
        assert done.returncode == 1, output
        assert "cannot lock ref 'refs/remotes/origin/main'" in done.stderr
        assert f"Next: forge land {ITEM}" in done.stderr.splitlines()
    first, second, *later = json.loads(log.read_text("utf-8"))
    assert second - first >= 1
    if failures == 2:
        assert not later
