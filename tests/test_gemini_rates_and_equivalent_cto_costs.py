"""Gemini 4 Neon and Helium API rates, optional API-equivalent pricing across all billing modes,
reconciled story cold-read totals, uncompacted local CI/usage recovery, incomplete-baseline pace
suppression, and compact M/B token formatting, API-equivalent USD display, singular touch grammar,
and unreported zero-token legacy model rows rendered from the real /board.json?page=cto endpoint.

Test-audit:
1. Protects: (a) usage_rates prices Gemini 4 Neon and Helium and prices api_key + plan + unknown
   billing when include_non_api=True while keeping default direct pricing api_key-only;
   (b) /board.json?page=cto reconciles story_reads_tokens strictly to activity=='read', recovers
   uncompacted local CI failures and usage receipts, suppresses pace_delta_pct when Git records
   merged work in a zero-PR baseline week, and exposes reported_attempts + equivalent costs;
   (c) insights.js renders real /board.json?page=cto data with exact M/B formatting (including
   100M and 250M without stripping integer zeros), API-equivalent USD labels, singular
   "1 touch/story", failed CI waits with merge count, and "unreported" for zero-reported models.
2. Regressions: missing Gemini rates, equivalent pricing omitting api_key runs, non-read groups
   inflating story_reads_tokens, compaction dropping local CI failures or usage receipts, fake
   pace acceleration from missing baseline PRs, 100M->1M / 250M->25M formatting bug, mixed-billing
   mislabeling, and bare "0" for legacy models without token reports.
3. Closest existing tests: tests/test_board_cto_v2_cost.py and tests/test_board_cto_v2_ui.py.
4. Exercises real live HTTP /board.json?page=cto and real headless Chrome with zero Forge route
   interception (faking only GitHub at the boundary).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from test_board_counts import github
from test_board_cto_metrics import _record_body, team  # noqa: F401 -- pytest fixture reused
from test_board_cto_v2_cost import _usage_receipt
from test_board_cto_v2_metrics import _clear_board_cache, _full_weeks, _pr
from test_board_releases_insights import PRELUDE, browse
from test_board_server import clone, get, live, pushed

pytestmark = pytest.mark.platform

STORY = "fix-cto-insights-cost-and-numbers"


def _append_local_event(team, event: dict) -> None:
    events_path = team.path / ".git" / "forge" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    with events_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event) + "\n")


def _folded_review(end):
    return {
        "round": 1, "until": (end - timedelta(minutes=35)).isoformat(),
        "total_seconds": 1500, "working_seconds": 1500, "waiting_seconds": 0, "unknown_seconds": 0,
        "time_breakdown": {
            "building": 1500, "fixing_findings": 0, "own_tests": 0, "reviewing": 0,
            "waiting_in_line": 0, "waiting_for_ci": 0, "waiting_for_owner": 0, "nothing_running": None,
        },
        "intervals": [], "seen": [], "known": True,
        "rounds": [{
            "round": 1, "worker_round": 1, "reviewed": True, "line": "Round 1",
            "findings": None, "new_findings": 0, "repeat_findings": 0,
            "seconds": {"building": 1500}, "seconds_known": False,
        }],
    }


def test_1_cto_equivalent_cost_reconciled_reads_and_uncompacted_recovery(team, tmp_path, monkeypatch):
    _clear_board_cache(team)
    teammate = clone(team, tmp_path)
    now = datetime.now(timezone.utc)
    week_starts = _full_weeks(now, 6)
    window_end = week_starts[5] + timedelta(days=7)
    pinned_now = window_end + timedelta(days=2, hours=12)
    monkeypatch.setenv("FORGE_NOW", pinned_now.isoformat())

    price_day = "2026-10-15"
    t_old_git = week_starts[0] + timedelta(days=2, hours=10)
    t_baseline_pr = week_starts[2] + timedelta(days=1, hours=10)
    t_part = week_starts[5] + timedelta(days=1, hours=10)
    t_fix = week_starts[5] + timedelta(days=2, hours=14)
    ana = {"login": "ana", "name": "Ana Silva"}
    ben = {"login": "ben", "name": "Ben Ode"}

    # Read snapshot has a real activity=='read' group (gemini-4-neon, plan: 100k in + 200k cache_read + 10k out = 310k, $0.48)
    # AND a stray non-read group (activity=='build', 90k tokens) that must NOT be counted in story_reads_tokens.
    story_read_usage = {
        "groups": [
            {
                "model": "gemini-4-neon",
                "activity": "read",
                "billing": "plan",
                "price_date": price_day,
                "attempts": 1,
                "unknown_attempts": 0,
                "duration_seconds": 30.0,
                "tokens": {
                    "uncached_input_tokens": 100_000,
                    "cache_read_tokens": 200_000,
                    "cache_write_5m_tokens": 0,
                    "cache_write_1h_tokens": 0,
                    "cache_write_tokens": 0,
                    "output_tokens": 10_000,
                    "reasoning_tokens": None,
                },
            },
            {
                "model": "claude-sonnet-5-6",
                "activity": "build",
                "billing": "api_key",
                "price_date": price_day,
                "attempts": 1,
                "unknown_attempts": 0,
                "duration_seconds": 20.0,
                "tokens": {
                    "uncached_input_tokens": 90_000,
                    "cache_read_tokens": 0,
                    "cache_write_5m_tokens": 0,
                    "cache_write_1h_tokens": 0,
                    "cache_write_tokens": 0,
                    "output_tokens": 0,
                    "reasoning_tokens": None,
                },
            },
        ],
        "incomplete_history": False,
    }
    read_notes_md = (
        "---\n"
        "reader: antigravity\n"
        f"read_at: {t_part.isoformat()}\n"
        "round: 1\n"
        "passed: yes\n"
        f"usage: {json.dumps(story_read_usage, sort_keys=True, separators=(',', ':'))}\n"
        "---\n\n"
        "No findings.\n"
    )

    # Part authored by Ana on Gemini Helium (plan): 200k in + 20k out = 220k tokens -> $0.45 API equiv.
    # Its PR body is compacted/missing an earlier local usage receipt + local CI failure, which live in events.jsonl.
    p1_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_part - timedelta(hours=1)).isoformat()}]},
        "ended_at": t_part.isoformat(),
        "summary": _folded_review(t_part),
        "usage": {
            "groups": [{
                "model": "gemini-helium", "activity": "build", "billing": "plan",
                "price_date": price_day, "attempts": 2, "unknown_attempts": 0,
                "duration_seconds": 60, "tokens": {"uncached_input_tokens": 200_000, "output_tokens": 20_000},
            }],
            "settled_runs": ["run-eq-p1-a"], "settled_attempts": ["eq-p1-b"],
        },
        "events": [],
        "timings": [],
    })
    # Fix authored by Ben combines:
    # - unknown billing build (claude-haiku-5-5): 1M in + 100k out = 1.1M tokens -> $0.15 API equiv ONLY.
    # - api_key review (gpt-6.1-terra): 100k in + 10k out = 110k tokens -> $0.15 in BOTH direct AND equivalent totals!
    # - legacy review run end without tokens (claude-sonnet-5-6): reported_attempts == 0.
    fix_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_fix - timedelta(hours=1)).isoformat()}]},
        "ended_at": t_fix.isoformat(),
        "summary": _folded_review(t_fix),
        # A legacy snapshot counted only the first of two builds before its cutoff.
        "usage": {
            "incomplete_history": True, "until": (t_fix - timedelta(minutes=25)).isoformat(),
            "groups": [{
                "activity": "build", "model": "claude-haiku-5-5", "billing": "unknown",
                "price_date": t_fix.date().isoformat(), "attempts": 1, "unknown_attempts": 0,
                "duration_seconds": 30, "tokens": {"uncached_input_tokens": 600_000, "output_tokens": 100_000},
            }],
        },
        "events": [
            _usage_receipt(
                "eq-fix-build", "build", "claude-haiku-5-5", "unknown",
                t_fix - timedelta(minutes=30), rnd=1, uncached=600_000, output=100_000,
            ),
            _usage_receipt(
                "eq-fix-rev", "review", "gpt-6.1-terra", "api_key",
                t_fix - timedelta(minutes=20), rnd=1, uncached=100_000, output=10_000,
            ),
            {
                "event": "run end",
                "id": "legacy-sonnet-rev-1",
                "run_id": "legacy-sonnet-run-1",
                "item": "eq-fix",
                "kind": "review",
                "model": "claude-sonnet-5-6",
                "outcome": "clean",
                "at": (t_fix - timedelta(minutes=15)).isoformat(),
            },
        ],
        "timings": [],
    })
    baseline_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_baseline_pr - timedelta(hours=1)).isoformat()}]},
        "ended_at": t_baseline_pr.isoformat(),
        "events": [],
        "timings": [],
    })

    story_doc = (
        "# STORY-EQ\n\n"
        "Owner: ana\n\n"
        "## What changes for you\n\n"
        "Tests equivalent costs.\n\n"
        "## Tasks\n\n"
        "| ID | Title | Depends on | Scope | Developer |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| P1 | Equivalent cost part | | src/a.py | ana |\n"
    )
    files = {
        "plans/STORY-EQ.md": story_doc,
        "plans/STORY-EQ.read.md": read_notes_md,
        ".factory/stories/STORY-EQ/story.json": json.dumps({
            "kind": "story",
            "title": "Equivalent cost story",
            "status": "done",
            "owner": "Ana Silva",
            "steps": [{"step": "start", "at": (t_part - timedelta(days=1)).isoformat()}, {"step": "merged", "at": t_part.isoformat()}],
        }),
        ".factory/stories/STORY-EQ/tasks/P1.json": json.dumps({
            "kind": "task",
            "branch": "task/STORY-EQ-P1",
            "title": "Equivalent cost part",
            "status": "merged",
            "owner": "Ana Silva",
            "steps": [{"step": "start", "at": (t_part - timedelta(hours=1)).isoformat()}, {"step": "merged", "at": t_part.isoformat()}],
        }),
        ".factory/fixes/eq-fix.json": json.dumps({
            "kind": "fix",
            "branch": "fix/eq-fix",
            "why": "Mixed billing fix",
            "done_when": "Done",
            "status": "merged",
            "owner": "Ben Ode",
            "steps": [{"step": "start", "at": (t_fix - timedelta(hours=1)).isoformat()}, {"step": "merged", "at": t_fix.isoformat()}],
        }),
        ".factory/fixes/baseline-pr.json": json.dumps({
            "kind": "fix",
            "branch": "fix/baseline-pr",
            "why": "Baseline week PR",
            "done_when": "Done",
            "status": "merged",
            "owner": "Ana Silva",
            "steps": [{"step": "start", "at": (t_baseline_pr - timedelta(hours=1)).isoformat()}, {"step": "merged", "at": t_baseline_pr.isoformat()}],
        }),
        # Git-recorded merged fix in week 0 where GitHub PR inventory has 0 PRs -> must suppress pace_delta_pct!
        ".factory/fixes/pre-migration-git.json": json.dumps({
            "kind": "fix",
            "branch": "fix/pre-migration-git",
            "why": "Pre-migration Git fix without GitHub PR",
            "done_when": "Done",
            "status": "merged",
            "owner": "Ana Silva",
            "steps": [{"step": "start", "at": (t_old_git - timedelta(hours=1)).isoformat()}, {"step": "merged", "at": t_old_git.isoformat()}],
        }),
    }
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", t_old_git.isoformat())
        dated.setenv("GIT_COMMITTER_DATE", t_old_git.isoformat())
        dated.setenv("GIT_AUTHOR_NAME", "ana")
        dated.setenv("GIT_AUTHOR_EMAIL", "old-ana@example.org")
        pushed(teammate, "Start pre-migration Git-only fix", {
            ".factory/fixes/pre-migration-git.json": files.pop(".factory/fixes/pre-migration-git.json"),
        })
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", t_fix.isoformat())
        dated.setenv("GIT_COMMITTER_DATE", t_fix.isoformat())
        pushed(teammate, "Seed Gemini, API-key + plan + unknown billing, and baseline history", files)
    team.git("fetch", "-q", "origin")
    team.git("merge", "-q", "--ff-only", "origin/main")

    _append_local_event(team, {
        **_usage_receipt("eq-fix-local", "build", "claude-haiku-5-5", "unknown",
                         t_fix - timedelta(minutes=28), rnd=1, uncached=400_000, output=0),
        "item": "eq-fix", "at": (t_fix - timedelta(minutes=27)).isoformat(), "id": "local-build",
    })
    for key, end, outcome in [("STORY-EQ/P1", t_part, "clean"), ("eq-fix", t_fix, "blocked")]:
        _append_local_event(team, {
            "item": key, "event": "review result", "id": f"review-{key}", "round": 1,
            "review_round": 1, "outcome": outcome, "at": (end - timedelta(minutes=41)).isoformat(),
            "findings": [] if outcome == "clean" else [{"title": "Wrong total", "disposition": "blocked"}],
        })
    with (team.path / ".git/forge/timings.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "item": "STORY-EQ/P1", "step": "CI wait", "round": 1, "outcome": "failed",
            "start": (t_part - timedelta(minutes=40)).isoformat(), "duration": 120,
        }) + "\n")
    _append_local_event(team, {
        "event": "CI result",
        "id": "local-ci-fail-1",
        "item": "STORY-EQ/P1",
        "outcome": "failed",
        "round": 1,
        "start": (t_part - timedelta(minutes=40)).isoformat(),
        "at": (t_part - timedelta(minutes=38)).isoformat(),
    })
    for attempt in ("eq-p1-a", "eq-p1-b", "eq-p1-local"):
        local = attempt == "eq-p1-local"
        receipt = _usage_receipt(
            attempt, "build", "gemini-helium", "plan", t_part - timedelta(minutes=45),
            rnd=2 if local else 1, uncached=100_000, output=0 if local else 10_000,
        )
        receipt.update(item="STORY-EQ/P1", at=receipt["ended_at"], id=attempt)
        if local:
            _append_local_event(team, {
                **receipt, "id": "started", "status": "started", "at": receipt["started_at"],
                "uncached_input_tokens": None, "output_tokens": None,
            })
        _append_local_event(team, receipt)

    prs = [
        _pr(19, "fix/baseline-pr", t_baseline_pr, baseline_body, ana, [".factory/fixes/baseline-pr.json"]),
        _pr(20, "task/STORY-EQ-P1", t_part, p1_body, ana, [".factory/stories/STORY-EQ/tasks/P1.json"]),
        _pr(21, "fix/eq-fix", t_fix, fix_body, ben, [".factory/fixes/eq-fix.json"]),
    ]
    github(SimpleNamespace(repo=team, gh=team.gh), prs)
    _clear_board_cache(team)

    with live(team) as url:
        code, _, raw = get(url, "/board.json?page=cto")
        assert code == 200, raw
        data = json.loads(raw)

        # Week 0 had 0 GitHub PRs while Git recorded pre-migration-git -> pace_delta_pct must be suppressed!
        assert data["pace_delta_pct"] is None

        # Local uncompacted CI failure must be recovered!
        assert data["total_ci_failures"] == 1
        assert data["ci_failed_items"] == 1
        assert data["reviewed_items"] == 2
        assert data["first_pass_clean"] == 1
        assert data["blocking_findings_caught"] == 1

        ai = data["ai_cost"]
        # Direct API pricing includes ONLY the retained api_key review ($0.15) on fix/eq-fix.
        assert ai["status"] == "partial"
        assert ai["total_cost_usd"] == pytest.approx(0.15, abs=1e-6)
        assert ai["cost_per_merge_usd"] == pytest.approx(0.15, abs=1e-6)
        assert ai["story_reads_cost_usd"] is None
        assert ai["story_reads_cost_status"] == "on_plan"

        # Story reads strictly reconciled to activity=='read' (310k, NOT 400k).
        assert ai["story_reads_tokens"] == 310_000
        by_act = {row["activity"]: row for row in ai["by_activity"]}
        assert by_act["read"]["tokens"] == 310_000
        # Local uncompacted receipt (+100k gemini-helium = +$0.15) is recovered alongside PR receipts!
        assert ai["total_tokens"] == 310_000 + 320_000 + 1_100_000 + 110_000
        assert ai["rework_tokens"] == 100_000
        assert ai["round_tagged_tokens"] == 1_530_000
        assert by_act["build"]["reported_attempts"] == 5
        assert by_act["review"]["unknown_attempts"] == by_act["review"]["reported_attempts"] == 1

        # API-equivalent totals include ALL THREE billing modes (api_key + plan + unknown):
        # Reads (gemini-4-neon, plan): $0.48
        # Build P1 (gemini-helium, plan): PR $0.45 + recovered local $0.15 = $0.60
        # Build fix (claude-haiku-5-5, unknown): $0.15
        # Review fix (gpt-6.1-terra, api_key): $0.15
        # Total API-equivalent = $0.48 + $0.60 + $0.15 + $0.15 = $1.38
        # Per measured merge (P1 $0.60 + fix $0.30) / 2 = $0.45
        assert ai["story_reads_equivalent_cost_usd"] == pytest.approx(0.48, abs=1e-6)
        assert ai["equivalent_cost_usd"] == pytest.approx(1.38, abs=1e-6)
        assert ai["equivalent_cost_per_merge_usd"] == pytest.approx(0.45, abs=1e-6)

        by_model = {row["model"]: row for row in ai["by_model"]}
        assert by_model["gemini-4-neon"]["equivalent_cost_usd"] == pytest.approx(0.48, abs=1e-6)
        assert by_model["gemini-helium"]["tokens"] == 320_000
        assert by_model["gemini-helium"]["equivalent_cost_usd"] == pytest.approx(0.60, abs=1e-6)
        assert by_model["gpt-6.1-terra"]["cost_usd"] == pytest.approx(0.15, abs=1e-6)
        assert by_model["gpt-6.1-terra"]["equivalent_cost_usd"] == pytest.approx(0.15, abs=1e-6)
        assert by_model["claude-haiku-5-5"]["cost_usd"] is None
        assert by_model["claude-haiku-5-5"]["equivalent_cost_usd"] == pytest.approx(0.15, abs=1e-6)
        # Legacy zero-token model exposes reported_attempts == 0!
        assert by_model["claude-sonnet-5-6"]["attempts"] == 1
        assert by_model["claude-sonnet-5-6"]["reported_attempts"] == 0
        assert by_model["claude-sonnet-5-6"]["tokens"] == 0

        people = {p["name"]: p for p in data["people"]}
        assert "ana" not in people
        assert people["Ana Silva"]["login"] == "ana"
        assert people["Ana Silva"]["cost_per_merge_usd"] is None
        assert people["Ana Silva"]["equivalent_cost_per_merge_usd"] == pytest.approx(0.60, abs=1e-6)
        assert people["Ben Ode"]["cost_per_merge_usd"] == pytest.approx(0.15, abs=1e-6)
        assert people["Ben Ode"]["equivalent_cost_per_merge_usd"] == pytest.approx(0.30, abs=1e-6)
        browse(PRELUDE + r"""
