"""New clients receive the notes-first guide through Forge."""
from __future__ import annotations

import pytest

from test_setup import _fresh_client

STORY = "FORGE-MODULAR-1"


@pytest.fixture
def client(repo, gh, tmp_path, adoption):
    top, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    return top


@pytest.mark.parametrize("adoption", ["new init"])
def test_4_a_new_app_starts_from_the_client_notes(client, adoption):
    # The everyday interview keeps its limit; a new app starts with notes instead.
    sentences = (
        "On a new app, the FDE puts every client note in docs/context/. Read all of them before "
        "you ask anything.",
        "Fill docs/product/BRIEF.md and the problem cards in docs/product/DISCOVERY.md from the "
        "notes, and list each contradiction and gap for the FDE.",
        "Ask the FDE one question at a time, and only about a point that changes a screen, a "
        "field or a flow. A new app has no fixed number of questions.",
        "Give every other open point a default, mark it (assumed) where you write it, and list "
        "these assumptions in one message for the FDE to change.",
        "Put each question the FDE cannot answer on the recap's Still to find out list, and "
        "build the prototype without waiting for the answer.",
    )
    for host in (".claude", ".codex"):
        guide = (client / host / "skills/forge/SKILL.md").read_text("utf-8")
        discovery = " ".join(guide.split("\n## Discovery\n")[1].split("\n## ")[0].split())
        for sentence in sentences:
            assert sentence in discovery
        assert "with the story limit" not in discovery


@pytest.mark.parametrize("adoption", ["new init"])
def test_5_the_constitution_starts_with_the_defaults_and_fixed_rules(client, adoption):
    # Defaults and the constitution are ready for the one plan approval before the prototype.
    sentences = (
        "Before the prototype, take the product answers from the client notes: what the app is "
        "for, who uses it, the records and fields it needs, the options of each choice list, and "
        "the key flows.",
        "Before the prototype plan approval, finish the app's "
        "constitution in docs/product/CONSTITUTION.md.",
        "At the start, write docs/product/CONSTITUTION.md with every default from Constitution "
        "defaults filled in, and raise a default with the FDE only when the notes contradict it.",
        "In an app whose tests run Nx's module-boundary lint, copy the fixed rules into the "
        "constitution's ## Fixed rules section, and ask nothing about them.",
        "In any other app, record the stack, package manager and folder layout that the app "
        "already uses, and leave out ## Fixed rules.",
    )
    fixed_rules = (
        "## Fixed rules\n"
        "- One app on pnpm and Prisma, split into modules.\n"
        "- Each module owns its tables, in its own schema file.\n"
        "- Built in: each module keeps its tables in its own Postgres schema, with core tables in "
        "core; links between business modules store an indexed id without a foreign key, and "
        "links to core keep their foreign key.\n"
        "- A module uses another module only through its public service, never through its tables.\n"
        "- The tests run Nx's module-boundary lint, so an import across modules fails them."
    )
    for host in (".claude", ".codex"):
        skills = client / host / "skills/forge"
        guide = (skills / "SKILL.md").read_text("utf-8")
        constitution = guide.split("\n## App constitution\n")[1].split("\n## Upgrade Forge\n")[0]
        joined = " ".join(constitution.split())
        for sentence in sentences:
            assert sentence in joined
        outline = constitution.split("```markdown\n")[1].split("```", 1)[0]
        assert fixed_rules in outline
        assert outline.index("## Defaults") < outline.index("## Fixed rules")
        assert outline.index("## Fixed rules") < outline.index("## Architecture choices")
        assert "## Constitution defaults" in (skills / "fde.md").read_text("utf-8")
