"""Read the coordinator guide and the topic references used in guide text checks."""

from pathlib import Path


def release_appendix():
    entry = Path(__file__).resolve().parents[1] / ".claude/skills/forge/SKILL.md"
    return "\n\n## Known Forge issues\n" + entry.read_text("utf-8").split("## Known Forge issues\n", 1)[1]


def client_guide():
    body = Path(__file__).resolve().parents[1] / "src/forge/templates/skill.md"
    return body.read_text("utf-8").rstrip("\n") + release_appendix()


def guide_with_references(guide, read=None):
    if read is None:
        read = lambda path: path.read_text(encoding="utf-8")
    fde = guide.with_name("fde.md")
    if guide.name == "skill.md":
        fde = Path(__file__).resolve().parents[1] / ".codex/skills/forge/fde.md"
    return "\n".join(read(path) for path in (
        guide, *(guide.with_name(f"{topic}-reference.md")
                 for topic in ("slow-ci", "prototype", "adopt", "settings", "close", "run", "plan")),
        fde,
    ))
