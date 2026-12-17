"""Enforce simplicity in code reviews, repair rounds, round limits and worker briefs."""
from __future__ import annotations

import json

from test_close import CLEAN, STORY_DOC, blocked, body, env, finding  # noqa: F401 -- pytest fixture
from test_two_round_limit import client, known
from test_worker import calls, install_claude

STORY = "FORGE-SIMPLICITY-1"


def _simpler_finding(priority: str, title: str, *, gain: int, work: int, harm: int,
                     evidence: str = "Replace the duplicate parser with repo.parse.") -> dict:
    """Build a Simpler: finding with explicit Gain/Work/Harm scores."""
    note = finding(priority, title)
    raise_line = "Raise: Simplicity\n" if priority == "P1" else ""
    note["body"] = (f"Gain {gain}, Work {work}, Harm {harm}\n"
                    f"{raise_line}Case: normal use - {evidence}")
    return note


def _setup_client(env):
    """Prepare a local-test client repo for simplicity enforcement checks."""
    client(env, adopted=False)
    env.use_local_tests()


def test_1_p1_simpler_blocks_while_advisory_simpler_passes(env):
    _setup_client(env)
    # New client setup delivers the updated Simpler: rules in both host guides.
    for host in (".claude", ".codex"):
        skill = " ".join((env.repo.path / host / "skills/forge/SKILL.md").read_text("utf-8").split())
        ref = " ".join((env.repo.path / host / "skills/forge/close-reference.md").read_text("utf-8").split())
        assert "demonstrable substantial over-engineering" in skill, host
        assert "goes back to the worker after the first blocked review" in ref, host
        assert "new blocking P1 `Simpler:` findings" in ref, host

    # Initial review P1 Simpler: blocks close and sends the fix to the worker.
    blocking_simpler = _simpler_finding(
        "P1", "Simpler: delete custom CSV parser → use csv.DictReader",
        gain=4, work=2, harm=3,
    )
    fix_item, _ = env.start_fix()
    env.reviews(blocked(blocking_simpler))
    stopped = env.close(fix_item)
    assert stopped.returncode == 1, stopped.stdout + stopped.stderr
    assert blocking_simpler["title"] in stopped.stderr
    assert f"Next: forge work {fix_item}" in stopped.stderr
    assert "Ready:" not in stopped.stdout
    assert "Named follow-up at the round limit" not in stopped.stdout

    # Advisory P2 Simpler: and P3 Simpler (existing): do not block close.
    p2_advice = _simpler_finding(
        "P2", "Simpler: rename helper → format_name", gain=2, work=1, harm=1,
        evidence="Minor naming preference.",
    )
    p3_existing = _simpler_finding(
        "P3", "Simpler (existing): collapse old wrapper", gain=1, work=1, harm=1,
        evidence="Pre-existing helper in the file.",
    )
    task_item, _ = env.start_task()
    env.reviews(blocked(p2_advice, p3_existing))
    passed = env.close(task_item)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert "Ready:" in passed.stdout
    assert p2_advice["title"] in passed.stdout
    assert p3_existing["title"] in passed.stdout


def test_2_repair_round_p1_simpler_blocks_through_round_limit(env):
    _setup_client(env)
    item, where = env.start_task()
    round1_blocker = finding("P1", "Saving drops the basket")
    repair_simpler = _simpler_finding(
        "P1", "Simpler: drop custom retry cache → reuse existing save helper",
        gain=4, work=2, harm=3,
    )

    env.reviews(blocked(round1_blocker), blocked(repair_simpler))
    first = env.close(item)
    assert first.returncode == 1, first.stdout + first.stderr
    assert round1_blocker["title"] in first.stderr
    env.open_pr(body(env.gh_calls("pr", "create")[-1]), draft=True)

    # Round 2 fixes the round-1 blocker but introduces a blocking P1 Simpler: finding.
    env.commit(where, "app.py", "print('repair with custom cache')\n", "Repair basket saving")
    second = env.close(item)
    assert second.returncode == 1, second.stdout + second.stderr
    assert repair_simpler["title"] in second.stderr
    assert "One more round, split or accept?" in second.stderr
    assert "Follow-up: new finding below P0 in a repair review" not in second.stdout
    assert "Named follow-up at the round limit" not in second.stdout
    assert "Ready:" not in second.stdout

    repair_prompt = " ".join(env.prompt().split("## Repair review", 1)[1].split())
    assert "repair-introduced over-engineering as P1 `Simpler:` under `Raise: Simplicity`" in repair_prompt


