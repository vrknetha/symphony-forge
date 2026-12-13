"""Check the instructions delivered by work, sync and close."""
import json

import pytest

from conftest import ROOT
from test_antigravity_build import install_agy
from test_close import blocked, env, finding  # noqa: F401 -- shared command fixture
from test_leaninstr_rules import _check_investigation
from test_short_brief import _mechanical, rendered_brief  # noqa: F401 -- shared command fixture
from test_worker import calls, install_claude

STORY = "FORGE-LEANINSTR-1"


def _configure(env, extra):
    repo = env.repo
    config = (repo.path / "forge.toml").read_text("utf-8")
    env.commit(repo.path, "forge.toml", config + extra)
    repo.git("push", "-q", "origin", "main")


def _work(env, item):
    log = install_claude(env.repo)
    worked = env.repo.forge("work", item)
    assert worked.returncode == 0, worked.stdout + worked.stderr
    return " ".join(calls(log)[-1]["brief"].split())


@pytest.mark.parametrize("sample", [True, False], ids=["sample", "end-to-end"])
def test_6_the_active_test_mode_agrees_with_builder_roles(env, sample):
    repo = env.repo
    _configure(env, 'repo = "client"\nstage = "prototype"\nsample_data = ' + str(sample).lower() + "\n")
    item, where = env.start_fix(allow_large="Prototype before sign-off")
    brief = _work(env, item)
    assert "This round's test mode" in brief and "Tests first" not in brief
    if sample:
        assert "walk each demo step in a browser" in brief
        assert "Do not add or run automated tests or CI" in brief
        assert "runs CI on every platform" not in brief and "Add every test" not in brief
    else:
        assert "forge test --round" in brief and "must fail on the code before the fix" in brief
        assert "end-to-end test through the real entry point" in brief
    synced = repo.forge("sync", cwd=where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    for role in ("tester", "refactorer"):
        rules = (where / ".claude/agents" / f"{role}.md").read_text("utf-8")
        assert "Follow the brief's test mode" in rules and "test first" not in rules
        if role == "refactorer":
            assert "pass unchanged" in rules


def test_7_the_builder_gets_one_ask_or_decide_rule(rendered_brief, repo):
    brief = _mechanical(rendered_brief)
    standards = (repo.path / ".codex/skills/forge/standards.md").read_text("utf-8")
    for text in (brief, standards):
        rule = " ".join(text.split())
        assert "Ask only when the answer changes the approved outcome, authority, risk or a one-way step" in rule
        assert "Otherwise decide" in rule and "Ruling:" in rule and "continue" in rule
        assert "do not guess and do not stop" not in rule


def test_8_builders_supply_evidence_and_get_no_three_check_limit(env):
    _configure(env, 'repo = "client"\nstage = "prototype"\n')
    item, _ = env.start_fix(allow_large="Prototype before sign-off")
    # Block close before the first worker session so it gets the full fix-round guidance.
    env.reviews(blocked(finding("P0", "Demo loses saved data")))
    closed = env.close(item)
    assert closed.returncode == 1, closed.stdout + closed.stderr
    brief = _work(env, item)
    assert "## Fix round" in brief and "P0 Demo loses saved data" in brief
    assert "Prototype proof" in brief and "Light reviews check only" not in brief
    assert "Never dismiss a finding yourself" in brief and "file:line evidence" in brief
    assert "Only the human dismisses" not in brief


@pytest.mark.platform
def test_9_a_builder_must_trace_the_cause_and_check_every_affected_path(env):
    item, _ = env.start_fix()
    brief = _work(env, item)
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    review = " ".join(env.prompt().split())
    for prompt in (brief, review):
        assert "shared function" not in prompt
    assert "Find the cause with evidence" in brief and "fix it where it lives" in brief
    assert "Check every affected path" in brief and "Show that each passes" in brief
    assert "callers, callees, config, schemas and tests" in brief
    assert "Which other paths share the same cause?" in review and "repair covers them" in review


def test_10_antigravity_uses_the_frontend_standards_and_only_available_roles(env, monkeypatch):
    _configure(env, 'reviews = "antigravity"\n')
    item, _ = env.start_fix(fix_kind="ui", worker="claude")
    brief = _work(env, item)
    assert "Codex, Claude and Antigravity" in brief and "Forge records it" in brief
    assert "Use roles only where the host ships them" in brief
    log = install_agy(env.repo, monkeypatch)
    fixture = ROOT / "tests/fixtures/autoreview-cde3fcb2/scripts/autoreview"
    monkeypatch.setenv("AUTOREVIEW", str(fixture))
    monkeypatch.setenv("STUB_AGY_REVIEW", json.dumps({
        "review_completion": "complete", "overall_correctness": "patch is correct",
        "overall_explanation": "The greeting works.", "overall_confidence": 1, "findings": [],
    }))
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    review = next(row["params"]["prompt"][0]["text"] for row in calls(log)
                  if row.get("method") == "session/prompt")
    for prompt in (brief, review):
        assert "Follow the design-skill rules in the Frontend section of the standards page" in prompt
        assert "Use impeccable for layout and copy" not in prompt


def test_11_builders_investigate_within_scope(rendered_brief, repo):
    # _check_investigation asserts the same contract for each delivered prompt.
    _check_investigation(_mechanical(rendered_brief))
    for role in ("worker", "fixer", "debugger"):
        _check_investigation((repo.path / ".claude/agents" / f"{role}.md").read_text("utf-8"))
