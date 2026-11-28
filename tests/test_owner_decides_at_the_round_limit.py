"""The owner decides on review leftovers; workers keep repairing P0s until stuck.

Only Autoreview and the worker's model are faked. Real Forge commands own the
rounds, stops, recorded choices and Known issues on new and upgraded clients.
"""
import json

import pytest

from test_close import STORY_DOC, blocked, env  # noqa: F401
from test_fix_plan_reads_capped import _client as read_client
from test_readloop_gates import dispose_all, say
from test_setup import _fresh_client
from test_two_round_limit import client, known, note
from test_upgrade_command import _repo_adopted_on_the_previous_release, unsynced_up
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


@pytest.mark.parametrize("adopted,target,case", [
    (adopted, target, case)
    for adopted in (False, True)
    for target in ("SHOP", "invoices")
    for case in ("below p0", "p0 once")
] + [(False, target, "p0 twice") for target in ("SHOP", "invoices")])
def test_3_from_round_two_a_cold_read_with_an_open_note_below_p0_stops_for_the_owner(
        repo, gh, tmp_path, adopted, target, case):
    read_client(repo, gh, tmp_path, adopted)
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
    first_harm = 5 if case == "p0 twice" else 2
    first_title = "Saving deletes the basket" if case == "p0 twice" else "Recovery loses saved quantities"
    say(repo, f"1. Blocking: {first_title}.\n"
        "   Case: normal use - A shopper reopens a saved basket and its contents are lost.\n"
        f"   Gain 4, Work 1, Harm {first_harm}\n")
    first = repo.forge("read", target, cwd=where)
    assert first.returncode == 0, first.stdout + first.stderr
    dispose_all(notes)

    second_harm = 2 if case == "below p0" else 5
    title = ("Recovery loses saved quantities again" if case == "below p0" else
             "Saving deletes a different basket" if case == "p0 twice" else
             "Saving deletes the basket")
    say(repo, f"1. Blocking: {title}.\n"
        "   Case: normal use - A shopper reopens a saved basket and its contents are lost.\n"
        f"   Gain 4, Work 1, Harm {second_harm}\n")
    second = repo.forge("read", target, cwd=where)
    calls_log = repo.bin / "claude-calls.jsonl"
    prompt = json.loads(calls_log.read_text("utf-8").splitlines()[-1])["prompt"]
    assert "Forge asks the owner about every other open note at the round limit." in " ".join(prompt.split())
    if case == "p0 once":
        assert second.returncode == 0, second.stdout + second.stderr
        assert "Wrote round 2" in second.stdout
        assert "One more round, split or accept?" not in second.stdout + second.stderr
        next_step = repo.forge("next", cwd=where)
        assert next_step.returncode == 0, next_step.stdout + next_step.stderr
        assert "One more round, split or accept?" not in next_step.stdout
        assert len(calls_log.read_text("utf-8").splitlines()) == 2
        dispose_all(notes)
        say(repo, "No findings.\n")
        third = repo.forge("read", target, cwd=where)
        assert third.returncode == 0, third.stdout + third.stderr
        assert "Round 3" in third.stdout
        assert len(calls_log.read_text("utf-8").splitlines()) == 3
        return

    question = "One more round, split or accept?"
    resolution = f'forge read {target} --resolve <accept|more|split> --reason "<human\'s choice>"'
    stop = f"Round 2 of the cold read of {target} stopped with open notes, so Forge asks the owner."
    assert second.returncode == 1, second.stdout + second.stderr
    assert stop in second.stderr
    assert question in second.stderr and title in second.stderr and resolution in second.stderr
    assert "Left open after round two" not in notes.read_text("utf-8")
    shown = repo.forge("next", cwd=where)
    assert shown.returncode == 0, shown.stdout + shown.stderr
    assert question in shown.stdout and resolution in shown.stdout and title in shown.stdout
    held = repo.forge("read", target, cwd=where)
    assert held.returncode == 1, held.stdout + held.stderr
    assert resolution in held.stderr
    assert len(calls_log.read_text("utf-8").splitlines()) == 2

    if case == "below p0":
        if not adopted and target == "SHOP":
            invalid = repo.forge("read", target, "--resolve", "accept", "--reason", " ", cwd=where)
            assert invalid.returncode == 1, invalid.stdout + invalid.stderr
            assert invalid.stderr == (
                "Record the human's choice only on a stopped cold-read loop, with a non-empty --reason.\n"
                f"Next: {resolution}\n")
            assert len(calls_log.read_text("utf-8").splitlines()) == 2
        reason = "The owner accepts the remaining recovery note"
        chosen = repo.forge("read", target, "--resolve", "accept", "--reason", reason, cwd=where)
        assert chosen.returncode == 0, chosen.stdout + chosen.stderr
        assert f"Disposition: keep - {reason}" in notes.read_text("utf-8")
        next_step = repo.forge("next", cwd=where)
        assert next_step.returncode == 0, next_step.stdout + next_step.stderr
        assert ("Plan Mode" if target == "SHOP" else "forge spec confirm invoices") in next_step.stdout
    else:
        chosen = repo.forge("read", target, "--resolve", "more", "--reason",
                            "The owner wants one more read", cwd=where)
        assert chosen.returncode == 0, chosen.stdout + chosen.stderr
        assert f"Next: forge read {target}" in chosen.stdout
        dispose_all(notes)
        say(repo, "No findings.\n")
        third = repo.forge("read", target, cwd=where)
        assert third.returncode == 0, third.stdout + third.stderr
        assert "Round 3" in third.stdout
        assert len(calls_log.read_text("utf-8").splitlines()) == 3


@pytest.mark.parametrize("adoption", ["new init", "previous release upgrade and sync"])
def test_4_clients_get_the_owner_decides_at_the_round_limit_guide(unsynced_up, adoption):
    up = unsynced_up
    if adoption == "new init":
        client, initialized = _fresh_client(up.repo, up.env.gh, up.tmp)
        assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    else:
        _repo_adopted_on_the_previous_release(up)
        client = up.folder

    sentences = (
        "Ordinary open findings become named follow-ups at the round limit.",
        "A coordinator cannot dismiss a P0 or required finding.",
        "When two rounds in a row leave close's tests failing or the same P0 open, `forge work` stops the item.",
        "Accept makes the open findings follow-ups in Known issues with the owner's reason.",
        "A cold read stops at the round limit (the repo's setting, two by default) when notes below P0 are still open, or when P0 notes are open in two rounds in a row.",
    )
    for host in (".claude", ".codex"):
        guide = " ".join((client / host / "skills/forge/SKILL.md").read_text("utf-8").split())
        for sentence in sentences:
            assert sentence in guide, (host, sentence)
        assert "Left open after round" not in guide
        assert "Other open notes become follow-ups" not in guide
