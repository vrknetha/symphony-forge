"""A story's history in the board's facts lists each cold-read round of its plan, its findings and
how each was answered, its approver and its merged part. Only the reader is a stub; board output is
all the test reads."""
import json
import os
import re
import subprocess
import threading
import time
import uuid

import pytest

from test_board import DOC
from test_board_dependency_timelines import _configured, _land_fixture
from test_story import claude_plan, hook, new_story, worktree
from test_tools_session_hold import Session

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


def _setup_native_claude_read(repo, gh, tmp_path, monkeypatch, *, doc_text=DOC):
    """Run a real native Claude Code read handback whose SubagentStop hook has not finished yet."""
    _configured(repo, gh, tmp_path, "new", ("SHOP",))
    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_BEDROCK_BASE_URL",
        "ANTHROPIC_VERTEX_BASE_URL",
        "ANTHROPIC_FOUNDRY_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    host_session_id = str(uuid.uuid4())
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", host_session_id)
    shop = new_story(repo, "SHOP")
    toml = shop / "forge.toml"
    toml.write_text(
        re.sub(r'(?m)^tools\s*=\s*".*"$', 'tools = "claude"', toml.read_text("utf-8")),
        encoding="utf-8",
    )
    if 'tools = "claude"' not in toml.read_text("utf-8"):
        toml.write_text(toml.read_text("utf-8") + '\ntools = "claude"\n', encoding="utf-8")
    assert repo.forge("sync", cwd=shop).returncode == 0
    doc = shop / "plans/SHOP.md"
    doc.write_text(doc_text, encoding="utf-8")
    events_path = repo.path / ".git/forge/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    # A prior failed read attempt used api_key billing so plan billing uniquely identifies the final read.
    failed_attempt = {
        "event": "usage attempt",
        "item": "SHOP",
        "attempt_id": "failed-read-1",
        "run_id": "run-failed-1",
        "activity": "read",
        "family": "claude",
        "model": "claude-sonnet-5-6",
        "billing": "api_key",
        "status": "failed",
        "started_at": "2026-10-09T09:00:00+00:00",
        "ended_at": "2026-10-09T09:00:10+00:00",
        "duration_seconds": 10.0,
        "uncached_input_tokens": 500,
        "output_tokens": 100,
    }
    with events_path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(failed_attempt) + "\n")
    owner = Session(repo, tmp_path / "claude-host", "claude-session")
    try:
        offered_run = owner.forge("read", "SHOP", cwd=shop)
        assert offered_run.returncode == 0, offered_run.stdout + offered_run.stderr
        offered = json.loads(offered_run.stdout)
        assert offered["role"] == "reader" and offered["tool"] == "claude"
        handed = owner.forge(
            "handback", "SHOP", "--round", str(offered["round"]),
            "--subagent", "agent-read-1", "--text", "No findings.", cwd=shop,
        )
        assert handed.returncode == 0, handed.stdout + handed.stderr
    finally:
        owner.close()
    stop_cmd = json.loads((shop / ".claude/settings.json").read_text("utf-8"))["hooks"]["SubagentStop"][0]["hooks"][0]["command"]
    return shop, doc_text, events_path, stop_cmd, host_session_id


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
    repo, gh, tmp_path, claude_payload, monkeypatch
):
    shop, amended, events_path, stop_cmd, host_session_id = _setup_native_claude_read(
        repo, gh, tmp_path, monkeypatch
    )
    # Stub Claude Code's auth status probe so the real SubagentStop hook classifies plan billing.
    claude_bin = repo.bin / "claude"
    claude_bin.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "if sys.argv[1:4] == ['auth', 'status', '--json']:\n"
        "    print(json.dumps({'loggedIn': True, 'apiProvider': 'firstParty', 'authMethod': 'claude.ai'}))\n"
        "    sys.exit(0)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    claude_bin.chmod(0o755)
    attempt_ids = _recorded_read_attempts(events_path)
    expected_attempts = len(attempt_ids)
    assert expected_attempts >= 2
    baseline_uncached = _recorded_token_sum(events_path, "SHOP", "uncached_input_tokens")
    baseline_output = _recorded_token_sum(events_path, "SHOP", "output_tokens")

    # Before approval, the committed read snapshot has not received the late plan-billed tokens yet.
    pre_board = json.loads(repo.forge("board", "--json").stdout)
    pre_row = next(item for item in pre_board["items"] if item["id"] == "SHOP")
    assert pre_row["usage"]["unknown_attempts"] == 1
    assert pre_row["usage"]["tokens"]["uncached_input_tokens"] == baseline_uncached
    assert pre_row["usage"]["cost"]["has_plan"] is False

    # Run the real SubagentStop hook after approval starts to deliver the late plan-billed receipt.
    transcript = tmp_path / "agent-read-1.jsonl"
    transcript.write_text(json.dumps({
        "type": "assistant",
        "message": {
            "id": "read-resp-late",
            "model": "claude-sonnet-5-6",
            "usage": {
                "input_tokens": 1200,
                "cache_read_input_tokens": 300,
                "output_tokens": 400,
            },
        },
    }) + "\n", encoding="utf-8")
    stop_payload = {
        "hook_event_name": "SubagentStop",
        "session_id": host_session_id,
        "agent_id": "agent-read-1",
        "cwd": str(shop),
        "agent_transcript_path": str(transcript),
    }
    hook_env = {**os.environ, "PATH": f"{repo.bin}{os.pathsep}{os.environ.get('PATH', '')}"}
    hook_result = {}
    writer_done = threading.Event()

    def run_late_hook():
        time.sleep(0.3)
        done = subprocess.run(
            ["sh", "-c", stop_cmd],
            input=json.dumps(stop_payload),
            cwd=shop,
            env=hook_env,
            capture_output=True,
            text=True,
        )
        hook_result["returncode"] = done.returncode
        hook_result["stdout"] = done.stdout
        hook_result["stderr"] = done.stderr
        writer_done.set()

    writer = threading.Thread(target=run_late_hook)
    writer.start()
    try:
        approved = hook(repo, claude_plan(claude_payload, amended, cwd=shop))
        assert approved.returncode == 0, approved.stdout + approved.stderr
    finally:
        writer.join(timeout=10)
    assert writer_done.is_set()
    assert hook_result["returncode"] == 0, hook_result
    assert hook_result["stdout"] == ""

    # Push approved story branch to origin so the fresh clone reads it without local logs.
    repo.git("merge", "-q", "--no-edit", "story/SHOP")
    _land_fixture(repo)

    # Fresh clone without local logs must show both reads once with distinct api_key and plan billing.
    fresh = _fresh_clone_board(repo, tmp_path, "fresh-late")
    row = next(item for item in fresh["items"] if item["id"] == "SHOP")
    usage = row["usage"]
    assert usage["attempts"] == expected_attempts
    assert usage["unknown_attempts"] == 0
    assert usage["tokens"]["uncached_input_tokens"] == baseline_uncached + 1200
    assert usage["tokens"]["cache_read_tokens"] == 300
    assert usage["tokens"]["output_tokens"] == baseline_output + 400
    assert usage["cost"]["has_plan"] is True
    plan_groups = [g for g in usage["groups"] if g["billing"] == "plan"]
    assert len(plan_groups) == 1
    assert plan_groups[0]["attempts"] == 1
    assert plan_groups[0]["unknown_attempts"] == 0
    assert plan_groups[0]["tokens"]["uncached_input_tokens"] == 1200
    assert plan_groups[0]["tokens"]["cache_read_tokens"] == 300
    assert plan_groups[0]["tokens"]["output_tokens"] == 400
    assert row["automation_seconds"] >= 10.0

    # Re-reading on the checkout with both local logs and saved notes never double-counts.
    local_data = json.loads(repo.forge("board", "--json").stdout)
    local_row = next(item for item in local_data["items"] if item["id"] == "SHOP")
    assert local_row["usage"]["attempts"] == expected_attempts
    assert local_row["usage"]["tokens"] == usage["tokens"]
    assert local_row["automation_seconds"] == row["automation_seconds"]


