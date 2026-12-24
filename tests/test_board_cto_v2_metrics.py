"""CTO executive metrics endpoint computes six-week delivery pace, same-population merge mix
(including story PRs), completed stories separately, single-sample cycle and flow efficiency
with measured coverage, bounded six-week story touches, confirmed blocking catches with
incomplete-history flags, and alphabetical author-credited per-developer efficiency.
Exercises src/forge/workflows/board_cto.py and src/forge/workflows/board_cto_people.py
through live HTTP on /board.json?page=cto.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_board_counts import github
from test_board_cto_metrics import _record_body, team  # noqa: F401 -- pytest fixture reused from sibling test
from test_board_server import clone, get, live, pushed

pytestmark = pytest.mark.platform

STORY = "FORGE-BOARD-CTO-2"


def _full_weeks(now: datetime, count: int = 6) -> list[datetime]:
    """The Mondays (00:00 UTC) starting the last `count` complete weeks, oldest first."""
    monday = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=now.weekday())
    return [monday - timedelta(weeks=n) for n in range(count, 0, -1)]


def _pr(number: int, branch: str, merged_at: datetime, body: str, who: dict, files: list[str] | None = None) -> dict:
    return {
        "number": number,
        "headRefName": branch,
        "state": "MERGED",
        "title": f"PR {branch}",
        "body": body,
        "isDraft": False,
        "mergedAt": merged_at.isoformat(),
        "mergedBy": {"login": who["login"]},
        "author": who,
        "url": f"https://github.com/acme/app/pull/{number}",
        "files": [{"path": path} for path in (files or [])],
    }


def _seed_v2_history(repo, tmp_path, monkeypatch):
    """Seed a 6-week repo with:
    - Ana Silva (owner) and Ben Ode (PR author on Ana's task) to verify author-first attribution
    - Prior 3 weeks: 2 merges; recent 3 weeks: 4 merges -> +100.0% pace delta
    - Merge mix across those 6 merges: 2 parts + 1 fix + 1 story PR + 1 outside Forge + 1 extra part = 6
      (exact check: parts=2, fixes=2, stories=1, outside_forge=1 -> 6)
    - One completed two-part story in the 6-week window with tracked touches (story + both parts)
    - Mixed flow sample: one fully measured merge (1h working, 0 unknown) and one 10h partially
      measured merge (1h working, 9h unknown)
    - Confirmed blocking P1 (`disposition == 'blocked'`) vs advisory/dismissed/follow_up/lived_with/light clean
    - Legacy blocked review lacking `disposition` -> unknown_blocking_dispositions > 0
    - Older merge whose committed state merged_at differs from PR mergedAt (preserving touch_merge)
    - Shortened single-round review with findings=None -> partial_history is True
    """
    teammate = clone(repo, tmp_path)
    now = datetime.now(timezone.utc)
    week_starts = _full_weeks(now, 6)

    # Place merges strictly inside the 6 complete UTC weeks.
    # Prior 3 weeks (indices 0, 1, 2): 2 merges total (week 0 and week 2)
    t_old_part = week_starts[0] + timedelta(days=1, hours=10)       # Ana owns, Ben authors -> part 1 (older merge, PR mergedAt != state merged_at)
    t_legacy_blk = week_starts[2] + timedelta(days=1, hours=11)     # Ben -> fix 1 (legacy blocked finding without disposition)
    # Recent 3 weeks (indices 3, 4, 5): 4 merges total
    t_story_pr = week_starts[3] + timedelta(days=1, hours=9)        # Ana -> story PR (merge_mix["stories"] == 1)
    t_part_two = week_starts[4] + timedelta(days=1, hours=12)       # Ana -> part 2 (fully timed flow: 1h working, 1h total, 0 unknown)
    t_partial_flow = week_starts[5] + timedelta(days=1, hours=14)   # Ben -> fix 2 (partial flow: 1h working, 10h total, 9h unknown; confirmed blocking P1)
    t_outside = week_starts[5] + timedelta(days=2, hours=15)        # Ben -> outside Forge

    # Two-part story completed in week 4 (at t_part_two).
    story_key = "STORY-V2"
    part1_key = f"{story_key}/P1"
    part2_key = f"{story_key}/P2"
    touch_approve = "a11111111111111111111111"
    touch_p1 = "b22222222222222222222222"
    touch_p2 = "c33333333333333333333333"
    touch_merge_old = "d44444444444444444444444"

    # Older merge: committed state merged_at is 5 minutes earlier than PR mergedAt.
    state_merged_old = t_old_part - timedelta(minutes=5)
    old_part_body = _record_body({
        "version": 1,
        "state": {
            "status": "merged",
            "touch_tracking": True,
            "touch_ids": [touch_p1, touch_merge_old],
            "touch_merge": touch_merge_old,
            "steps": [{"step": "start", "at": (t_old_part - timedelta(hours=2)).isoformat()}],
        },
        "ended_at": t_old_part.isoformat(),
        "events": [
            {"event": "review result", "at": (t_old_part - timedelta(minutes=30)).isoformat(),
             "round": 1, "review_round": 1, "id": "rev-old-1", "outcome": "clean", "findings": []},
        ],
        "timings": [
            {"step": "review", "start": (t_old_part - timedelta(minutes=32)).isoformat(),
             "duration": 60.0, "outcome": "clean", "round": 1},
        ],
    })

    # Legacy blocked review lacking disposition + shortened single-round entry with findings=None.
    legacy_body = _record_body({
        "version": 1,
        "state": {
            "status": "merged",
            "touch_tracking": True,
            "touch_ids": [],
            "touch_merge": "automated",
            "steps": [{"step": "start", "at": (t_legacy_blk - timedelta(hours=3)).isoformat()}],
        },
        "ended_at": t_legacy_blk.isoformat(),
        "events": [
            {"event": "review result", "at": (t_legacy_blk - timedelta(minutes=20)).isoformat(),
             "round": 2, "review_round": 2, "id": "rev-legacy-2", "outcome": "blocked",
             "findings": [{"title": "Missing permission guard on endpoint", "priority": "P1", "file": "src/api.py"}]},
        ],
        "summary": {
            "round": 1,
            "until": (t_legacy_blk - timedelta(hours=1)).isoformat(),
            "total_seconds": 7200.0,
            "working_seconds": 3600.0,
            "waiting_seconds": 0.0,
            "unknown_seconds": 3600.0,
            "time_breakdown": {
                "building": 3600.0, "fixing_findings": 0.0, "own_tests": 0.0, "reviewing": 0.0,
                "waiting_in_line": 0.0, "waiting_for_ci": 0.0, "waiting_for_owner": 0.0,
                "nothing_running": None,
            },
            "intervals": [],
            "seen": [],
            "known": False,
            "rounds": [{
                "round": 1,
                "worker_round": 1,
                "first": None,
                "last": None,
                "reviewed": True,
                "reviews": 1,
                "line": "Round 1: building 1h",
                "findings": None,
                "new_findings": None,
                "repeat_findings": None,
                "seconds": {"building": 3600.0},
            }],
        },
        "timings": [
            {"step": "review", "start": (t_legacy_blk - timedelta(minutes=22)).isoformat(),
             "duration": 60.0, "outcome": "blocked", "round": 2},
        ],
    })

    # Fully timed merge: 1h total, 1h working, 0 wait, 0 unknown (100% flow efficiency for this item alone).
    p2_start = t_part_two - timedelta(hours=1)
    p2_body = _record_body({
        "version": 1,
        "state": {
            "status": "merged",
            "touch_tracking": True,
            "touch_ids": [touch_p2],
            "touch_merge": "automated",
            "steps": [{"step": "start", "at": p2_start.isoformat()}],
        },
        "ended_at": t_part_two.isoformat(),
        "summary": {
            "round": 0,
            "until": t_part_two.isoformat(),
            "total_seconds": 3600.0,
            "working_seconds": 3600.0,
            "waiting_seconds": 0.0,
            "unknown_seconds": 0.0,
            "time_breakdown": {
                "building": 3600.0, "fixing_findings": 0.0, "own_tests": 0.0, "reviewing": 0.0,
                "waiting_in_line": 0.0, "waiting_for_ci": 0.0, "waiting_for_owner": 0.0,
                "nothing_running": None,
            },
            "intervals": [
                {"start": p2_start.isoformat(), "end": t_part_two.isoformat(), "kind": "working", "category": "building"},
            ],
            "seen": [],
            "known": True,
            "rounds": [],
        },
        "events": [
            # Light / advisory review with P1 text that was clean (must NOT count as blocking_findings_caught).
            {"event": "review result", "at": t_part_two.isoformat(),
             "round": 1, "review_round": 1, "id": "rev-p2-1", "outcome": "clean",
             "findings": [
                 {"title": "Advisory note about timeout", "priority": "P1", "file": "src/b.py", "disposition": "follow_up"},
                 {"title": "Dismissed cache concern", "priority": "P1", "file": "src/b.py", "disposition": "dismissed"},
             ]},
        ],
        "timings": [
            {"step": "review", "start": t_part_two.isoformat(),
             "duration": 0.0, "outcome": "clean", "round": 1},
        ],
    })

    # Partially timed merge: 10h total, 1h working, 0 wait, 9h unknown (MUST be excluded from flow_efficiency_pct).
    pf_start = t_partial_flow - timedelta(hours=10)
    pf_body = _record_body({
        "version": 1,
        "state": {
            "status": "merged",
            "touch_tracking": True,
            "touch_ids": [],
            "touch_merge": "automated",
            "steps": [{"step": "start", "at": pf_start.isoformat()}],
        },
        "ended_at": t_partial_flow.isoformat(),
        "summary": {
            "round": 2,
            "until": t_partial_flow.isoformat(),
            "total_seconds": 36000.0,
            "working_seconds": 3600.0,
            "waiting_seconds": 0.0,
            "unknown_seconds": 32400.0,
            "time_breakdown": {
                "building": 3600.0, "fixing_findings": 0.0, "own_tests": 0.0, "reviewing": 0.0,
                "waiting_in_line": 0.0, "waiting_for_ci": 0.0, "waiting_for_owner": 0.0,
                "nothing_running": None,
            },
            "intervals": [
                {"start": pf_start.isoformat(), "end": (pf_start + timedelta(hours=1)).isoformat(), "kind": "working", "category": "building"},
                {"start": (pf_start + timedelta(hours=1)).isoformat(), "end": t_partial_flow.isoformat(), "kind": "unknown", "category": "unknown"},
            ],
            "seen": [],
            "known": True,
            "rounds": [{
                "round": 1,
                "worker_round": 1,
                "first": None,
                "last": None,
                "reviewed": True,
                "reviews": 1,
                "line": "Round 1: building 30m",
                "findings": [
                    {"title": "Race condition in state lock", "priority": "P1", "file": "src/lock.py", "disposition": "blocked"},
                    {"title": "Accepted minor edge case", "priority": "P2", "file": "src/lock.py", "disposition": "accepted"},
                    {"title": "Split follow-up retry", "priority": "P2", "file": "src/lock.py", "disposition": "split"},
                    {"title": "Pending check", "priority": "P2", "file": "src/lock.py", "disposition": "pending"},
                    {"title": "Lived with parse path", "priority": "P2", "file": "src/lock.py", "disposition": "lived_with"},
                ],
                "new_findings": 5,
                "repeat_findings": 0,
                "seconds": {"building": 1800.0},
            }, {
                "round": 2,
                "worker_round": 2,
                "first": None,
                "last": None,
                "reviewed": True,
                "reviews": 1,
                "line": "Round 2: building 30m",
                "findings": [],
                "new_findings": 0,
                "repeat_findings": 0,
                "seconds": {"building": 1800.0},
            }],
        },
        "events": [
            # Genuinely blocking P1 with disposition == "blocked" alongside non-blocking dispositions.
            {"event": "review result", "at": (t_partial_flow - timedelta(hours=2)).isoformat(),
             "round": 1, "review_round": 1, "id": "rev-pf-1", "outcome": "blocked",
             "findings": [
                 {"title": "Race condition in state lock", "priority": "P1", "file": "src/lock.py", "disposition": "blocked"},
                 {"title": "Accepted minor edge case", "priority": "P2", "file": "src/lock.py", "disposition": "accepted"},
                 {"title": "Split follow-up retry", "priority": "P2", "file": "src/lock.py", "disposition": "split"},
                 {"title": "Pending check", "priority": "P2", "file": "src/lock.py", "disposition": "pending"},
                 {"title": "Lived with parse path", "priority": "P2", "file": "src/lock.py", "disposition": "lived_with"},
             ]},
            {"event": "review result", "at": (t_partial_flow - timedelta(minutes=20)).isoformat(),
             "round": 2, "review_round": 2, "id": "rev-pf-2", "outcome": "clean", "findings": []},
        ],
        "timings": [
            {"step": "review", "start": (t_partial_flow - timedelta(hours=2, minutes=2)).isoformat(),
             "duration": 60.0, "outcome": "blocked", "round": 1},
            {"step": "review", "start": (t_partial_flow - timedelta(minutes=22)).isoformat(),
             "duration": 60.0, "outcome": "clean", "round": 2},
        ],
    })

    story_doc = (
        f"# {story_key}\n\n"
        "Owner: ana\n\n"
        "## What changes for you\n\n"
        "Adds CTO metrics.\n\n"
        "## Tasks\n\n"
        "| ID | Title | Depends on | Scope | Developer |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| P1 | Part one | | src/a.py | ana |\n"
        "| P2 | Part two | P1 | src/b.py | ana |\n"
    )
    open_story_doc = (
        "# STORY-OPEN\n\n"
        "Owner: ana\n\n"
        "## What changes for you\n\n"
        "Open story owned by Ana.\n\n"
        "## Tasks\n\n"
        "| ID | Title | Depends on | Scope | Developer |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| O1 | Open part | | src/open.py | ana |\n"
    )
    files = {
        f"plans/{story_key}.md": story_doc,
        "plans/STORY-OPEN.md": open_story_doc,
        ".factory/stories/STORY-OPEN/story.json": json.dumps({
            "kind": "story",
            "title": "Open story owned by Ana",
            "status": "approved",
            "steps": [{"step": "start", "at": t_outside.isoformat()}],
        }),
        f".factory/stories/{story_key}/story.json": json.dumps({
            "kind": "story",
            "title": "CTO v2 metrics story",
            "status": "done",
            "owner": "Ana Silva",
            "touch_tracking": True,
            "touch_ids": [touch_approve],
            "steps": [
                {"step": "start", "at": (week_starts[0] + timedelta(hours=1)).isoformat()},
                {"step": "merged", "at": t_part_two.isoformat()},
            ],
        }),
        f".factory/stories/{story_key}/tasks/P1.json": json.dumps({
            "kind": "task",
            "branch": f"task/{story_key}-P1",
            "title": "Part one authored by Ben",
            "status": "merged",
            "owner": "Ana Silva",
            "touch_tracking": True,
            "touch_ids": [touch_p1],
            "steps": [
                {"step": "start", "at": (t_old_part - timedelta(hours=2)).isoformat()},
                {"step": "merged", "at": state_merged_old.isoformat()},
            ],
        }),
        f".factory/stories/{story_key}/tasks/P2.json": json.dumps({
            "kind": "task",
            "branch": f"task/{story_key}-P2",
            "title": "Part two owned and authored by Ana",
            "status": "merged",
            "owner": "Ana Silva",
            "touch_tracking": True,
            "touch_ids": [touch_p2],
            "steps": [
                {"step": "start", "at": p2_start.isoformat()},
                {"step": "merged", "at": t_part_two.isoformat()},
            ],
        }),
        ".factory/fixes/legacy-blk.json": json.dumps({
            "kind": "fix",
            "branch": "fix/legacy-blk",
            "why": "Legacy blocked review fix",
            "done_when": "Done",
            "status": "merged",
            "owner": "Ben Ode",
            "touch_tracking": True,
            "touch_ids": [],
            "steps": [
                {"step": "start", "at": (t_legacy_blk - timedelta(hours=3)).isoformat()},
                {"step": "merged", "at": t_legacy_blk.isoformat()},
            ],
        }),
        ".factory/fixes/partial-flow.json": json.dumps({
            "kind": "fix",
            "branch": "fix/partial-flow",
            "why": "Partial flow with confirmed blocking P1",
            "done_when": "Done",
            "status": "merged",
            "owner": "Ben Ode",
            "touch_tracking": True,
            "touch_ids": [],
            "steps": [
                {"step": "start", "at": pf_start.isoformat()},
                {"step": "merged", "at": t_partial_flow.isoformat()},
            ],
        }),
    }
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", t_outside.isoformat())
        dated.setenv("GIT_COMMITTER_DATE", t_outside.isoformat())
        pushed(teammate, "Seed CTO v2 metrics history", files)
    repo.git("fetch", "-q", "origin")
    repo.git("merge", "-q", "--ff-only", "origin/main")
    repo.git("switch", "-qc", "task/STORY-OPEN-O1")
    repo.write(".factory/stories/STORY-OPEN/tasks/O1.json", json.dumps({
        "kind": "task",
        "branch": "task/STORY-OPEN-O1",
        "title": "Open part owned by Ana",
        "status": "started",
        "steps": [{"step": "start", "at": t_outside.isoformat()}],
    }))
    repo.git("add", ".factory/stories/STORY-OPEN/tasks/O1.json")
    repo.git("commit", "-qm", "Start open part owned by Ana")

    ana = {"login": "ana", "name": "Ana Silva"}
    ben = {"login": "ben", "name": "Ben Ode"}

    prs = [
        _pr(10, f"task/{story_key}-P1", t_old_part, old_part_body, ben, [f".factory/stories/{story_key}/tasks/P1.json"]),
        _pr(11, "fix/legacy-blk", t_legacy_blk, legacy_body, ben, [".factory/fixes/legacy-blk.json"]),
        _pr(12, f"story/{story_key}", t_story_pr, "", ana, [f".factory/stories/{story_key}/story.json"]),
        _pr(13, f"task/{story_key}-P2", t_part_two, p2_body, ana, [f".factory/stories/{story_key}/tasks/P2.json"]),
        _pr(14, "fix/partial-flow", t_partial_flow, pf_body, ben, [".factory/fixes/partial-flow.json"]),
        _pr(15, "hotfix/outside-forge", t_outside, "", ben, ["README.md"]),
    ]
    github(SimpleNamespace(repo=repo, gh=repo.gh), prs)
    return prs, {
        "story_key": story_key,
        "part1_key": part1_key,
        "part2_key": part2_key,
    }


def _clear_board_cache(repo) -> None:
    forge_dir = Path(repo.path) / ".git" / "forge"
    if forge_dir.is_dir():
        for cached in forge_dir.glob("*.json"):
            cached.unlink()


def test_1_cto_metrics_computes_pace_single_sample_flow_blocking_catches_and_author_efficiency(
    team, tmp_path, monkeypatch,
):
    _clear_board_cache(team)
    _seed_v2_history(team, tmp_path, monkeypatch)

    with live(team) as url:
        code, _, raw = get(url, "/board.json?page=cto")
        assert code == 200, raw
        data = json.loads(raw)

        # Delivery pace, active dev leverage, same-population merge mix, completed stories separately.
        assert data["trends_incomplete"] is False
        assert data["shipped_total"] == 6
        assert data["weeks_counted"] == 6
        assert data["merges_per_week"] == 1.0
        # Prior 3 weeks = 2 merges, recent 3 weeks = 4 merges -> +100.0%
        assert data["pace_delta_pct"] == 100.0
        assert data["gated_pct"] == 83.3  # 5 of 6 through Forge
        assert data["active_devs"] == 2
        assert data["merges_per_active_dev_week"] == 0.5  # 6 / (2 * 6)
        mix = data["merge_mix"]
        assert mix == {"parts": 2, "fixes": 2, "stories": 1, "outside_forge": 1}
        assert mix["parts"] + mix["fixes"] + mix["stories"] + mix["outside_forge"] == data["shipped_total"]
        assert data["completed_stories_6w"] == 1

        # Bounded six-week story touches: approval (1) + P1 (1 + merge touch = 2) + P2 (1, automated) = 4 distinct touches.
        assert data["stories_with_touches"] == 1
        assert data["median_story_touches"] == 4.0

        # Older merge preserved touch_merge despite committed merged_at differing from PR mergedAt:
        # Touches: P1=2, P2=1, legacy-blk=0, partial-flow=0 -> 4 tracked, 0 unknown, 50% zero-touch, 75% <=1.
        assert data["tracked_touch_items"] == 4
        assert data["unknown_human_touches"] == 0
        assert data["zero_touch_pct"] == 50.0
        assert data["autonomous_merge_pct"] == 75.0

        # Blocking findings: only disposition == "blocked" on rev-pf-1 counts (1).
        # Legacy rev-legacy-1 lacks disposition -> unknown_blocking_dispositions == 1.
        # Shortened single-round entry on legacy-blk -> partial_history is True.
        assert data["blocking_findings_caught"] == 1
        assert data["unknown_blocking_dispositions"] == 1
        assert data["partial_history"] is True
        assert data["blocking_findings_incomplete"] is True

        # Category tightening: "permission guard" and "race condition / lock" map to Correctness / bug.
        assert data["categories"]["Correctness / bug"] >= 2

        # Mixed flow sample (?last=2 selects partial-flow and P2):
        # P2 is fully timed (1h working, 0 unknown); partial-flow has 9h unknown (excluded from flow_efficiency_pct).
        code_two, _, raw_two = get(url, "/board.json?page=cto&last=2")
        assert code_two == 200, raw_two
        mixed = json.loads(raw_two)
        assert mixed["items_analyzed"] == 2
        assert mixed["measured_flow_items"] == 1
        assert mixed["partial_flow_items"] == 1
        assert mixed["flow_efficiency_pct"] == 100.0
        assert mixed["median_unknown_seconds"] is not None and mixed["median_unknown_seconds"] > 0

        # Partial-only query (?last=1 selects partial-flow): flow_efficiency_pct must be None.
        code_one, _, raw_one = get(url, "/board.json?page=cto&last=1")
        assert code_one == 200, raw_one
        partial_only = json.loads(raw_one)
        assert partial_only["measured_flow_items"] == 0
        assert partial_only["partial_flow_items"] == 1
        assert partial_only["flow_efficiency_pct"] is None
        assert partial_only["median_unknown_seconds"] == 32400.0

        # Author-credited alphabetical per-developer efficiency:
        people = data["people"]
        names = [p["name"] for p in people]
        assert names == sorted(names, key=str.casefold)
        by_name = {p["name"]: p for p in people}
        assert "Ana Silva" in by_name and "Ben Ode" in by_name
        ana_row, ben_row = by_name["Ana Silva"], by_name["Ben Ode"]
        # Ana owns open story + open part O1 (and P1, which Ben authored) and authored 2 PRs in trends (story PR + P2).
        assert ana_row["open"] == 1
        assert ana_row["stories_owned"] == 1
        assert ana_row["shipped_6w"] == 2
        assert ana_row["reviewed_items"] == 1
        assert ana_row["first_pass_clean"] == 1
        assert ana_row["first_pass_clean_rate"] == 100.0
        assert ana_row["tokens_per_merge"] is None
        assert ana_row["cost_per_merge_usd"] is None
        assert ana_row["cost_status"] == "unavailable"
        # Ben authored P1 (owned by Ana!), legacy-blk, partial-flow, and outside-forge -> 4 PRs in trends.
        assert ben_row["open"] == 0
        assert ben_row["stories_owned"] == 0
        assert ben_row["shipped_6w"] == 4
        # Ben's analyzed merges are P1 (clean), legacy-blk (blocked), partial-flow (blocked -> clean).
        assert ben_row["reviewed_items"] == 3
        assert ben_row["first_pass_clean"] == 1
        assert ben_row["first_pass_clean_rate"] == 33.3
        assert ben_row["median_human_touches"] == 0.0

    # Capped/unknown week: mark one past week incomplete via prs-week cache and verify trends_incomplete is True.
    forge_dir = Path(team.path) / ".git" / "forge"
    now = datetime.now(timezone.utc)
    week_starts = _full_weeks(now, 6)
    capped_file = forge_dir / f"prs-week-{week_starts[0]:%Y-%m-%d}.json"
    capped_rows = [
        _pr(1000 + i, f"bulk-{i}", week_starts[0] + timedelta(hours=1), "", {"login": "ben", "name": "Ben Ode"})
        for i in range(1000)
    ]
    capped_file.write_text(
        json.dumps({"fetched_at": now.isoformat(), "data": capped_rows}),
        encoding="utf-8",
    )
    prs_cache = forge_dir / "prs-cache.json"
    if prs_cache.exists():
        prs_cache.unlink()

    with live(team) as url:
        code_cap, _, raw_cap = get(url, "/board.json?page=cto")
        assert code_cap == 200, raw_cap
        capped = json.loads(raw_cap)
        assert capped["trends_incomplete"] is True
        assert capped["shipped_total"] is None
        assert capped["weeks_counted"] is None
        assert capped["merges_per_week"] is None
        assert capped["gated_pct"] is None
        assert capped["pace_delta_pct"] is None
        assert capped["active_devs"] is None
        assert capped["merges_per_active_dev_week"] is None
        assert capped["merge_mix"] is None