def test_3_fresh_and_resumed_worker_briefs_include_smallest_fix_guidance(env):
    _setup_client(env)
    config = (env.repo.path / "forge.toml").read_text("utf-8").replace(
        'workers = "codex"', 'workers = "claude"')
    env.commit(env.repo.path, "forge.toml", config, "Use Claude worker for brief test")
    env.repo.git("push", "-q", "origin", "main")
    log = install_claude(env.repo)
    item, where = env.start_approved_task(STORY_DOC)

    # Fresh worker brief includes both new REVIEW_LOOP instructions.
    worked = env.repo.forge("work", item)
    assert worked.returncode == 0, worked.stdout + worked.stderr
    fresh_brief = calls(log)[-1]["brief"]
    smallest_fix = (
        "When repairing a finding, choose the smallest sufficient fix and reuse any existing "
        "helper named in the finding"
    )
    repair_simpler = (
        "From round two, new blocking P1 `Simpler:` findings also stay open and wait for the "
        "owner's choice at the review limit."
    )
    assert smallest_fix in fresh_brief
    assert repair_simpler in fresh_brief

    # After a blocked review, the resumed repair brief also includes both instructions.
    env.reviews(blocked(finding("P1", "Saving drops the basket")), CLEAN)
    assert env.close(item).returncode == 1
    resumed = env.repo.forge("work", item, cwd=where)
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    resumed_brief = calls(log)[-1]["brief"]
    assert "The earlier brief in this conversation still applies." in resumed_brief
    assert smallest_fix in resumed_brief
    assert repair_simpler in resumed_brief


def _added_work_finding(title: str, math_line: str, *, gain: int = 4, work: int = 2,
                        harm: int = 1, extra: str = "") -> dict:
    """Build a P1 Adds work: finding with explicit scores and optional extra body lines."""
    note = finding("P1", title)
    lines = [f"Gain {gain}, Work {work}, Harm {harm}"]
    if extra:
        lines.append(extra)
    lines.append(f"Adds work: {math_line}")
    note["body"] = "\n".join(lines)
    return note


def test_4_added_work_value_demotes_below_bar_and_reblocks_on_correction(env):
    _setup_client(env)
    # New client setup delivers the F x H < 2 x C rule in both host close-reference guides.
    for host in (".claude", ".codex"):
        ref = " ".join((env.repo.path / host / "skills/forge/close-reference.md").read_text("utf-8").split())
        assert "or with `F x H < 2 x C`, becomes a follow-up in Known issues" in ref, host

    # Initial story review: wrong reported total (6) is ignored when real 1 * 2 = 2 < 4,
    # while a passing Adds work: finding (2 * 2 = 4 >= 4) still blocks close.
    below = _added_work_finding("Retry transient lookup", "retry lookup; F 1 x H 2 = 6; 2 x C 2 = 4")
    passing = _added_work_finding("Validate payment amount", "validate amount; F 2 x H 2 = 4; 2 x C 2 = 4")
    corrected = _added_work_finding("Retry transient lookup", "retry lookup; F 2 x H 2 = 4; 2 x C 2 = 4")
    task_item, where = env.start_task()
    env.reviews(blocked(below, passing), blocked(corrected))
    closed = env.close(task_item)
    assert closed.returncode == 1, closed.stdout + closed.stderr
    assert "Does not block: Adds work below F x H >= 2 x C bar." in closed.stdout
    assert "Validate payment amount" in closed.stderr
    published = body(env.gh_calls("pr", "create")[-1])
    assert "Validate payment amount (app.py:1): blocks the merge" in published
    assert "Retry transient lookup (app.py:1): Adds work below F x H >= 2 x C bar." in published
    assert known(env, where)["Retry transient lookup"]["reason"] == "Adds work below F x H >= 2 x C bar."
    env.open_pr(published, draft=True)

    # Round 2 (default task_review_rounds = 2): round-1 blocker is fixed and the earlier
    # Adds work: finding repeats with passing figures (F 2 x H 2 = 4 >= 2 x C 2 = 4).
    # bound_review clears the carried known dismissal, and the round-2 limit records
    # Named follow-up at the round limit in Known issues.
    env.commit(where, "app.py", "print('validated')\n", "Validate payment amount")
    second = env.close(task_item)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "Named follow-up at the round limit" in second.stdout
    assert "Adds work below F x H >= 2 x C bar." not in second.stdout
    assert known(env, where)["Retry transient lookup"]["reason"] == "Named follow-up at the round limit"


