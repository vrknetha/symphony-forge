"""Background runner tolerates worktrees removed mid-pass."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

STORY = "fix-runner-vanished-worktree-order"
pytestmark = pytest.mark.platform


def _env(home: Path) -> dict[str, str]:
    return {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }


def _git(cwd: Path, home: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=_env(home), check=True, capture_output=True, text=True,
    ).stdout.strip()


def _run_py(code: str, cwd: Path, home: Path) -> dict:
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd, env=_env(home), check=True, capture_output=True, text=True,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_1_order_ready_and_conflicts_survive_vanished_worktree(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    top = tmp_path / "repo"
    top.mkdir()
    _git(top, home, "init", "-b", "main")
    _git(top, home, "remote", "add", "origin", top.as_posix())
    (top / "README.md").write_text("seed\n", encoding="utf-8")
    _git(top, home, "add", "README.md")
    _git(top, home, "commit", "-q", "-m", "seed")
    _git(top, home, "update-ref", "refs/remotes/origin/main", "HEAD")

    live_tree = top / "wt-live"
    _git(top, home, "worktree", "add", "-q", "-b", "fix/live", str(live_tree), "origin/main")
    (live_tree / "live.py").write_text("LIVE = True\n", encoding="utf-8")
    _git(live_tree, home, "add", "live.py")
    _git(live_tree, home, "commit", "-q", "-m", "live change")

    gone_tree = tmp_path / "wt-gone"
    bare_dir = tmp_path / "wt-no-git"
    bare_dir.mkdir()

    script = f"""
import json
from pathlib import Path
from forge import runner_batch
from forge.workflows import ci_pools
from forge.workqueue import EligibilityPlan

top = Path({top.as_posix()!r})
live_tree = Path({live_tree.as_posix()!r})
gone_tree = Path({gone_tree.as_posix()!r})
bare_dir = Path({bare_dir.as_posix()!r})

local = {{
    "gone": ("fix/gone", gone_tree, {{"status": "ready"}}),
    "no-git": ("fix/no-git", bare_dir, {{"status": "ready"}}),
    "live": ("fix/live", live_tree, {{"status": "ready"}}),
}}
ordered = runner_batch.order_ready(top, ["gone", "no-git", "live"], local, EligibilityPlan(parts=()))

cache = {{}}
wait_vanished = ci_pools.runner_conflicts_with_waiting(
    top, "main", "live", live_tree, {{"status": "ready"}},
    {{"gone": gone_tree, "no-git": bare_dir}}, cache,
)
cand_gone = ci_pools.runner_conflicts_with_waiting(
    top, "main", "gone", gone_tree, {{"status": "ready"}},
    {{"live": live_tree}}, cache,
)
cand_no_git = ci_pools.runner_conflicts_with_waiting(
    top, "main", "no-git", bare_dir, {{"status": "ready"}},
    {{"live": live_tree}}, cache,
)
print(json.dumps({{
    "ordered": ordered,
    "wait_vanished": wait_vanished,
    "cache_keys": sorted(cache.keys()),
    "cand_gone": cand_gone,
    "cand_no_git": cand_no_git,
}}))
"""
    out = _run_py(script, top, home)
    assert out["ordered"][0] == "live", out
    assert set(out["ordered"]) == {"gone", "no-git", "live"}, out
    assert out["wait_vanished"] is False, out
    assert "gone" not in out["cache_keys"] and "no-git" not in out["cache_keys"], out
    assert out["cand_gone"] is True, out
    assert out["cand_no_git"] is True, out
