"""The owner decides on review leftovers; workers keep repairing P0s until stuck.

Only Autoreview and the worker's model are faked. Real Forge commands own the
rounds, stops, recorded choices and Known issues on new clients. Legacy stop
records remain covered separately.
"""
import json

import pytest

from test_close import STORY_DOC, blocked, body, env  # noqa: F401
from test_fix_plan_reads_capped import _client as read_client
from test_readloop_gates import dispose_all, say
from test_setup import _fresh_client
from test_two_round_limit import client, known, note
from test_upgrade_command import unsynced_up
from test_worker import calls, install_claude
from test_story import DOC, new_story
from test_records import SPEC

STORY = "FORGE-ROUNDS-2"


def test_1_a_part_keeps_ordinary_findings_until_its_second_review(env):
    client(env, False)
    entry = note("P1", "Saving loses quantities")
    env.reviews(blocked(entry), blocked(entry))
    item, where = env.start_approved_task(STORY_DOC)
    first = env.close(item)
    assert first.returncode == 1 and entry["title"] in first.stderr
    assert "One more round, split or accept?" not in first.stderr
    env.commit(where, "app.py", "print('first repair')\n", "Repair saving")
    second = env.close(item)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "Named follow-up at the round limit" in second.stdout
    issues = known(env, where)
    assert issues[entry["title"]]["kept"] == "follow-up"
    assert len(env.review_calls()) == 2


@pytest.mark.parametrize("case", ["fix", "part", "new p0", "required"])
def test_2_a_serious_finding_stops_at_the_second_review_and_cannot_be_dismissed(env, case):
    client(env, False)
    path = env.repo.path / "forge.toml"
    env.commit(env.repo.path, "forge.toml", "auto_more_round = true\n" + path.read_text("utf-8"))
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_approved_task(STORY_DOC) if case == "part" else env.start_fix()
    critical = note("P0", "Saving deletes the basket")
    critical["body"] += "\nRaise: Functional"
    finding = note("P1", "Not done: The readme opens with a greeting") if case == "required" else critical
    env.reviews(blocked(finding))
    early = env.close(item)
    assert early.returncode == 1 and finding["title"] in early.stderr
    denied = env.close(item, "--dismiss", "1", "--because", "app.py:1 Already fixed")
    assert denied.returncode == 1 and "needs a repair or the owner's choice" in denied.stderr
    if case == "fix":
        log = install_claude(env.repo)
        worked = env.repo.forge("work", item)
        assert worked.returncode == 0, worked.stdout + worked.stderr
    env.commit(where, "app.py", "print('repair saving')\n", "Repair saving")
    if case == "new p0":
        finding = note("P0", "Reopening deletes the basket")
    env.reviews(blocked(finding))
    stopped = env.close(item)
    assert stopped.returncode == 1, stopped.stdout + stopped.stderr
    assert "One more round, split or accept?" in stopped.stderr
    assert finding["title"] in stopped.stdout and "Applied the owner's policy" not in stopped.stdout
    assert len(env.review_calls()) == 2
    if case == "fix":
        reason = "Repair basket saving once more"
        resolved = env.close(item, "--resolve", "more", "--reason", reason)
        assert resolved.returncode == 0, resolved.stdout + resolved.stderr
        worked = env.repo.forge("work", item)
        assert worked.returncode == 0, worked.stdout + worked.stderr
        _, extra_turn = calls(log)
        assert reason in extra_turn["brief"]
    if case == "part":
        log = install_claude(env.repo)
        split = env.close(item, "--resolve", "split", "--reason", "Fix basket deletion separately")
        assert split.returncode == 0, split.stdout + split.stderr
        worked = env.repo.forge("work", item)
        assert worked.returncode == 0, worked.stdout + worked.stderr
        brief = calls(log)[-1]["brief"]
        assert "Review findings to fix" not in brief
        ready = env.close(item)
        assert ready.returncode == 0 and "Ready:" in ready.stdout, ready.stdout + ready.stderr
        assert "Human touches: 1\n" in body(env.gh_calls("pr", "edit")[-1])


