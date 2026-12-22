"""New repos do not ship simplified-technical-english, and sync removes retired copies."""
from pathlib import Path

from conftest import ROOT
from test_setup import _fresh_client

STORY = "FIX-PLAIN-ENGLISH-SKILL"
SKILL = "skills/simplified-technical-english"
RETIRED_FILES = ("SKILL.md", "LICENSE", "NOTICE.md", "references/writing-rules.md",
                 "references/substitutions.md", "examples/before-after.md", "scripts/ste_check.py")


def test_1_clients_do_not_get_retired_skill_and_sync_removes_it(repo, gh, tmp_path):
    client, made = _fresh_client(repo, gh, tmp_path)
    assert made.returncode == 0, made.stdout + made.stderr

    for host in (".claude", ".codex"):
        # Old contract shipped simplified-technical-english to both hosts and told agents to use it.
        # New contract omits it, keeps security-audit, and keeps the plain-English rule in AGENTS.md.
        assert not (client / host / SKILL).exists()
        assert (client / host / "skills/security-audit/SKILL.md").is_file()
        guide = (client / host / "skills/forge/SKILL.md").read_text(encoding="utf-8")
        assert "simplified-technical-english" not in guide

    brief = (ROOT / "src/forge/templates/brief.md").read_text(encoding="utf-8")
    assert "simplified-technical-english" not in brief
    agents = (client / "AGENTS.md").read_text(encoding="utf-8")
    assert "Write replies, summaries and questions in plain English" in agents

    # Simulate an existing client repo that still has a regular retired copy and a symlinked shared copy.
    repo.git("checkout", "-q", "-b", "fix/retire-plain-english", cwd=client)
    shared = tmp_path / "shared-ste"
    for name in ("SKILL.md", "references/writing-rules.md"):
        shared_file = shared / name
        shared_file.parent.mkdir(parents=True, exist_ok=True)
        shared_file.write_text("# shared skill\n", encoding="utf-8")
    (client / ".claude" / SKILL).symlink_to(shared, target_is_directory=True)
    for name in RETIRED_FILES:
        target = client / ".codex" / SKILL / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# retired skill\n", encoding="utf-8")
    assert (client / ".codex" / SKILL / "scripts/ste_check.py").is_file()

    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert (client / ".claude" / SKILL).is_symlink()
    for name in ("SKILL.md", "references/writing-rules.md"):
        assert (shared / name).read_text(encoding="utf-8") == "# shared skill\n"
    assert not (client / ".codex" / SKILL).exists(), f".codex/{SKILL} folder should be removed"
    for host in (".claude", ".codex"):
        assert (client / host / "skills/security-audit/SKILL.md").is_file()
    assert not (Path(ROOT) / "src/forge/templates" / SKILL).exists()
