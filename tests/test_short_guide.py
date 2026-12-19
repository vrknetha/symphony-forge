"""Check the instructions Forge delivers to coordinators and builders."""
import re

import pytest

from test_setup import _fresh_client
from test_worker import calls, install_claude

STORY = "FORGE-GUIDECUT-2"
MOVED = {
    "close-reference.md": (
        "A coordinator cannot dismiss a P0 or required finding.",
        "Read the worker's final handoff and resolve its stated blockers before `forge close`.",
        "In local mode, close's tests and review run at the same time.",
        "A release tag must point to a commit in the default branch's first-parent history.",
        "The output is `records_only=true` only for a push or pull request with a successful, finished run",
    ),
    "settings-reference.md": (
        "gh api repos/{owner}/{repo}/actions/permissions",
        'forge fix amend <fix> --append "<text>"',
        "If a repair already used this minute's name",
        "Choose a family that did not build the change or write the plan",
        "If the default branch moved after close, `forge merge` combines it with the reviewed branch",
        "Optional `test_runner` selects a different label for pull-request and nightly full-suite test jobs",
        "If an interrupted switch's fix contains only that setting and the default branch has moved",
        "Codex task repairs through the SDK use `[models.fix.codex]`.",
        "Background close tries a signed-in reviewer who did not build any round.",
        "If GitHub cancels a check on its second attempt, Forge tries it a third time.",
        "A record-only push waits for published code checks and same-code retries even with a blocked review.",
        "current review, even if its number changes.",
        "A coordinator cannot dismiss a P0 or required finding.",
        "The migration Harm floor applies when the change adds or edits a migration across its commits.",
    ),
    "plan-reference.md": (
        "wait for that task through After, then own only their files.",
        "In which country or region must the data stay, including backups and copies held by service providers?",
        "How long must each kind of record stay, and when must the app permanently remove it?",
        'A finding inside the cold read\'s "What counts" boundary is cut',
    ),
    "fde.md": (
        "Ask at most two questions for a fix and eight for a story",
        "The same day, draft a recap in `docs/context/` for the customer to confirm",
    ),
    "run-reference.md": (
        'If a worker ends with a `Question:` paragraph, answer with `forge work <item> --note "<answer>"`.',
        "Any failed check ends the wait at once, even while other checks are queued or running.",
        "A stop that asks the owner needs a recorded choice with `forge close --resolve`.",
        "Forge admits each worker round by machine capacity.",
        "Problems noted before accepted client sign-off no longer count towards these lines.",
        "A recorded result or merge frees the builder place even with an open coordinator session.",
        "Forge ignores a dropped fix whose checkout no longer exists.",
        "The next worker round gets those details.",
        "When .test_durations is the only conflict, work and close keep both JSON objects' entries",
        "Claude SDK workers get their helper roles and `general-purpose` through turn options only.",
        "To merge only an owner decision, put the exact record path and the intended change in Done when.",
        "Generated client CI on a `windows-*` runner wraps `forge test --change` in PowerShell.",
    ),
}


@pytest.fixture
def client_guides(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    return client, [client / host / "skills/forge/SKILL.md" for host in (".claude", ".codex")]


def test_3_delivered_guide_links_to_moved_rules(client_guides):
    _, guides = client_guides
    for guide in guides:
        text = guide.read_text("utf-8")
        guide_links = set()
        for page in (guide, *guide.parent.glob("*-reference.md"), guide.with_name("fde.md")):
            for link, anchor in re.findall(
                r"\]\(([^\s):#]+\.md)(?:#([^)]*))?\)", page.read_text("utf-8")
            ):
                if page == guide:
                    guide_links.add(link)
                target = page.parent / link
                assert target.is_file(), (page, link)
                if anchor:
                    headings = re.findall(r"^#{1,6} +(.+)$", target.read_text("utf-8"), re.M)
                    assert anchor in {
                        re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-")
                        for heading in headings
                    }, (page, link, anchor)
        assert '| "Close it" or "Land it" | See [Close and release checks](close-reference.md)' in text
        assert "## Merges and settings\n\nOpen [Merges and settings](settings-reference.md#merges-and-settings)" in text
        assert "## Discovery\n\nFind the problem before planning. Open [Discovery](fde.md)" in text
        for pointer in (
            "settings-reference.md#worker-models-and-routing",
            "run-reference.md#steering-a-codex-worker",
            "run-reference.md#keeping-work-moving",
            "run-reference.md#keep-ci-fast",
            "run-reference.md#hotspots",
            "plan-reference.md#planning-a-story",
            "plan-reference.md#app-constitution",
            "plan-reference.md#cold-read-findings",
        ):
            assert f"]({pointer})" in text
        guide_words = " ".join(text.split())
        assert 'never change it to `"agent"` or run `forge merge enable`' in guide_words
        for name, rules in MOVED.items():
            assert name in guide_links
            reference = " ".join((guide.parent / name).read_text("utf-8").split())
            for rule in rules:
                assert rule in reference
                assert rule not in guide_words


def test_5_delivered_working_style_and_mechanical_brief(repo, client_guides):
    client, guides = client_guides
    warnings = re.compile(r"\b(?:MUST|NEVER|ALWAYS|IMPORTANT|CRITICAL)\b|(?i:double-check|think carefully)")
    for guide in guides:
        text = guide.read_text("utf-8")
        section = text.split("## Start with `forge next`\n", 1)[1].split("\n## ", 1)[0]
        assert "### Working style" in section
        style = " ".join(section.split("### Working style", 1)[1].split())
        for rule in (
            # AGENTS.md now owns reply length for both hosts.
            "AGENTS.md",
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
        assert "--regression-of" in text and "--escape-kind" in text
        ref_text = (guide.parent / "run-reference.md").read_text("utf-8")
        assert "## Confirmed regressions" in ref_text
        assert "--regression-of" in ref_text and "--escape-kind" in ref_text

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
    assert "--regression-of" in brief and "--escape-kind" in brief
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
