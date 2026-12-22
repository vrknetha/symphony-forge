"""Word budgets and topic routing at the worker's delivered brief."""
import json
import re
from pathlib import Path

import pytest

from test_app_constitution import _fixture_git
from test_setup import _fresh_client
from test_task import DOC, story
from test_worker import ROOT, calls, install_claude

STORY = "FORGE-GUIDECUT-2"
ALWAYS_WORDS = 4_500
PREVIOUS_MECHANICAL_BRIEF = 8_729  # Same stub and fix at 1e6661b73.
CUT = 3_000

TOPICS = {
    "starter-feature": "The fixed list, Python.",
    "agent-tools": "A feature's resources come from",
    "screens": "Close also refuses a changed UI file that animates all properties",
    "database": "Every migration must work with the previous release",
}


@pytest.fixture
def rendered_brief(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    signoff = "docs/decisions/0001-client-signoff.md"
    repo.write(signoff, "---\nstatus: accepted\n---\n\n# Client sign-off\n")
    config = client / "forge.toml"
    config.write_text(re.sub(r'^workers = ".*"$', 'workers = "claude"',
                             config.read_text("utf-8"), flags=re.M), encoding="utf-8")
    repo.git("add", signoff, "forge.toml")
    _fixture_git(repo, tmp_path, "commit", "-q", "-m", "Sign off and use the stub worker")
    _fixture_git(repo, tmp_path, "push", "-q", "origin", "main")
    log = install_claude(repo)

    def run(item, *start, task_part=False):
        started = repo.forge(*start)
        assert started.returncode == 0, started.stdout + started.stderr
        folder = (client.parent / f"client-{item.replace('/', '-')}" if task_part else
                  Path(re.search(r" in (.+)\n", started.stdout)[1]))
        if not task_part:
            # Declare a unique scope so file-queue ordering lets unrelated brief checks run in sequence.
            record = folder / f".factory/fixes/{item}.json"
            record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{item}.txt"]}), "utf-8")
        before = len(calls(log))
        worked = repo.forge("work", item, cwd=folder)
        assert worked.returncode == 0, worked.stdout + worked.stderr
        received = calls(log)[before:]
        assert received, item
        return received[-1]["brief"]

    return run


def _mechanical(render):
    return render("shorten-status-labels", "fix", "start", "Shorten status labels", "--done",
                  "Status labels are shorter", "--kind", "mechanical")


@pytest.mark.platform
def test_2_brief_fits_both_word_budgets(rendered_brief):
    brief = _mechanical(rendered_brief)
    rendered_words = len(brief.split())
    assert rendered_words <= PREVIOUS_MECHANICAL_BRIEF - CUT, rendered_words
    assert "Every `Not done:` finding blocks a fix" in brief
    assert "For a story task, `Not done` blocks" not in brief

    template = (ROOT / "src/forge/templates/brief.md").read_text(encoding="utf-8")
    front = template.split("<!-- prototype-proof -->\n", 1)[0]
    always = re.sub(r"<!-- if [\w-]+ -->\n.*?<!-- end -->\n", "", front, flags=re.S)
    always_words = len(always.split())
    assert always_words <= ALWAYS_WORDS, always_words


@pytest.mark.platform
def test_4_worker_gets_guidance_for_relevant_topics(repo, rendered_brief):
    render = rendered_brief
    plain = _mechanical(render)
    assert not [topic for topic, rule in TOPICS.items() if rule in plain]
    assert ".codex/skills/database/SKILL.md" in plain
    for rule in ("Four principles govern every change.", "Is it needed at all?",
                 "Add work only when F x H", "Choose the simplest option.",
                 "Forge does the right thing by default",
                 "Data rule: the table, every row in it and the feature's existing change history stay",
                 "RetryKeys.once"):
        assert rule in plain, rule

    untyped = render("shorten-status-messages", "fix", "start", "Shorten status messages",
                     "--done", "Status messages are shorter")
    assert not [topic for topic, rule in TOPICS.items() if rule not in untyped]

    for item, why, done, kind, topic in (
        ("update-storage", "Update storage", "The migration preserves existing records",
         "mechanical", "database"),
        ("describe-the-mcp-tool", "Describe the MCP tool", "Its help text is clear",
         "mechanical", "agent-tools"),
        ("shorten-headings", "Shorten headings", "Headings are shorter", "ui", "screens"),
        ("check-browser-labels", "Check browser labels", "A Playwright test verifies the labels",
         "mechanical", "screens"),
    ):
        brief = render(item, "fix", "start", why, "--done", done, "--kind", kind)
        assert {name for name, rule in TOPICS.items() if rule in brief} == {topic}

    doc = (DOC.replace("The board's routes | 1", "Run forge task feature | 1")
           .replace("`src/**/routes/*`", "`routes.py`")
           .replace("`web/help.py`", "`apps/persistence/models.py`"))
    story(repo, doc=doc, approved=doc)
    brief = render("BOARD/ROUTES", "task", "start", "BOARD/ROUTES", task_part=True)
    assert {name for name, rule in TOPICS.items() if rule in brief} == {"starter-feature"}
    scoped = render("BOARD/HELP", "task", "start", "BOARD/HELP", task_part=True)
    assert {name for name, rule in TOPICS.items() if rule in scoped} == {"database"}