def test_5_floored_rare_and_migration_findings_block_and_clear_reused_rare_followup(env):
    _setup_client(env)
    # 1. P1 Raise: Data loss + Case: rare + below-bar Adds work: blocks close.
    data_loss = _added_work_finding(
        "Flush writes before close", "fsync on close; F 1 x H 2 = 2; 2 x C 2 = 4",
        gain=4, work=2, harm=4, extra="Raise: Data loss\nCase: rare - crash during shutdown",
    )
    fix_item, fix_where = env.start_fix()
    env.reviews(blocked(data_loss))
    refused = env.close(fix_item)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert data_loss["title"] in refused.stderr
    assert "Rare case outside normal use" not in refused.stdout
    assert "Adds work below F x H >= 2 x C bar." not in refused.stdout
    fix_prompt = " ".join(env.prompt().split())
    assert "Extra defensive edge cases not promised by the Done-when line are added work" in fix_prompt

    # 2. P1 migration finding already scored Harm 4 + Case: rare on a migration branch blocks close.
    mig_item, _ = env.start_task("T1", changes={"db/migrations/001_init.sql": "CREATE TABLE items (id INT);\n"})
    mig_finding = finding("P1", "Migration drops existing rows", file="db/migrations/001_init.sql")
    mig_finding["body"] = "Gain 4, Work 1, Harm 4\nCase: rare - legacy rows exist during migration"
    env.reviews(blocked(mig_finding))
    mig_refused = env.close(mig_item)
    assert mig_refused.returncode == 1, mig_refused.stdout + mig_refused.stderr
    assert mig_finding["title"] in mig_refused.stderr
    assert "Rare case outside normal use" not in mig_refused.stdout

    # 3. Reused saved review clears old automatic "Rare case outside normal use" on a floored
    # finding, refreshes its legacy Known issues entry to open, and blocks close, while preserving
    # direct and carried owner splits and owner acceptances.
    split_note = finding("P1", "Split rare data loss")
    split_note["body"] = "Gain 4, Work 2, Harm 4\nRaise: Data loss\nCase: rare - split by owner"
    accepted_note = finding("P1", "Accepted rare data loss")
    accepted_note["body"] = "Gain 4, Work 2, Harm 4\nRaise: Data loss\nCase: rare - accepted by owner"
    carried_split = finding("P1", "Carried split rare data loss")
    carried_split["body"] = "Gain 4, Work 2, Harm 4\nRaise: Data loss\nCase: rare - carried split"
    carried_accepted = finding("P1", "Carried accepted rare data loss")
    carried_accepted["body"] = "Gain 4, Work 2, Harm 4\nRaise: Data loss\nCase: rare - carried accept"
    escalated_split = finding("P0", "Escalated split data loss")
    escalated_split["body"] = "Gain 5, Work 2, Harm 5\nRaise: Data loss\nCase: normal use - escalated P0"
    state_file = fix_where / f".factory/fixes/{fix_item}.json"
    saved = json.loads(state_file.read_text("utf-8"))
    saved["known"] = [
        {"title": data_loss["title"], "file": "app.py", "line": 1, "gain": 4, "work": 2, "harm": 4,
         "outcome": "follow-up", "reason": "Rare case outside normal use", "round": 1,
         "area": "app.py", "security": False},
    ]
    saved["review"]["findings"] = [
        {**saved["review"]["findings"][0], "follow_up": "Rare case outside normal use"},
        {"priority": "P1", "title": split_note["title"], "body": split_note["body"],
         "gain": 4, "work": 2, "harm": 4, "file": "app.py", "line": 1,
         "follow_up": "Split into follow-up fix"},
        {"priority": "P1", "title": accepted_note["title"], "body": accepted_note["body"],
         "gain": 4, "work": 2, "harm": 4, "file": "app.py", "line": 1},
        {"priority": "P1", "title": carried_split["title"], "body": carried_split["body"],
         "gain": 4, "work": 2, "harm": 4, "file": "app.py", "line": 1},
        {"priority": "P1", "title": carried_accepted["title"], "body": carried_accepted["body"],
         "gain": 4, "work": 2, "harm": 4, "file": "app.py", "line": 1},
        {"priority": "P0", "title": escalated_split["title"], "body": escalated_split["body"],
         "gain": 5, "work": 2, "harm": 5, "file": "app.py", "line": 1},
    ]
    saved["review"]["dismissals"] = [
        {"finding": 3, "because": "accepted by the owner: tracked elsewhere", "accepted": True},
        {"finding": 4, "because": "known: Split into follow-up fix", "carried": True},
        {"finding": 5, "because": "accepted by the owner: tracked elsewhere", "carried": True},
        {"finding": 6, "because": "known: Split into follow-up fix", "carried": True},
    ]
    saved["review"]["status"] = "clean"
    state_file.write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
    calls_before = len(env.review_calls())
    reused = env.close(fix_item)
    assert len(env.review_calls()) == calls_before, "expected reused saved review without a new model call"
    assert reused.returncode == 1, reused.stdout + reused.stderr
    assert f"blocks the merge. {data_loss['title']}" in reused.stdout
    assert f"blocks the merge. {escalated_split['title']}" in reused.stdout
    for kept_note in (split_note, accepted_note, carried_split, carried_accepted):
        assert f"blocks the merge. {kept_note['title']}" not in reused.stdout
    assert "Does not block: Split into follow-up fix." in reused.stdout
    for dismissed_note in (accepted_note, carried_split, carried_accepted):
        assert dismissed_note["title"] not in reused.stderr
    reloaded = json.loads(state_file.read_text("utf-8"))
    assert "follow_up" not in reloaded["review"]["findings"][0]
    assert reloaded["review"]["findings"][1]["follow_up"] == "Split into follow-up fix"
    assert reloaded["review"]["dismissals"] == [
        {"finding": 3, "because": "accepted by the owner: tracked elsewhere", "accepted": True},
        {"finding": 4, "because": "known: Split into follow-up fix", "carried": True},
        {"finding": 5, "because": "accepted by the owner: tracked elsewhere", "carried": True},
    ]
    refreshed = next(entry for entry in reloaded["known"] if entry["title"] == data_loss["title"])
    assert refreshed["outcome"] == "open"
    assert refreshed["reason"] == ""
    assert data_loss["title"] not in known(env, fix_where)


