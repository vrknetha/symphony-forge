STORY = "fix/when-several-items-land-together-one-mer"

import os
import subprocess
import sys
import time

import pytest

from test_story import worktree
from test_train_land_all import _all, _ready, client, env, train  # noqa: F401


@pytest.mark.platform
@pytest.mark.timeout(360)
def test_1_a_merge_train_keeps_the_worktree_until_close_finishes(train, monkeypatch):
    env = train
    _ready(env, monkeypatch, ("aa", "bb"))
    tree = worktree(env.repo, "fix/aa")
    gh = env.repo.bin / "gh"
    marker = 'if args[:2] == ["api", "rate_limit"]:'
    gh.write_text(gh.read_text("utf-8").replace(marker, '''
import os
if os.environ.get("PAUSE_AA_CLOSE") and args[:4] == ["pr", "list", "--head", "fix/aa"]:
    paused = here / "close-paused"
    if not paused.exists():
        os.chdir(here)
        paused.touch()
        deadline = time.monotonic() + 240
        while not (here / "release-close").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not (here / "release-close").exists():
            answer("Timed out waiting for the test to release close", 1)
''' + marker, 1), "utf-8")
    close = subprocess.Popen(
        [sys.executable, str(env.repo.bin / "forge"), "close", "aa"], cwd=env.repo.path,
        env={**os.environ, "PAUSE_AA_CLOSE": "1"}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        deadline = time.monotonic() + 30
        while close.poll() is None and not (env.repo.bin / "close-paused").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert (env.repo.bin / "close-paused").exists()
        done = _all(env)
        assert done.returncode == 0, done.stdout + done.stderr
        assert "Train: the combined check passed. Forge merges 2 changes in order." in done.stdout
        assert "aa merged." in done.stdout
        assert tree.is_dir(), done.stdout + done.stderr
        assert "Forge kept its worktree while another command uses it." in done.stdout
        while_closing = _all(env)
        assert while_closing.returncode == 0 and tree.is_dir(), while_closing.stdout + while_closing.stderr
    finally:
        (env.repo.bin / "release-close").touch()
        try:
            output, _ = close.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            close.kill()
            close.communicate()
            raise
    assert close.returncode == 0 and "The pull request for aa is merged." in output, output
    after = _all(env)
    assert after.returncode == 0 and not tree.exists(), after.stdout + after.stderr
