"""A story's history in the board's facts lists each cold-read round of its plan, its findings and
how each was answered, its approver and its merged part. Only the reader is a stub; board output is
all the test reads."""
import json
import re
import threading
import time
import uuid

import pytest

from test_board import DOC
from test_board_dependency_timelines import _configured, _land_fixture
from test_story import claude_plan, hook, new_story, worktree

STORY = "FORGE-BOARD-2"


def _answer(notes, number, disposition):
    """Write a disposition under finding `number`, as a person answering the read does."""
    text = notes.read_text("utf-8")
    text = re.sub(rf"^({number}\. .*(?:\n   Gain .*)?)$", rf"\1\n   Disposition: {disposition}",
                  text, count=1, flags=re.M)
    notes.write_text(text, encoding="utf-8")


def story_history_lists_read_rounds(repo, gh, tmp_path, claude_payload, history):
    """Run from criterion 12's one test in tests/test_board_how_it_went.py."""
    _configured(repo, gh, tmp_path, history, ("SHOP",))
    says = repo.bin / "claude-says.md"
    shop = new_story(repo, "SHOP")
    doc, notes = shop / "plans/SHOP.md", shop / "plans/SHOP.read.md"
    doc.write_text(DOC, encoding="utf-8")

    # Round one retains each human answer: cut, keep and defer.
    says.write_text("1. Saving without sign-in exposes another shopper's basket.\n"
                   "   Gain 4, Work 1, Harm 4\n2. The basket limit is unclear.\n"
                   "3. Saved baskets have no expiry rule.\n", encoding="utf-8")
    assert repo.forge("read", "SHOP").returncode == 0
    _answer(notes, 1, "cut")
    _answer(notes, 2, "keep because shoppers asked for no limit")
    _answer(notes, 3, "defer")
    amended = DOC.replace("come back to it later", "come back to it on another day")
    doc.write_text(amended, encoding="utf-8")
    # With high harm in both rounds, the limit carries the remaining note to builders.
    says.write_text("4. Saving deletes another shopper's basket.\n   Gain 4, Work 1, Harm 4\n",
                   encoding="utf-8")
    read = repo.forge("read", "SHOP")
    assert read.returncode == 0 and "reached its round limit" in read.stdout, read.stdout + read.stderr
    approved = hook(repo, claude_plan(claude_payload, amended, cwd=shop))
    assert approved.returncode == 0, approved.stderr
    # One part built and merged after the approval.
    repo.git("merge", "-q", "--no-edit", "story/SHOP")
    started = repo.forge("task", "start", "SHOP/SAVE")
    assert started.returncode == 0, started.stdout + started.stderr
    part = worktree(repo, "task/SHOP-SAVE")
    (part / "basket.txt").write_text("saved\n", encoding="utf-8")
    repo.git("add", "-A", cwd=part)
    repo.git("commit", "-qm", "Save a basket", cwd=part)
    repo.git("merge", "-q", "--no-edit", "task/SHOP-SAVE")
    _land_fixture(repo)

    data = json.loads(repo.forge("board", "--json").stdout)
    row = next(item for item in data["items"] if item["id"] == "SHOP")
    rounds = row["read_rounds"]
    assert [r["round"] for r in rounds] == [1, 2]
    assert rounds[0]["findings"] == [
        {"title": "Saving without sign-in exposes another shopper's basket.",
         "disposition": "cut", "reason": None},
        {"title": "The basket limit is unclear.", "disposition": "keep", "reason": "shoppers asked for no limit"},
        {"title": "Saved baskets have no expiry rule.", "disposition": "defer", "reason": None}]
    assert rounds[1]["findings"] == [
        {"title": "Saving deletes another shopper's basket.", "disposition": "keep",
         "reason": "must prove all: add a test that proves it"}]
    # Only the latest round is dated.
    assert rounds[0]["read_at"] is None and rounds[1]["read_at"]

    assert row["approved_by"]
    merged = next(part for part in row["children"] if part["id"] == "SHOP/SAVE")
    assert merged["state"] == "done", merged["state"]


def _fresh_clone_board(repo, tmp_path, name):
    """Clone origin without any local .git/forge logs and return `forge board --json`."""
    remote = repo.git("remote", "get-url", "origin")
    clone_dir = tmp_path / name
    repo.git("clone", "-q", remote, str(clone_dir))
    done = repo.forge("board", "--json", cwd=clone_dir)
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout)


