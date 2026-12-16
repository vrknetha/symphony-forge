"""Check the read-only turn guidance shipped to new repos."""

from conftest import ROOT
from test_setup import _fresh_client

STORY = "FORGE-AGY-READONLY-1"


def test_3_new_repos_get_current_read_only_guidance(repo, gh, tmp_path):
    """Rule: The guide compares read-only turns and explains each Antigravity limit."""
    # A stale template can promise the old shell restriction even when runtime tests
    # pass. The ask guide test checks command syntax only. Init needs no test seam.
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    for host in (".claude", ".codex"):
        folder = client / host / "skills/forge"
        guide = " ".join((folder / "SKILL.md").read_text(encoding="utf-8").split())
        reference = " ".join((folder / "settings-reference.md").read_text(encoding="utf-8").split())
        assert "guide.md#what-a-read-only-turn-gets" in guide
        assert "refuse shell commands" not in guide + reference

    brief = " ".join((ROOT / "src/forge/templates/brief.md").read_text(encoding="utf-8").split())
    assert "refuse shell commands" not in brief
    assert "a throwaway clone with a full shell" in brief
    assert "one continuation in the same session" in brief

    public = (ROOT / "docs/guide.md").read_text(encoding="utf-8")
    section = public.split("### What a read-only turn gets\n", 1)[1].split("\n## ", 1)[0]
    assert "| What Forge sends | Codex | Antigravity |" in section
    for row in ("Files copied", "Files dropped", "Prompt and Review rules", "Profile folder contents"):
        assert f"| {row} |" in section
    for limit in ("File-writing tool", "Web tools", "Tool-server calls", "Destructive commands",
                  "Sensitive files", "Workspace hooks and tool servers", "Fresh clone"):
        explanation = section.split(f"- **{limit}.**", 1)[1].split("\n- ", 1)[0]
        assert "Prevents " in explanation and "Cost " in explanation, limit