import os
with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', executable_path=os.environ.get('PLAYWRIGHT_CHROME_EXECUTABLE_PATH'),
                                headless=True, args=['--no-sandbox'])
    try:
        page = opened(browser, 'light', 'insights')
        cost = page.get_by_role('region', name='Executive summary').locator('.cto-card').nth(3)
        expect(cost.locator('.cto-value')).to_have_text('$0.15 / PR')
        expect(cost).to_contain_text('$0.15 total')
        expect(cost).to_contain_text('story plan reads $0.48 API equiv.')
        expect(cost).not_to_contain_text('incl. $0.48')
        ai_spend = page.get_by_role('region', name='AI spend and efficiency')
        expect(ai_spend).to_contain_text('100% of merge tokens round-tagged (excludes story reads)')
    finally:
        browser.close()
""", url, {})


@pytest.mark.parametrize("read_billing", ["plan", "api_key"])
def test_2_insights_renders_real_compact_mb_tokens_equivalent_cost_and_unreported(team, tmp_path, monkeypatch, read_billing):
    """Real Chrome renders the real /board.json?page=cto endpoint (zero Forge route mocking) for
    100M, 250M, and 1.25B compact tokens, API-equivalent USD costs, singular '1 touch/story',
    failed CI waits, and 'unreported' for legacy models without token reports."""
    _clear_board_cache(team)
    teammate = clone(team, tmp_path)
    now = datetime.now(timezone.utc)
    week_starts = _full_weeks(now, 6)
    window_end = week_starts[5] + timedelta(days=7)
    pinned_now = window_end + timedelta(days=2, hours=12)
    monkeypatch.setenv("FORGE_NOW", pinned_now.isoformat())

    price_day = "2026-10-15"
    t_p1 = week_starts[5] + timedelta(days=1, hours=10)
    t_p2 = week_starts[5] + timedelta(days=2, hours=14)
    ana = {"login": "ana", "name": "Ana Silva"}

    # Only the shared read can be direct API spend. Both merges are on plan.
    story_read_usage = {
        "groups": [
            {
                "model": "gemini-4-neon",
                "activity": "read",
                "billing": read_billing,
                "price_date": price_day,
                "attempts": 1,
                "unknown_attempts": 0,
                "duration_seconds": 60.0,
                "tokens": {
                    "uncached_input_tokens": 100_000_000,
                    "cache_read_tokens": 0,
                    "cache_write_5m_tokens": 0,
                    "cache_write_1h_tokens": 0,
                    "cache_write_tokens": 0,
                    "output_tokens": 0,
                    "reasoning_tokens": None,
                },
            },
        ],
        "incomplete_history": False,
    }
    read_notes_md = (
        "---\n"
        "reader: antigravity\n"
        f"read_at: {t_p1.isoformat()}\n"
        "round: 1\n"
        "passed: yes\n"
        f"usage: {json.dumps(story_read_usage, sort_keys=True, separators=(',', ':'))}\n"
        "---\n\n"
        "No findings.\n"
    )

    # P1: exactly 250,000,000 uncached input on gemini-helium (plan) -> 250M tokens, $375.00 API equiv.
    p1_body = _record_body({
        "version": 1,
        "state": {
            "status": "merged",
            "touch_tracking": True,
            "touch_ids": [],
            "touch_merge": "automated",
            "steps": [{"step": "start", "at": (t_p1 - timedelta(hours=1)).isoformat()}],
        },
        "ended_at": t_p1.isoformat(),
        "events": [
            _usage_receipt(
                "mb-p1", "build", "gemini-helium", "plan",
                t_p1 - timedelta(minutes=30), rnd=1, uncached=250_000_000, output=0,
            ),
            {
                "event": "CI result",
                "id": "mb-ci-fail-1",
                "outcome": "failed",
                "round": 1,
                "start": (t_p1 - timedelta(minutes=20)).isoformat(),
                "at": (t_p1 - timedelta(minutes=18)).isoformat(),
            },
        ],
        "timings": [],
    })
    # P2: 1,250,000,000 uncached input on gemini-4-neon (plan) -> 1.25B tokens, $3,750.00 API equiv.
    # Plus one legacy review run without token reports (claude-sonnet-5-6 -> "unreported").
    p2_body = _record_body({
        "version": 1,
        "state": {
            "status": "merged",
            "touch_tracking": True,
            "touch_ids": [],
            "touch_merge": "automated",
            "steps": [{"step": "start", "at": (t_p2 - timedelta(hours=1)).isoformat()}],
        },
        "ended_at": t_p2.isoformat(),
        "events": [
            _usage_receipt(
                "mb-p2", "build", "gemini-4-neon", "plan",
                t_p2 - timedelta(minutes=30), rnd=1, uncached=1_250_000_000, output=0,
            ),
            _usage_receipt(
                "mb-zero", "build", "gpt-6.1-sol", "plan",
                t_p2 - timedelta(minutes=20), rnd=1, uncached=0, output=0,
            ),
            {
                "event": "run end",
                "id": "mb-legacy-rev",
                "run_id": "mb-legacy-rev-run",
                "item": "STORY-MB/P2",
                "kind": "review",
                "model": "claude-sonnet-5-6",
                "outcome": "clean",
                "at": (t_p2 - timedelta(minutes=10)).isoformat(),
            },
        ],
        "timings": [],
    })

    story_doc = (
        "# STORY-MB\n\n"
        "Owner: ana\n\n"
        "## What changes for you\n\n"
        "Verifies M/B token formatting.\n\n"
        "## Tasks\n\n"
        "| ID | Title | Depends on | Scope | Developer |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| P1 | Quarter-billion part | | src/a.py | ana |\n"
        "| P2 | Billion-token part | P1 | src/b.py | ana |\n"
    )
    files = {
        "plans/STORY-MB.md": story_doc,
        "plans/STORY-MB.read.md": read_notes_md,
        ".factory/stories/STORY-MB/story.json": json.dumps({
            "kind": "story",
            "title": "Compact formatting story",
            "status": "done",
            "owner": "Ana Silva",
            "touch_tracking": True,
            "touch_ids": ["a11111111111111111111111"],
            "touch_merge": "automated",
            "steps": [{"step": "start", "at": (t_p1 - timedelta(days=1)).isoformat()}, {"step": "merged", "at": t_p2.isoformat()}],
        }),
        ".factory/stories/STORY-MB/tasks/P1.json": json.dumps({
            "kind": "task",
            "branch": "task/STORY-MB-P1",
            "title": "Quarter-billion part",
            "status": "merged",
            "owner": "Ana Silva",
            "steps": [{"step": "start", "at": (t_p1 - timedelta(hours=1)).isoformat()}, {"step": "merged", "at": t_p1.isoformat()}],
        }),
        ".factory/stories/STORY-MB/tasks/P2.json": json.dumps({
            "kind": "task",
            "branch": "task/STORY-MB-P2",
            "title": "Billion-token part",
            "status": "merged",
            "owner": "Ana Silva",
            "steps": [{"step": "start", "at": (t_p2 - timedelta(hours=1)).isoformat()}, {"step": "merged", "at": t_p2.isoformat()}],
        }),
    }
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", t_p2.isoformat())
        dated.setenv("GIT_COMMITTER_DATE", t_p2.isoformat())
        pushed(teammate, "Seed real M/B CTO UI fixture", files)
    team.git("fetch", "-q", "origin")
    team.git("merge", "-q", "--ff-only", "origin/main")

    prs = [
        _pr(30, "task/STORY-MB-P1", t_p1, p1_body, ana, [".factory/stories/STORY-MB/tasks/P1.json"]),
        _pr(31, "task/STORY-MB-P2", t_p2, p2_body, ana, [".factory/stories/STORY-MB/tasks/P2.json"]),
    ]
    github(SimpleNamespace(repo=team, gh=team.gh), prs)
    _clear_board_cache(team)

    script = PRELUDE + r"""
