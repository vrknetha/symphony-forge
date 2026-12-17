"""Audit: a quota holder must return its land place without a resource cycle.

The existing handoff test has ample quota and finishes a normal wait. These
cases saturate both resources during running-to-queued and pre-push cleanup.
Only GitHub, review and the child poll clock are fake; land owns both places.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import _end_left, machine_cores
from test_close import env  # noqa: F401
from test_fix_agent_runs_wait_in_line import _until
from test_land_releases_check_wait_slots import HELD_CHECKS, _advance_remote_main, _docs_fix
from test_queue_land_all import _fix, _number, _settings, client  # noqa: F401 -- pytest fixture

STORY = "check-waits-by-quota"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("handoff", ["queued", "records"])
@pytest.mark.timeout(180)
def test_3_land_returns_its_place_without_holding_quota(client, monkeypatch, handoff):
    env = client
    machine_cores(env.repo, 2)
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "86400")
    base = _fix(env, monkeypatch, "base", 1, {"base.py": "VALUE = 1\n"})
    _fix(env, monkeypatch, "independent", 2, {"independent.py": "VALUE = 1\n"})
    held = HELD_CHECKS
    if handoff == "queued":
        # A real incoming product change bypasses the records-only pre-push
        # wait, so this case reaches the normal running-to-queued handoff.
        incoming = _fix(env, monkeypatch, "next-default", 3, {"from-default.txt": "Another change\n"})
        future = env.repo.git("rev-parse", "HEAD", cwd=incoming)
        env.repo.git("push", "-q", "origin", "fix/next-default")
        held = held.replace('before + "^{tree}"', repr(future + "^{tree}"))
        held = held.replace(
            'status = "completed" if released else "in_progress" if history.exists() else "queued"',
            f'status = "completed" if (here / "merged-{_number("fix/independent")}").exists() '
            'else "queued" if released else "in_progress" if history.exists() else "queued"')
    else:
        prepared = env.repo.forge("close", "base")
        assert prepared.returncode == 0, prepared.stdout + prepared.stderr
        env.commit(base, ".factory/quota-note.json", '{"note": "Record the completed build"}\n')
        # This case starts directly at a records-only push, with no base move.
        (env.repo.bin / "base-behind").write_text("", encoding="utf-8")
    (env.tmp / "wait-independent").write_text((env.repo.bin / "base-green").as_posix(), encoding="utf-8")
    reviewer = Path(os.environ["AUTOREVIEW"])
    reviewer.write_text(reviewer.read_text("utf-8").replace(
        "range(600 if _wait.exists() else 0)", "range(1800 if _wait.exists() else 0)"), encoding="utf-8")
    gh = env.repo.bin / "gh"
    gh.write_text(gh.read_text("utf-8").replace(
        'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:',
        '''if args[:2] == ["api", "rate_limit"]:
    answer(json.dumps({"resources": {
        "core": {"remaining": 3000, "reset": int(time.time()) + 3600},
        "graphql": {"remaining": 5000, "reset": int(time.time()) + 3600}}}))
''' + held + 'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:', 1), encoding="utf-8")
    # Advance the check-poll clocks. OS locks, subprocess timeouts and
    # the land coordinator's handoffs retain real time.
    clock = env.repo.bin / "sitecustomize.py"
    clock.write_text(clock.read_text("utf-8") + f'''
import subprocess, sys, time
import json
from pathlib import Path
from types import SimpleNamespace
subprocess.time = SimpleNamespace(sleep=time.sleep)
real_sleep, real_monotonic = time.sleep, time.monotonic
elapsed = 0
previous = None
history = Path({json.dumps((env.repo.bin / 'held-checks.jsonl').as_posix())})
reviews = Path({json.dumps((env.tmp / 'review-starts.jsonl').as_posix())})
merged = Path({json.dumps((env.repo.bin / ('merged-' + _number('fix/independent'))).as_posix())})
def sleep(seconds):
    global elapsed, previous
    if seconds == 15:
        rows = history.read_text("utf-8").splitlines() if history.exists() else []
        state = json.loads(rows[-1])["state"] if rows else ""
        edge = (state, reviews.exists() and "independent" in reviews.read_text("utf-8"), merged.exists())
        if edge != previous:
            elapsed += 60
            previous = edge
        real_sleep(0.1)
    else:
        real_sleep(seconds)
time.sleep = sleep
time.monotonic = lambda: real_monotonic() + elapsed
''', encoding="utf-8")
    process = subprocess.Popen([sys.executable, str(env.repo.bin / "forge"), "land", "base", "independent"],
                               cwd=env.repo.path, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        try:
            output, error = process.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
            _end_left(env.tmp)
            output, error = process.communicate(timeout=10)
            pytest.fail("Land deadlocked while returning its place:\n" + output + error)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
    assert process.returncode == 0, output + error
    assert output.index("independent merged.") < output.index("base merged."), output
    assert "Merged (2):" in output
    states = [json.loads(line)["state"] for line in (env.repo.bin / "held-checks.jsonl").read_text("utf-8").splitlines()]
    assert "in_progress" in states and states[-1] == "completed", states
    if handoff == "queued":
        assert "queued" in states[states.index("in_progress") + 1:], states


@pytest.mark.parametrize("mode", ["unlabeled", "records_review"])
@pytest.mark.timeout(180)
def test_4_unlabeled_unknown_queued_check_fails_closed_across_pools(client, monkeypatch, mode):
    """Unlabeled unknown queued checks fail closed across all configured CI pools yet still release
    the local land place so an earlier green child can resume; _let_finish also keeps queued review
    jobs in pool capacity alongside running GPU tests."""
    env = client
    machine_cores(env.repo, 2)  # 1 land place
    monkeypatch.setenv("FORGE_CHECKS_POLL", "0.05")
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "120")
    _settings(env, runner="ubuntu-24.04", test_runner="gpu")

    if mode == "records_review":
        base = _fix(env, monkeypatch, "base", 1, {"base.py": "VALUE = 1\n"})
        assert env.repo.forge("close", "base").returncode == 0
        env.commit(base, ".factory/review-note.json", '{"note": "record only"}\n')
        _docs_fix(env, monkeypatch, "docs-free", 2, {"docs/note.md": "Docs only.\n"})
        release_review = env.tmp / "release-review"
        polls = env.tmp / "records-polls.log"
        hook = f'''if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:
    branch = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
    if branch == "fix/base":
        with pathlib.Path({polls.as_posix()!r}).open("a", encoding="utf-8") as log:
            log.write("poll\\n")
        if pathlib.Path({release_review.as_posix()!r}).exists():
            rows = [{{"name": "tests", "status": "completed", "conclusion": "success"}},
                    {{"name": "Review pull request", "status": "completed", "conclusion": "success"}},
                    {{"name": "forge-pr-check", "status": "completed", "conclusion": "success"}}]
        else:
            rows = [{{"name": "tests", "status": "in_progress", "conclusion": None, "labels": ["gpu"]}},
                    {{"name": "Review pull request", "status": "queued", "conclusion": None, "labels": ["ubuntu-24.04"]}}]
        answer("\\n".join(json.dumps(r) for r in rows))
'''
        gh = env.repo.bin / "gh"
        gh.write_text(gh.read_text("utf-8").replace(
            'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:',
            hook + 'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:', 1), encoding="utf-8")
        out_file = env.tmp / "records-review-land.out"
        pools_path = env.repo.path / ".git" / "forge" / "ci-pools.json"
        with out_file.open("w", encoding="utf-8") as sink:
            proc = subprocess.Popen(
                [sys.executable, str(env.repo.bin / "forge"), "land", "base", "docs-free"],
                cwd=env.repo.path, stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
            )
        try:
            _until(lambda: (polls.exists() and len(polls.read_text("utf-8").splitlines()) >= 3)
                   or proc.poll() is not None, "_let_finish to observe queued Review pull request")
            assert proc.poll() is None, out_file.read_text("utf-8")
            snap = next(iter(json.loads(pools_path.read_text("utf-8")).values()))
            assert snap["queued_pools"] == ["ubuntu-24.04"] and snap["running_pools"] == ["gpu"], snap
            assert "Starting docs-free." not in out_file.read_text("utf-8"), out_file.read_text("utf-8")
            release_review.touch()
            assert proc.wait(timeout=60) == 0, out_file.read_text("utf-8")
        finally:
            release_review.touch()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            _end_left(env.tmp)
        assert "Merged (2):" in out_file.read_text("utf-8"), out_file.read_text("utf-8")
        return

    # Mode "unlabeled": first lends while running, second takes the only place and hits an unlabeled
    # queued check -> second still releases the place so first can turn green and merge while second
    # remains fail-closed, withholding docs-free until GitHub reports labels for second.
    _fix(env, monkeypatch, "first", 1, {"first.py": "FIRST = 1\n"})
    _fix(env, monkeypatch, "second", 2, {"second.py": "SECOND = 1\n"})
    _docs_fix(env, monkeypatch, "docs-free", 3, {"docs/note.md": "Docs only.\n"})

    reveal_labels = env.tmp / "reveal-labels"
    second_unlabeled = env.tmp / "second-unlabeled"
    first_green = env.tmp / "first-green"
    first_merged = env.repo.bin / f"merged-{_number('fix/first')}"
    docs_merged = env.repo.bin / f"merged-{_number('fix/docs-free')}"
    hook = f'''if args[:3] == ["api", "--jq", ".jobs[]"] and "/actions/runs/777/jobs" in args[-1]:
    if pathlib.Path({reveal_labels.as_posix()!r}).exists():
        answer(json.dumps({{"id": 888, "name": "custom-deploy", "status": "queued", "labels": ["gpu"]}}))
    answer("not found", 1)
if args[:3] == ["api", "--jq", "[.][]"] and "/actions/jobs/888" in args[-1]:
    answer("not found", 1)
if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:
    branch = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
    if branch == "fix/first":
        if pathlib.Path({first_green.as_posix()!r}).exists():
            rows = [{{"name": "tests", "status": "completed", "conclusion": "success"}},
                    {{"name": "forge-pr-check", "status": "completed", "conclusion": "success"}}]
        else:
            rows = [{{"name": "tests", "status": "in_progress", "conclusion": None, "labels": ["gpu"]}},
                    {{"name": "forge-pr-check", "status": "completed", "conclusion": "success"}}]
        answer("\\n".join(json.dumps(r) for r in rows))
    if branch == "fix/second":
        if pathlib.Path({docs_merged.as_posix()!r}).exists():
            answer("\\n".join(json.dumps(r) for r in [
                {{"name": "tests", "status": "completed", "conclusion": "success"}},
                {{"name": "forge-pr-check", "status": "completed", "conclusion": "success"}}]))
        pathlib.Path({second_unlabeled.as_posix()!r}).touch()
        answer("\\n".join(json.dumps(r) for r in [
            {{"name": "custom-deploy", "status": "queued", "conclusion": None,
              "details_url": "https://github.com/acme/shop/actions/runs/777/job/888"}},
            {{"name": "tests", "status": "in_progress", "conclusion": None, "labels": ["gpu"]}}]))
'''
    gh = env.repo.bin / "gh"
    gh.write_text(gh.read_text("utf-8").replace(
        'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:',
        hook + 'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:', 1), encoding="utf-8")

    out_file = env.tmp / "fail-closed-land.out"
    with out_file.open("w", encoding="utf-8") as sink:
        proc = subprocess.Popen(
            [sys.executable, str(env.repo.bin / "forge"), "land", "first", "second", "docs-free"],
            cwd=env.repo.path, stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
        )
    try:
        _until(lambda: second_unlabeled.exists() or proc.poll() is not None, "second to hit unlabeled queued check")
        assert proc.poll() is None, out_file.read_text("utf-8")
        _until(lambda: "queued checks cannot be matched to one pool" in env.repo.forge("next", "--queue").stdout
               or proc.poll() is not None, "work queue to show fail-closed CI wait")
        assert "Starting docs-free." not in out_file.read_text("utf-8"), out_file.read_text("utf-8")

        # Turn first green while second is STILL queued/unlabeled: second released the land place, so first merges!
        first_green.touch()
        _until(lambda: first_merged.exists() or proc.poll() is not None,
               "first to resume and merge while second stays queued")
        assert proc.poll() is None and first_merged.exists(), out_file.read_text("utf-8")
        assert "Starting docs-free." not in out_file.read_text("utf-8"), out_file.read_text("utf-8")

        # Reporting labels attributes custom-deploy to gpu only, releasing ubuntu-24.04 for docs-free.
        reveal_labels.touch()
        try:
            assert proc.wait(timeout=60) == 0, out_file.read_text("utf-8")
        except subprocess.TimeoutExpired:
            pytest.fail("Fail-closed land timed out:\n" + out_file.read_text("utf-8"))
    finally:
        first_green.touch()
        reveal_labels.touch()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        _end_left(env.tmp)

    output = out_file.read_text("utf-8")
    assert "Merged (3):" in output, output
    assert output.index("first merged.") < output.index("Starting docs-free."), output
    assert output.index("docs-free merged.") < output.index("second merged."), output