@pytest.mark.platform
def test_16_approval_bounds_wait_when_claude_read_hook_never_reports(
    repo, gh, tmp_path, claude_payload, monkeypatch
):
    shop, amended, events_path, _stop_cmd, _session_id = _setup_native_claude_read(
        repo, gh, tmp_path, monkeypatch
    )
    attempt_ids = _recorded_read_attempts(events_path)
    expected_attempts = len(attempt_ids)
    assert expected_attempts >= 2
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
    assert usage["unknown_attempts"] == 1
    assert f"1 of {expected_attempts} runs missing tokens" == usage["coverage_display"]
    assert usage["cost"]["has_plan"] is False
    assert usage["tokens"]["uncached_input_tokens"] == baseline_uncached
    assert usage["tokens"]["output_tokens"] == baseline_output
    assert row["automation_seconds"] >= 10.0
    assert usage["cost"]["status"] == "partial"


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


def test_18_late_distinct_attempt_in_same_run_survives_in_fresh_clone(
    repo, gh, tmp_path, claude_payload
):
    _configured(repo, gh, tmp_path, "new", ("SHOP",))
    says = repo.bin / "claude-says.md"
    says.write_text("No findings.\n", encoding="utf-8")
    shop = new_story(repo, "SHOP")
    doc = shop / "plans/SHOP.md"
    doc.write_text(DOC, encoding="utf-8")
    events_path = repo.path / ".git/forge/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    first_attempt = {
        "event": "usage attempt",
        "item": "SHOP",
        "attempt_id": "same-run-1",
        "run_id": "run-shared",
        "activity": "read",
        "family": "claude",
        "model": "claude-sonnet-5-6",
        "billing": "api_key",
        "status": "completed",
        "started_at": "2026-10-09T09:00:00+00:00",
        "ended_at": "2026-10-09T09:00:10+00:00",
        "duration_seconds": 10.0,
        "uncached_input_tokens": 400,
        "output_tokens": 100,
    }
    with events_path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(first_attempt) + "\n")
    assert repo.forge("read", "SHOP").returncode == 0

    # A second distinct attempt in the same run arrives after read commit and before approval,
    # with an earlier start time than the first attempt's end time.
    late_sibling = {
        "event": "usage attempt",
        "item": "SHOP",
        "attempt_id": "same-run-2",
        "run_id": "run-shared",
        "activity": "read",
        "family": "claude",
        "model": "claude-sonnet-5-6",
        "billing": "api_key",
        "status": "completed",
        "started_at": "2026-10-09T09:00:05+00:00",
        "ended_at": "2026-10-09T09:00:17+00:00",
        "duration_seconds": 12.0,
        "uncached_input_tokens": 900,
        "output_tokens": 250,
    }
    with events_path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(late_sibling) + "\n")
    expected_attempts = len(_recorded_read_attempts(events_path))
    expected_uncached = _recorded_token_sum(events_path, "SHOP", "uncached_input_tokens")
    expected_output = _recorded_token_sum(events_path, "SHOP", "output_tokens")

    approved = hook(repo, claude_plan(claude_payload, DOC, cwd=shop))
    assert approved.returncode == 0, approved.stdout + approved.stderr
    repo.git("merge", "-q", "--no-edit", "story/SHOP")
    _land_fixture(repo)

    fresh = _fresh_clone_board(repo, tmp_path, "fresh-same-run")
    row = next(item for item in fresh["items"] if item["id"] == "SHOP")
    assert row["usage"]["attempts"] == expected_attempts
    assert row["usage"]["tokens"]["uncached_input_tokens"] == expected_uncached
    assert row["usage"]["tokens"]["output_tokens"] == expected_output
    assert row["automation_seconds"] >= 22.0

    # Local board with both saved notes and local events must not double-count either attempt.
    local_data = json.loads(repo.forge("board", "--json").stdout)
    local_row = next(item for item in local_data["items"] if item["id"] == "SHOP")
    assert local_row["usage"]["attempts"] == expected_attempts
    assert local_row["usage"]["tokens"] == row["usage"]["tokens"]
    assert local_row["automation_seconds"] == row["automation_seconds"]


