"""Check the separate-process fallback while Antigravity chat helpers are unverified."""
import json
import os

import pytest

from conftest import ROOT, _install, sdk_data  # noqa: F401
from test_antigravity_build import install_agy
from test_story import DOC, new_story, setup, worktree
from test_tools_session_hold import Session
from test_worker import calls

STORY = "FORGE-AGYCHAT-1"


@pytest.mark.platform
def test_3_antigravity_chat_runs_antigravity_work_as_helpers(
        repo, gh, tmp_path, monkeypatch, sdk_data):
    setup(repo, keys=("SHOP", "WISH"))
    log = install_agy(repo, monkeypatch)
    monkeypatch.setenv("AUTOREVIEW", str(
        ROOT / "tests/fixtures/autoreview-cde3fcb2/scripts/autoreview"))
    repo.write("forge.local.toml", 'workers = "antigravity"\n')
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("STUB_AGY_COMMIT", "1")
    monkeypatch.setenv("STUB_AGY_REVIEW", "No findings.")
    shop = new_story(repo, "SHOP")
    (shop / "plans/SHOP.md").write_text(DOC, encoding="utf-8")
    started = repo.forge("fix", "start", "Tidy the words", "--done", "The words read well")
    assert started.returncode == 0, started.stdout + started.stderr
    folder = worktree(repo, "fix/tidy-the-words")
    host = Session(repo, tmp_path / "host", "agy-session")
    try:
        monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "owner-chat")
        worked = host.forge("work", "tidy-the-words")
        assert worked.returncode == 0, worked.stdout + worked.stderr
        assert "Antigravity runs " in worked.stdout
        assert "forge handback" not in worked.stdout
        assert (folder / "antigravity.txt").is_file()
        assert not (folder / ".agents/agents").exists()

        # The fallback still reads the plan when neither of the other tools is installed.
        empty_data = tmp_path / "without-sdks"
        empty_data.mkdir()
        monkeypatch.setenv("XDG_DATA_HOME", str(empty_data))
        monkeypatch.delenv("STUB_AGY_COMMIT")
        read = host.forge("read", "SHOP")
        assert read.returncode == 0, read.stdout + read.stderr
        assert "found nothing" in read.stdout
        assert [entry["argv"][0] for entry in calls(log) if "argv" in entry] == ["acp", "acp"]

        # Installing Codex restores the separate cross-tool read.
        wish = new_story(repo, "WISH")
        (wish / "plans/WISH.md").write_text(DOC, encoding="utf-8")
        _install(repo.bin, "codex-app-server",
                 (ROOT / "tests/stubs/codex-app-server").read_text(encoding="utf-8"))
        program = repo.bin / ("codex-app-server.cmd" if os.name == "nt" else "codex-app-server")
        codex_home = tmp_path / "codex-home"
        codex_home.mkdir()
        (codex_home / "config.toml").write_text(
            f'[projects.{json.dumps(str(repo.path))}]\ntrust_level = "trusted"\n',
            encoding="utf-8")
        monkeypatch.setenv("CODEX_BIN", str(program))
        monkeypatch.setenv("CODEX_HOME", str(codex_home))
        monkeypatch.setenv("XDG_DATA_HOME", str(sdk_data))
        monkeypatch.setenv("STUB_CODEX_TEXT", "No findings.")
        read = host.forge("read", "WISH")
        assert read.returncode == 0, read.stdout + read.stderr
        assert "found nothing" in read.stdout
        assert '"turn/start"' in (repo.bin / "codex-app-server.jsonl").read_text("utf-8")
        assert [entry["argv"][0] for entry in calls(log) if "argv" in entry] == ["acp", "acp"]
    finally:
        host.close()
