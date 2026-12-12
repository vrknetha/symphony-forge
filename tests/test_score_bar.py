"""The bar decides what holds work; settled notes stay settled; loops stop by the bar and by area.

Runs the real close, work, read, next and sign-off commands on a repo made by forge init. Only
Autoreview, the reader, the worker, GitHub and the clock are stubbed; the stubs write the scored
findings and notes.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

import conftest
from conftest import _install
from test_close import CLEAN, GREEN, STORY_DOC, blocked, body, env  # noqa: F401 (env is a fixture)
from test_proto_signoff import SOL_HIGH, _client, _decision
from test_score_notes import _client_repo, _scored
from test_story import DOC, READER, new_story
from test_worker import calls, install_claude

STORY = "FORGE-SCORE-1"
CASES = ["init"]
HEAD = ["| # | Problem, for whom | Gain | Work | Harm | Proposed |", "|---|---|---|---|---|---|"]


def _client_on_this_release(env, tmp_path, case: str) -> None:
    _client_repo(env, tmp_path, False)
    env.checks(GREEN)  # init's branch-protection answers must not stand in for CI's


def _findings_in(brief: str) -> str:
    return brief.split("### Open serious findings", 1)[1].split("### Failing checks", 1)[0]


def _says(repo, text: str) -> None:
    _install(repo.bin, "claude", READER.format(python=sys.executable))
    (repo.bin / "claude-says.md").write_text(text, encoding="utf-8")


def _read_prompt(repo) -> str:
    return json.loads((repo.bin / "claude-calls.jsonl").read_text("utf-8").splitlines()[-1])["prompt"]


@pytest.mark.parametrize("case", [*CASES, "sign-off"])
def test_2_only_notes_at_the_bar_hold_work_and_the_rest_are_listed(env, tmp_path, monkeypatch, case):
    repo = env.repo
    if case == "sign-off":
        (tmp_path / "sign-off").mkdir()
        fix, answers, queue = _client(repo, tmp_path / "sign-off", monkeypatch)
        _decision(fix, answers)
        p2_finding = {"say": SOL_HIGH, "report": {"review_status": "findings", "findings": [
            _scored("P2", "The demo loses its basket", "Gain 5, Work 1, Harm 1\nRaise: Functional")]}}
        # Only the product review runs now; its first result must be the scored finding.
        queue.write_text(json.dumps([p2_finding]))
        refused = repo.forge("decision", "accept", "client-signoff", "--by", "Ravi", cwd=fix)
        assert refused.returncode == 1
        assert "found a blocking issue: The demo loses its basket" in refused.stderr
        queue.write_text(json.dumps([{"say": SOL_HIGH, "report": {"review_status": "findings", "findings": [
            _scored("P1", "The demo title is long", "Gain 2, Work 1, Harm 1\nRaise: Functional")]}}]))
        passed = repo.forge("decision", "accept", "client-signoff", "--by", "Ravi", cwd=fix)
        assert passed.returncode == 0, passed.stdout + passed.stderr
        return
    env.use_local_tests()
    _client_on_this_release(env, tmp_path, case)

    # Read persists one example of each below-bar outcome.
    _says(repo, "1. Blocking: The title could be shorter.\n   Raise: Plan gap\n   Gain 2, Work 1, Harm 1\n"
                "2. Blocking: A rare path lacks a test.\n   Raise: Plan gap\n   Gain 3, Work 1, Harm 1\n")
    shop = new_story(repo, "SHOP")
    (shop / "plans/SHOP.md").write_text(DOC, encoding="utf-8")
    read = repo.forge("read", "SHOP")
    assert read.returncode == 0, read.stdout + read.stderr
    notes = (shop / "plans/SHOP.read.md").read_text("utf-8")
    assert "passed: yes\n" in notes
    assert "   Gain 2, Work 1, Harm 1\n   Disposition: keep - below the bar (live with)\n" in notes
    assert "   Gain 3, Work 1, Harm 1\n   Disposition: keep - below the bar (follow-up)\n" in notes

    # A finding saved before scores still holds work by its priority, until its next round.
    old = {"commit": repo.git("rev-parse", "HEAD"), "status": "blocked", "dismissals": [], "blocking_level": "P1",
           "findings": [{"priority": "P1", "title": "Saved serious finding", "body": "Evidence",
                         "file": "app.py", "line": 1},
                        {"priority": "P3", "title": "Saved advice", "body": "Evidence",
                         "file": "app.py", "line": 1}]}
    log = install_claude(repo)
    if case != "init":
        item, where = env.start_fix(review=old)
        assert repo.forge("work", item).returncode == 0
        brief = _findings_in(calls(log)[-1]["brief"])
        assert "Saved serious finding" in brief and "Saved advice" not in brief

    # A story part keeps one repair round before its owner review stop.
    (shop / "plans/SHOP.md").write_text(STORY_DOC, encoding="utf-8")
    _says(repo, "No findings.\n")
    assert repo.forge("read", "SHOP").returncode == 0
    where = _approve(env, STORY_DOC, f"core.hooksPath={tmp_path / 'no-hooks'}")
    item = "SHOP/T1"
    env.commit(where, "app.py", "print('hello')\n",
               "Save a basket\n\nProof list:\n- 1: check: A shopper can save a basket.")
    log = install_claude(repo)

    # Stop and fix-this-round scores hold, regardless of the reviewer's priority.
    held = [("Saving loses the note", 3, 2, 3),
            ("The main path cannot finish", 5, 5, 1)]
    for n, _ in enumerate(held):
        env.commit(where, f"docs/held-{n}.md", f"# Held case {n}\n")
    env.reviews(blocked(*[
        _scored("P2", title, f"Gain {gain}, Work {work}, Harm {harm}\nRaise: Functional", f"docs/held-{n}.md")
        for n, (title, gain, work, harm) in enumerate(held)],
                        _scored("P1", "The button label is long", "Gain 2, Work 1, Harm 1\nRaise: Functional")))
    closed = env.close(item)
    assert closed.returncode == 1, closed.stdout + closed.stderr
    assert "The review left serious findings open" in closed.stderr
    first_review = body(env.gh_calls("pr", "edit")[-1])
    lived_text = first_review.split("Lived with:", 1)[1].split("</details>", 1)[0]
    assert "The button label is long" in lived_text
    assert "Gain 2, Work 1, Harm 1" in lived_text
    assert repo.forge("work", item).returncode == 0
    brief = _findings_in(calls(log)[-1]["brief"])
    assert all(title in brief for title, *_ in held)
    assert "The button label is long" not in brief

    # Close reports both below-bar outcomes with their scores.
    followed = [("The rare path lacks a test", 3, 1, 1)]
    lived = [("Old baskets show a stale total", 2, 1, 1)]
    env.commit(where, "app.py", "print('saved the note')\n")
    for n, _ in enumerate([*followed, *lived]):
        env.commit(where, f"docs/below-{n}.md", f"# Advice case {n}\n")
    env.reviews(blocked(*[
        _scored("P1", title, f"Gain {gain}, Work {work}, Harm {harm}\nRaise: Functional", f"docs/below-{n}.md")
        for n, (title, gain, work, harm) in enumerate([*followed, *lived])]))
    ready = env.close(item)
    assert ready.returncode == 0, ready.stdout + ready.stderr
    assert "Ready:" in ready.stdout
    text = body(env.gh_calls("pr", "edit")[-1])
    follow_text = text.split("Follow-ups:", 1)[1].split("</details>", 1)[0].split("Lived with:", 1)[0]
    for title, gain, work, harm in [*followed, *lived]:
        assert title in follow_text and f"Gain {gain}, Work {work}, Harm {harm}" in follow_text


def _approve(env, doc: str, no_hooks: str) -> Path:
    """Approve story SHOP's doc, whose read already passed, then start its first part."""
    repo = env.repo
    plan = {"plan": doc, "isAgent": False, "filePath": "/plans/plan.md"}
    payload = conftest._payload("PostToolUse", repo.path, "ExitPlanMode", {"plan": doc}, plan)
    approved = repo.forge("hook", "approval", input=json.dumps(payload))
    assert approved.returncode == 0, approved.stdout + approved.stderr
    repo.git("merge", "-q", "--ff-only", "story/SHOP")
    repo.git("-c", no_hooks, "push", "-q", "origin", "main")
    started = repo.forge("task", "start", "SHOP/T1")
    assert started.returncode == 0, started.stdout + started.stderr
    return Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])


