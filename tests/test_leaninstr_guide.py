"""Check the rules a new client receives and the planner's write prompt."""
import re

import pytest

from conftest import ROOT
from test_leaninstr_rules import _check_investigation
from test_short_guide import client_guides  # noqa: F401 -- reuse the init fixture

STORY = "FORGE-LEANINSTR-1"


@pytest.fixture
def instructions(client_guides):
    client, guides = client_guides
    agents = (client / "AGENTS.md").read_text("utf-8")
    return agents, [guide.read_text("utf-8") for guide in guides]


def test_13_bug_reports_require_consent(instructions):
    agents, guides = instructions
    for rules in (agents, *(g.split("## Reporting a Forge bug\n")[1].split("\n## ")[0] for g in guides)):
        report = " ".join(rules.lower().split())
        assert "tell the person" in report and "only after they agree" in report
        assert re.search(r"(leave out the repo's|no client) code, names, paths (and|or) secrets", report)
        assert "fill every" in report


def test_14_reply_detail_depends_on_the_next_action(instructions):
    agents, guides = instructions
    assert "what changed, what failed and what comes next" in agents
    assert "only if it changes the next action" in agents
    for text in (agents, *guides):
        assert not re.search(r"(reply in|start with) (one or two|three|[123]) lines|three plain lines", text, re.I)


def test_15_only_consequential_choices_need_the_owner(instructions):
    agents, guides = instructions
    rule = next((line for line in agents.splitlines() if "Ruling:" in line), "")
    for term in ("Ask only", "approved outcome", "authority", "risk", "one-way", "decide"):
        assert term in rule
    assert "ask which applies" not in agents
    for guide in guides:
        assert "Grill any request" not in guide and "Never wait for the answer" not in guide


def test_16_all_three_hosts_record_worker_questions(instructions):
    agents, guides = instructions
    for text in (agents, *guides, (ROOT / "AGENTS.md").read_text("utf-8")):
        question = next((line for line in text.splitlines() if "`Question:`" in line), "")
        for term in ("Claude Code", "Codex", "Antigravity", "record"):
            assert term in question
        assert "until a live check on 1.5.17" not in text


def test_17_coordinator_and_planner_investigate_within_scope(instructions):
    agents, guides = instructions
    write = (ROOT / "src/forge/templates/plan-run.md").read_text("utf-8").split("<!-- answer -->")[0]
    for prompt in (agents, write):
        _check_investigation(prompt)
    for guide in guides:
        style = guide.split("### Working style")[1].split("\n## ")[0]
        assert "AGENTS.md" in style and "test your assumptions" not in style.lower()


def test_18_signoff_follows_the_table_without_a_count(instructions):
    _, guides = instructions
    for guide in guides:
        section = guide.split("### Client questions for sign-off")[1].split("\n## ")[0].lower()
        assert "the topics in the table" in section and "| phone view |" in section
        assert not re.search(r"\b(twelve|thirteen|\d+) topics", section)