def _setup_native_claude_read(repo, gh, tmp_path, *, attempt_id, session_id, doc_text=DOC):
    """Configure a story whose final read committed before its Claude Code usage hook finished."""
    _configured(repo, gh, tmp_path, "new", ("SHOP",))
    says = repo.bin / "claude-says.md"
    says.write_text("No findings.\n", encoding="utf-8")
    shop = new_story(repo, "SHOP")
    doc = shop / "plans/SHOP.md"
    doc.write_text(doc_text, encoding="utf-8")
    events_path = repo.path / ".git/forge/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    # A prior failed read attempt happened locally before the passing read was saved.
    failed_attempt = {
        "event": "usage attempt",
        "item": "SHOP",
        "attempt_id": "failed-read-1",
        "run_id": "run-failed-1",
        "activity": "read",
        "family": "claude",
        "model": "claude-sonnet-5-6",
        "billing": "plan",
        "status": "failed",
        "started_at": "2026-10-09T09:00:00+00:00",
        "ended_at": "2026-10-09T09:00:10+00:00",
        "duration_seconds": 10.0,
        "uncached_input_tokens": 500,
        "output_tokens": 100,
    }
    # The final native read committed its notes while its hook had not yet reported tokens.
    pending_read = {
        "event": "usage attempt",
        "item": "SHOP",
        "attempt_id": attempt_id,
        "run_id": "run-final-1",
        "activity": "read",
        "family": "claude",
        "model": "claude-sonnet-5-6",
        "billing": "unknown",
        "status": "completed",
        "started_at": "2026-10-09T09:01:00+00:00",
        "ended_at": "2026-10-09T09:01:15+00:00",
        "duration_seconds": 15.0,
    }
    with events_path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(failed_attempt) + "\n")
        log.write(json.dumps(pending_read) + "\n")
    read = repo.forge("read", "SHOP")
    assert read.returncode == 0, read.stdout + read.stderr
    # Record the Grill native session metadata matching a Claude Code native read handback.
    grill_path = repo.path / ".git/forge/threads/read/SHOP.json"
    grill_path.parent.mkdir(parents=True, exist_ok=True)
    grill_data = json.loads(grill_path.read_text("utf-8")) if grill_path.is_file() else {}
    grill_data["native"] = {
        "session": session_id,
        "subagent": "agent-read-1",
        "last_attempt_id": attempt_id,
    }
    grill_path.write_text(json.dumps(grill_data), encoding="utf-8")
    return shop, doc_text, events_path


def _recorded_read_attempts(events_path):
    rows = [json.loads(line) for line in events_path.read_text("utf-8").splitlines() if line.strip()]
    return {
        row["attempt_id"]
        for row in rows
        if row.get("event") == "usage attempt" and row.get("item") == "SHOP"
    }


