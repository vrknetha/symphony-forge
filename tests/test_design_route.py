"""Design routing through the real forge work command and the third-party worker edges."""
from __future__ import annotations

import json
import os
import shutil

from test_codex_worker import BUILDER_CONFIG, _codex_repo, _sent, sdk_data
from test_worker import calls, install_claude
from test_story import prototype_design

import pytest

STORY = "FORGE-DESIGN-1"


def test_3_user_facing_task_uses_design_claude_with_split_workers(repo, monkeypatch, sdk_data, request):
    # Was "even with codex workers"; workers = codex now builds everything on Codex, and split
    # keeps this route.
    folder, codex_log = _codex_repo(repo, monkeypatch, sdk_data, client=True)
    config = folder / "forge.toml"
    config.write_text(config.read_text("utf-8").replace('workers = "codex"', 'workers = "split"'),
                      encoding="utf-8")
    # Committed: a round that ends with changes uncommitted gets a second, commit-nudge turn.
    repo.git("commit", "--allow-empty", "-qam", "Use split workers", cwd=folder)
    # A client repo counts as live unless forge.toml says prototype.
    repo.write("forge.toml", (repo.path / "forge.toml").read_text("utf-8").replace(
        'repo = "client"', 'repo = "client"\nstage = "prototype"').replace(
        'workers = "codex"', 'workers = "split"'))
    prototype_design(repo)
    repo.git("add", "docs/design/prototype", "docs/decisions/0001-prototype-design.md")
    repo.git("commit", "--allow-empty", "-q", "-am", "Prototype stage")
    repo.git("push", "-q", "origin", "main")
    claude_log = install_claude(repo)
    result = repo.forge("work", "BOARD/PAGE")
    assert result.returncode == 0, result.stdout + result.stderr
    [call] = calls(claude_log)
    assert (call["options"]["model"], call["options"]["effort"]) == ("claude-sonnet-5-5", "high")
    assert call["cwd"] == str(folder)
    assert "| PAGE | The page |" in call["brief"]
    assert _sent(codex_log, "turn/start") == []

    # Fixes now name their kind; only UI fixes use design, regardless of their allowance.
    assert repo.forge("fix", "start", "Fix the login typo", "--done", "It says Log in",
                      "--kind", "ui").returncode == 0
    fix = repo.path.parent / "repo-fix-fix-the-login-typo"
    state_file = fix / ".factory" / "fixes" / "fix-the-login-typo.json"
    state_file.write_text(json.dumps({**json.loads(state_file.read_text("utf-8")), "scope": ["login.txt"]}), "utf-8")
    prototype = repo.forge("work", "fix-the-login-typo")
    assert prototype.returncode == 0, prototype.stdout + prototype.stderr
    assert len(calls(claude_log)) == 2
    assert _sent(codex_log, "turn/start") == []

    state = json.loads(state_file.read_text("utf-8"))
    state["allow_large"] = "Other allowance"
    state_file.write_text(json.dumps(state), encoding="utf-8")
    # Committed: a round that ends with changes uncommitted gets a second, commit-nudge turn.
    repo.git("commit", "--allow-empty", "-qam", "Allow other work", cwd=fix)
    request.getfixturevalue("claude_session")
    # The UI fix keeps Claude now; neither coordinating app should claim this toolkit round.
    monkeypatch.delenv("CLAUDECODE", raising=False)
    ordinary = repo.forge("work", "fix-the-login-typo")
    assert ordinary.returncode == 0, ordinary.stdout + ordinary.stderr
    assert len(_sent(codex_log, "turn/start")) == 0
    assert len(calls(claude_log)) == 3

    # Forge's source repo with explicit Codex workers keeps its ordinary worker model.
    config.write_text(config.read_text("utf-8").replace('repo = "client"',
                                                     'repo = "forge-source"').replace(
        'workers = "split"', 'workers = "codex"'), encoding="utf-8")
    repo.git("commit", "--allow-empty", "-qam", "Use the source repo", cwd=folder)
    # Workers come from the default branch unless the task changed them from where it started.
    main = repo.path / "forge.toml"
    main.write_text(main.read_text("utf-8").replace('workers = "split"', 'workers = "codex"'), encoding="utf-8")
    repo.git("commit", "-qam", "Use Codex workers")
    repo.git("push", "-q", "origin", "main")
    source = repo.forge("work", "BOARD/PAGE")
    assert source.returncode == 0, source.stdout + source.stderr
    assert len(_sent(codex_log, "turn/start")) == 1
    assert len(calls(claude_log)) == 3

    config.write_text(config.read_text("utf-8").replace('repo = "forge-source"',
                                                     'repo = "client"').replace(
        'workers = "codex"', 'workers = "split"') +
                      '\n[models.design.claude]\nmodel = "custom-opus"\neffort = "high"\n',
                      encoding="utf-8")
    repo.git("commit", "--allow-empty", "-qam", "Use a custom design model", cwd=folder)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    monkeypatch.delenv("CLAUDECODE", raising=False)
    custom = repo.forge("work", "BOARD/PAGE")
    assert custom.returncode == 0, custom.stdout + custom.stderr
    assert (calls(claude_log)[-1]["options"]["model"], calls(claude_log)[-1]["options"]["effort"]) == ("custom-opus", "high")
    # The round before ran on Codex, so this one starts a fresh Claude session with the whole
    # brief (it used to continue the first round's session).
    assert "because its last round ran on Codex" in custom.stdout
    assert "## Test instructions" in calls(claude_log)[-1]["brief"]
    assert not calls(claude_log)[-1]["options"].get("resume")
    assert len(_sent(codex_log, "turn/start")) == 1

    # A client story row without User-facing uses the configured Codex worker.
    started = repo.forge("task", "start", "BOARD/HELP")
    assert started.returncode == 0, started.stdout + started.stderr
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("CODEX_THREAD_ID")
    ordinary_task = repo.forge("work", "BOARD/HELP")
    assert ordinary_task.returncode == 0, ordinary_task.stdout + ordinary_task.stderr
    assert len(_sent(codex_log, "turn/start")) == 2
    assert len(calls(claude_log)) == 4

    # Design still uses its own Claude model when the repo chooses Claude for ordinary work.
    config.write_text(config.read_text("utf-8").replace('workers = "split"',
                                                     'workers = "claude"'), encoding="utf-8")
    repo.git("commit", "--allow-empty", "-qam", "Use Claude workers", cwd=folder)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    monkeypatch.delenv("CLAUDECODE")
    claude_worker = repo.forge("work", "BOARD/PAGE")
    assert claude_worker.returncode == 0, claude_worker.stdout + claude_worker.stderr
    assert (calls(claude_log)[-1]["options"]["model"], calls(claude_log)[-1]["options"]["effort"]) == ("custom-opus", "high")
    assert len(_sent(codex_log, "turn/start")) == 2


