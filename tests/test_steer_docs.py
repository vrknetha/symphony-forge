STORY = "FORGE-STEER-1"

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_5_sync_and_guide_explain_coordinator_steering(repo):
    repo.git("checkout", "-q", "-b", "fix/steering-docs")
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\ntest = "true"\n')

    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stderr
    skill_paths = (".claude/skills/forge/SKILL.md", ".codex/skills/forge/SKILL.md")
    skill_sections = []
    for path in skill_paths:
        folder = (repo.path / path).parent
        run = (folder / "run-reference.md").read_text(encoding="utf-8")
        settings = (folder / "settings-reference.md").read_text(encoding="utf-8")
        steering = run.split("## Steering a Codex worker\n", 1)[1].split("\n## ", 1)[0]
        models = settings.split("## Worker models and routing\n", 1)[1].split("\n## ", 1)[0]
        skill = (folder / "SKILL.md").read_text(encoding="utf-8")
        overview = skill.split("## Steering a Codex worker\n", 1)[1].split("\n## ", 1)[0]
        assert 'forge land <item> --note "<text>"' in overview
        assert "starting or running builder" in overview
        skill_sections.append(steering + models)
    guide = (ROOT / "docs/guide.md").read_text(encoding="utf-8")
    guide_section = guide.split("### Notes, worker questions and quick answers\n", 1)[1]
    guide_section = guide_section.split("\n## ", 1)[0]

    for section in (*skill_sections, guide_section):
        prose = " ".join(section.split())
        assert 'forge work <item> --note "<text>"' in prose
        assert 'forge land <item> --note "<text>"' in prose
        assert "same subagent" in prose and "same conversation" in prose
        assert "From the coordinator" in prose and "round" in prose and "Scope" in prose
        assert 'Question:' in prose and 'forge work <item> --note "<answer>"' in prose
        assert 'forge close <item>' in prose and "conversation" in prose
        assert "`explorer`" in prose and "read-only" in prose
