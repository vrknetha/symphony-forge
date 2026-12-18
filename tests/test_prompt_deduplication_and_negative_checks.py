"""Pre-commit negative-test brief check, single-body repair reviews, and deduplicated cold reads."""
from __future__ import annotations

import pytest

from conftest import ROOT
from test_close import CLEAN, blocked, env, finding  # noqa: F401 -- pytest fixture
from test_codex_worker import sdk_data  # noqa: F401 -- pytest fixture
from test_phases import _flat
from test_readloop_rounds import FIRST, _setup
from test_short_brief import _mechanical, rendered_brief  # noqa: F401 -- pytest fixture
from test_story import DOC

STORY = "FIX-PROMPT-DEDUPLICATION"
NEGATIVE_TEST_CHECK = (
    "Before committing, run each new or changed test against pre-change code "
    "(or a reverted copy) and confirm it fails for the intended reason, then passes with it."
)


@pytest.mark.platform
def test_1_brief_includes_pre_commit_negative_test_check_within_byte_budget(rendered_brief):  # noqa: F811 -- pytest fixture
    template = ROOT / "src/forge/templates/brief.md"
    size = len(template.read_bytes())
    assert size <= 48_000, f"brief.md: {size:,} bytes exceeds the 48,000-byte limit"
    raw_brief = _mechanical(rendered_brief)
    rendered_size = len(raw_brief.encode("utf-8"))
    assert rendered_size <= 48_000, f"rendered brief: {rendered_size:,} bytes exceeds the 48,000-byte limit"
    assert NEGATIVE_TEST_CHECK in _flat(raw_brief)


def test_2_repair_review_renders_open_finding_body_once_and_keeps_identity_evidence(env):  # noqa: F811 -- pytest fixture
    item, where = env.start_task()
    open_body = "Unique open body: basket loses saved items on refresh."
    dismissed_body = "Unique dismissed body: owner chose account-only saving."
    advice_body = "Unique advice body: remove redundant helper step."

    open_blocker = {**finding("P1", "Saving drops the basket"), "body": f"Gain 4, Work 2, Harm 4\n{open_body}"}
    dismissed = {**finding("P1", "Saving requires an account"), "body": f"Gain 3, Work 2, Harm 3\n{dismissed_body}"}
    advice = {**finding("P2", "Simpler: remove the extra step"), "body": f"Gain 1, Work 1, Harm 1\n{advice_body}"}

    env.reviews(blocked(open_blocker, dismissed, advice), CLEAN)
    assert env.close(item).returncode == 1
    reason = "app.py:1 owner chose account-only saving"
    assert env.close(item, "--dismiss", "2", "--because", reason).returncode == 1

    env.commit(where, "app.py", "print('keep basket')\n", "Fix basket saving")
    assert env.close(item).returncode == 0

    prompt = env.prompt()
    settled_context, repair_section = prompt.split("## Repair review", 1)
    _, recheck_list = repair_section.split(
        "Open blocking findings from the previous round to recheck:", 1)

    # Open finding body appears exactly once in the entire prompt, inside the recheck list.
    assert prompt.count(open_body) == 1
    assert open_body in recheck_list
    assert open_body not in settled_context

    # Settled finding bodies are omitted from the repair-review prompt.
    assert dismissed_body not in prompt
    assert advice_body not in prompt

    # Reopen and settled identity evidence stay intact.
    assert f"1. P1 {open_blocker['title']} (app.py:1)" in settled_context
    assert (f"2. P1 {dismissed['title']} (app.py:1); dismissed because {reason}") in settled_context
    assert f"3. P2 {advice['title']} (app.py:1)" in settled_context
    assert f"- {dismissed['title']} (app.py): dismissed because {reason}" in settled_context
    assert f"- {advice['title']} (app.py): known: below the bar (live with)" in settled_context


@pytest.mark.platform
def test_3_cold_reads_omit_repeated_notes_and_dispositions_while_keeping_replacement_context(
        repo, monkeypatch, tmp_path, sdk_data):  # noqa: F811 -- pytest fixture
    repo.reader_sessions = {}
    try:
        reader = _setup(repo, monkeypatch, tmp_path, sdk_data, "codex")
        notes_marker = "Unique plan note marker: keep basket offline cache."
        doc_with_notes = DOC.rstrip() + f"\n\n## Notes\n\n- {notes_marker}\n"
        reader.doc.write_text(doc_with_notes, encoding="utf-8")

        # Round 1 (fresh): full doc carries ## Notes once; no repeated sections.
        reader.ok(f"1. {FIRST}\n")
        round1_prompt = reader.prompt()
        assert round1_prompt.count(notes_marker) == 1
        assert "Earlier rounds' notes and answers:" not in round1_prompt
        assert "The doc's Notes and decisions:" not in round1_prompt

        # Round 2 (continued): disposition appears once; no repeated sections.
        disposition_text = "keep because shoppers asked for it"
        reader.dispose(FIRST, disposition_text)
        reader.ok("2. Totals need tax.\n")
        assert reader.continued()
        round2_prompt = reader.prompt()
        assert round2_prompt.count(notes_marker) == 0
        assert round2_prompt.count(disposition_text) == 1
        assert "Earlier rounds' notes and answers:" not in round2_prompt
        assert "The doc's Notes and decisions:" not in round2_prompt

        # Round 3 (replacement after lost session): full doc + disposition once; no repeated sections.
        reader.dispose("Totals need tax.", "cut")
        reader.lose()
        reader.ok("No findings.\n")
        assert not reader.continued()
        round3_prompt = reader.prompt()
        assert "You are doing the one cold read" in round3_prompt
        assert round3_prompt.count(notes_marker) == 1
        assert round3_prompt.count(disposition_text) == 1
        assert "Earlier rounds' notes and answers:" not in round3_prompt
        assert "The doc's Notes and decisions:" not in round3_prompt
    finally:
        for session in repo.reader_sessions.values():
            session.close()
