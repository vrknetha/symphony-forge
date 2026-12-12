"""The cold-read command supplies the Codex budget when the repo omits it."""

import json
import tomllib

import pytest

from test_codex_worker import _sent, sdk_data  # noqa: F401
from test_fix_the_owner_moved_this_repo_s_workers_from import _codex
from test_story import DOC, GRILL, new_story, setup
from test_tools_session_hold import Session

STORY = "FIX-FORGE-S-DEFAULTS-SPEND-MORE-ON-CLAUDE-CO"


@pytest.mark.platform
def test_1_codex_plan_read_defaults_to_astra_high(repo, monkeypatch, sdk_data):
    setup(repo)
    shop = new_story(repo, "SHOP")
    settings = shop / "forge.toml"
    settings.write_text(settings.read_text("utf-8").replace(GRILL, ""), "utf-8")
    (shop / "plans/SHOP.md").write_text(DOC, "utf-8")
    log = _codex(repo, monkeypatch, sdk_data)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")

    read = repo.forge("read", "SHOP")

    assert read.returncode == 0, read.stdout + read.stderr
    [start] = _sent(log, "thread/start")
    assert start["config"]["model"] == "gpt-6.3-astra"
    assert start["config"]["model_reasoning_effort"] == "high"


@pytest.mark.platform
def test_2_native_codex_plan_read_uses_the_synced_astra_high_role(repo, tmp_path, monkeypatch, sdk_data):
    setup(repo)
    shop = new_story(repo, "SHOP")
    settings = shop / "forge.toml"
    settings.write_text('tools = "codex"\n' + settings.read_text("utf-8"), "utf-8")
    (shop / "plans/SHOP.md").write_text(DOC, "utf-8")
    _codex(repo, monkeypatch, sdk_data)
    monkeypatch.delenv("CLAUDECODE", raising=False)

    synced = repo.forge("sync", cwd=shop)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    session = Session(repo, tmp_path / "coordinator", "codex-session")
    try:
        read = session.forge("read", "SHOP", cwd=shop)
        assert read.returncode == 0, read.stdout + read.stderr
        offer = json.loads(read.stdout)
        assert (offer["role"], offer["tool"]) == ("reader", "codex")
        role = tomllib.loads((shop / ".codex/agents/reader.toml").read_text("utf-8"))
        assert (role.get("model"), role.get("model_reasoning_effort")) == ("gpt-6.3-astra", "high")
    finally:
        session.close()
