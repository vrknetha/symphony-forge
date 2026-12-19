"""Mid-task builder switches between two families avoid close deadlocks."""
import json
import os
import shutil

import pytest

from conftest import ROOT
from test_antigravity_build import install_agy
from test_close import CLEAN, env, finding, report  # noqa: F401 -- pytest fixture import
from test_setup import _fresh_client
from test_story import worktree
from test_worker import install_claude

STORY = "fix-reviewer-switch-deadlock"
pytestmark = pytest.mark.platform


def _build_two_families(env, monkeypatch, isolated_codex_home, item="tidy-readme"):
    """Start a fix built by Codex then Claude Code, leaving both in its builder history."""
    repo = env.repo
    monkeypatch.delenv("CODEX_THREAD_ID")
    (isolated_codex_home / "config.toml").write_text(
        f'[projects.{json.dumps(str(repo.path.resolve()))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    codex = repo.bin / ("codex-app-server.cmd" if os.name == "nt" else "codex-app-server")
    monkeypatch.setenv("CODEX_BIN", str(codex))
    repo.enable_codex_sdk()
    install_claude(repo)
    settings = (repo.path / "forge.toml").read_text("utf-8")
    env.commit(repo.path, "forge.toml", 'reviews = "claude"\n' + settings)
    repo.git("push", "-q", "origin", "main")
    started = repo.forge("fix", "start", "Readme greets new readers",
                         "--slug", item, "--done", "The readme opens with a greeting")
    assert started.returncode == 0, started.stdout + started.stderr
    folder = worktree(repo, f"fix/{item}")

    repo.write("forge.local.toml", 'workers = "codex"\n')
    monkeypatch.setenv("STUB_CODEX_TOUCH", "greeting.txt")
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    built = repo.forge("work", item)
    assert built.returncode == 0, built.stdout + built.stderr
    repo.git("show", "HEAD:greeting.txt", cwd=folder)

    repo.write("forge.local.toml", 'workers = "claude"\n')
    monkeypatch.setenv("STUB_CLAUDE_LEAVE", "closing.txt")
    monkeypatch.setenv("STUB_CLAUDE_COMMIT_FROM", "1")
    built = repo.forge("work", item)
    assert built.returncode == 0, built.stdout + built.stderr
    repo.git("show", "HEAD:closing.txt", cwd=folder)
    return item, folder


@pytest.mark.parametrize("third", ["uninstalled", "signed-out"])
def test_1_two_family_machine_falls_back_to_non_latest_builder_after_blocked_round(
        env, monkeypatch, isolated_codex_home, tmp_path, third):
    repo = env.repo
    item, folder = _build_two_families(env, monkeypatch, isolated_codex_home)
    if third == "uninstalled":
        monkeypatch.setenv("AGY_BIN", str(tmp_path / "missing-agy"))
    else:
        install_agy(repo, monkeypatch)
        monkeypatch.setenv("STUB_AGY_SIGNED_OUT", "1")

    env.open_pr("Readme greets new readers")
    env.reviews({"exit": 0, "report": report(finding("P0", "Greeting is missing", "closing.txt"))})
    blocked = env.close(item)
    assert blocked.returncode == 1, blocked.stdout + blocked.stderr
    calls = env.review_calls()
    assert len(calls) == 1
    args = calls[0]["args"]
    assert args[args.index("--engine") + 1] == "codex"

    # Repair commit after blocked round; --no-review would refuse, automatic fallback must succeed.
    env.commit(folder, "closing.txt", "fixed closing\n")
    env.reviews(CLEAN)
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    calls = env.review_calls()
    assert len(calls) == 2
    args = calls[1]["args"]
    assert args[args.index("--engine") + 1] == "codex"


def test_2_three_family_machine_allows_non_latest_with_reason_and_refuses_latest(
        env, monkeypatch, isolated_codex_home):
    repo = env.repo
    item, _ = _build_two_families(env, monkeypatch, isolated_codex_home)
    install_agy(repo, monkeypatch)
    env.open_pr("Readme greets new readers")

    # Plain --reviewer <earlier> without --reason is still refused, mentioning --reason "<why>".
    refused = env.close(item, "--reviewer", "codex")
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert f"Codex built {item}, so Forge will not let Codex review it." in refused.stderr
    assert f'forge close {item} --reviewer codex --reason "<why>"' in refused.stderr
    assert not env.review_calls()

    # --reviewer <latest> --reason "<why>" is still refused.
    latest_refused = env.close(item, "--reviewer", "claude", "--reason", "Antigravity is out of quota")
    assert latest_refused.returncode == 1, latest_refused.stdout + latest_refused.stderr
    assert f"Claude Code built {item}, so Forge will not let Claude Code review it." in latest_refused.stderr
    assert not env.review_calls()

    # --reviewer <earlier> --reason "<why>" allows the non-latest builder to review.
    env.reviews(CLEAN)
    allowed = env.close(item, "--reviewer", "codex", "--reason", "Antigravity is out of quota")
    assert allowed.returncode == 0, allowed.stdout + allowed.stderr
    [call] = env.review_calls()
    args = call["args"]
    assert args[args.index("--engine") + 1] == "codex"


@pytest.mark.parametrize("client_age", ["new", "upgraded"])
def test_3_clients_receive_reviewer_fallback_guidance(repo, gh, tmp_path, client_age):
    if client_age == "new":
        client, initialized = _fresh_client(repo, gh, tmp_path)
        assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    else:
        repo.git("switch", "-qc", "fix/upgrade")
        client = repo.path
        shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", client, dirs_exist_ok=True)
        config = (client / "forge.toml").read_text("utf-8")
        version = repo.forge("--version").stdout.split()[-1]
        repo.write("forge.toml", config.replace('version = "v1.2.2"', f'version = "{version}"'))
        synced = repo.forge("sync")
        assert synced.returncode == 0, synced.stdout + synced.stderr
    for host in (".claude", ".codex"):
        settings_ref = (client / host / "skills/forge/settings-reference.md").read_text("utf-8")
        assert "If no third unbuilt family is installed and signed in" in settings_ref
        assert '--reviewer <non-latest-family> --reason "<why>"' in settings_ref
        skill = (client / host / "skills/forge/SKILL.md").read_text("utf-8")
        assert "If no unbuilt family is installed and signed in, close uses a non-latest builder" in skill
        assert 'if one is but unavailable (e.g. out of quota), pass `--reviewer <non-latest> --reason "<why>"`' in skill
