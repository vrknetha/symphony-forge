"""A temporary login failure must not park a dependent part for the runner's lifetime."""
import pytest

from test_close import env  # noqa: F401 -- fixture for land
from test_land import _agent, land  # noqa: F401 -- runner fixture
from test_runner_moves_approved_work_to_merge import (
    TWO_PART_PLAN,
    _approve,
    _human_merge,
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
def test_2_dependent_part_starts_after_blocker_merges_without_a_wake(
        land, tmp_path, monkeypatch, claude_payload, fake_clock):
    _install_multi_gh(land, tmp_path)
    _agent(land, 'merge = "human"\n')
    monkeypatch.setenv("FORGE_RUNNER_TICK", "30")
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "999999999")
    folder = _setup_two_part_story(land)
    land.gh.respond("api", "user", stdout="alice\n")
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    _start_runner_fix(land, "other", "other.md")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0

    def log():
        return _runner_log(land)

    _wait_for(lambda: all(f"{item} is ready; a human merges" in log()
                          for item in ("SHOP-1/ONE", "other")), timeout=90, detail=log)
    assert not (tmp_path / "repo-SHOP-1-TWO").exists()
    # When the blocker merges, the runner cannot yet verify who approved the plan.
    land.gh.respond("api", "user", exit=1)
    before = len(land.gh_calls("api", "user"))
    _human_merge(land, tmp_path, "task/SHOP-1-ONE")
    _wait_for(lambda: not (tmp_path / "repo-SHOP-1-ONE").exists(), timeout=60, detail=log)
    _wait_for(lambda: len(land.gh_calls("api", "user")) > before, timeout=30, detail=log)
    assert not (tmp_path / "repo-SHOP-1-TWO").exists()

    land.gh.respond("api", "user", stdout="alice\n")
    _human_merge(land, tmp_path, "fix/other")
    _wait_for(lambda: "SHOP-1/TWO is ready; a human merges" in log() or _runner_exited(tmp_path),
              timeout=90, detail=log)
    assert "SHOP-1/TWO is ready; a human merges" in log(), log()
    _human_merge(land, tmp_path, "task/SHOP-1-TWO")
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60, detail=log)
