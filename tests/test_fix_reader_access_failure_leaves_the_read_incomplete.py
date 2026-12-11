"""A reader that could not open its inputs cannot finish a cold read."""

import pytest

from test_story import DOC, new_story, setup

STORY = "on-a-client-build-machine-codex-s-sandbo"


@pytest.mark.parametrize("reason", [
    "Because the sandbox failed to start, I could not open the plan or repository files.",
    "I couldn't read the repository files.",
    "No files were opened.",
    "Read incomplete: The sandbox failed to start.",
    "**Read incomplete:** File access was blocked.",
    "`Read incomplete: File access was blocked.`",
    "- I could not open the plan.",
    "I couldn't open the file that contains the plan.",
    "I wasn't able to open the plan.",
    "Codex sandbox failed to start.",
])
def test_1_reader_access_failure_leaves_the_read_incomplete(repo, reason):
    setup(repo)
    shop = new_story(repo, "SHOP")
    (shop / "plans" / "SHOP.md").write_text(DOC, encoding="utf-8")
    (repo.bin / "claude-says.md").write_text(f"{reason}\nNo findings.\n", encoding="utf-8")

    read = repo.forge("read", "SHOP")

    assert read.returncode == 1, read.stdout + read.stderr
    assert "cold read" in read.stderr and "incomplete" in read.stderr
    assert reason in read.stderr
    assert "another reader family" in read.stderr
    assert "reviews" in read.stderr and "forge.local.toml" in read.stderr
    notes = (shop / "plans" / "SHOP.read.md").read_text(encoding="utf-8")
    assert "## Round " not in notes