def _recorded_token_sum(events_path, item, field):
    by_id = {}
    for line in events_path.read_text("utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("event") == "usage attempt" and row.get("item") == item:
            if type(row.get(field)) is int:
                by_id[row["attempt_id"]] = row[field]
    return sum(by_id.values())


def test_15_approval_captures_late_claude_read_receipt_and_fresh_clone_shows_it_once(
    repo, gh, tmp_path, claude_payload
):
    attempt_id = "final-read-late"
    session_id = f"claude:{uuid.uuid4()}"
    shop, amended, events_path = _setup_native_claude_read(
        repo, gh, tmp_path, attempt_id=attempt_id, session_id=session_id
    )
    attempt_ids = _recorded_read_attempts(events_path)
    expected_attempts = len(attempt_ids)
    baseline_uncached = _recorded_token_sum(events_path, "SHOP", "uncached_input_tokens")
    baseline_output = _recorded_token_sum(events_path, "SHOP", "output_tokens")
    # Verify the read commit saved the unknown final attempt for matching by attempt_id.
    notes_text = (shop / "plans/SHOP.read.md").read_text("utf-8")
    assert attempt_id in notes_text

    # Simulate the background Claude Code hook writing the late receipt after approval starts.
    late_receipt = {
        "event": "usage attempt",
        "item": "SHOP",
        "attempt_id": attempt_id,
        "run_id": "run-final-1",
        "activity": "read",
        "family": "claude",
        "model": "claude-sonnet-5-6",
        "billing": "plan",
        "status": "completed",
        "started_at": "2026-10-09T09:01:00+00:00",
        "ended_at": "2026-10-09T09:01:15+00:00",
        "duration_seconds": 15.0,
        "uncached_input_tokens": 1200,
        "cache_read_tokens": 300,
        "output_tokens": 400,
    }
    writer_done = threading.Event()

    def write_late():
        time.sleep(0.3)
        with events_path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(late_receipt) + "\n")
        writer_done.set()

    writer = threading.Thread(target=write_late)
    writer.start()
    try:
        approved = hook(repo, claude_plan(claude_payload, amended, cwd=shop))
        assert approved.returncode == 0, approved.stdout + approved.stderr
    finally:
        writer.join(timeout=5)
    assert writer_done.is_set()

    # Push approved story branch to origin so the fresh clone reads it without local logs.
    repo.git("merge", "-q", "--no-edit", "story/SHOP")
    _land_fixture(repo)

    # Fresh clone without local logs must show both reads once with tokens and billing.
    fresh = _fresh_clone_board(repo, tmp_path, "fresh-late")
    row = next(item for item in fresh["items"] if item["id"] == "SHOP")
    usage = row["usage"]
    assert usage["attempts"] == expected_attempts
    assert usage["tokens"]["uncached_input_tokens"] == baseline_uncached + 1200
    assert usage["tokens"]["cache_read_tokens"] == 300
    assert usage["tokens"]["output_tokens"] == baseline_output + 400
    assert usage["cost"]["has_plan"] is True
    assert row["automation_seconds"] >= 25.0

    # Re-reading on the checkout with both local logs and saved notes never double-counts.
    local_data = json.loads(repo.forge("board", "--json").stdout)
    local_row = next(item for item in local_data["items"] if item["id"] == "SHOP")
    assert local_row["usage"]["attempts"] == expected_attempts
    assert local_row["usage"]["tokens"] == usage["tokens"]
    assert local_row["automation_seconds"] == row["automation_seconds"]


@pytest.mark.platform
def test_16_approval_bounds_wait_when_claude_read_hook_never_reports(
    repo, gh, tmp_path, claude_payload
):
    attempt_id = "final-read-missing"
    session_id = f"claude:{uuid.uuid4()}"
    shop, amended, events_path = _setup_native_claude_read(
        repo, gh, tmp_path, attempt_id=attempt_id, session_id=session_id
    )
    expected_attempts = len(_recorded_read_attempts(events_path))
    baseline_uncached = _recorded_token_sum(events_path, "SHOP", "uncached_input_tokens")
    baseline_output = _recorded_token_sum(events_path, "SHOP", "output_tokens")
    started = time.monotonic()
    approved = hook(repo, claude_plan(claude_payload, amended, cwd=shop))
    elapsed = time.monotonic() - started
    assert approved.returncode == 0, approved.stdout + approved.stderr
    assert 5.5 <= elapsed <= 20.0, f"Expected ~6s bounded wait, got {elapsed:.2f}s"

    repo.git("merge", "-q", "--no-edit", "story/SHOP")
    _land_fixture(repo)

    fresh = _fresh_clone_board(repo, tmp_path, "fresh-missing")
    row = next(item for item in fresh["items"] if item["id"] == "SHOP")
    usage = row["usage"]
    assert usage["attempts"] == expected_attempts
    assert usage["unknown_attempts"] >= 1
    assert f"{usage['unknown_attempts']} of {expected_attempts} runs missing tokens" == usage["coverage_display"]
    assert usage["tokens"]["uncached_input_tokens"] == baseline_uncached
    assert usage["tokens"]["output_tokens"] == baseline_output
    assert row["automation_seconds"] >= 25.0
    assert usage["cost"]["status"] == "unavailable"