@pytest.mark.parametrize("target,case", [
    ("SHOP", "new low"), ("SHOP", "high once"), ("SHOP", "high twice"),
    ("invoices", "new assign"), ("invoices", "legacy high"), ("SHOP", "legacy high"),
    ("SHOP", "legacy low"),
    ("SHOP", "legacy repeat"),
])
def test_3_the_cold_read_limit_gives_high_harm_a_round_and_keeps_legacy_stops(
        repo, gh, tmp_path, target, case):
    read_client(repo, gh, tmp_path, case.startswith("legacy"))
    where = new_story(repo, "SHOP")
    if target == "SHOP":
        doc = where / "plans/SHOP.md"
        doc.write_text(DOC, encoding="utf-8")
    else:
        doc = where / "docs/specs/invoices.md"
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text(SPEC, encoding="utf-8")
        saved = repo.forge("spec", "save", target, cwd=where)
        assert saved.returncode == 0, saved.stdout + saved.stderr
    notes = doc.with_suffix(".read.md")
    first_harm = 5 if case == "high twice" else 2
    say(repo, f"1. Blocking: Recovery loses saved quantities.\n   Gain 4, Work 1, Harm {first_harm}\n")
    first = repo.forge("read", target, cwd=where)
    assert first.returncode == 0, first.stdout + first.stderr
    dispose_all(notes)

    second_harm = 2 if case in ("new low", "new assign", "legacy low", "legacy repeat") else 5
    title = ("Not fixed 1: Recovery still loses quantities" if case in ("new assign", "legacy repeat")
             else "Blocking: Saving deletes a different basket.")
    say(repo, f"1. {title}\n   Gain 4, Work 1, Harm {second_harm}\n")
    second = repo.forge("read", target, cwd=where)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "asks the owner" not in second.stdout + second.stderr
    if case == "legacy low":
        # This note held at the old bar but no longer holds in round two.
        notes.write_text(notes.read_text("utf-8").replace("read_bar: narrow\n", "")
                         .replace("passed: yes", "passed: no"), encoding="utf-8")
        before = notes.read_bytes()
        passed = repo.forge("read", target, cwd=where)
        assert passed.returncode == 0 and "Next: forge next" in passed.stdout
        assert notes.read_bytes() == before
        return
    if case == "legacy repeat":
        before = notes.read_text("utf-8").replace("read_bar: narrow\n", "").replace("passed: yes", "passed: no")
        before = before.replace("loop_choice: accept", "loop_choice:").replace(
            "loop_reason: round limit: builders must prove the open notes", "loop_reason:").replace(
            "   Disposition: keep - must prove all: add a test that proves it\n", "")
        notes.write_text(before, encoding="utf-8")
        shown = repo.forge("next", cwd=where)
        assert "Next: forge read SHOP" in shown.stdout
        passed = repo.forge("read", target, cwd=where)
        assert passed.returncode == 0 and "Next: forge next" in passed.stdout
        assert "keep - must prove all: add a test that proves it" in notes.read_text("utf-8")
        return
    if case in ("new low", "new assign", "high twice"):
        assert "Next: forge next" in second.stdout and "passed: yes" in notes.read_text("utf-8")
        if case == "new assign":
            assert "keep - round limit, no builders" in notes.read_text("utf-8")
        if case == "high twice":
            assert "keep - must prove all: add a test that proves it" in notes.read_text("utf-8")
        return

    assert "Wrote round 2" in second.stdout
    if case == "legacy high":
        # The old release left two consecutive high-harm rounds stopped for the owner.
        notes.write_text(notes.read_text("utf-8").replace("read_bar: narrow\n", "")
                         .replace("Harm 2", "Harm 5", 1), encoding="utf-8")
        before = notes.read_bytes()
        stopped = repo.forge("read", target, cwd=where)
        assert stopped.returncode == 1 and "asks the owner" in stopped.stderr
        assert "One more round, split or accept?" in stopped.stderr
        assert notes.read_bytes() == before
        shown = repo.forge("next", cwd=where)
        assert "One more round, split or accept?" in shown.stdout
        from test_close import answer_stop
        answer_stop(repo, target, "more", kind="read", cwd=where)
        chosen = repo.forge("read", target, "--resolve", "more", "--reason",
                            "The owner wants one more read", cwd=where)
        assert chosen.returncode == 0, chosen.stdout + chosen.stderr
        if target == "SHOP":
            state_path = where / ".factory/stories/SHOP/story.json"
            assert json.loads(state_path.read_text("utf-8"))["human_touches"] == 1
            notes.write_bytes(before)
            answer_stop(repo, target, "more", kind="read", cwd=where)
            replay = repo.forge("read", target, "--resolve", "more", "--reason",
                                "The owner wants one more read", cwd=where)
            assert replay.returncode == 0, replay.stdout + replay.stderr
            assert json.loads(state_path.read_text("utf-8"))["human_touches"] == 1

    dispose_all(notes)
    say(repo, "No findings.\n")
    third = repo.forge("read", target, cwd=where)
    assert third.returncode == 0, third.stdout + third.stderr
    assert "Round 3" in third.stdout
    calls_log = repo.bin / "claude-calls.jsonl"
    assert len(calls_log.read_text("utf-8").splitlines()) == 3


@pytest.mark.parametrize("adoption", ["new init"])
def test_4_clients_get_the_owner_decides_at_the_round_limit_guide(unsynced_up, adoption):
    up = unsynced_up
    client, initialized = _fresh_client(up.repo, up.env.gh, up.tmp)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    sentences = {
        "close-reference.md": (
            "Ordinary open findings become named follow-ups at the round limit.",
            "A coordinator cannot dismiss a P0 or required finding.",
            "Accept makes the open findings follow-ups in Known issues with the owner's reason.",
        ),
        "run-reference.md": (
            "When two rounds in a row leave close's tests failing or the same P0 open, `forge work` stops the item.",
        ),
        "plan-reference.md": (
            "New notes hold only at Harm 4 or 5, even in rare cases.",
            "At the cold-read round limit Forge assigns open notes to the builders as must-prove checks.",
        ),
    }
    for host in (".claude", ".codex"):
        for name, rules in sentences.items():
            guide = " ".join((client / host / "skills/forge" / name).read_text("utf-8").split())
            for rule in rules:
                assert rule in guide, (host, name, rule)
        assert "Left open after round" not in guide
        assert "Other open notes become follow-ups" not in guide
