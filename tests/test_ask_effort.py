"""Check one-question thinking levels through the Forge command."""
import subprocess

import pytest

from conftest import ROOT
from test_ask_command import _ask_record, _install_agy_with_autoreview
from test_codex_worker import _codex_repo, _sent
from test_worker import calls as claude_calls, install_claude

STORY = "FORGE-ASKEFFORT-1"
pytestmark = pytest.mark.platform


def _ask(repo, *flags):
    result = repo.forge("ask", "Explain this module", *flags)
    assert result.returncode == 0, result.stdout + result.stderr


def _thought_levels(log):
    return [params["value"] for params in _sent(log, "session/set_config_option")
            if params["configId"] == "thought_level"]


def test_1_effort_overrides_the_setting_for_one_question(repo, monkeypatch, sdk_data):
    _, stub = _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    install_claude(repo, worker=True)
    claude_log = repo.bin / "claude-calls.jsonl"
    agy_log = _install_agy_with_autoreview(repo, monkeypatch)
    settings = (repo.path / "forge.toml", repo.path / "forge.local.toml")
    base = settings[0].read_text("utf-8")
    repo.write("forge.local.toml", 'tools = "both"\n')
    repo.write("forge.toml", base + '\n[models.ask]\nmodel = "gpt-6.2-sol"\neffort = "medium"\n')
    before = [path.read_bytes() for path in settings]
    _ask(repo, "--effort", "xhigh")
    codex_first = _ask_record(repo)["conversation"]
    _ask(repo)
    starts, resumes = _sent(stub, "thread/start"), _sent(stub, "thread/resume")
    assert len(starts) == len(resumes) == 1
    assert starts[0]["config"]["model_reasoning_effort"] == "xhigh"
    assert resumes[0]["threadId"] == codex_first
    turns = _sent(stub, "turn/start")
    assert turns[-1]["effort"] == "medium"
    assert [path.read_bytes() for path in settings] == before

    repo.write("forge.toml", base + '\n[models.ask.claude]\nmodel = "claude-sonnet-5-5"\neffort = "high"\n'
               '\n[models.ask.antigravity]\nmodel = "gemini-4-neon"\neffort = "medium"\n')
    before = [path.read_bytes() for path in settings]
    _ask(repo, "--model", "claude-haiku-5-5", "--effort", "max")
    claude_first = _ask_record(repo)["conversation"]
    _ask(repo)
    assert [(call["options"]["model"], call["options"]["effort"]) for call in claude_calls(claude_log)] == [
        ("claude-haiku-5-5", "max"), ("claude-sonnet-5-5", "high"),
    ]
    assert claude_calls(claude_log)[1]["options"]["resume"] == claude_first

    _ask(repo, "--model", "gemini-4-neon", "--effort", "xhigh")
    gemini_first = _ask_record(repo)["conversation"]
    assert _thought_levels(agy_log) == ["xhigh"]
    _ask(repo, "--model", "gemini-4-neon")
    assert _thought_levels(agy_log) == ["xhigh", "medium"]
    assert _sent(agy_log, "session/resume")[-1]["sessionId"] == gemini_first
    assert [path.read_bytes() for path in settings] == before

    repo.write("forge.toml", base)
    _ask(repo, "--effort", "high")
    options = claude_calls(claude_log)[-1]["options"]
    assert options["effort"] == "high" and options.get("model") is None

    monkeypatch.setenv("STUB_CODEX_STATUS", "failed")
    failed = repo.forge("ask", "Q", "--model", "gpt-6.2-sol", "--effort", "high", "--new")
    assert failed.returncode == 1
    assert "Next: run forge ask again with the same question and --model gpt-6.2-sol and --effort high and --new" in failed.stderr


def test_2_a_level_the_family_does_not_offer_is_refused(repo, monkeypatch, sdk_data):
    _, stub = _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    agy_log = _install_agy_with_autoreview(repo, monkeypatch)
    result = repo.forge("ask", "Q", "--model", "gemini-4-neon", "--effort", "max", "--new")
    assert result.returncode == 1
    assert "low, medium, high, xhigh" in result.stderr
    assert "Next: run forge ask again with the same question and --model gemini-4-neon and --new." in result.stderr
    assert "Use an available --effort level" in result.stderr
    assert not _sent(agy_log, "session/prompt")
    _ask(repo, "--model", "gemini-4-neon", "--effort", "xhigh")
    assert len(_sent(agy_log, "session/prompt")) == 1

    result = repo.forge("ask", "Q", "--model", "gpt-6.2-sol", "--effort", "ultra")
    assert result.returncode == 1
    assert all(f"'{level}'" in result.stderr for level in ("low", "medium", "high", "xhigh", "max"))
    assert "forge ask --help" in result.stderr
    assert not stub.exists()


def test_3_gemini_asks_default_to_high(repo, monkeypatch):
    log = _install_agy_with_autoreview(repo, monkeypatch)
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n')
    _ask(repo, "--model", "gemini-4-neon")
    assert _thought_levels(log) == ["high"]
    settings = (repo.path / "forge.toml").read_text("utf-8")
    repo.write("forge.toml", settings + '\n[models.ask.antigravity]\nmodel = "gemini-4-neon"\neffort = "medium"\n')
    _ask(repo, "--model", "gemini-4-neon")
    assert _thought_levels(log) == ["high", "medium"]


def test_4_guide_and_listing_show_effort_and_old_settings_still_work(repo, gh, tmp_path, monkeypatch, sdk_data):
    _, stub = _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    client, remote = tmp_path / "client", tmp_path / "client.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(client)], check=True)
    repo.git("remote", "add", "origin", str(remote), cwd=client)
    gh.respond("api", stdout="{}")
    result = repo.forge("init", "--actions", "yes", cwd=client)
    assert result.returncode == 0, result.stdout + result.stderr
    usage = 'forge ask "<question>" [--model <model>] [--effort <level>] [--new]'
    for rel in (".claude/skills/forge/settings-reference.md", ".codex/skills/forge/settings-reference.md"):
        guide = " ".join((client / rel).read_text("utf-8").split())
        assert usage in guide and "for that question only" in guide, rel
    assert "--effort" in repo.forge("ask", "--help", cwd=client).stdout
    assert "--new" in repo.forge("ask", "--help", cwd=client).stdout
    listing = (ROOT / "docs/commands.md").read_text("utf-8")
    ask_row = next((row for row in listing.splitlines() if row.startswith(f"| `{usage}` |")), "")
    assert "same checkout and model family" in ask_row
    assert "`--new` or switch families to start fresh" in ask_row
    assert "Every turn is read-only" in ask_row

    settings = (repo.path / "forge.toml").read_text("utf-8")
    repo.write("forge.toml", settings + '\n[models.ask]\nmodel = "gpt-6.2-sol"\neffort = "high"\n')
    _ask(repo)
    assert _sent(stub, "thread/start")[-1]["config"]["model_reasoning_effort"] == "high"
