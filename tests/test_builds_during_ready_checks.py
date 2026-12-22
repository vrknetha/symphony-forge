"""Free builders can work while a ready pull request waits for CI."""
from pathlib import Path

import json

import pytest

from test_close import CLEAN, GREEN, env, run  # noqa: F401 -- fixture for land
from test_land import RUNS, _agent, _runs, land  # noqa: F401 -- runner fixture
from test_runner_moves_approved_work_to_merge import (
    OVERLAP_ONE,
    _approve,
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _setup_two_part_story,
    _start_runner_fix,
    _wait_for,
    runner_cleanup,  # noqa: F401 -- owns detached children
)

STORY = "the-runner-holds-independent-builds-behi"


@pytest.mark.platform
def test_1_independent_task_and_fix_build_during_ready_ci_wait_with_merge_priority(
        land, tmp_path, monkeypatch, claude_payload):
    _install_multi_gh(land, tmp_path)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "180")
    monkeypatch.setenv("FORGE_CHECKS_POLL", "0.5")
    _agent(land)
    repo = land.repo
    folder = _setup_two_part_story(land, plan=OVERLAP_ONE)
    _approve(land, folder, OVERLAP_ONE, claude_payload, monkeypatch)
    started = repo.forge("fix", "start", "Independent fix", "--slug", "independent", "--done", "Add a file")
    assert started.returncode == 0, started.stderr
    independent_tree = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    record_rel = ".factory/fixes/independent.json"
    record = independent_tree / record_rel
    record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": ["independent.txt"]}), "utf-8")
    repo.git("add", record_rel, cwd=independent_tree)
    repo.git("commit", "-qm", "Declare scope for independent", cwd=independent_tree)
    _start_runner_fix(land, "ready-pr", "ready.md")
    land.reviews(*([CLEAN] * 6))
    closed = land.close("ready-pr")
    assert closed.returncode == 0 and "Ready: ready-pr " in closed.stdout, closed.stdout + closed.stderr

    head = repo.git("rev-parse", "origin/fix/ready-pr")
    route = f"/commits/{head}/check-runs"
    previous = land.gh_calls(*RUNS, path=route)
    assert previous
    land.gh.respond(*previous[-1], stdout=_runs([run("tests", None, "in_progress"), *GREEN[1:]])[0])
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert repo.forge("lanes").returncode == 0

    def built():
        return all((tmp_path / folder / "work-1.txt").exists()
                   for folder in ("repo-SHOP-1-ONE", "repo-fix-independent"))

    _wait_for(lambda: len(land.gh_calls(*RUNS, path=route)) > len(previous) and built(),
              timeout=45, detail=lambda: _runner_log(land))
    assert not (repo.bin / "merge-order.jsonl").exists()
    land.gh.respond(*previous[-1], stdout=_runs(GREEN)[0])
    _wait_for(lambda: _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
    order = [json.loads(line) for line in (repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines()]
    assert order[0] == "fix/ready-pr", order
    assert set(order[1:]) == {"fix/independent", "task/SHOP-1-ONE"}, _runner_log(land)
