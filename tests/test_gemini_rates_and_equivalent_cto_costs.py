"""Gemini 4 Neon and Helium API rates, optional API-equivalent pricing, reconciled story cold-read
totals, and compact M/B token formatting, API-equivalent USD fallback, and unreported zero-token
legacy model rows on the Insights page.

Test-audit:
1. Protects: (a) usage_rates contains Gemini 4 Neon and Helium rates and prices plan/unknown
   billing runs only when include_non_api=True; (b) /board.json?page=cto exposes
   equivalent_cost_usd/status across summary, stages, models, story reads, and people, and
   reconciles story_reads_tokens strictly to activity=='read'; (c) insights.js formats M/B token
   counts compactly, falls back to API-equivalent USD when direct API-key pricing is unavailable,
   and shows "unreported" instead of "0" for zero-token legacy model rows.
2. Regressions: missing Gemini rates returning unavailable, plan/unknown runs hiding API-equivalent
   spend, non-read groups in story snapshots inflating story_reads_tokens, raw 9-10 digit token
   strings in Insights, blank/unavailable costs when API-equivalent estimates exist, and "0" shown
   for legacy model rows with zero recorded tokens.
3. Closest existing tests: tests/test_board_cto_v2_cost.py (HTTP cost endpoint) and
   tests/test_board_cto_v2_ui.py (Insights Playwright rendering). Neither covers Gemini rates,
   include_non_api, non-read groups in story read snapshots, M/B formatting, API-equivalent
   fallbacks, or zero-token legacy model rows.
4. Exercises real usage_rates helpers, live HTTP /board.json?page=cto, and real headless Chrome on
   #insights (third-party GitHub / route mocking only).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from test_board_counts import github
from test_board_cto_metrics import _record_body, _seed_mixed_history, team  # noqa: F401 -- pytest fixture reused
from test_board_cto_v2_cost import _usage_receipt
from test_board_cto_v2_metrics import _clear_board_cache, _full_weeks, _pr
from test_board_releases_insights import PRELUDE, browse
from test_board_server import clone, get, live, pushed

pytestmark = pytest.mark.platform

STORY = "fix-cto-insights-cost-and-numbers"


def test_1_cto_equivalent_cost_and_reconciled_story_reads(team, tmp_path, monkeypatch):
    _clear_board_cache(team)
    teammate = clone(team, tmp_path)
    now = datetime.now(timezone.utc)
    week_starts = _full_weeks(now, 6)
    window_end = week_starts[5] + timedelta(days=7)
    pinned_now = window_end + timedelta(days=2, hours=12)
    monkeypatch.setenv("FORGE_NOW", pinned_now.isoformat())

    price_day = "2026-10-15"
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
    p1_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_part - timedelta(hours=1)).isoformat()}]},
        "ended_at": t_part.isoformat(),
        "events": [
            _usage_receipt(
                "eq-p1", "build", "gemini-helium", "plan",
                t_part - timedelta(minutes=30), rnd=1, uncached=200_000, output=20_000,
            ),
        ],
        "timings": [],
    })
    # Fix authored by Ben on Claude Haiku (unknown billing): 1M in + 100k out = 1.1M tokens -> $0.15 API equiv.
    fix_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_fix - timedelta(hours=1)).isoformat()}]},
        "ended_at": t_fix.isoformat(),
        "events": [
            _usage_receipt(
                "eq-fix", "build", "claude-haiku-5-5", "unknown",
                t_fix - timedelta(minutes=30), rnd=1, uncached=1_000_000, output=100_000,
            ),
        ],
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
            "why": "Unknown billing fix",
            "done_when": "Done",
            "status": "merged",
            "owner": "Ben Ode",
            "steps": [{"step": "start", "at": (t_fix - timedelta(hours=1)).isoformat()}, {"step": "merged", "at": t_fix.isoformat()}],
        }),
    }
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", t_fix.isoformat())
        dated.setenv("GIT_COMMITTER_DATE", t_fix.isoformat())
        pushed(teammate, "Seed Gemini and API-equivalent CTO cost history", files)
    team.git("fetch", "-q", "origin")
    team.git("merge", "-q", "--ff-only", "origin/main")

    prs = [
        _pr(20, "task/STORY-EQ-P1", t_part, p1_body, ana, [".factory/stories/STORY-EQ/tasks/P1.json"]),
        _pr(21, "fix/eq-fix", t_fix, fix_body, ben, [".factory/fixes/eq-fix.json"]),
    ]
    github(SimpleNamespace(repo=team, gh=team.gh), prs)
    _clear_board_cache(team)

    with live(team) as url:
        code, _, raw = get(url, "/board.json?page=cto")
        assert code == 200, raw
        data = json.loads(raw)
        ai = data["ai_cost"]

        # Direct API pricing is unavailable (only plan + unknown billing).
        assert ai["status"] == "unavailable"
        assert ai["total_cost_usd"] is None
        assert ai["cost_per_merge_usd"] is None
        assert ai["story_reads_cost_usd"] is None
        assert ai["story_reads_cost_status"] == "on_plan"

        # Story reads strictly reconciled to activity=='read' (310k, NOT 400k).
        assert ai["story_reads_tokens"] == 310_000
        by_act = {row["activity"]: row for row in ai["by_activity"]}
        assert by_act["read"]["tokens"] == 310_000
        assert ai["total_tokens"] == 310_000 + 220_000 + 1_100_000

        # API-equivalent totals across all billing modes.
        # Reads (gemini-4-neon): 0.1*3.00 + 0.2*0.15 + 0.01*15.00 = $0.48
        # Build P1 (gemini-helium): 0.2*1.50 + 0.02*7.50 = $0.45
        # Build fix (claude-haiku-5-5): 1.0*0.10 + 0.1*0.50 = $0.15
        assert ai["story_reads_equivalent_cost_usd"] == pytest.approx(0.48, abs=1e-6)
        assert ai["story_reads_equivalent_cost_status"] == "complete"
        assert ai["equivalent_cost_usd"] == pytest.approx(1.08, abs=1e-6)
        assert ai["equivalent_cost_status"] == "complete"
        assert ai["equivalent_cost_per_merge_usd"] == pytest.approx(0.30, abs=1e-6)

        assert by_act["read"]["equivalent_cost_usd"] == pytest.approx(0.48, abs=1e-6)
        assert by_act["read"]["equivalent_cost_status"] == "complete"
        assert by_act["build"]["equivalent_cost_usd"] == pytest.approx(0.60, abs=1e-6)
        assert by_act["build"]["equivalent_cost_status"] == "complete"

        by_model = {row["model"]: row for row in ai["by_model"]}
        assert "claude-sonnet-5-6" not in by_model
        assert by_model["gemini-4-neon"]["equivalent_cost_usd"] == pytest.approx(0.48, abs=1e-6)
        assert by_model["gemini-4-neon"]["equivalent_cost_status"] == "complete"
        assert by_model["gemini-helium"]["equivalent_cost_usd"] == pytest.approx(0.45, abs=1e-6)
        assert by_model["gemini-helium"]["equivalent_cost_status"] == "complete"
        assert by_model["claude-haiku-5-5"]["equivalent_cost_usd"] == pytest.approx(0.15, abs=1e-6)
        assert by_model["claude-haiku-5-5"]["equivalent_cost_status"] == "complete"

        people = {p["name"]: p for p in data["people"]}
        assert people["Ana Silva"]["cost_per_merge_usd"] is None
        assert people["Ana Silva"]["equivalent_cost_per_merge_usd"] == pytest.approx(0.45, abs=1e-6)
        assert people["Ana Silva"]["equivalent_cost_status"] == "complete"
        assert people["Ben Ode"]["cost_per_merge_usd"] is None
        assert people["Ben Ode"]["equivalent_cost_per_merge_usd"] == pytest.approx(0.15, abs=1e-6)
        assert people["Ben Ode"]["equivalent_cost_status"] == "complete"


def test_2_insights_compact_tokens_equivalent_cost_and_legacy_unreported(team, tmp_path, monkeypatch):
    _seed_mixed_history(team, tmp_path, monkeypatch)
    payload = {
        "trends_incomplete": False,
        "shipped_total": 4,
        "weeks_counted": 6,
        "merges_per_week": 0.7,
        "gated_pct": 100.0,
        "pace_delta_pct": None,
        "active_devs": 1,
        "merges_per_active_dev_week": 0.7,
        "merge_mix": {"parts": 2, "fixes": 2, "stories": 0, "outside_forge": 0},
        "completed_stories_6w": 0,
        "median_cycle_seconds": 1800.0,
        "median_active_seconds": 1200.0,
        "median_wait_seconds": 600.0,
        "median_unknown_seconds": 0.0,
        "flow_efficiency_pct": 66.7,
        "measured_flow_items": 2,
        "partial_flow_items": 0,
        "median_human_touches": 1.0,
        "total_human_touches": 2,
        "unknown_human_touches": 0,
        "tracked_touch_items": 2,
        "zero_touch_pct": 0.0,
        "autonomous_merge_pct": 100.0,
        "median_story_touches": None,
        "stories_with_touches": 0,
        "items_analyzed": 2,
        "reviewed_items": 2,
        "first_pass_clean": 2,
        "first_pass_clean_rate": 100.0,
        "unknown_review_outcome": 0,
        "total_extra_rounds": 0,
        "total_ci_failures": 0,
        "blocking_findings_caught": 0,
        "unknown_blocking_dispositions": 0,
        "blocking_findings_incomplete": False,
        "partial_history": False,
        "categories": {},
        "rework_items": [],
        "ai_cost": {
            "status": "on_plan",
            "total_cost_usd": None,
            "cost_per_merge_usd": None,
            "equivalent_cost_usd": 42.75,
            "equivalent_cost_status": "complete",
            "equivalent_cost_per_merge_usd": 10.69,
            "priced_items": 0,
            "plan_only_items": 2,
            "measured_usage_items": 2,
            "usage_coverage_pct": 100.0,
            "story_reads_tokens": 2_350_000,
            "story_reads_cost_usd": None,
            "story_reads_cost_status": "on_plan",
            "story_reads_equivalent_cost_usd": 4.25,
            "story_reads_equivalent_cost_status": "complete",
            "total_tokens": 1_500_000_000,
            "tokens_per_merge": 748_825_000,
            "by_activity": [
                {
                    "activity": "build",
                    "tokens": 1_250_000_000,
                    "cost_usd": None,
                    "cost_status": "on_plan",
                    "equivalent_cost_usd": 32.5,
                    "equivalent_cost_status": "complete",
                    "attempts": 4,
                    "plan_attempts": 4,
                },
                {
                    "activity": "review",
                    "tokens": 247_650_000,
                    "cost_usd": None,
                    "cost_status": "on_plan",
                    "equivalent_cost_usd": 6.0,
                    "equivalent_cost_status": "complete",
                    "attempts": 2,
                    "plan_attempts": 2,
                },
                {
                    "activity": "read",
                    "tokens": 2_350_000,
                    "cost_usd": None,
                    "cost_status": "on_plan",
                    "equivalent_cost_usd": 4.25,
                    "equivalent_cost_status": "complete",
                    "attempts": 1,
                    "plan_attempts": 1,
                },
            ],
            "by_model": [
                {
                    "model": "gemini-4-neon",
                    "tokens": 1_250_000_000,
                    "cost_usd": None,
                    "cost_status": "on_plan",
                    "equivalent_cost_usd": 32.5,
                    "equivalent_cost_status": "complete",
                    "attempts": 4,
                    "billing": "plan",
                },
                {
                    "model": "legacy-zero-model",
                    "tokens": 0,
                    "cost_usd": None,
                    "cost_status": "unavailable",
                    "equivalent_cost_usd": None,
                    "equivalent_cost_status": "unavailable",
                    "attempts": 3,
                    "billing": "unknown",
                },
            ],
            "first_pass_tokens": 0,
            "rework_tokens": 0,
            "round_tagged_tokens": 0,
            "rework_tax_pct": None,
            "rework_tax_coverage_pct": None,
            "rework_tax_measured_items": 0,
        },
        "people": [
            {
                "name": "Ana Silva",
                "login": "ana",
                "open": 0,
                "stories_owned": 0,
                "shipped_6w": 4,
                "merges_per_week": 0.7,
                "share_pct": 100.0,
                "median_cycle_seconds": 1800.0,
                "reviewed_items": 2,
                "first_pass_clean": 2,
                "first_pass_clean_rate": 100.0,
                "median_human_touches": 1.0,
                "tokens_per_merge": 748_825_000,
                "cost_per_merge_usd": None,
                "cost_status": "on_plan",
                "equivalent_cost_per_merge_usd": 10.69,
                "equivalent_cost_status": "complete",
            },
        ],
    }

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
        page.route('**/board.json?*page=cto*', lambda route: route.fulfill(
            status=200,
            content_type='application/json',
            body=json.dumps(expected['payload']),
        ))
        page.goto(url + '#insights')
        expect(page.locator('main')).to_have_attribute('aria-busy', 'false', timeout=60000)

        summary_card = page.get_by_role('region', name='Executive summary').locator('.cto-card').nth(3)
        expect(summary_card.locator('.cto-value')).to_have_text('$10.69 / merge', timeout=15000)
        expect(summary_card.locator('.cto-sub').nth(0)).to_have_text(
            '$42.75 API equiv. · 1.5B tokens · incl. $4.25 API equiv. story reads · on plan · API equiv.'
        )

        ai_spend = page.get_by_role('region', name='AI spend and efficiency')
        expect(ai_spend.locator('.cto-summary')).to_have_text(
            '1.5B reported tokens · $42.75 API equiv. · on plan · API equiv. · shared story cold reads: 2.35M tokens ($4.25 API equiv.)'
        )
        stages = ai_spend.locator('.cto-stages li')
        expect(stages.nth(0).locator('.cto-stage-meta')).to_have_text('1.25B tokens · $32.50 · on plan · API equiv.')
        expect(stages.nth(1).locator('.cto-stage-meta')).to_have_text('248M tokens · $6.00 · on plan · API equiv.')
        expect(stages.nth(2).locator('.cto-stage-meta')).to_have_text('2.35M tokens · $4.25 · on plan · API equiv.')

        model_rows = ai_spend.locator('.cto-model-table tbody tr')
        expect(model_rows).to_have_count(2)
        assert [' '.join(c.split()) for c in model_rows.nth(0).locator('th, td').all_inner_texts()] == [
            'gemini-4-neon', '4', '1.25B', 'On plan', '$32.50 (API equiv.)',
        ]
        assert [' '.join(c.split()) for c in model_rows.nth(1).locator('th, td').all_inner_texts()] == [
            'legacy-zero-model', '3', 'unreported', 'Unavailable', 'unavailable',
        ]

        people = page.get_by_role('region', name='People', exact=True)
        ana_row = [' '.join(c.split()) for c in people.locator('tbody tr').nth(0).locator('th, td').all_inner_texts()]
        assert ana_row[8] == '$10.69 (API equiv.)', ana_row
        page.close()
    finally:
        browser.close()
"""
    with live(team) as url:
        browse(script, url, {"payload": payload})