@pytest.mark.platform
def test_4_missing_or_cleanly_failed_claude_falls_back_to_sol(repo, monkeypatch,
                                                                            sdk_data):
    # A two-tool fallback needs both kits, so run without a coordinating session.
    repo.enable_claude_sdk()
    monkeypatch.delenv("CODEX_THREAD_ID")
    folder, codex_log = _codex_repo(repo, monkeypatch, sdk_data, client=True)
    claude_log = install_claude(repo)
    config = folder / "forge.toml"
    config.write_text(config.read_text("utf-8").replace('workers = "codex"', 'workers = "split"') +
                      '\n[models.design.codex]\nmodel = "gpt-6-nova"\neffort = "xhigh"\n',
                      encoding="utf-8")
    repo.git("commit", "--allow-empty", "-qam", "Use Nova for design", cwd=folder)
    monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")
    clean = repo.forge("work", "BOARD/PAGE")
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "fell back to Codex" in clean.stdout and "exit code 3" in clean.stdout
    assert any(line.startswith("Building BOARD/PAGE with Codex (gpt-6-nova, xhigh) because Claude ")
               for line in clean.stdout.splitlines()), clean.stdout
    [claude_call] = calls(claude_log)
    [first] = _sent(codex_log, "thread/start")
    assert first["config"] == {**BUILDER_CONFIG, "features.multi_agent": True, "model": "gpt-6-nova",
                               "model_reasoning_effort": "xhigh",
                               "agents.default_subagent_model": "gpt-6-luna",
                               "agents.default_subagent_reasoning_effort": "max"}
    assert first["approvalPolicy"] == "on-request"
    [turn] = _sent(codex_log, "turn/start")
    assert turn["input"][0]["text"] == claude_call["brief"]
    log = (repo.path / ".git" / "forge" / "work-BOARD-PAGE.log").read_text("utf-8")
    assert "fell back to Codex" in log and "exit code 3" in log

    # Delegation stays enabled and configured helpers survive the design override above.
    # Without a separate Claude command the SDK still runs; a clean SDK failure uses
    # design defaults with no configured helpers.
    version = repo.forge("--version").stdout.split()[-1]
    config.write_text(
        f'version = "{version}"\nrepo = "client"\nworkers = "split"\n', encoding="utf-8")
    repo.git("commit", "--allow-empty", "-qam", "Use the defaults", cwd=folder)
    os.unlink(repo.bin / "claude")
    if os.name == "nt":
        os.unlink(repo.bin / "claude.cmd")
    git_dir = os.path.dirname(shutil.which("git"))
    monkeypatch.setenv("PATH", os.pathsep.join((str(repo.bin), git_dir, os.defpath)))
    missing = repo.forge("work", "BOARD/PAGE")
    assert missing.returncode == 0, missing.stdout + missing.stderr
    assert "fell back to Codex" in missing.stdout and "exit code 3" in missing.stdout
    assert _sent(codex_log, "thread/start")[-1]["config"] == {
        **BUILDER_CONFIG, "features.multi_agent": True, "model": "gpt-6.3-astra", "model_reasoning_effort": "medium"}
    install_claude(repo)
    assert len(calls(claude_log)) == 2
    # The round started on Claude after a round that ended on Codex, so its fallback starts a new
    # conversation with the whole brief (it used to resume the first fallback's).
    assert _sent(codex_log, "thread/resume") == []
    assert len(_sent(codex_log, "thread/start")) == 2
    assert "## Test instructions" in _sent(codex_log, "turn/start")[-1]["input"][0]["text"]
    assert len(_sent(codex_log, "turn/start")) == 2

    # If Claude leaves a file behind, the same failure must stay with Claude.
    script = repo.bin / "claude_agent_sdk" / "__init__.py"
    original = script.read_text("utf-8")
    script.write_text(original.replace('    yield ResultMessage(session_id=session',
                                       '    Path("worker-change.txt").write_text("changed", encoding="utf-8")\n'
                                       '    yield ResultMessage(session_id=session'), encoding="utf-8")
    monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")
    failed = repo.forge("work", "BOARD/PAGE")
    assert failed.returncode == 1
    assert "exit code 3" in failed.stderr
    assert "fell back to Codex" not in failed.stdout
    assert (folder / "worker-change.txt").read_text("utf-8") == "changed"
    assert len(calls(claude_log)) == 3
    assert len(_sent(codex_log, "turn/start")) == 2

    script.write_text(original.replace('    yield ResultMessage(session_id=session',
                                       '    Path("README.md").write_text("staged change", encoding="utf-8")\n'
                                       '    subprocess.run(["git", "add", "README.md"], check=True)\n'
                                       '    yield ResultMessage(session_id=session'), encoding="utf-8")
    staged = repo.forge("work", "BOARD/PAGE")
    assert staged.returncode == 1 and "exit code 3" in staged.stderr
    assert repo.git("diff", "--cached", "--name-only", cwd=folder) == "README.md"
    assert len(_sent(codex_log, "turn/start")) == 2
