"""CTO executive metrics endpoint computes AI unit economics, once-per-story cold-read usage
(excluded from per-merge and per-developer averages), per-row pricing completeness across stages,
models, and developers, and round-tagged rework tax with coverage.
Exercises src/forge/workflows/board_cto.py and src/forge/workflows/board_cto_people.py
through live HTTP on /board.json?page=cto.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from test_board_counts import github
from test_board_cto_metrics import _record_body, team  # noqa: F401 -- pytest fixture reused from sibling test
from test_board_cto_v2_metrics import _clear_board_cache, _full_weeks, _pr
from test_board_server import clone, get, live, pushed

pytestmark = pytest.mark.platform

STORY = "FORGE-BOARD-CTO-2"


def _usage_receipt(
    attempt_id: str,
    activity: str,
    model: str,
    billing: str,
    at: datetime,
    *,
    rnd: int | None = None,
    uncached: int | None = None,
    cache_read: int | None = None,
    cache_write_5m: int | None = None,
    cache_write_1h: int | None = None,
    cache_write: int | None = None,
    output: int | None = None,
    reasoning: int | None = None,
) -> dict:
    row: dict = {
        "event": "usage attempt",
        "attempt_id": attempt_id,
        "run_id": f"run-{attempt_id}",
        "activity": activity,
        "model": model,
        "billing": billing,
        "status": "completed",
        "started_at": at.isoformat(),
        "ended_at": (at + timedelta(seconds=30)).isoformat(),
        "duration_seconds": 30.0,
    }
    if rnd is not None:
        row["round"] = rnd
    if uncached is not None:
        row["uncached_input_tokens"] = uncached
    if cache_read is not None:
        row["cache_read_tokens"] = cache_read
    if cache_write_5m is not None:
        row["cache_write_5m_tokens"] = cache_write_5m
    if cache_write_1h is not None:
        row["cache_write_1h_tokens"] = cache_write_1h
    if cache_write is not None:
        row["cache_write_tokens"] = cache_write
    if output is not None:
        row["output_tokens"] = output
    if reasoning is not None:
        row["reasoning_tokens"] = reasoning
    return row


def test_2_cto_cost_prices_stages_models_story_reads_rework_tax_and_dev_usage(
    team, tmp_path, monkeypatch,
):
    _clear_board_cache(team)
    teammate = clone(team, tmp_path)
    now = datetime.now(timezone.utc)
    week_starts = _full_weeks(now, 6)
    window_end = week_starts[5] + timedelta(days=7)
    pinned_now = window_end + timedelta(days=2, hours=12)
    monkeypatch.setenv("FORGE_NOW", pinned_now.isoformat())

    # Use a date after EFFECTIVE_2026_10_01 so all dated rates match deterministically.
    price_day = "2026-10-15"
    t_mixed = week_starts[2] + timedelta(days=1, hours=10)
    t_rework = week_starts[3] + timedelta(days=1, hours=12)
    t_part1 = week_starts[5] + timedelta(days=1, hours=10)
    t_part2 = week_starts[5] + timedelta(days=2, hours=14)

    ana = {"login": "ana", "name": "Ana Silva"}
    ben = {"login": "ben", "name": "Ben Ode"}
    cara = {"login": "cara", "name": "Cara Lin"}

    # Story STORY-COST has two priced cold reads saved in plans/STORY-COST.read.md frontmatter.
    # Read 1: claude-sonnet-5-6 (100k uncached = $0.20, 10k output = $0.10 -> $0.30, 110,000 tokens)
    # Read 2: claude-sonnet-5-6 (50k uncached = $0.10, 5k output = $0.05 -> $0.15, 55,000 tokens)
    # Total story reads: 165,000 tokens, $0.45 (complete).
    story_read_usage = {
        "groups": [
            {
                "model": "claude-sonnet-5-6",
                "activity": "read",
                "billing": "api_key",
                "price_date": price_day,
                "attempts": 2,
                "unknown_attempts": 0,
                "duration_seconds": 90.0,
                "tokens": {
                    "uncached_input_tokens": 150_000,
                    "cache_read_tokens": 0,
                    "cache_write_5m_tokens": 0,
                    "cache_write_1h_tokens": 0,
                    "cache_write_tokens": 0,
                    "output_tokens": 15_000,
                    "reasoning_tokens": None,
                },
            }
        ],
        "incomplete_history": False,
    }
    read_notes_md = (
        "---\n"
        f"reader: claude\n"
        f"read_at: {t_part1.isoformat()}\n"
        "round: 2\n"
        "passed: yes\n"
        f"usage: {json.dumps(story_read_usage, sort_keys=True, separators=(',', ':'))}\n"
        "---\n\n"
        "No findings.\n"
    )

    # Plan-billed part 1 authored by Ana Silva: 20,000 billable tokens on plan.
    p1_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_part1 - timedelta(hours=1)).isoformat()}]},
        "ended_at": t_part1.isoformat(),
        "events": [
            _usage_receipt(
                "cost-p1-a1", "build", "claude-sonnet-5-6", "plan",
                t_part1 - timedelta(minutes=30), rnd=1, uncached=18_000, output=2_000,
            ),
        ],
        "timings": [],
    })
    # Plan-billed part 2 authored by Ben Ode: 30,000 billable tokens on plan.
    p2_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_part2 - timedelta(hours=1)).isoformat()}]},
        "ended_at": t_part2.isoformat(),
        "events": [
            _usage_receipt(
                "cost-p2-a1", "build", "claude-sonnet-5-6", "plan",
                t_part2 - timedelta(minutes=30), rnd=1, uncached=25_000, output=5_000,
            ),
        ],
        "timings": [],
    })

    # API-priced fix by Cara Lin: Round 1 + Round 2 + untagged folded usage.
    # Also includes reasoning_tokens on OpenAI receipt to ensure it is NOT double-counted.
    # Round 1 (gpt-6.1-sol): 100k uncached + 20k output = 120,000 billable tokens (reasoning 50,000 excluded)
    #   Cost: 0.1 * $2.00 + 0.02 * $10.00 = $0.40
    # Round 2 (gpt-6.1-sol): 60k uncached + 20k output = 80,000 billable tokens
    #   Cost: 0.06 * $2.00 + 0.02 * $10.00 = $0.32
    # Untagged folded usage (gpt-6.1-sol, review): 50k uncached + 0 output = 50,000 billable tokens
    #   Cost: 0.05 * $2.00 = $0.10
    # Note: `until` is older than the Round 1/2 receipt timestamps so compact_usage keeps both.
    rework_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_rework - timedelta(hours=2)).isoformat()}]},
        "ended_at": t_rework.isoformat(),
        "usage": {
            "groups": [
                {
                    "model": "gpt-6.1-sol",
                    "activity": "review",
                    "billing": "api_key",
                    "price_date": price_day,
                    "attempts": 1,
                    "unknown_attempts": 0,
                    "duration_seconds": 15.0,
                    "tokens": {
                        "uncached_input_tokens": 50_000,
                        "cache_read_tokens": 0,
                        "cache_write_5m_tokens": 0,
                        "cache_write_1h_tokens": 0,
                        "cache_write_tokens": 0,
                        "output_tokens": 0,
                        "reasoning_tokens": None,
                    },
                }
            ],
            "incomplete_history": False,
        },
        "events": [
            _usage_receipt(
                "cost-rw-r1", "build", "gpt-6.1-sol", "api_key",
                t_rework - timedelta(minutes=90), rnd=1, uncached=100_000, output=20_000, reasoning=50_000,
            ),
            _usage_receipt(
                "cost-rw-r2", "build", "gpt-6.1-sol", "api_key",
                t_rework - timedelta(minutes=45), rnd=2, uncached=60_000, output=20_000,
            ),
        ],
        "timings": [],
    })

    # Mixed-model fix by Cara Lin in build stage:
    # - priced model `claude-opus-5-6` with one measured attempt (100k uncached = $0.40, 10k output = $0.20 -> $0.60)
    #   AND one missing-token attempt of the SAME model -> model row must be "partial"!
    # - unsupported model `mystery-model-z` with tokens -> model row must be "unavailable", cost_usd None!
    mixed_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_mixed - timedelta(hours=2)).isoformat()}]},
        "ended_at": t_mixed.isoformat(),
        "events": [
            _usage_receipt(
                "cost-mx-opus-ok", "build", "claude-opus-5-6", "api_key",
                t_mixed - timedelta(minutes=60), uncached=100_000, output=10_000,
            ),
            _usage_receipt(
                "cost-mx-opus-miss", "build", "claude-opus-5-6", "api_key",
                t_mixed - timedelta(minutes=50),
            ),
            _usage_receipt(
                "cost-mx-unknown", "build", "mystery-model-z", "api_key",
                t_mixed - timedelta(minutes=40), uncached=40_000, output=10_000,
            ),
        ],
        "timings": [],
    })

    story_doc = (
        "# STORY-COST\n\n"
        "Owner: ana\n\n"
        "## What changes for you\n\n"
        "Adds cost tracking.\n\n"
        "## Tasks\n\n"
        "| ID | Title | Depends on | Scope | Developer |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| P1 | Plan part one | | src/a.py | ana |\n"
        "| P2 | Plan part two | P1 | src/b.py | ben |\n"
    )
    files = {
        "plans/STORY-COST.md": story_doc,
        "plans/STORY-COST.read.md": read_notes_md,
        ".factory/stories/STORY-COST/story.json": json.dumps({
            "kind": "story",
            "title": "Cost story with two reads",
            "status": "done",
            "owner": "Ana Silva",
            "steps": [{"step": "start", "at": (t_part1 - timedelta(days=1)).isoformat()}, {"step": "merged", "at": t_part2.isoformat()}],
        }),
        ".factory/stories/STORY-COST/tasks/P1.json": json.dumps({
            "kind": "task",
            "branch": "task/STORY-COST-P1",
            "title": "Plan part one",
            "status": "merged",
            "owner": "Ana Silva",
            "steps": [{"step": "start", "at": (t_part1 - timedelta(hours=1)).isoformat()}, {"step": "merged", "at": t_part1.isoformat()}],
        }),
        ".factory/stories/STORY-COST/tasks/P2.json": json.dumps({
            "kind": "task",
            "branch": "task/STORY-COST-P2",
            "title": "Plan part two",
            "status": "merged",
            "owner": "Ben Ode",
            "steps": [{"step": "start", "at": (t_part2 - timedelta(hours=1)).isoformat()}, {"step": "merged", "at": t_part2.isoformat()}],
        }),
        ".factory/fixes/rework-tax.json": json.dumps({
            "kind": "fix",
            "branch": "fix/rework-tax",
            "why": "Round tagged rework fix",
            "done_when": "Done",
            "status": "merged",
            "owner": "Cara Lin",
            "steps": [{"step": "start", "at": (t_rework - timedelta(hours=2)).isoformat()}, {"step": "merged", "at": t_rework.isoformat()}],
        }),
        ".factory/fixes/mixed-models.json": json.dumps({
            "kind": "fix",
            "branch": "fix/mixed-models",
            "why": "Mixed model completeness fix",
            "done_when": "Done",
            "status": "merged",
            "owner": "Cara Lin",
            "steps": [{"step": "start", "at": (t_mixed - timedelta(hours=2)).isoformat()}, {"step": "merged", "at": t_mixed.isoformat()}],
        }),
    }
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", t_part2.isoformat())
        dated.setenv("GIT_COMMITTER_DATE", t_part2.isoformat())
        pushed(teammate, "Seed CTO AI cost history", files)
    team.git("fetch", "-q", "origin")
    team.git("merge", "-q", "--ff-only", "origin/main")

    prs = [
        _pr(10, "fix/mixed-models", t_mixed, mixed_body, cara, [".factory/fixes/mixed-models.json"]),
        _pr(11, "fix/rework-tax", t_rework, rework_body, cara, [".factory/fixes/rework-tax.json"]),
        _pr(12, "task/STORY-COST-P1", t_part1, p1_body, ana, [".factory/stories/STORY-COST/tasks/P1.json"]),
        _pr(13, "task/STORY-COST-P2", t_part2, p2_body, ben, [".factory/stories/STORY-COST/tasks/P2.json"]),
    ]
    github(SimpleNamespace(repo=team, gh=team.gh), prs)
    _clear_board_cache(team)

    with live(team) as url:
        # 1) ?last=2 selects ONLY the two plan-billed parts (P1, P2) of STORY-COST.
        code_two, _, raw_two = get(url, "/board.json?page=cto&last=2")
        assert code_two == 200, raw_two
        two = json.loads(raw_two)
        c2 = two["ai_cost"]
        # Story reads counted ONCE: 165,000 tokens, $0.45.
        assert c2["story_reads_tokens"] == 165_000
        assert c2["story_reads_cost_usd"] == pytest.approx(0.45, abs=1e-6)
        assert c2["story_reads_cost_status"] == "complete"
        assert c2["total_cost_usd"] == pytest.approx(0.45, abs=1e-6)
        assert c2["total_tokens"] == 165_000 + 20_000 + 30_000
        assert c2["priced_items"] == 0
        assert c2["plan_only_items"] == 2
        assert c2["cost_per_merge_usd"] is None
        assert c2["tokens_per_merge"] == 25_000  # (20k + 30k) / 2, excluding shared story reads
        assert c2["measured_usage_items"] == 2
        assert c2["usage_coverage_pct"] == 100.0
        # Neither Ana nor Ben is charged for the shared story cold read.
        p2_by_name = {p["name"]: p for p in two["people"]}
        assert p2_by_name["Ana Silva"]["cost_per_merge_usd"] is None
        assert p2_by_name["Ana Silva"]["cost_status"] == "on_plan"
        assert p2_by_name["Ana Silva"]["tokens_per_merge"] == 20_000
        assert p2_by_name["Ben Ode"]["cost_per_merge_usd"] is None
        assert p2_by_name["Ben Ode"]["cost_status"] == "on_plan"
        assert p2_by_name["Ben Ode"]["tokens_per_merge"] == 30_000

        # 2) ?last=1 selects ONLY P2; story reads are STILL counted exactly once ($0.45, 165,000 tokens).
        code_one, _, raw_one = get(url, "/board.json?page=cto&last=1")
        assert code_one == 200, raw_one
        one = json.loads(raw_one)
        c1 = one["ai_cost"]
        assert c1["story_reads_tokens"] == 165_000
        assert c1["story_reads_cost_usd"] == pytest.approx(0.45, abs=1e-6)
        assert c1["total_cost_usd"] == pytest.approx(0.45, abs=1e-6)
        assert c1["priced_items"] == 0
        assert c1["plan_only_items"] == 1
        assert c1["cost_per_merge_usd"] is None
        assert c1["tokens_per_merge"] == 30_000

        # 3) Full sample: priced + plan + untagged folded + round-tagged + unsupported + missing-token same model.
        code_all, _, raw_all = get(url, "/board.json?page=cto")
        assert code_all == 200, raw_all
        data = json.loads(raw_all)
        ai = data["ai_cost"]

        # Total tokens: story reads (165k) + P1 (20k) + P2 (30k) + rework (120k + 80k + 50k = 250k) + mixed (110k + 50k = 160k) = 625,000
        # (reasoning_tokens=50,000 on gpt-6.1-sol is NOT double-counted!)
        assert ai["total_tokens"] == 625_000
        assert ai["story_reads_tokens"] == 165_000
        assert ai["story_reads_cost_usd"] == pytest.approx(0.45, abs=1e-6)
        assert ai["status"] == "partial"
        # Total USD: story reads ($0.45) + rework ($0.40 + $0.32 + $0.10 = $0.82) + mixed opus ($0.60) = $1.87
        assert ai["total_cost_usd"] == pytest.approx(1.87, abs=1e-6)
        assert ai["priced_items"] == 2
        assert ai["plan_only_items"] == 2
        # cost_per_merge_usd = (0.82 + 0.60) / 2 = 0.71 (never diluted by plan items or story reads!)
        assert ai["cost_per_merge_usd"] == 0.71
        assert ai["tokens_per_merge"] == 115_000  # (20k + 30k + 250k + 160k) / 4

        # Round-tagged rework tax with coverage:
        # Round 1: P1 (20k) + P2 (30k) + rework R1 (120k) = 170,000
        # Round 2: rework R2 (80k) = 80,000
        # round_tagged_tokens = 250,000 -> rework_tax_pct = 80k / 250k = 32.0%
        # coverage = 250k / 625k = 40.0% (< 100%)
        assert ai["first_pass_tokens"] == 170_000
        assert ai["rework_tokens"] == 80_000
        assert ai["round_tagged_tokens"] == 250_000
        assert ai["rework_tax_pct"] == 32.0
        assert ai["rework_tax_coverage_pct"] == 40.0
        assert ai["rework_tax_measured_items"] == 3

        # By activity: build mixes priced + missing-token + unsupported -> "partial".
        by_act = {row["activity"]: row for row in ai["by_activity"]}
        assert by_act["build"]["cost_status"] == "partial"
        assert by_act["build"]["plan_attempts"] == 2
        assert by_act["review"]["cost_status"] == "complete"
        assert by_act["review"]["cost_usd"] == pytest.approx(0.10, abs=1e-6)
        assert by_act["read"]["cost_status"] == "complete"
        assert by_act["read"]["tokens"] == 165_000
        assert by_act["read"]["cost_usd"] == pytest.approx(0.45, abs=1e-6)

        # By model:
        # - gpt-6.1-sol: fully priced -> "complete"
        # - claude-opus-5-6: priced + missing-token attempt of SAME model -> "partial"
        # - mystery-model-z: unsupported model -> "unavailable", cost_usd is None
        # - claude-sonnet-5-6: priced reads (api_key) + plan builds (plan) -> billing "mixed"
        by_model = {row["model"]: row for row in ai["by_model"]}
        assert by_model["gpt-6.1-sol"]["cost_status"] == "complete"
        assert by_model["gpt-6.1-sol"]["billing"] == "api_key"
        assert by_model["gpt-6.1-sol"]["cost_usd"] == pytest.approx(0.82, abs=1e-6)
        assert by_model["claude-opus-5-6"]["cost_status"] == "partial"
        assert by_model["claude-opus-5-6"]["cost_usd"] == pytest.approx(0.60, abs=1e-6)
        assert by_model["mystery-model-z"]["cost_status"] == "unavailable"
        assert by_model["mystery-model-z"]["cost_usd"] is None
        assert by_model["claude-sonnet-5-6"]["billing"] == "mixed"
        assert by_model["claude-sonnet-5-6"]["cost_status"] == "complete"

        # Cara Lin mixes priced rework + mixed/unsupported build -> "partial"
        people = {p["name"]: p for p in data["people"]}
        assert people["Cara Lin"]["cost_status"] == "partial"
        assert people["Cara Lin"]["cost_per_merge_usd"] == 0.71
        assert people["Cara Lin"]["tokens_per_merge"] == 205_000  # (250k + 160k) / 2
