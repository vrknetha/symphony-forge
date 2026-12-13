"""New clients receive shared browser test guidance for both agent hosts."""
import subprocess
from pathlib import Path

import pytest

STORY = "FIX-PLAYWRIGHT-TESTS-SKILL"


@pytest.mark.parametrize("actions", ["yes", "no"])
def test_1_init_ships_playwright_rules(repo, gh, tmp_path, actions):
    client, remote = tmp_path / "client", tmp_path / "client.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(client)], check=True)
    repo.git("remote", "add", "origin", str(remote), cwd=client)
    gh.respond("api", stdout="{}")
    result = repo.forge("init", "--actions", actions, cwd=client)
    assert result.returncode == 0, result.stdout + result.stderr
    agents = (client / "AGENTS.md").read_text(encoding="utf-8")
    managed = agents.split("<!-- forge:begin -->", 1)[1].split("<!-- forge:end -->", 1)[0]
    assert ("Leave the required change tests to pull request CI." in managed) == (actions == "yes")
    for host in (".claude", ".codex"):
        skill = client / host / "skills/playwright-tests/SKILL.md"
        assert skill.is_file(), f"Init did not ship {host}'s Playwright rules"
        source = Path(__file__).resolve().parents[1] / "src/forge/templates/skills/playwright-tests/SKILL.md"
        assert skill.read_text(encoding="utf-8") == source.read_text(encoding="utf-8")
