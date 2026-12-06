"""Claude defaults change for new settings and omitted entries, never explicit old pins.

Real Forge commands own the assertions; Claude, uv and GitHub are faked at their edges.
"""
import json
import re
import tomllib
from pathlib import Path

from test_fix_reviews_always_run_on_codex_so_a_team_wi import _claude_only
from test_setup import _fresh_client
from test_story import DOC, GRILL, new_story, setup
from test_tools_session_hold import Session
from test_worker import calls, install_claude
from test_close import env  # noqa: F401

STORY = "FIX-CLAUDE-SONNET-DEFAULT"
SONNET = {"model": "claude-sonnet-5-5", "effort": "xhigh"}


def test_1_init_claude_only_repo_uses_low_implementation_and_sonnet_reads(repo, gh, tmp_path):
    client, result = _fresh_client(repo, gh, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    settings = client / "forge.toml"
    # Init writes both hosts. Choose Claude for this new client through its existing setting.
    settings.write_text(settings.read_text("utf-8").replace('workers = "split"',
                                                          'workers = "claude"'), "utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    config = tomllib.loads(settings.read_text("utf-8"))
    assert config["workers"] == "claude"
    models = config["models"]
    for kind in ("build", "fix", "lite"):
        assert models[kind]["claude"] == {**SONNET, "effort": "low",
                                           "subagents": "claude-haiku-5-5", "subagent_effort": "high"}
    assert models["design"]["claude"] == SONNET
    assert models["grill"]["claude"] == {**SONNET, "effort": "high"}
    assert models["review"]["claude"] == {
        "model": "claude-opus-5-5", "effort": "high"}
    frontend = (client / ".claude/agents/frontend.md").read_text("utf-8")
    assert 'model: "claude-sonnet-5-5"' in frontend and 'effort: "xhigh"' in frontend
    guide = (client / ".codex/skills/forge/settings-reference.md").read_text("utf-8")
    assert "claude-sonnet-5-5" in guide and "xhigh" in guide
    assert "claude-sonnet-5-5" in guide and "high" in guide


def test_2_new_repo_keeps_model_pins_on_sync_and_gets_opt_in_notes(repo, gh, tmp_path):
    client, result = _fresh_client(repo, gh, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    settings = client / "forge.toml"
    text = settings.read_text("utf-8")
    for kind, model in (("grill", "opus"), ("design", "claude-opus-5-5")):
        text, changed = re.subn(rf'(?ms)^\[models\.{kind}\.claude\]\n.*?(?=^\[|\Z)',
                                f'[models.{kind}.claude]\nmodel = "{model}"\neffort = "high"\n\n', text)
        assert changed == 1, kind
    settings.write_text(text, "utf-8")
    repo.git("checkout", "-qb", "fix/keep-model-pins", cwd=client)
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    models = tomllib.loads(settings.read_text("utf-8"))["models"]
    assert models["grill"]["claude"] == {"model": "opus", "effort": "high"}
    assert models["design"]["claude"] == {"model": "claude-opus-5-5", "effort": "high"}
    for host in (".claude", ".codex"):
        notes = (client / host / "skills/forge/settings-reference.md").read_text("utf-8")
        assert "claude-sonnet-5-5" in notes and "xhigh" in notes
        assert 'model = "claude-sonnet-5-5", effort = "low"' in notes
        assert 'model = "claude-sonnet-5-5", effort = "high"' in notes
        assert "Existing model entries stay unchanged" in notes


def test_3_plan_read_with_no_claude_entry_uses_builtin_sonnet_high(repo, tmp_path, monkeypatch):
    setup(repo)
    shop = new_story(repo, "SHOP")
    toml = shop / "forge.toml"
    # A native first read uses Claude in a Claude-only repo. Both tools require Codex here.
    toml.write_text(toml.read_text("utf-8").replace(GRILL, 'tools = "claude"\n'), "utf-8")
    (shop / "plans/SHOP.md").write_text(DOC, "utf-8")
    log = install_claude(repo)
    # Launch before Claude-only PATH filtering can remove Node's shared command folder.
    owner = Session(repo, tmp_path / "default-reader-session", "claude-session")
    try:
        _claude_only(tmp_path, monkeypatch, repo.bin)
        monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
        monkeypatch.setenv("CLAUDECODE", "1")
        result = owner.forge("read", "SHOP")
        assert result.returncode == 0, result.stdout + result.stderr
        offered = json.loads(result.stdout)
        assert (offered["role"], offered["tool"], offered["model"], offered["effort"]) == (
            "reader", "claude", "claude-sonnet-5-5", "high")
        assert Path(offered["checkout"]).resolve() == shop.resolve()
        assert calls(log) == []
        finished = owner.forge("handback", "SHOP", "--round", str(offered["round"]),
                               "--subagent", "default-reader", "--text", "No findings.")
        assert finished.returncode == 0, finished.stdout + finished.stderr
        assert "reader: claude (claude-sonnet-5-5), a subagent of this Claude Code session" in (
            (shop / "plans/SHOP.read.md").read_text("utf-8"))
    finally:
        owner.close()


def test_4_lite_and_fix_with_no_claude_entries_use_builtin_sonnet_low(repo):
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nworkers = "claude"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "--allow-empty", "-qm", "Configure Claude workers")
    repo.git("push", "-q", "origin", "main")
    log = install_claude(repo)
    started = repo.forge("fix", "start", "Correct greeting", "--done", "Greeting is correct")
    assert started.returncode == 0, started.stdout + started.stderr
    for _ in range(2):
        result = repo.forge("work", "correct-greeting")
        assert result.returncode == 0, result.stdout + result.stderr
        assert (calls(log)[-1]["options"]["model"], calls(log)[-1]["options"]["effort"]) == ("claude-sonnet-5-5", "low")
