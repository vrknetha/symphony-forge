"""Temporary Git repositories must never rewrite a hook's real repository.

Audit: real pytest and the pinned-release hook check run with an inherited Git
environment. Before the fix, temporary Git commands modify the caller's repo.
No Git call is faked.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT, _install
from test_close import env  # noqa: F401

STORY = "no-bare-flip"


def test_1_every_test_clears_inherited_git_environment_before_bare_remote_setup(tmp_path):
    sentinel = tmp_path / "sentinel"
    subprocess.run(["git", "init", "-q", str(sentinel)], check=True)
    suite = tmp_path / "suite"
    suite.mkdir()
    shutil.copy2(ROOT / "tests/conftest.py", suite / "conftest.py")
    (suite / "test_remote.py").write_text(
        "import os, subprocess\n"
        "def test_bare_remote_without_repo_fixture(tmp_path):\n"
        "    subprocess.run(['git', 'init', '-q', '--bare', str(tmp_path / 'remote.git')], "
        "check=True)\n"
        "    assert not any(name.startswith('GIT_') for name in os.environ)\n"
        "    # A Forge run, a helper path and a Claude Code session around the suite leak nothing.\n"
        "    for name in ('FORGE_LAND_ROUNDS', 'FORGE_WORKER', 'AUTOREVIEW', 'CLAUDECODE'):\n"
        "        assert name not in os.environ, name\n"
        "    assert os.environ['CODEX_THREAD_ID'] == 'thr-test-coordinator'\n"
        "    assert os.environ['FORGE_LIVE_CODEX'] == '0'  # the real-Codex opt-in passes through\n",
        encoding="utf-8")
    environment = {**os.environ, "GIT_DIR": str(sentinel / ".git"),
                   "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "test.inherited",
                   "GIT_CONFIG_VALUE_0": "yes", "PYTEST_ADDOPTS": "",
                   "FORGE_LAND_ROUNDS": "1", "FORGE_WORKER": "1", "AUTOREVIEW": "/elsewhere",
                   "CLAUDECODE": "1", "CODEX_THREAD_ID": "outer-session", "FORGE_LIVE_CODEX": "0"}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", str(suite)],
                          cwd=tmp_path, env=environment, capture_output=True, text=True,
                          encoding="utf-8", timeout=120)
    bare = subprocess.run(["git", "-C", str(sentinel), "config", "--local", "core.bare"],
                          check=True, capture_output=True, text=True).stdout.strip()
    assert bare == "false", done.stdout + done.stderr
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.platform
def test_3_a_merge_commit_handed_to_the_pinned_release_keeps_the_repository(env):
    repo = env.repo
    # uv fetches a git+ source with its own plain `git init` and `git reset --hard`, run with
    # the environment it was given; this stub does the same in a temporary folder.
    _install(repo.bin, "uv", f"""#!{sys.executable}
import subprocess, tempfile
cache = tempfile.mkdtemp()
subprocess.run(["git", "init", "-q"], cwd=cache, check=True)
subprocess.run(["git", "read-tree", "--empty"], cwd=cache, check=True)
""")
    _, where = env.start_fix()
    pinned = re.sub(r'version = "[^"]+"', 'version = "v1.2.2"',
                    (repo.path / "forge.toml").read_text(encoding="utf-8"))
    env.commit(repo.path, "forge.toml", pinned, "Pin an earlier release")
    hook = Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir")) / "hooks/pre-commit"
    hook.write_text('#!/bin/sh\nexec forge hook pre-commit "$@"\n', encoding="utf-8")
    hook.chmod(0o755)
    repo.git("merge", "-q", "--no-ff", "--no-commit", "main", cwd=where)
    # Git runs the hook with GIT_DIR and GIT_INDEX_FILE naming this linked worktree.
    repo.git("commit", "-q", "--no-edit", cwd=where)
    assert repo.git("config", "core.bare") == "false"
    assert repo.git("status", "--porcelain", cwd=where) == ""
    assert len(repo.git("rev-list", "--parents", "-1", "HEAD", cwd=where).split()) == 3
