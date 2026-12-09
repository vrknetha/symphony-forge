"""Every stop question shows the open notes as one table ranked by score, and the guide carries
the table rule and the coordinator's rule.

Runs the real close, read, next and sync commands on a repo made by forge init. Only Autoreview,
the reader and GitHub are stubbed; they write the scored findings and notes.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from test_close import env  # noqa: F401 (env is a fixture)
from test_score_bar import CASES, _client_on_this_release, _round, _says
from test_score_notes import _scored
from test_story import DOC, new_story

STORY = "FORGE-SCORE-1"
HEAD = ["| # | Problem, for whom | Gain | Work | Harm | Proposed |", "|---|---|---|---|---|---|"]


def _table(text: str) -> list[str]:
    # History includes settled findings; this test owns the open-note decision table.
    lines = text.splitlines()
    if HEAD[0] not in lines:
        return []
    start = lines.index(HEAD[0])
    end = next((n for n in range(start, len(lines)) if not lines[n].startswith("|")), len(lines))
    return lines[start:end]


@pytest.mark.parametrize("case", CASES)
def test_5_stop_questions_rank_open_notes_in_one_table(env, tmp_path, case):
    _client_on_this_release(env, tmp_path, case)
    repo = env.repo

    # The guide arrives with the table rule, the coordinator's rule and the stop rule, and without the old rules.
    for host in (".claude", ".codex"):
        folder = repo.path / host / "skills/forge"
        run = (folder / "run-reference.md").read_text("utf-8")
        guide = " ".join(((folder / "SKILL.md").read_text("utf-8") + "\n" + run).split())
        assert "shows the open notes as one table ranked by score" in guide
        # The owner now decides at both the second-round ask and the hard stop.
        assert "The owner decides" in guide
        assert "settle it yourself" not in guide
        assert "never a dismissal for being unnecessary, rare or low value" not in guide
        assert "whatever files they were in" not in guide

    # Only the findings that still block appear in the ranked owner question.
    item, where = env.start_fix()
    found = lambda title, scores, number, who="": _scored(  # noqa: E731
        "P1", title, f"{scores}\nRaise: Functional.{who}", f"docs/{number}.md")
    findings = (
           found("Other shells", "Gain 3, Work 4, Harm 3", 3, " Fish users get no prompt."),
           found("Saving drops the basket", "Gain 3, Work 2, Harm 2", 4, " Returning shoppers lose it."),
           found("Checkout hides receipts", "Gain 4, Work 2, Harm 4", 5, " Buyers cannot find receipts."),
           found("The label is long", "Gain 2, Work 1, Harm 1", 6, " Readers squint."),
           found("Prices round down", "Gain 4, Work 1, Harm 2", 7, " Sellers lose cents."),
           found("Search skips accents", "Gain 3, Work 1, Harm 2", 8, " Shoppers abroad miss items."),
           found("Coupons stack", "Gain 5, Work 2, Harm 3", 9, " Shops lose money."),
           _scored("P0", "Checkout never opens", "Gain 5, Work 1, Harm 5\nRaise: Functional. Buyers cannot pay.",
                   "app.py"))
    _round(env, item, where, 1, *findings)
    _round(env, item, where, 2, *findings)
    rows = [*HEAD,
            "| 8 | Checkout never opens: buyers cannot pay. | 5 | 1 | 5 | fix now |",
            "| 3 | Checkout hides receipts: buyers cannot find receipts. | 4 | 2 | 4 | fix now |",
            "| 7 | Coupons stack: shops lose money. | 5 | 2 | 3 | fix now |"]
    # Repeating close holds the same owner question without another review round.
    stop = env.close(item).stderr
    assert _table(stop) == rows, stop
    assert "One more round, split or accept?" in stop.split(rows[-1], 1)[1]
    assert ("Ask the human to choose one more round, split or accept the remaining findings, in these words:"
            in stop and "settle it yourself" not in stop)
    assert "\n".join(rows) in repo.forge("next").stdout

    # A stop with a finding saved before scores and a scored one: every open finding is a plain
    # line, never a partial table.
    old = {"commit": "0" * 40, "status": "blocked", "dismissals": [], "blocking_level": "P1",
           "findings": [{"priority": "P1", "title": "Saved serious finding", "body": "Evidence",
                         "file": "app.py", "line": 1},
                        {"priority": "P1", "title": "Scored finding", "body": "Gain 4, Work 1, Harm 2\nEvidence",
                         "file": "app.py", "line": 2, "gain": 4, "work": 1, "harm": 2}]}
    env.start("old-stop", "fix/old-stop", ".factory/fixes/old-stop.json",
              {"kind": "fix", "why": "Old stop", "done_when": "It stops", "review": old,
               "stop": {"file": "app.py", "at": datetime.now(timezone.utc).isoformat()}}, {"app.py": "x = 1\n"})
    said = repo.forge("next").stdout
    assert ("It still has these problems:\n- Saved serious finding: evidence\n"
            "- Scored finding: evidence\nOne more round") in said, said

    # A read loop stops: its blocking notes in the same ranked table, numbered as the read notes number them.
    def read_two(key: str, last: str):
        shop = new_story(repo, key)
        (shop / "plans" / f"{key}.md").write_text(DOC, encoding="utf-8")
        # Recreate a pre-upgrade high-harm stop from a round that got extra time.
        for number in (1, 2):
            scores = ("   Gain 4, Work 1, Harm 2\n" if number == 1 else
                      "   Gain 4, Work 1, Harm 1\n" if key == "SHOP" else "")
            label = "Blocking:" if number == 1 else "Not fixed 1:"
            _says(repo, f"1. {label} Gap {number}.\n   Raise: Not done. Builders guess the limit.\n"
                  + scores + (last if number == 2 else ""))
            read = repo.forge("read", key)
            if number < 2:
                notes = shop / "plans" / f"{key}.read.md"
                notes.write_text(notes.read_text("utf-8").rstrip() + "\n   Disposition: keep - fine\n", encoding="utf-8")
        assert read.returncode == 0, read.stdout + read.stderr
        notes.write_text(notes.read_text("utf-8").replace("read_bar: narrow\n", "").replace(
            "Gain 4, Work 1, Harm 2", "Gain 4, Work 1, Harm 4", 1), encoding="utf-8")
        read = repo.forge("read", key)
        assert read.returncode == 1, read.stdout + read.stderr
        return shop, read.stderr

    note = lambda n, title, scores: f"{n}. Blocking: {title}.\n   Raise: Not done. Shoppers notice.\n   {scores}\n"  # noqa: E731
    shop, stop = read_two("SHOP", note(2, "Saved baskets vanish", "Gain 4, Work 2, Harm 4")
                            + note(3, "Totals drift", "Gain 5, Work 1, Harm 4")
                            + note(4, "Sorting is random", "Gain 3, Work 1, Harm 2")
                            + note(5, "Names are cut", "Gain 4, Work 2, Harm 4")
                            + note(6, "Dates are local", "Gain 3, Work 2, Harm 1"))
    rows = [*HEAD,
            "| 4 | Totals drift: shoppers notice. | 5 | 1 | 4 | fix now |",
            "| 3 | Saved baskets vanish: shoppers notice. | 4 | 2 | 4 | fix now |",
            "| 6 | Names are cut: shoppers notice. | 4 | 2 | 4 | fix now |",
            "| 2 | Not fixed 1: Gap 2: builders guess the limit. | 4 | 1 | 1 | fix this round |"]
    assert _table(stop) == rows, stop
    assert "\n".join(rows) in repo.forge("next", cwd=shop).stdout
    # Low-Harm Gain 3 notes now settle as follow-ups, so they leave the open-note table.
    notes = (shop / "plans/SHOP.read.md").read_text("utf-8")
    assert "Sorting is random" in notes and "Dates are local" in notes
    assert notes.count("Disposition: keep - below the bar (follow-up)") == 2

    # A read note without scores beside a scored one: the read stop lists every note as a plain line.
    _, stop = read_two("BAKE", note(2, "Totals drift", "Gain 5, Work 1, Harm 4"))
    assert ("It still has these problems:\n- Not fixed 1: Gap 2: builders guess the limit.\n"
            "- Totals drift: shoppers notice.\nOne more round") in stop, stop
    assert not _table(stop)
