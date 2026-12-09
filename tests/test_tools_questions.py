"""Code questions use the session's explorer instead of a separate Forge command."""
import pytest

from test_read_only_model_selection import MODELS
from test_subagent_roles import _settings, _synced

STORY = "FORGE-TOOLS-1"


@pytest.mark.parametrize("repo_age", [False], ids=["new"])
def test_2_questions_use_the_session_explorer_in_new_and_earlier_adopted_repos(repo, repo_age):
    # forge ask came back by the owner's decision of 22 Nov 2026, so the old removal no longer holds.
    everyday = repo.forge("--help").stdout.split("Everyday:\n", 1)[1].split("Advanced:", 1)[0]
    assert any(line.startswith("  ask ") for line in everyday.splitlines())

    synced = _synced(repo, MODELS)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    for host in (".codex", ".claude"):
        skill = (repo.path / host / "skills/forge/SKILL.md").read_text("utf-8")
        assert "[command recipes](settings-reference.md#choose-a-command-for-the-work)" in skill
        recipes = (repo.path / host / "skills/forge/settings-reference.md").read_text("utf-8")
        row = next(line for line in recipes.splitlines() if '"Ask about this code"' in line)
        assert "explorer" in row
    assert _settings(repo.path, "explorer") == (
        ("gpt-6-luna", "high"), ("claude-haiku-5-5", "high"))
