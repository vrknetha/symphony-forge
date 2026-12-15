"""A saturated land queue lends a running-check wait's place to independent work.

The real commands own admission, close, checks and merges in src/forge/land.py.
GitHub advances main at the first merge, then holds the refreshed close's checks
until an independent change reaches review. This also covers the behind-base
retry in src/forge/merge.py, which must preserve the queue's check-slot handoff.
"""

import json
import os
from pathlib import Path

import pytest

from conftest import machine_cores
from test_close import env  # noqa: F401
from test_queue_land_all import _edit, _fix, _number, client  # noqa: F401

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
    land_sleeps = env.tmp / "land-queue-sleeps.log"
    shim = env.repo.bin / "forge"
    shim.write_text(shim.read_text("utf-8").replace("from forge.cli import main",
        "import inspect, pathlib, time\n"
        "_real_sleep = time.sleep\n"
        "def _check_land_sleep(secs):\n"
        "    frame = inspect.currentframe().f_back\n"
        "    if frame and frame.f_code.co_name == '_queue' and frame.f_code.co_filename.endswith('land.py'):\n"
        f"        with pathlib.Path({land_sleeps.as_posix()!r}).open('a', encoding='utf-8') as out:\n"
        "            out.write(f'{secs}\\n')\n"
        "    return _real_sleep(secs)\n"
        "time.sleep = _check_land_sleep\n"
        "from forge.cli import main"), encoding="utf-8")

    done = env.repo.forge("land", "--all", timeout=240)

    assert done.returncode == 0, done.stdout + done.stderr
    assert not land_sleeps.exists(), f"land._queue polled with time.sleep: {land_sleeps.read_text('utf-8')}"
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
    assert "Merged (4):" in done.stdout, done.stdout
