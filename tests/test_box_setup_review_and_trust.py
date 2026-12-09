"""Setup gives the SSH box the review helper and trusts its clone in Claude Code."""
import json
import os

import pytest

from ssh_host import AUTOREVIEW_PIN, machine
from test_host_setup import _clone, _repo, _setup
from test_codex_worker import sdk_data  # noqa: F401

STORY = "FIX-SETUP-LEAVES-THE-BOX-WITHOUT-THE-PINNED"
pytestmark = [pytest.mark.platform, pytest.mark.skipif(os.name == "nt", reason="SSH uses a POSIX shell")]


@pytest.fixture
def box_host(repo, monkeypatch, sdk_data):
    _repo(repo, monkeypatch, sdk_data)
    host = machine(repo)
    host.install_round_runner()
    host.install_claude()
    return host


@pytest.mark.parametrize("rerun", [False, True], ids=["new-box", "upgraded-box"])
def test_1_setup_installs_the_pinned_review_helper(repo, box_host, rerun):
    skill = box_host.home / ".codex/skills/autoreview"
    helper = skill / "scripts/autoreview"
    stamp = skill / ".upstream-sha"
    if rerun:
        first = _setup(repo, "--host", "devbox")
        assert first.returncode == 0, first.stderr
        helper.parent.mkdir(parents=True, exist_ok=True)
        helper.write_text("old helper", encoding="utf-8")
        stamp.write_text("old pin", encoding="utf-8")

    done = _setup(repo, *(() if rerun else ("--host", "devbox")))
    assert done.returncode == 0, done.stderr
    assert stamp.is_file(), "setup did not install the pinned helper"
    assert stamp.read_text("utf-8").strip() == AUTOREVIEW_PIN
    assert os.access(helper, os.X_OK)
    assert box_host.run('"$HOME/.codex/skills/autoreview/scripts/autoreview" --help').returncode == 0


@pytest.mark.parametrize("rerun", [False, True], ids=["new-box", "upgraded-box"])
def test_2_setup_trusts_only_the_clone_and_keeps_claude_settings(repo, box_host, rerun):
    config = box_host.home / ".claude.json"
    other = str(box_host.home / "other")
    settings = {"theme": "dark", "projects": {other: {"hasTrustDialogAccepted": False}}}
    if rerun:
        first = _setup(repo, "--host", "devbox")
        assert first.returncode == 0, first.stderr
        settings["projects"][str(_clone(box_host))] = {"allowedTools": ["Read"], "hasTrustDialogAccepted": False}
        config.write_text(json.dumps(settings), encoding="utf-8")

    done = _setup(repo, *(() if rerun else ("--host", "devbox")))
    assert done.returncode == 0, done.stderr
    clone = str(_clone(box_host))
    expected = settings if rerun else {"projects": {}}
    expected["projects"].setdefault(clone, {})["hasTrustDialogAccepted"] = True
    assert config.is_file(), "setup did not create Claude Code's trust configuration"
    assert json.loads(config.read_text("utf-8")) == expected