def test_19_board_summary_defers_usage_until_full_board(repo, gh, tmp_path, claude_payload):
    from test_board_server import get, live

    _configured(repo, gh, tmp_path, "new", ("SHOP",))
    says = repo.bin / "claude-says.md"
    says.write_text("No findings.\n", encoding="utf-8")
    shop = new_story(repo, "SHOP")
    (shop / "plans/SHOP.md").write_text(DOC, encoding="utf-8")
    events_path = repo.path / ".git/forge/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    read_attempt = {
        "event": "usage attempt",
        "item": "SHOP",
        "attempt_id": "summary-read-1",
        "run_id": "run-summary-1",
        "activity": "read",
        "family": "claude",
        "model": "claude-sonnet-5-6",
        "billing": "api_key",
        "status": "completed",
        "started_at": "2026-10-09T09:00:00+00:00",
        "ended_at": "2026-10-09T09:00:10+00:00",
        "duration_seconds": 10.0,
        "uncached_input_tokens": 700,
        "output_tokens": 150,
    }
    with events_path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(read_attempt) + "\n")
    assert repo.forge("read", "SHOP").returncode == 0
    assert hook(repo, claude_plan(claude_payload, DOC, cwd=shop)).returncode == 0
    repo.git("merge", "-q", "--no-edit", "story/SHOP")
    _land_fixture(repo)

    remote = repo.git("remote", "get-url", "origin")
    clone_dir = tmp_path / "fresh-summary"
    repo.git("clone", "-q", remote, str(clone_dir))
    saved_path = repo.path
    repo.path = clone_dir
    try:
        with live(repo) as url:
            status, _, body = get(url, "/board.json?page=releases")
            assert status == 200, body
            summary_view = json.loads(body)
            summary_row = next(item for item in summary_view["items"] if item["id"] == "SHOP")
            assert "usage" not in summary_row
            assert "automation_seconds" not in summary_row

            status, _, detail_body = get(url, "/board.json?page=item&id=SHOP")
            assert status == 200, detail_body
            full_row = json.loads(detail_body)["item"]
    finally:
        repo.path = saved_path
    assert full_row["usage"]["attempts"] >= 1
    assert full_row["usage"]["tokens"]["uncached_input_tokens"] >= 700
    assert full_row["usage"]["tokens"]["output_tokens"] >= 150
    assert full_row["automation_seconds"] >= 10.0


