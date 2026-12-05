"""Check the instructions Forge delivers to coordinators and builders."""
import re

import pytest

from test_setup import _fresh_client
from test_worker import calls, install_claude

STORY = "FORGE-GUIDECUT-2"
GUIDE_WORDS = 30_500
MOVED = {
    "settings-reference.md": (
        "gh api repos/{owner}/{repo}/actions/permissions",
        'forge fix amend <fix> --append "<text>"',
        "If a repair already used this minute's name",
        "Choose a family that did not build the change or write the plan",
    ),
}


@pytest.fixture
def client_guides(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    return client, [client / host / "skills/forge/SKILL.md" for host in (".claude", ".codex")]


def test_1_delivered_guide_fits_the_word_budget(client_guides):
    _, guides = client_guides
    for guide in guides:
        body = guide.read_text("utf-8").split("\n## Known Forge issues\n", 1)[0]
        assert len(body.split()) <= GUIDE_WORDS, guide


def test_3_delivered_guide_links_to_moved_rules(client_guides):
    _, guides = client_guides
    for guide in guides:
        text = guide.read_text("utf-8")
        links = re.findall(r"\]\(([^):#]+\.md)(?:#[^)]*)?\)", text)
        for link in links:
            assert (guide.parent / link).is_file(), link
        for name, rules in MOVED.items():
            assert name in links
            reference = (guide.parent / name).read_text("utf-8")
            for rule in rules:
                assert rule in reference
                assert rule not in text


def test_5_delivered_working_style_and_mechanical_brief(repo, client_guides):
    client, guides = client_guides
    warnings = re.compile(r"\b(?:MUST|NEVER|ALWAYS|IMPORTANT|CRITICAL)\b|(?i:double-check|think carefully)")
    for guide in guides:
        text = guide.read_text("utf-8")
        section = text.split("## Start with `forge next`\n", 1)[1].split("\n## ", 1)[0]
        assert "### Working style" in section
        style = " ".join(section.split("### Working style", 1)[1].split())
        for rule in (
            "one or two lines unless the owner asks for more",
            "only for independent work that can run in parallel",
            "a read across many files",
            "Read `forge next`",
            "repo, the approved plan, or a recorded decision",
            "Start ready work",
            "`forge next --wait`",
            "when every open item needs the owner or no work is left",
        ):
            assert rule in style
        assert not warnings.search(text)

    log = install_claude(repo)
    started = repo.forge("fix", "start", "Check the mechanical brief", "--slug", "mechanical-brief",
                         "--done", "The generated brief uses plain instructions",
                         "--kind", "mechanical", "--tool", "claude", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    checkout = client.with_name(f"{client.name}-fix-mechanical-brief")
    worked = repo.forge("work", "mechanical-brief", "--tool", "claude", cwd=checkout)
    assert worked.returncode == 0, worked.stdout + worked.stderr
    brief = calls(log)[-1]["brief"]
    assert "You are the worker." in brief
    assert not warnings.search(brief)


def test_6_delivered_guide_describes_actual_fix_merge_and_close_rules(client_guides):
    _, guides = client_guides
    for guide in guides:
        text = " ".join(guide.read_text("utf-8").split())
        for rule in (
            'In a client repo with `stage = "prototype"` and no accepted sign-off on the fetched default branch',
            "A live client repo uses its merge setting before and after sign-off.",
            "In a prototype repo, `forge fix start` requires `--kind ui`, `--kind backend`, or `--kind mechanical`.",
            "Close leaves the branch as it is when the trial merge is clean and GitHub reports neither a conflict nor a behind branch.",
        ):
            assert rule in text
        for old in (
            "In a client repo before the default branch has an accepted sign-off",
            'forge fix start "<why>" --done "<done when>" --slug <name>',
            "Close brings in the current default branch before it tests or reviews.",
        ):
            assert old not in text
        recipes = (guide.parent / "settings-reference.md").read_text("utf-8")
        conversion = next(line for line in recipes.splitlines() if line.startswith('| "Make it a fix"'))
        assert '`forge fix start "<its Problem>" --done "<its first Done-when>" --kind <kind>`' in conversion