def _events(env, item: str, kind: str) -> list[dict]:
    path = env.repo.path / ".git/forge/events.jsonl"
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    return [row for row in rows if row.get("item") == item and row.get("event") == kind]


def test_6_review_events_record_scores_and_final_dispositions_and_read_legacy(env):
    _setup_client(env)
    # 1. Fix close records final scores, dispositions, and follow_up_reason after bound_review
    # and review_limit: blocked P1 Simpler:, auto-demoted Adds work:, round-limit P1, and P2 lived_with.
    simpler_p1 = _simpler_finding(
        "P1", "Simpler: delete custom CSV parser → use csv.DictReader",
        gain=4, work=2, harm=3,
    )
    below_bar = _added_work_finding(
        "Retry transient lookup", "retry lookup; F 1 x H 2 = 2; 2 x C 2 = 4",
        gain=4, work=2, harm=1,
    )
    round_limit_p1 = {
        **finding("P1", "Saving drops notes"),
        "body": "Gain 4, Work 2, Harm 2\nCase: normal use - Notes are lost on save.",
    }
    advisory_p2 = _simpler_finding(
        "P2", "Simpler: rename helper → format_name",
        gain=2, work=1, harm=1, evidence="Minor naming preference.",
    )
    fix_item, fix_where = env.start_fix(steps=[])
    env.reviews(blocked(simpler_p1, below_bar, round_limit_p1, advisory_p2))
    stopped = env.close(fix_item)
    assert stopped.returncode == 1, stopped.stdout + stopped.stderr
    [first_review] = _events(env, fix_item, "review result")
    assert first_review["outcome"] == "blocked"
    assert first_review["review_round"] == 1
    assert first_review["cause"] == "first review"
    assert first_review["mechanical"] is False
    by_title = {entry["title"]: entry for entry in first_review["findings"]}
    assert by_title[simpler_p1["title"]] == {
        "title": simpler_p1["title"], "priority": "P1", "file": "app.py",
        "gain": 4, "work": 2, "harm": 3, "disposition": "blocked",
    }
    assert by_title[below_bar["title"]] == {
        "title": below_bar["title"], "priority": "P1", "file": "app.py",
        "gain": 4, "work": 2, "harm": 1, "disposition": "follow_up",
        "follow_up_reason": "Adds work below F x H >= 2 x C bar.",
    }
    assert by_title[round_limit_p1["title"]] == {
        "title": round_limit_p1["title"], "priority": "P1", "file": "app.py",
        "gain": 4, "work": 2, "harm": 2, "disposition": "follow_up",
        "follow_up_reason": "Named follow-up at the round limit",
    }
    assert by_title[advisory_p2["title"]] == {
        "title": advisory_p2["title"], "priority": "P2", "file": "app.py",
        "gain": 2, "work": 1, "harm": 1, "disposition": "lived_with",
    }

    # The owner can accept only after the repair review still blocks.
    env.commit(fix_where, "app.py", "print('save still needs repair')\n")
    env.reviews(blocked(simpler_p1))
    stopped = env.close(fix_item)
    assert "One more round, split or accept?" in stopped.stderr
    _, repair_review = _events(env, fix_item, "review result")

    # Owner --resolve accept emits a "review disposition" event with "accepted" without
    # double-counting "review result".
    accepted = env.close(fix_item, "--resolve", "accept", "--reason", "Owner accepts simplicity tradeoff")
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    assert len(_events(env, fix_item, "review result")) == 2
    [accept_event] = _events(env, fix_item, "review disposition")
    assert accept_event["review_id"] == repair_review["id"]
    assert accept_event["outcome"] == "clean"
    accepted_by_title = {entry["title"]: entry for entry in accept_event["findings"]}
    assert accepted_by_title[simpler_p1["title"]]["disposition"] == "accepted"

    # 2. Reused-review --dismiss and worker decline (refreshed-only, no --dismiss) each emit
    # "review disposition" with scores, original review ID, and unchanged review-result count.
    dismissable = {
        **finding("P1", "Missing fallback header"),
        "body": "Gain 4, Work 2, Harm 2\nCase: normal use - Header omitted.",
    }
    declinable = {
        **finding("P1", "Avoid duplicate format pass"),
        "body": "Gain 4, Work 2, Harm 2\nCase: normal use - Formatting runs twice.",
    }
    task_item, task_where = env.start_task()
    env.reviews(blocked(dismissable, declinable))
    blocked_task = env.close(task_item)
    assert blocked_task.returncode == 1, blocked_task.stdout + blocked_task.stderr
    [task_review] = _events(env, task_item, "review result")
    calls_before = len(env.review_calls())
    dismissed = env.close(task_item, "--dismiss", "1", "--because", "app.py:1 Covered by existing guard")
    assert dismissed.returncode == 1, dismissed.stdout + dismissed.stderr
    assert len(env.review_calls()) == calls_before
    assert len(_events(env, task_item, "review result")) == 1
    [dismiss_event] = _events(env, task_item, "review disposition")
    assert dismiss_event["review_id"] == task_review["id"]
    assert dismiss_event["outcome"] == "blocked"
    assert dismiss_event["findings"] == [
        {"title": dismissable["title"], "priority": "P1", "file": "app.py",
         "gain": 4, "work": 2, "harm": 2, "disposition": "dismissed"},
        {"title": declinable["title"], "priority": "P1", "file": "app.py",
         "gain": 4, "work": 2, "harm": 2, "disposition": "blocked"},
    ]
    decline_line = f"Declined: {declinable['title']} (app.py): not worth the code - The repair costs more than this case."
    env.repo.git("commit", "--allow-empty", "-q", "-m", "Keep current formatting", "-m", decline_line, cwd=task_where)
    declined_close = env.close(task_item)
    assert declined_close.returncode == 0, declined_close.stdout + declined_close.stderr
    assert len(env.review_calls()) == calls_before
    assert len(_events(env, task_item, "review result")) == 1
    [_, decline_event] = _events(env, task_item, "review disposition")
    assert decline_event["review_id"] == task_review["id"]
    assert decline_event["outcome"] == "clean"
    assert decline_event["findings"] == [
        {"title": dismissable["title"], "priority": "P1", "file": "app.py",
         "gain": 4, "work": 2, "harm": 2, "disposition": "dismissed"},
        {"title": declinable["title"], "priority": "P1", "file": "app.py",
         "gain": 4, "work": 2, "harm": 2, "disposition": "follow_up",
         "follow_up_reason": "Declined as not worth the code: The repair costs more than this case."},
    ]

    # 3. Owner --resolve split emits "review disposition" with "split" and follow_up_reason.
    split_fix, split_where = env.start(
        "split-simpler", "fix/split-simpler", ".factory/fixes/split-simpler.json",
        {"kind": "fix", "why": "Simplify parser", "done_when": "Parser is simple", "steps": []},
        {"app.py": "print('hello')\n"},
    )
    env.reviews(blocked(simpler_p1))
    assert env.close(split_fix).returncode == 1
    env.commit(split_where, "app.py", "print('parser still needs repair')\n")
    env.reviews(blocked(simpler_p1))
    stopped = env.close(split_fix)
    assert "One more round, split or accept?" in stopped.stderr
    _, split_review = _events(env, split_fix, "review result")
    splitted = env.close(split_fix, "--resolve", "split", "--reason", "Split cleanup into follow-up")
    assert splitted.returncode == 0, splitted.stdout + splitted.stderr
    assert len(_events(env, split_fix, "review result")) == 2
    [split_event] = _events(env, split_fix, "review disposition")
    assert split_event["review_id"] == split_review["id"]
    assert split_event["outcome"] == "clean"
    assert split_event["findings"][0]["disposition"] == "split"
    assert split_event["findings"][0]["follow_up_reason"].startswith("Split into follow-up fix ")

    # 4. Mixed legacy review events (without scores/disposition) and new events load cleanly on board.
    events_path = env.repo.path / ".git/forge/events.jsonl"
    legacy_row = {
        "id": "legacy-review-1", "item": "old-fix", "event": "review result", "round": 1,
        "review_round": 1, "outcome": "blocked", "at": "2026-11-10T01:00:00+00:00",
        "findings": [{"title": "Old finding", "priority": "P1", "file": "app.py"}],
    }
    with events_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(legacy_row) + "\n")
    board = env.repo.forge("board", "--json")
    assert board.returncode == 0, board.stdout + board.stderr
    payload = json.loads(board.stdout)
    assert any(e.get("item") == split_fix for e in payload["events"])
    assert any(e.get("item") == "old-fix" for e in payload["events"])