def test_17_board_combines_parallel_parts_older_part_reads_and_fix_usage(
    repo, gh, tmp_path, claude_payload
):
    _configured(repo, gh, tmp_path, "new", ("SHOP",))
    says = repo.bin / "claude-says.md"
    says.write_text("No findings.\n", encoding="utf-8")
    parallel_doc = DOC.replace("| SAVE | yes |", "| none | yes |")
    shop = new_story(repo, "SHOP")
    doc = shop / "plans/SHOP.md"
    doc.write_text(parallel_doc, encoding="utf-8")
    events_path = repo.path / ".git/forge/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    receipts = [
        # Story cold read
        {
            "event": "usage attempt", "item": "SHOP", "attempt_id": "r1", "run_id": "run-r1",
            "activity": "read", "family": "claude", "model": "claude-sonnet-5-6",
            "billing": "api_key", "status": "completed",
            "started_at": "2026-10-09T09:00:00+00:00", "ended_at": "2026-10-09T09:00:20+00:00",
            "duration_seconds": 20.0, "uncached_input_tokens": 1000, "output_tokens": 200,
        },
        # Parallel part 1 (build)
        {
            "event": "usage attempt", "item": "SHOP/SAVE", "attempt_id": "p1", "run_id": "run-p1",
            "activity": "build", "family": "codex", "model": "gpt-5",
            "billing": "api_key", "status": "completed",
            "started_at": "2026-10-09T10:00:00+00:00", "ended_at": "2026-10-09T10:02:00+00:00",
            "duration_seconds": 120.0, "uncached_input_tokens": 4000, "output_tokens": 1000,
        },
        # Parallel part 2 (build overlapping part 1)
        {
            "event": "usage attempt", "item": "SHOP/SHOW", "attempt_id": "p2", "run_id": "run-p2",
            "activity": "build", "family": "codex", "model": "gpt-5",
            "billing": "api_key", "status": "completed",
            "started_at": "2026-10-09T10:00:00+00:00", "ended_at": "2026-10-09T10:01:00+00:00",
            "duration_seconds": 60.0, "uncached_input_tokens": 2000, "output_tokens": 500,
        },
        # Standalone fix
        {
            "event": "usage attempt", "item": "small-fix", "attempt_id": "f1", "run_id": "run-f1",
            "activity": "review", "family": "claude", "model": "claude-haiku-5-5",
            "billing": "plan", "status": "completed",
            "started_at": "2026-10-09T11:00:00+00:00", "ended_at": "2026-10-09T11:00:30+00:00",
            "duration_seconds": 30.0, "uncached_input_tokens": 800, "output_tokens": 100,
        },
    ]
    with events_path.open("a", encoding="utf-8") as log:
        for row in receipts:
            log.write(json.dumps(row) + "\n")
    assert repo.forge("read", "SHOP").returncode == 0
    assert hook(repo, claude_plan(claude_payload, parallel_doc, cwd=shop)).returncode == 0
    repo.git("merge", "-q", "--no-edit", "story/SHOP")
    assert repo.forge("task", "start", "SHOP/SAVE").returncode == 0
    assert repo.forge("task", "start", "SHOP/SHOW").returncode == 0
    assert repo.forge("fix", "start", "Small fix", "--done", "Fixed", "--slug", "small-fix").returncode == 0
    _land_fixture(repo)
    expected_story_attempts = len(_recorded_read_attempts(events_path)) + 2
    expected_uncached = _recorded_token_sum(events_path, "SHOP", "uncached_input_tokens") + 6000
    expected_output = _recorded_token_sum(events_path, "SHOP", "output_tokens") + 1500

    data = json.loads(repo.forge("board", "--json").stdout)
    items = {item["id"]: item for item in data["items"]}
    story_row = items["SHOP"]
    # Story adds its own read + both parallel parts once.
    assert story_row["usage"]["attempts"] == expected_story_attempts
    assert story_row["automation_seconds"] >= 200.0
    assert story_row["usage"]["tokens"]["uncached_input_tokens"] == expected_uncached
    assert story_row["usage"]["tokens"]["output_tokens"] == expected_output
    assert {row["activity"] for row in story_row["usage"]["by_activity"]} == {"read", "build"}
    assert {row["model"] for row in story_row["usage"]["by_model"]} >= {"claude-sonnet-5-6", "gpt-5"}
    # Task row exposes its own usage and automation time.
    save_row = next(child for child in story_row["children"] if child["id"] == "SHOP/SAVE")
    assert save_row["usage"]["attempts"] == 1
    assert save_row["automation_seconds"] == 120.0
    assert save_row["usage"]["tokens"]["uncached_input_tokens"] == 4000
    # Fix row exposes its own usage and on-plan cost status.
    fix_row = items["small-fix"]
    assert fix_row["usage"]["attempts"] == 1
    assert fix_row["automation_seconds"] == 30.0
    assert fix_row["usage"]["cost"]["status"] == "on_plan"
    assert fix_row["usage"]["cost"]["display"] == "on plan"