import os
with sync_playwright() as p:
    browser = p.chromium.launch(
        channel='chrome',
        executable_path=os.environ.get('PLAYWRIGHT_CHROME_EXECUTABLE_PATH'),
        headless=True,
        args=['--no-sandbox'],
    )
    try:
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.goto(url + '#insights')
        expect(page.locator('main')).to_have_attribute('aria-busy', 'false', timeout=60000)

        # Total tokens: 100M (read) + 250M (P1) + 1.25B (P2) = 1.6B
        # Total API equiv: $300 + $375 + $3,750 = $4,425.00; per merge = ($375 + $3,750) / 2 = $2,062.50
        cards = page.get_by_role('region', name='Executive summary').locator('.cto-card')
        expect(cards.nth(2).locator('.cto-sub').nth(0)).to_contain_text('1 human step/story (target ≤ 3)', timeout=15000)
        cost = cards.nth(3)
        if expected['direct_read']:
            expect(cost.locator('.cto-value')).to_have_text('$2,062.50 API equiv. / PR')
            expect(cost.locator('.cto-sub').nth(0)).to_contain_text('$300.00 total · 1.6B tokens')
            expect(cost.locator('.cto-mix')).to_contain_text('incl. $300.00 story plan reads')
        else:
            expect(cost.locator('.cto-value')).to_have_text('$2,062.50 / PR')
            expect(cost.locator('.cto-sub').nth(0)).to_contain_text('$4,425.00 total (API equiv.) · 1.6B tokens')
            expect(cost.locator('.cto-mix')).to_contain_text('incl. $300.00 story plan reads')

        ai_spend = page.get_by_role('region', name='AI spend and efficiency')
        expect(ai_spend.locator('.cto-summary')).to_contain_text('1.6B reported tokens')
        read_cost = '$300.00' if expected['direct_read'] else '$300.00 API equiv.'
        expect(ai_spend.locator('.cto-summary')).to_contain_text(f'shared story cold reads: 100M tokens ({read_cost})')
        stages = ai_spend.locator('.cto-stages li')
        expect(stages.nth(0).locator('.cto-stage-meta')).to_contain_text('1.5B tokens · $4,125.00')
        expect(stages.nth(1).locator('.cto-stage-meta')).to_contain_text('unreported')
        expect(stages.nth(2).locator('.cto-stage-meta')).to_contain_text('100M tokens · $300.00')

        model_headers = [' '.join(c.split()) for c in ai_spend.locator('.cto-model-table thead th').all_inner_texts()]
        assert model_headers == ['Model', 'Runs', 'Tokens', 'Est. cost'], model_headers
        model_rows = ai_spend.locator('.cto-model-table tbody tr')
        expect(model_rows).to_have_count(4)
        row_texts = [[' '.join(c.split()) for c in model_rows.nth(i).locator('th, td').all_inner_texts()] for i in range(4)]
        assert row_texts[0][0] == 'gemini-4-neon' and row_texts[0][2] == '1.35B', row_texts
        assert row_texts[1][0] == 'gemini-helium' and row_texts[1][2] == '250M', row_texts
        assert row_texts[2][0] == 'claude-sonnet-5-6' and row_texts[2][2] == 'unreported', row_texts
        assert row_texts[3][0] == 'gpt-6.1-sol' and row_texts[3][2] == '0', row_texts
        assert all(len(row) == 4 for row in row_texts), row_texts

        quality = page.get_by_role('region', name='Quality and rework')
        expect(quality.locator('.cto-summary')).to_contain_text('1 failed CI wait (1 merge)')

        people = page.get_by_role('region', name='People', exact=True)
        ana_row = [' '.join(c.split()) for c in people.locator('tbody tr').nth(0).locator('th, td').all_inner_texts()]
        assert ana_row[8].startswith('$2,062.50 ('), ana_row
        page.close()
    finally:
        browser.close()