def test_20_legacy_read_snapshot_preserves_dedup_boundary_across_reread_and_approval(
    repo, gh, tmp_path, claude_payload
):
    _configured(repo, gh, tmp_path, "new", ("SHOP",))
    says = repo.bin / "claude-says.md"
    says.write_text("No findings.\n", encoding="utf-8")
    shop = new_story(repo, "SHOP")
    doc = shop / "plans/SHOP.md"
    doc.write_text(DOC, encoding="utf-8")
    events_path = repo.path / ".git/forge/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    earlier_attempt = {
        "event": "usage attempt",
        "item": "SHOP",
        "attempt_id": "earlier-read-1",
        "run_id": "run-earlier-1",
        "activity": "read",
        "family": "claude",
        "model": "claude-sonnet-5-6",
        "billing": "api_key",
        "status": "completed",
        "started_at": "2026-10-09T09:00:00+00:00",
        "ended_at": "2026-10-09T09:00:10+00:00",
        "duration_seconds": 10.0,
        "uncached_input_tokens": 600,
        "output_tokens": 120,
    }
    with events_path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(earlier_attempt) + "\n")
    assert repo.forge("read", "SHOP").returncode == 0

    # Rewrite the committed snapshot to the earlier cutoff-only format (no settled_attempts)
    # while earlier_attempt remains in local events.jsonl, then run a second read and approval.
    notes_path = shop / "plans/SHOP.read.md"
    rewritten = []
    for line in notes_path.read_text("utf-8").splitlines(keepends=True):
        if line.startswith("usage: "):
            snap = json.loads(line[len("usage: "):].strip())
            snap.pop("settled_attempts", None)
            snap.pop("settled_before", None)
            line = f"usage: {json.dumps(snap, sort_keys=True, separators=(',', ':'))}\n"
        rewritten.append(line)
    notes_path.write_text("".join(rewritten), encoding="utf-8")
    repo.git("add", "plans/SHOP.read.md", cwd=shop)
    repo.git("commit", "-qm", "Simulate earlier cutoff-only snapshot", cwd=shop)

    amended = DOC.replace("come back to it later", "come back to it on another day")
    doc.write_text(amended, encoding="utf-8")
    assert repo.forge("read", "SHOP").returncode == 0
    approved = hook(repo, claude_plan(claude_payload, amended, cwd=shop))
    assert approved.returncode == 0, approved.stdout + approved.stderr

    expected_attempts = len(_recorded_read_attempts(events_path))
    expected_uncached = _recorded_token_sum(events_path, "SHOP", "uncached_input_tokens")
    expected_output = _recorded_token_sum(events_path, "SHOP", "output_tokens")

    repo.git("merge", "-q", "--no-edit", "story/SHOP")
    _land_fixture(repo)

    fresh = _fresh_clone_board(repo, tmp_path, "fresh-legacy-transition")
    row = next(item for item in fresh["items"] if item["id"] == "SHOP")
    assert row["usage"]["attempts"] == expected_attempts
    assert row["usage"]["tokens"]["uncached_input_tokens"] == expected_uncached
    assert row["usage"]["tokens"]["output_tokens"] == expected_output
    local_data = json.loads(repo.forge("board", "--json").stdout)
    local_row = next(item for item in local_data["items"] if item["id"] == "SHOP")
    assert local_row["usage"]["attempts"] == expected_attempts
    assert local_row["usage"]["tokens"] == row["usage"]["tokens"]
