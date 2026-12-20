"""New and previously adopted repos receive the coordinator's guide sections.

The shipped text is the delivery contract. Plugin tests own runtime behavior;
this check does not keep a second copy of the guide's wording.
"""
import shutil

import pytest

from conftest import ROOT
from test_setup import _fresh_client, _version

STORY = "FIX-TEST-AUDIT-FOLLOWUPS"


@pytest.fixture(params=["new"])
def guide_files(repo, gh, tmp_path, request):
    if request.param == "new":
        client, result = _fresh_client(repo, gh, tmp_path)
    else:
        shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", repo.path,
                        dirs_exist_ok=True)
        repo.git("checkout", "-q", "-b", "fix/mod-guide")
        config = (repo.path / "forge.toml").read_text(encoding="utf-8")
        repo.write("forge.toml", config.replace('version = "v1.2.2"',
                                               f'version = "{_version(repo)}"'))
        client, result = repo.path, repo.forge("sync")
    assert result.returncode == 0, result.stdout + result.stderr
    return [client / host / "skills/forge/SKILL.md"
            for host in (".claude", ".codex")]


@pytest.fixture
def guide(guide_files):
    return [path.read_text(encoding="utf-8") for path in guide_files]


def section(guide, heading):
    return guide.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0].strip()


def test_1_new_and_previously_adopted_repos_receive_the_mod_guide_sections(guide_files, guide):
    template = (ROOT / "src/forge/templates/skill.md").read_text(encoding="utf-8")
    for heading in ("The Forge pane", "Save decisions and ideas", "Planning a story"):
        expected = section(template, heading)
        assert expected, heading
        for shipped in guide:
            assert section(shipped, heading) == expected, heading
    # Previously chat could be the only record. The delivered prompt must now
    # name each durable home and how to question a new direction.
    decisions = section(template, "Save decisions and ideas")
    for contract in ("Understand each", "same turn", "never leave it only in chat",
                     "Grill new directions", "one question at a time", "recommendation first",
                     "plan's Notes", "forge close <item> --resolve", "--reason",
                     "standing rule or direction", "forge decision new <slug>",
                     "next fix", "one pull request per decision", "plans/ideas.md",
                     "short dated list", "forge start", "owner says later",
                     "saves discovery questions", "carries these entries into a new fix or story",
                     "Answered` line", "Both lines stay in the file",
                     "Remove a saved-for-later entry", "owner says to do it now"):
        assert contract in decisions, contract
    # Started stories now move through writing, reading and note answers in the
    # background. Keep the owner choices and approval boundary in both guides.
    plan_template = ROOT / "src/forge/templates/plan-reference.md"
    expected_plan = section(plan_template.read_text("utf-8"), "Planning a story")
    for path in guide_files:
        shipped_plan = path.with_name("plan-reference.md").read_text("utf-8")
        assert section(shipped_plan, "Planning a story") == expected_plan
    planning = " ".join(expected_plan.split())
    for contract in ("After a story starts, its runner writes the plan, cold-reads it",
                     "answers blocking notes and records choices in Notes",
                     "After the read passes, the runner sends one notice for the human to approve "
                     "the plan.",
                     "Forge never approves it.",
                     "Specs and decisions keep their manual cold-read and confirmation flow.",
                     "add the answer under the existing `Question for the owner` heading",
                     "commit the plan and story record together",
                     "At the cold-read round limit Forge assigns open notes to the builders as must-prove checks.",
                     "show the plan unchanged from its title through `## For the builders`, "
                     "along with the choices in Notes",
                     "In Claude Code, exit Plan Mode with that text as the plan.",
                     "In Codex, ask the owner to type the"):
        assert contract in planning, contract