"""
    with live(team) as url:
        code, _, raw = get(url, "/board.json?page=cto")
        assert code == 200, raw
        assert json.loads(raw)["median_story_touches"] == 1
        browse(script, url, {"direct_read": read_billing == "api_key"})


def test_3_heaviest_merges_uses_matching_published_groups_including_folded_history(team):
    end = datetime.now(timezone.utc) - timedelta(days=1)
    group = {
        "activity": "build", "model": "gemini-helium", "billing": "unknown", "price_date": "2026-12-23",
        "attempts": 2, "unknown_attempts": 0, "duration_seconds": 45,
        "tokens": {"uncached_input_tokens": 400, "cache_read_tokens": 500, "output_tokens": 100},
    }
    prs = []
    for number, groups in [(1, [group]), (2, [group]), (3, [dict(group, tokens={"output_tokens": 10})]),
                           (4, [group, dict(group, model="gemini-4-neon")])]:
        usage = {"groups": groups}
        record = {"version": 1, "state": {}, "events": [], "timings": []}
        if number == 1:
            record["summary"] = {**_folded_review(end), "usage": usage}
        else:
            record["usage"] = usage
        line = "input 1,800 (cached 1,000), output 200" if number == 4 else "input 900 (cached 500), output 100"
        body = _record_body(record).replace("## How it went\n", f"## How it went\nBuild tokens: {line}\n")
        prs.append(_pr(number, f"fix/pr-{number}", end, body, {"login": "ana"}))
    github(SimpleNamespace(repo=team, gh=team.gh), prs)
    _clear_board_cache(team)
    with live(team) as url:
        code, _, raw = get(url, "/board.json?page=insights")
        assert code == 200, raw
        groups = json.loads(raw)["team"]["heaviest_merges"]["groups"]
        rows = {int(row["url"].split("/")[-1]): (g["model"], row["reported"], row["runs"])
                for g in groups for row in g["rows"]}
        assert rows == {1: ("gemini-helium", 2, 2), 2: ("gemini-helium", 2, 2),
                        3: (None, None, None), 4: (None, 4, 4)}
