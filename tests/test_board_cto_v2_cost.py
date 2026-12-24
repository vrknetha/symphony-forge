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
    t_story2_part = week_starts[4] + timedelta(days=1, hours=10)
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

    # Story STORY-COST-2 has one priced cold read with distinct model/tokens/cost:
    # gpt-6.1-terra (50k uncached = $0.05, 10k output = $0.05 -> $0.10, 60,000 tokens).
    story2_read_usage = {
        "groups": [
            {
                "model": "gpt-6.1-terra",
                "activity": "read",
                "billing": "api_key",
                "price_date": price_day,
                "attempts": 1,
                "unknown_attempts": 0,
                "duration_seconds": 45.0,
                "tokens": {
                    "uncached_input_tokens": 50_000,
                    "cache_read_tokens": 0,
                    "cache_write_5m_tokens": 0,
                    "cache_write_1h_tokens": 0,
                    "cache_write_tokens": 0,
                    "output_tokens": 10_000,
                    "reasoning_tokens": None,
                },
            }
        ],
        "incomplete_history": False,
    }
    story2_read_notes_md = (
        "---\n"
        "reader: codex\n"
        f"read_at: {t_story2_part.isoformat()}\n"
        "round: 1\n"
        "passed: yes\n"
        f"usage: {json.dumps(story2_read_usage, sort_keys=True, separators=(',', ':'))}\n"
        "---\n\n"
        "No findings.\n"
    )

    # Plan-billed part 1 authored by Ana Silva: 20,000 billable tokens on plan (claude-sonnet-5-6 mixes with STORY-COST reads).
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
    # Plan-billed part 2 authored by Ben Ode: 30,000 billable tokens on plan-only model claude-haiku-5-5.
    p2_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_part2 - timedelta(hours=1)).isoformat()}]},
        "ended_at": t_part2.isoformat(),
        "events": [
            _usage_receipt(
                "cost-p2-a1", "build", "claude-haiku-5-5", "plan",
                t_part2 - timedelta(minutes=30), rnd=1, uncached=25_000, output=5_000,
            ),
        ],
        "timings": [],
    })
    # Plan-billed part Q1 of STORY-COST-2 authored by Ana Silva: 10,000 billable tokens on plan-only model claude-haiku-5-5.
    q1_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_story2_part - timedelta(hours=1)).isoformat()}]},
        "ended_at": t_story2_part.isoformat(),
        "events": [
            _usage_receipt(
                "cost-q1-a1", "build", "claude-haiku-5-5", "plan",
                t_story2_part - timedelta(minutes=30), rnd=1, uncached=8_000, output=2_000,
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
    story2_doc = (
        "# STORY-COST-2\n\n"
        "Owner: ana\n\n"
        "## What changes for you\n\n"
        "Adds second parent story for read scoping.\n\n"
        "## Tasks\n\n"
        "| ID | Title | Depends on | Scope | Developer |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| Q1 | Second story plan part | | src/c.py | ana |\n"
    )
    files = {
        "plans/STORY-COST.md": story_doc,
        "plans/STORY-COST.read.md": read_notes_md,
        "plans/STORY-COST-2.md": story2_doc,
        "plans/STORY-COST-2.read.md": story2_read_notes_md,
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
        ".factory/stories/STORY-COST-2/story.json": json.dumps({
            "kind": "story",
            "title": "Second cost story with distinct read",
            "status": "done",
            "owner": "Ana Silva",
            "steps": [{"step": "start", "at": (t_story2_part - timedelta(days=1)).isoformat()}, {"step": "merged", "at": t_story2_part.isoformat()}],
        }),
        ".factory/stories/STORY-COST-2/tasks/Q1.json": json.dumps({
            "kind": "task",
            "branch": "task/STORY-COST-2-Q1",
            "title": "Second story plan part",
            "status": "merged",
            "owner": "Ana Silva",
            "steps": [{"step": "start", "at": (t_story2_part - timedelta(hours=1)).isoformat()}, {"step": "merged", "at": t_story2_part.isoformat()}],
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
        _pr(12, "task/STORY-COST-2-Q1", t_story2_part, q1_body, ana, [".factory/stories/STORY-COST-2/tasks/Q1.json"]),
        _pr(13, "task/STORY-COST-P1", t_part1, p1_body, ana, [".factory/stories/STORY-COST/tasks/P1.json"]),
        _pr(14, "task/STORY-COST-P2", t_part2, p2_body, ben, [".factory/stories/STORY-COST/tasks/P2.json"]),
    ]
    github(SimpleNamespace(repo=team, gh=team.gh), prs)
    _clear_board_cache(team)

    with live(team) as url:
        # 1) ?last=2 selects ONLY the two plan-billed parts (P1, P2) of STORY-COST; STORY-COST-2 reads are excluded.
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
        # Plan-only Build stage and plan-only model row must never invent $0.
        c2_by_act = {row["activity"]: row for row in c2["by_activity"]}
        assert c2_by_act["build"]["cost_status"] == "on_plan"
        assert c2_by_act["build"]["cost_usd"] is None
        assert c2_by_act["build"]["tokens"] == 50_000
        assert c2_by_act["build"]["plan_attempts"] == 2
        assert c2_by_act["read"]["cost_status"] == "complete"
        assert c2_by_act["read"]["cost_usd"] == pytest.approx(0.45, abs=1e-6)
        c2_by_model = {row["model"]: row for row in c2["by_model"]}
        assert "gpt-6.1-terra" not in c2_by_model
        assert c2_by_model["claude-sonnet-5-6"]["billing"] == "mixed"
        assert c2_by_model["claude-sonnet-5-6"]["cost_status"] == "complete"
        assert c2_by_model["claude-sonnet-5-6"]["cost_usd"] == pytest.approx(0.45, abs=1e-6)
        assert c2_by_model["claude-haiku-5-5"]["billing"] == "plan"
        assert c2_by_model["claude-haiku-5-5"]["cost_status"] == "on_plan"
        assert c2_by_model["claude-haiku-5-5"]["cost_usd"] is None
        # Neither Ana nor Ben is charged for the shared story cold read.
        p2_by_name = {p["name"]: p for p in two["people"]}
        assert p2_by_name["Ana Silva"]["cost_per_merge_usd"] is None
        assert p2_by_name["Ana Silva"]["cost_status"] == "on_plan"
        assert p2_by_name["Ana Silva"]["tokens_per_merge"] == 20_000
        assert p2_by_name["Ben Ode"]["cost_per_merge_usd"] is None
        assert p2_by_name["Ben Ode"]["cost_status"] == "on_plan"
        assert p2_by_name["Ben Ode"]["tokens_per_merge"] == 30_000

        # 2) ?last=1 selects ONLY P2; STORY-COST reads are counted once and STORY-COST-2 reads are excluded.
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
        c1_by_act = {row["activity"]: row for row in c1["by_activity"]}
        assert c1_by_act["build"]["cost_status"] == "on_plan"
        assert c1_by_act["build"]["cost_usd"] is None
        c1_by_model = {row["model"]: row for row in c1["by_model"]}
        assert "gpt-6.1-terra" not in c1_by_model
        assert c1_by_model["claude-haiku-5-5"]["cost_status"] == "on_plan"
        assert c1_by_model["claude-haiku-5-5"]["cost_usd"] is None

        # 3) ?last=3 expands to include STORY-COST-2/Q1, adding STORY-COST-2's reads exactly once ($0.10, 60,000 tokens).
        code_three, _, raw_three = get(url, "/board.json?page=cto&last=3")
        assert code_three == 200, raw_three
        three = json.loads(raw_three)
        c3 = three["ai_cost"]
        assert c3["story_reads_tokens"] == 225_000  # 165k + 60k
        assert c3["story_reads_cost_usd"] == pytest.approx(0.55, abs=1e-6)  # $0.45 + $0.10
        assert c3["story_reads_cost_status"] == "complete"
        assert c3["total_cost_usd"] == pytest.approx(0.55, abs=1e-6)
        assert c3["total_tokens"] == 225_000 + 20_000 + 30_000 + 10_000
        assert c3["priced_items"] == 0
        assert c3["plan_only_items"] == 3
        assert c3["cost_per_merge_usd"] is None
        assert c3["tokens_per_merge"] == 20_000  # (20k + 30k + 10k) / 3
        c3_by_act = {row["activity"]: row for row in c3["by_activity"]}
        assert c3_by_act["build"]["cost_status"] == "on_plan"
        assert c3_by_act["build"]["cost_usd"] is None
        assert c3_by_act["build"]["plan_attempts"] == 3
        assert c3_by_act["read"]["tokens"] == 225_000
        assert c3_by_act["read"]["cost_usd"] == pytest.approx(0.55, abs=1e-6)
        c3_by_model = {row["model"]: row for row in c3["by_model"]}
        assert c3_by_model["gpt-6.1-terra"]["billing"] == "api_key"
        assert c3_by_model["gpt-6.1-terra"]["cost_status"] == "complete"
        assert c3_by_model["gpt-6.1-terra"]["tokens"] == 60_000
        assert c3_by_model["gpt-6.1-terra"]["cost_usd"] == pytest.approx(0.10, abs=1e-6)
        assert c3_by_model["claude-haiku-5-5"]["billing"] == "plan"
        assert c3_by_model["claude-haiku-5-5"]["cost_status"] == "on_plan"
        assert c3_by_model["claude-haiku-5-5"]["cost_usd"] is None
        p3_by_name = {p["name"]: p for p in three["people"]}
        assert p3_by_name["Ana Silva"]["cost_per_merge_usd"] is None
        assert p3_by_name["Ana Silva"]["cost_status"] == "on_plan"
        assert p3_by_name["Ana Silva"]["tokens_per_merge"] == 15_000  # (20k + 10k) / 2, excluding both story reads
        assert p3_by_name["Ben Ode"]["cost_per_merge_usd"] is None
        assert p3_by_name["Ben Ode"]["cost_status"] == "on_plan"
        assert p3_by_name["Ben Ode"]["tokens_per_merge"] == 30_000

        # 4) Full sample: priced + plan + untagged folded + round-tagged + unsupported + missing-token same model + two stories.
        code_all, _, raw_all = get(url, "/board.json?page=cto")
        assert code_all == 200, raw_all
        data = json.loads(raw_all)
        ai = data["ai_cost"]

        # Total tokens: story reads (165k + 60k = 225k) + P1 (20k) + P2 (30k) + Q1 (10k) + rework (250k) + mixed (160k) = 695,000
        # (reasoning_tokens=50,000 on gpt-6.1-sol is NOT double-counted!)
        assert ai["total_tokens"] == 695_000
        assert ai["story_reads_tokens"] == 225_000
        assert ai["story_reads_cost_usd"] == pytest.approx(0.55, abs=1e-6)
        assert ai["status"] == "partial"
        # Total USD: story reads ($0.45 + $0.10 = $0.55) + rework ($0.40 + $0.32 + $0.10 = $0.82) + mixed opus ($0.60) = $1.97
        assert ai["total_cost_usd"] == pytest.approx(1.97, abs=1e-6)
        assert ai["priced_items"] == 2
        assert ai["plan_only_items"] == 3
        # cost_per_merge_usd = (0.82 + 0.60) / 2 = 0.71 (never diluted by plan items or story reads!)
        assert ai["cost_per_merge_usd"] == 0.71
        assert ai["tokens_per_merge"] == 94_000  # (20k + 30k + 10k + 250k + 160k) / 5

        # Round-tagged rework tax with coverage:
        # Round 1: P1 (20k) + P2 (30k) + Q1 (10k) + rework R1 (120k) = 180,000
        # Round 2: rework R2 (80k) = 80,000
        # round_tagged_tokens = 260,000 -> rework_tax_pct = 80k / 260k = 30.8%
        # coverage = 260k / 695k = 37.4% (< 100%)
        assert ai["first_pass_tokens"] == 180_000
        assert ai["rework_tokens"] == 80_000
        assert ai["round_tagged_tokens"] == 260_000
        assert ai["rework_tax_pct"] == 30.8
        assert ai["rework_tax_coverage_pct"] == 37.4
        assert ai["rework_tax_measured_items"] == 4

        # By activity: build mixes priced ($0.40 + $0.32 + $0.60 = $1.32) + plan + missing-token + unsupported -> "partial".
        by_act = {row["activity"]: row for row in ai["by_activity"]}
        assert by_act["build"]["cost_status"] == "partial"
        assert by_act["build"]["plan_attempts"] == 3
        assert by_act["build"]["cost_usd"] == pytest.approx(1.32, abs=1e-6)
        assert by_act["review"]["cost_status"] == "complete"
        assert by_act["review"]["cost_usd"] == pytest.approx(0.10, abs=1e-6)
        assert by_act["read"]["cost_status"] == "complete"
        assert by_act["read"]["tokens"] == 225_000
        assert by_act["read"]["cost_usd"] == pytest.approx(0.55, abs=1e-6)

        # By model:
        # - gpt-6.1-sol: fully priced -> "complete"
        # - claude-opus-5-6: priced + missing-token attempt of SAME model -> "partial"
        # - gpt-6.1-terra: STORY-COST-2 reads only -> "complete" ($0.10)
        # - mystery-model-z: unsupported model -> "unavailable", cost_usd is None
        # - claude-sonnet-5-6: priced reads (api_key, $0.45) + plan build (plan) -> billing "mixed", cost_usd $0.45
        # - claude-haiku-5-5: plan-only builds -> billing "plan", cost_status "on_plan", cost_usd is None
        by_model = {row["model"]: row for row in ai["by_model"]}
        assert by_model["gpt-6.1-sol"]["cost_status"] == "complete"
        assert by_model["gpt-6.1-sol"]["billing"] == "api_key"
        assert by_model["gpt-6.1-sol"]["cost_usd"] == pytest.approx(0.82, abs=1e-6)
        assert by_model["claude-opus-5-6"]["cost_status"] == "partial"
        assert by_model["claude-opus-5-6"]["cost_usd"] == pytest.approx(0.60, abs=1e-6)
        assert by_model["gpt-6.1-terra"]["cost_status"] == "complete"
        assert by_model["gpt-6.1-terra"]["billing"] == "api_key"
        assert by_model["gpt-6.1-terra"]["cost_usd"] == pytest.approx(0.10, abs=1e-6)
        assert by_model["mystery-model-z"]["cost_status"] == "unavailable"
        assert by_model["mystery-model-z"]["cost_usd"] is None
        assert by_model["claude-sonnet-5-6"]["billing"] == "mixed"
        assert by_model["claude-sonnet-5-6"]["cost_status"] == "complete"
        assert by_model["claude-sonnet-5-6"]["cost_usd"] == pytest.approx(0.45, abs=1e-6)
        assert by_model["claude-haiku-5-5"]["billing"] == "plan"
        assert by_model["claude-haiku-5-5"]["cost_status"] == "on_plan"
        assert by_model["claude-haiku-5-5"]["cost_usd"] is None

        # Cara Lin mixes priced rework + mixed/unsupported build -> "partial"
        people = {p["name"]: p for p in data["people"]}
        assert people["Cara Lin"]["cost_status"] == "partial"
        assert people["Cara Lin"]["cost_per_merge_usd"] == 0.71
        assert people["Cara Lin"]["tokens_per_merge"] == 205_000  # (250k + 160k) / 2
        assert people["Ana Silva"]["cost_status"] == "on_plan"
        assert people["Ana Silva"]["cost_per_merge_usd"] is None
        assert people["Ana Silva"]["tokens_per_merge"] == 15_000
        assert people["Ben Ode"]["cost_status"] == "on_plan"
        assert people["Ben Ode"]["cost_per_merge_usd"] is None
        assert people["Ben Ode"]["tokens_per_merge"] == 30_000
