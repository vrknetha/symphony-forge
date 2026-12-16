"""Claude role defaults reach the host files through init and sync."""
from __future__ import annotations

import pytest

from test_setup import _fresh_client
from test_subagent_roles import _settings

STORY = "FIX-CLAUDE-SONNET-DEFAULT"

CODEX_MODELS = """
[models.build.codex]
model = "gpt-6.1-sol"
effort = "medium"
[models.lite.codex]
model = "gpt-6-luna"
effort = "max"
[models.design.codex]
model = "gpt-6-sol"
effort = "xhigh"
[models.review.codex]
model = "gpt-6.1-sol"
effort = "high"
"""
CLAUDE_MODELS = """
[models.build.claude]
model = "claude-sonnet-5-5"
effort = "xhigh"
[models.lite.claude]
model = "claude-sonnet-5-5"
effort = "xhigh"
[models.design.claude]
model = "claude-sonnet-5-5"
effort = "xhigh"
[models.grill.claude]
model = "custom-opus"
effort = "medium"
[models.review.claude]
model = "claude-opus-4-6"
effort = "low"
"""


@pytest.mark.parametrize("models,planning,implementation_effort,design_effort", [
    (None, ("claude-sonnet-5-5", "high"), "low", "high"),
    (CODEX_MODELS, ("claude-sonnet-5-5", "high"), "low", "high"),
    (CODEX_MODELS + CLAUDE_MODELS, ("custom-opus", "medium"), "xhigh", "xhigh"),
], ids=["new-repo", "missing-claude-entries", "configured-grill-and-old-review"])
def test_5_init_and_sync_write_claude_role_defaults_and_preserve_codex_settings(
        repo, gh, tmp_path, models, planning, implementation_effort, design_effort):
    # Building stays on Sonnet. Planning follows grill rather than design, while diagnostic
    # roles use Sonnet independently of review pins owned by the external reviewer.
    top = repo.path
    if models is None:
        top, initialized = _fresh_client(repo, gh, tmp_path)
        assert initialized.returncode == 0, initialized.stdout + initialized.stderr
        settings = top / "forge.toml"
        settings.write_text(settings.read_text(encoding="utf-8").replace(
            'workers = "codex"', 'workers = "claude"').replace(
            'workers = "split"', 'workers = "claude"'), encoding="utf-8")
        result = repo.forge("sync", cwd=top)
    else:
        repo.git("checkout", "-q", "-b", "fix/role-defaults")
        version = repo.forge("--version").stdout.split()[-1]
        repo.write("forge.toml", f'version = "{version}"\nworkers = "claude"\n'
                                f'test = "make check"\n{models}')
        result = repo.forge("sync")
    assert result.returncode == 0, result.stdout + result.stderr

    for name in ("worker", "coder", "frontend", "tester", "refactorer"):
        # An omitted entry uses low effort. Explicit pins keep xhigh, and frontend uses the design default.
        effort = design_effort if name == "frontend" else implementation_effort
        assert _settings(top, name)[1] == ("claude-sonnet-5-5", effort), name
    # Missing explore entries use the read-only defaults, regardless of lite settings.
    assert _settings(top, "explorer")[1] == ("claude-haiku-5-5", "high")
    for name in ("planner", "architect"):
        assert _settings(top, name)[1] == planning, name
    for name in ("debugger", "security", "performance"):
        assert _settings(top, name)[1] == ("claude-sonnet-5-5", "high"), name

    if models is None:
        # Init pins both tools' reviews. Codex diagnostic roles use its review entry.
        for name in ("debugger", "security", "performance"):
            assert _settings(top, name)[0] == ("gpt-6.3-astra", "high"), name

    if models is not None:
        for name in ("worker", "coder", "tester", "refactorer"):
            assert _settings(repo.path, name)[0] == ("gpt-6.1-sol", "medium"), name
        assert _settings(repo.path, "explorer")[0] == ("gpt-6.1-terra", "medium")
        # The frontend role builds on the design entry, as planning does here.
        for name in ("frontend", "planner", "architect"):
            assert _settings(repo.path, name)[0] == ("gpt-6-sol", "xhigh"), name
        for name in ("debugger", "security", "performance"):
            assert _settings(repo.path, name)[0] == ("gpt-6.1-sol", "high"), name
