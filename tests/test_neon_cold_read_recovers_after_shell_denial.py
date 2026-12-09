"""Cold reads save Neon's answer after a shell refusal ends its first turn."""

import pytest

from conftest import ROOT
from test_antigravity_build import install_agy
from test_story import DOC, approved_constitution, new_story
from test_worker import calls

STORY = "a-neon-code-review-or-cold-read-can-lose"


@pytest.mark.platform
def test_1_read_recovers_neon_cold_read_after_shell_denial(repo, monkeypatch):
    """Rule: A refused shell call can end a Neon turn without losing the cold read."""
    log = install_agy(repo, monkeypatch)
    helper = ROOT / "tests/fixtures/autoreview-ce14dcca/scripts/autoreview"
    monkeypatch.setenv("AUTOREVIEW", str(helper))
    answer = "1. Advisory: Name the basket owner."
    monkeypatch.setenv("STUB_AGY_REVIEW_RECOVERY", "cancelled")
    monkeypatch.setenv("STUB_AGY_REVIEW_PERMISSION", "update")
    monkeypatch.setenv("STUB_AGY_READ_ANSWER", answer)
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nreviews = "antigravity"\n'
                             'models.grill.antigravity = {model = "gemini-4-neon", effort = "low"}\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Select Neon for cold reads")
    approved_constitution(repo)
    repo.git("push", "-q", "origin", "main")
    shop = new_story(repo, "BASKET")
    (shop / "plans/BASKET.md").write_text(DOC, encoding="utf-8")

    read = repo.forge("read", "BASKET", cwd=shop)

    assert read.returncode == 0, read.stdout + read.stderr
    notes = (shop / "plans/BASKET.read.md").read_text(encoding="utf-8")
    assert "Advisory: Name the basket owner." in notes
    assert "I will inspect the patch." not in notes
    initial, recovery = [row["params"] for row in calls(log) if row.get("method") == "session/prompt"]
    assert initial["sessionId"] == recovery["sessionId"]
    assert "Shell commands are unavailable" not in initial["prompt"][0]["text"]
    assert recovery["prompt"][0]["text"].startswith("A tool was refused in read-only mode.")
    assert "read-only commands and file tools in the repo copy" in recovery["prompt"][0]["text"]
