"""Forge finds a coordinating Claude Code session running from a versioned binary under .claude."""
import json

import pytest

from conftest import machine_cores
from test_codex_reader import GRILL
from test_codex_worker import _toml
from test_story import DOC, new_story, setup
from test_tools_session_hold import Session

pytestmark = pytest.mark.platform

STORY = "native-py-session-misses-the-claude-code"


def test_1_versioned_claude_binary_owns_session(repo, gh, monkeypatch, tmp_path):
    # Done when: Forge finds the coordinating Claude Code session when the host process runs from a
    # versioned binary path under .claude (such as ~/.claude/remote/ccd-cli/2.1.334-...).
    setup(repo, keys=("SHOP",))
    machine_cores(repo, 2)
    monkeypatch.delenv("FORGE_RUNNER", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_SESSION_ID", "session-chat")

    version = repo.forge("--version").stdout.split()[-1]
    config = _toml(version, "split", GRILL).replace(
        'workers = "split"', 'workers = "split"\ntools = "claude"')
    shop = new_story(repo, "SHOP")
    (shop / "plans/SHOP.md").write_text(DOC, "utf-8")
    (shop / "forge.toml").write_text(config, "utf-8")

    sessions = []
    try:
        host_dir = tmp_path / ".claude" / "remote" / "ccd-cli"
        host_dir.parent.mkdir(parents=True, exist_ok=True)
        owner = Session(repo, host_dir, "2.1.334-test")
        sessions.append(owner)

        read = owner.forge("read", "SHOP")
        assert read.returncode == 0, read.stdout + read.stderr
        handed = json.loads(read.stdout)
        assert isinstance(handed["round"], int)

        lanes = repo.forge("lanes", "--json")
        assert lanes.returncode == 0, lanes.stdout + lanes.stderr
        entries = json.loads(lanes.stdout)["agents"]["entries"]
        assert len(entries) == 1
        assert entries[0]["session"].startswith(f"claude:{owner.pid}:")

        stopped = owner.forge("stop", "SHOP")
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr

        # A non-versioned executable under .claude must not pass as the Claude host process.
        helper_dir = tmp_path / ".claude" / "hooks"
        helper_dir.parent.mkdir(parents=True, exist_ok=True)
        helper = Session(repo, helper_dir, "python-host")
        sessions.append(helper)

        refused = helper.forge("read", "SHOP")
        assert refused.returncode == 1
        assert "Forge cannot find the coordinating Claude Code session; nothing ran." in refused.stderr
    finally:
        for session in reversed(sessions):
            session.close()
