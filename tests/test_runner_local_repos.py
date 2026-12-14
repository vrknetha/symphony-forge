"""Only local hosts start runners, and only live repos remain registered."""
from pathlib import Path

import pytest

from test_close import env  # noqa: F401 -- fixture for land
from test_land import land  # noqa: F401 -- runner fixture
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh,
    _runner_exited,
    _wait_for,
    runner_cleanup,  # noqa: F401 -- owns detached children
)

STORY = "the-runner-holds-independent-builds-behi"


@pytest.mark.platform
def test_3_only_the_host_starts_a_runner(land, tmp_path, monkeypatch):
    _install_multi_gh(land, tmp_path)
    monkeypatch.delenv("FORGE_NO_RUNNER")
    launches = tmp_path / "runner-spawns.jsonl"
    monkeypatch.setenv("FORGE_BOX_GUEST", "1")
    assert land.repo.forge("lanes").returncode == 0
    assert not launches.exists()

    monkeypatch.delenv("FORGE_BOX_GUEST")
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: _runner_exited(tmp_path))
    assert launches.exists()


@pytest.mark.platform
def test_4_lanes_removes_missing_paths_and_keeps_other_repos(land, tmp_path):
    registry = tmp_path / "config" / "forge" / "repos"
    registry.parent.mkdir(parents=True, exist_ok=True)
    other = tmp_path / "another repo"
    other.mkdir()
    (other / "forge.toml").write_bytes((land.repo.path / "forge.toml").read_bytes())
    paths = [other, tmp_path / "missing", land.repo.path]
    registry.write_text("".join(path.as_posix() + "\n" for path in paths), encoding="utf-8")

    result = land.repo.forge("lanes")
    assert result.returncode == 0, result.stderr
    assert [Path(line) for line in registry.read_text("utf-8").splitlines()] == [other, land.repo.path]