@pytest.mark.parametrize("case", CASES)
def test_3_settled_notes_reach_later_reads_and_reviews_as_known(env, tmp_path, case):
    repo = env.repo
    _client_on_this_release(env, tmp_path, case)
    repo.write("docs/decisions/0001-client-signoff.md",
               '---\nstatus: accepted\nconfirmed_by: "A Client"\n---\n\n# The client signed off\n')
    no_hooks = f"core.hooksPath={tmp_path / 'no-hooks'}"
    repo.git("add", "-A")
    repo.git("-c", no_hooks, "commit", "-qm", "Sign-off")
    repo.git("-c", no_hooks, "push", "-q", "origin", "main")
    # Gain 4 keeps these settled-note cases at the bar now that low-Harm Gain 3 follows up.
    _says(repo, "1. Blocking: Sign-in is out of scope.\n   Raise: Plan gap\n   Gain 4, Work 1, Harm 1\n"
                "2. Blocking: The title could be shorter.\n   Raise: Plan gap\n   Gain 2, Work 1, Harm 1\n")
    shop = new_story(repo, "SHOP")
    (shop / "plans/SHOP.md").write_text(STORY_DOC, encoding="utf-8")
    assert repo.forge("read", "SHOP").returncode == 0
    notes = shop / "plans/SHOP.read.md"
    text = notes.read_text("utf-8")
    assert "passed: no\n" in text
    notes.write_text(text.replace("Harm 1\n2.", "Harm 1\n   Disposition: keep - sign-in is out of scope\n2.", 1),
                     encoding="utf-8")
    # A non-blocking round-two note is also retained in the next reader's context.
    (repo.bin / "claude-says.md").write_text(
        "3. Blocking: Saving needs a button.\n   Raise: Plan gap\n   Gain 4, Work 1, Harm 1\n", encoding="utf-8")
    read = repo.forge("read", "SHOP")
    assert read.returncode == 0 and "Next: forge next" in read.stdout
    notes.write_text(notes.read_text("utf-8").rstrip() +
                     "\n   Disposition: keep - saving already has a button\n", encoding="utf-8")
    (repo.bin / "claude-says.md").write_text("No findings.\n", encoding="utf-8")
    assert repo.forge("read", "SHOP").returncode == 0
    settled = _read_prompt(repo).split("each with its scores and its disposition:", 1)[1].split("For a story,", 1)[0]
    assert "Sign-in is out of scope" in settled and "The title could be shorter" in settled
    assert "Saving needs a button" in settled
    assert "below the bar (live with)" in settled

    where = _approve(env, STORY_DOC, no_hooks)
    env.commit(where, "app.py", "print('saved')\n")
    env.reviews(blocked(_scored("P2", "Label wording", "Gain 2, Work 1, Harm 1\nRaise: Functional"),
                        _scored("P2", "Button colour", "Gain 2, Work 1, Harm 1\nRaise: Functional")))
    assert env.close("SHOP/T1").returncode == 0
    assert env.close("SHOP/T1", "--dismiss", "2", "--because", "app.py:1 the colour is set").returncode == 0
    known = env.prompt().split("## Known and accepted", 1)[1].split("##", 1)[0]
    assert "Sign-in is out of scope" in known and "The title could be shorter" in known

    # The part's second review stops for a P0 and records ordinary findings as follow-ups.
    env.commit(where, "app.py", "print('saved twice')\n")
    env.reviews(blocked(_scored("P0", "Saving drops the basket", "Gain 5, Work 1, Harm 5\nRaise: Functional\n"
                        "Case: normal use - Saving deletes the basket."),
                        _scored("P1", "Saving skips the coupon", "Gain 4, Work 1, Harm 2\nRaise: Functional"),
                        _scored("P2", "Label spacing", "Gain 2, Work 1, Harm 1\nRaise: Functional")))
    stopped = env.close("SHOP/T1")
    assert stopped.returncode == 1 and "Ask the human" in stopped.stderr
    assert "settle it yourself" not in stopped.stderr
    known = env.prompt().split("## Known and accepted", 1)[1].split("##", 1)[0]
    assert "Label wording (app.py): known: below the bar (live with); Gain 2, Work 1, Harm 1" in known
    assert "Button colour (app.py): dismissed because app.py:1 the colour is set; Gain 2, Work 1, Harm 1" in known
    # An item saved before the known list: the owner's accept rebuilds it from every saved round.
    path = ".factory/stories/SHOP/tasks/T1.json"
    state = json.loads((where / path).read_text("utf-8"))
    state.pop("known")
    env.commit(where, path, json.dumps(state), "Rounds saved before the known list")
    accepted = env.close("SHOP/T1", "--resolve", "accept", "--reason", "The owner lives with these")
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr

    env.commit(where, "app.py", "print('saved again')\n")
    env.reviews(blocked(_scored("P1", "Saving drops the basket", "Gain 4, Work 2, Harm 1\nRaise: Functional")))
    again = env.close("SHOP/T1")
    assert again.returncode == 0, again.stdout + again.stderr
    assert "Ready:" in again.stdout
    known = env.prompt().split("## Known and accepted", 1)[1].split("##", 1)[0]
    assert "Saving drops the basket (app.py): accepted by the owner" in known
    assert "Sign-in is out of scope" in known
    # Every earlier round's finding is listed, the accepted ones with the owner's reason.
    assert ("Label spacing (app.py): accepted by the owner: Human accepted the remaining finding: "
            "The owner lives with these") in known
    assert "Label wording (app.py): known: below the bar (live with)" in known
    # It stays known in every later review, after the repeat that was dismissed as settled.
    env.commit(where, "app.py", "print('saved three times')\n")
    env.reviews(CLEAN)
    assert env.close("SHOP/T1").returncode == 0
    known = env.prompt().split("## Known and accepted", 1)[1].split("##", 1)[0]
    assert "Saving drops the basket (app.py): accepted by the owner" in known
    assert "Label wording (app.py): known: below the bar (live with)" in known


def _round(env, item, where, number, *findings, code=1):
    env.commit(where, "app.py", f"print({number})\n")
    # Every finding names this round's own edits, not a canned report over absent code.
    for entry in findings:
        location = entry["code_location"]
        path, line = location["file_path"], location["line"]
        lines = (where / path).read_text("utf-8").splitlines() if (where / path).exists() else []
        lines.extend([""] * max(0, line - len(lines)))
        lines[line - 1] += f"  # review round {number}"
        env.commit(where, path, "\n".join(lines) + "\n")
    env.reviews(blocked(*findings) if findings else CLEAN)
    result = env.close(item)
    assert result.returncode == code, result.stdout + result.stderr
    return result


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
    found = lambda title, scores, number, who="": _scored(  # noqa: E731 # local score fixture shorthand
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

    note = lambda n, title, scores: f"{n}. Blocking: {title}.\n   Raise: Not done. Shoppers notice.\n   {scores}\n"  # noqa: E731 # preserve the review-note fixture format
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
