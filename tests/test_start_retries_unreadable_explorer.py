"""An unreadable Antigravity explorer reply can be recovered through forge start."""
import json
import sys

import pytest

from conftest import _install
from test_codex_worker import _sent
from test_start_uses_builder_explorer import IDEA, REPLY, _settings, config, provider_log, start

STORY = "FIX-WHEN-ANTIGRAVITY-RETURNS-TWO-UNREADABLE"


@pytest.mark.platform
@pytest.mark.parametrize("family", ["antigravity"])
def test_1_start_tries_one_other_explorer_and_acts_only_on_a_valid_reply(
        repo, monkeypatch, config, provider_log, start, isolated_codex_home):
    _settings(repo, config)
    repo.enable_codex_sdk()
    (isolated_codex_home / "config.toml").write_text(
        f'[projects.{json.dumps(str(repo.path))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    _install(repo.bin, "codex", f"#!{sys.executable}\nprint('Logged in')\n")
    _install(repo.bin, "claude", f"#!{sys.executable}\nprint('{{\"loggedIn\": true}}')\n")
    monkeypatch.setenv("STUB_AGY_REVIEW", "Unreadable Antigravity reply")
    codex_log = repo.bin / "codex-app-server.jsonl"
    branches = repo.git("branch", "--list")
    ideas = repo.path / "plans/ideas.md"

    for reply in ("Unreadable alternate reply", REPLY):
        monkeypatch.setenv("STUB_CODEX_TEXT", reply)
        result = start()
        if reply == REPLY:
            assert result.returncode == 0, result.stdout + result.stderr
            assert "Ask the human: What should change?" in result.stdout
            assert f"Waiting for an answer: {IDEA}" in ideas.read_text(encoding="utf-8")
        else:
            assert result.returncode == 1, result.stdout + result.stderr
            assert "Forge cannot read the other explorer's reply. Nothing started." in result.stderr
            assert not ideas.exists()
        assert repo.git("branch", "--list") == branches
        assert len(_sent(provider_log, "session/prompt")) == 2
        threads = _sent(codex_log, "thread/start")
        assert len(threads) == 1
        assert threads[0]["sandbox"] == "read-only"
        assert len(_sent(codex_log, "turn/start")) == 1
        assert not (repo.bin / "claude-calls.jsonl").exists()
        provider_log.unlink()
        codex_log.unlink()
