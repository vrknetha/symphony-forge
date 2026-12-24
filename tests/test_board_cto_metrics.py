"""The board header shows SymphonyForge branding and /board.json?page=cto returns executive metrics
and deterministic quality retrospective data from Forge's existing records.
Exercises src/forge/board_app/shell.html, src/forge/board_app/tokens.css,
src/forge/workflows/board_cto.py, and src/forge/workflows/board_server.py through live HTTP.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from test_board_counts import github
from test_board_dependency_timelines import _client
from test_board_server import clone, get, live, pushed

STORY = "FORGE-BOARD-CTO-1"


@pytest.fixture
def team(repo, gh, tmp_path):
    _client(repo, gh, tmp_path, "new")
    gh.respond("pr", "list", stdout="[]")
    gh.respond("api", "graphql", stdout=json.dumps({"data": {"repository": {"pullRequests": {"nodes": []}}}}))
    repo.gh = gh
    return repo


def _record_body(payload: dict) -> str:
    return f"<!-- forge:begin -->\n## How it went\n<!-- forge:time-record {json.dumps(payload)} -->\n<!-- forge:end -->\n"


def _seed_mixed_history(repo, tmp_path, monkeypatch):
    """Seed one complete week with Forge merges (clean-with-nonblocking, failed-review-then-clean,
    multi-round folded+CI failure, unreviewed, and skipped mechanical) plus one non-Forge merge."""
    teammate = clone(repo, tmp_path)
    base_at = (datetime.now(timezone.utc) - timedelta(days=9)).replace(hour=10, minute=0, second=0, microsecond=0)
    t_unrev = base_at + timedelta(minutes=10)
    t_skip = base_at + timedelta(minutes=20)
    t_retry_clean = base_at + timedelta(minutes=30)
    t_clean = base_at + timedelta(minutes=40)
    t_rework = base_at + timedelta(hours=2)
    t_around = base_at + timedelta(hours=3)

    clean_start = (t_clean - timedelta(minutes=30)).isoformat()
    retry_start = (t_retry_clean - timedelta(minutes=25)).isoformat()
    rework_start = (t_rework - timedelta(minutes=90)).isoformat()
    ci_start = (t_rework - timedelta(minutes=20)).isoformat()

    # touch_merge lives ONLY in the published PR time record state, matching real Forge merges.
    clean_body = _record_body({
        "version": 1,
        "state": {
            "status": "merged",
            "touch_tracking": True,
            "touch_ids": ["111111111111111111111111"],
            "touch_merge": "automated",
            "steps": [{"step": "start", "at": clean_start}],
        },
        "ended_at": t_clean.isoformat(),
        "events": [
            {"event": "review result", "at": (t_clean - timedelta(minutes=10)).isoformat(),
             "round": 1, "review_round": 1, "id": "rev-clean-1", "outcome": "clean",
             "findings": [
                 {"title": "Add clearer docs comment", "priority": "P2", "file": "src/a.py"},
                 {"title": "Simpler: remove redundant wrapper", "priority": "P2", "file": "src/a.py"},
             ]},
        ],
        "timings": [
            {"step": "review", "start": (t_clean - timedelta(minutes=12)).isoformat(),
             "duration": 120.0, "outcome": "clean", "round": 1},
        ],
    })

    # A review that failed to finish followed by a clean retry still counts as first-pass clean.
    retry_clean_body = _record_body({
        "version": 1,
        "state": {
            "status": "merged",
            "touch_tracking": True,
            "touch_ids": ["555555555555555555555555"],
            "touch_merge": "automated",
            "steps": [{"step": "start", "at": retry_start}],
        },
        "ended_at": t_retry_clean.isoformat(),
        "events": [
            {"event": "review result", "at": (t_retry_clean - timedelta(minutes=15)).isoformat(),
             "round": 1, "review_round": 1, "id": "rev-err-1", "outcome": "failed", "findings": None},
            {"event": "review result", "at": (t_retry_clean - timedelta(minutes=5)).isoformat(),
             "round": 1, "review_round": 2, "id": "rev-ok-2", "outcome": "clean", "findings": []},
        ],
        "timings": [
            {"step": "review", "start": (t_retry_clean - timedelta(minutes=17)).isoformat(),
             "duration": 60.0, "outcome": "failed", "round": 1},
            {"step": "review", "start": (t_retry_clean - timedelta(minutes=7)).isoformat(),
             "duration": 90.0, "outcome": "clean", "round": 1},
        ],
    })

    rework_body = _record_body({
        "version": 1,
        "state": {
            "status": "merged",
            "touch_tracking": True,
            "touch_ids": [
                "222222222222222222222222",
                "333333333333333333333333",
                "444444444444444444444444",
            ],
            "touch_merge": "444444444444444444444444",
            "steps": [{"step": "start", "at": rework_start}],
        },
        "ended_at": t_rework.isoformat(),
        "summary": {
            "round": 2,
            "until": (t_rework - timedelta(minutes=30)).isoformat(),
            "total_seconds": 3600.0,
            "working_seconds": 2400.0,
            "waiting_seconds": 1200.0,
            "unknown_seconds": 0.0,
            "time_breakdown": {
                "building": 2400.0, "fixing_findings": 0.0, "own_tests": 0.0, "reviewing": 0.0,
                "waiting_in_line": 0.0, "waiting_for_ci": 1200.0, "waiting_for_owner": 0.0,
                "nothing_running": None,
            },
            "intervals": [],
            "seen": [],
            "known": True,
            "rounds": [{
                "round": None,
                "worker_round": None,
                "first": 1,
                "last": 2,
                "reviewed": True,
                "reviews": 2,
                "line": "Rounds 1–2: building 40m; findings: 2 new, 0 repeated",
                "findings": None,
                "new_findings": 2,
                "repeat_findings": 0,
                "seconds": {"building": 2400.0},
            }],
        },
        "events": [
            {"event": "CI result", "at": (t_rework - timedelta(minutes=15)).isoformat(),
             "start": ci_start, "round": 3, "outcome": "failed"},
            {"event": "run end", "kind": "ci", "at": (t_rework - timedelta(minutes=15)).isoformat(),
             "start": ci_start, "round": 3, "outcome": "failed"},
            {"event": "review result", "at": (t_rework - timedelta(minutes=5)).isoformat(),
             "round": 3, "review_round": 3, "id": "rev-rework-3", "outcome": "clean",
             "findings": [
                 {"title": "Missing regression test for edge case", "priority": "P1", "file": "tests/test_x.py"},
                 {"title": "Cache lock fails under load", "priority": "P1", "file": "src/x.py"},
             ]},
        ],
        "timings": [
            {"step": "CI wait", "start": ci_start, "duration": 300.0, "outcome": "failed", "round": 3},
            {"step": "review", "start": (t_rework - timedelta(minutes=7)).isoformat(),
             "duration": 120.0, "outcome": "clean", "round": 3},
        ],
    })

    skip_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": (t_skip - timedelta(minutes=10)).isoformat()}]},
        "ended_at": t_skip.isoformat(),
        "events": [
            {"event": "review result", "at": (t_skip - timedelta(minutes=2)).isoformat(),
             "round": 1, "review_round": 1, "id": "rev-skip-1", "outcome": "clean",
             "mechanical": True, "mechanical_reason": "docs-only", "findings": []},
        ],
        "timings": [],
    })

    # Committed state files intentionally omit touch_merge (Forge only records it in published PR state).
    files = {
        ".factory/fixes/clean-pass.json": json.dumps({
            "kind": "fix", "branch": "fix/clean-pass", "why": "Clean fix with nonblocking note",
            "done_when": "Clean fix done", "status": "merged",
            "touch_tracking": True, "touch_ids": ["111111111111111111111111"],
            "steps": [{"step": "start", "at": clean_start}, {"step": "merged", "at": t_clean.isoformat()}],
        }),
        ".factory/fixes/retry-clean.json": json.dumps({
            "kind": "fix", "branch": "fix/retry-clean", "why": "Review tool retried cleanly",
            "done_when": "Retry clean done", "status": "merged",
            "touch_tracking": True, "touch_ids": ["555555555555555555555555"],
            "steps": [{"step": "start", "at": retry_start}, {"step": "merged", "at": t_retry_clean.isoformat()}],
        }),
        ".factory/fixes/rework-fix.json": json.dumps({
            "kind": "fix", "branch": "fix/rework-fix",
            "why": "A Forge upgrade hit deadbeef forge close --force worst cache issue",
            "done_when": "Rework fix done", "status": "merged",
            "touch_tracking": True,
            "touch_ids": ["222222222222222222222222", "333333333333333333333333"],
            "steps": [{"step": "start", "at": rework_start}, {"step": "merged", "at": t_rework.isoformat()}],
        }),
        ".factory/fixes/unreviewed-fix.json": json.dumps({
            "kind": "fix", "branch": "fix/unreviewed-fix", "why": "Unreviewed historical fix",
            "done_when": "Done", "status": "merged",
            "steps": [{"step": "start", "at": (t_unrev - timedelta(minutes=15)).isoformat()},
                      {"step": "merged", "at": t_unrev.isoformat()}],
        }),
        ".factory/fixes/docs-skip.json": json.dumps({
            "kind": "fix", "branch": "fix/docs-skip", "why": "Mechanical docs fix",
            "done_when": "Done", "status": "merged",
            "steps": [{"step": "start", "at": (t_skip - timedelta(minutes=10)).isoformat()},
                      {"step": "merged", "at": t_skip.isoformat()}],
        }),
    }
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", t_rework.isoformat())
        dated.setenv("GIT_COMMITTER_DATE", t_rework.isoformat())
        pushed(teammate, "Seed CTO metrics fixes", files)
    repo.git("fetch", "-q", "origin")
    repo.git("merge", "-q", "--ff-only", "origin/main")

    ana = {"login": "ana", "name": "Ana Silva"}
    ben = {"login": "ben", "name": "Ben Ode"}

    def pr(number, branch, merged_at, body, who):
        return {
            "number": number, "headRefName": branch, "state": "MERGED", "title": f"PR {branch}",
            "body": body, "isDraft": False, "mergedAt": merged_at.isoformat(),
            "mergedBy": {"login": who["login"]}, "author": who,
            "url": f"https://github.com/acme/app/pull/{number}",
        }

    github(SimpleNamespace(repo=repo, gh=repo.gh), [
        pr(1, "fix/unreviewed-fix", t_unrev, "", ana),
        pr(2, "fix/docs-skip", t_skip, skip_body, ana),
        pr(3, "fix/retry-clean", t_retry_clean, retry_clean_body, ana),
        pr(4, "fix/clean-pass", t_clean, clean_body, ana),
        pr(5, "fix/rework-fix", t_rework, rework_body, ana),
        pr(6, "hotfix-outside-forge", t_around, "", ben),
    ])


def test_1_board_serves_symphonyforge_brand_and_cto_metrics_json(team, tmp_path, monkeypatch):
    # Empty history first: zero shipped in complete weeks, null rates/medians, invalid last returns 400.
    github(SimpleNamespace(repo=team, gh=team.gh), [])
    with live(team) as url:
        status, headers, html_bytes = get(url, "/")
        assert status == 200
        html = html_bytes.decode("utf-8")
        assert "<title>SymphonyForge board</title>" in html
        assert '<svg class="brand-mark"' in html
        assert "SymphonyForge <span class=\"repo\" data-repo></span>" in html
        csp = headers.get("Content-Security-Policy") or ""
        assert "default-src 'none'" in csp and "script-src 'self'" in csp

        code, _, empty_body = get(url, "/board.json?page=cto")
        assert code == 200, empty_body
        empty = json.loads(empty_body)
        assert empty["shipped_total"] == 0
        assert empty["gated_pct"] is None
        assert empty["items_analyzed"] == 0
        assert empty["reviewed_items"] == 0
        assert empty["first_pass_clean"] == 0
        assert empty["first_pass_clean_rate"] is None
        assert empty["median_cycle_seconds"] is None
        assert empty["median_human_touches"] is None
        assert empty["total_extra_rounds"] == 0
        assert empty["total_ci_failures"] == 0
        assert empty["rework_items"] == []

        for bad in ("/board.json?page=cto&last=abc", "/board.json?page=cto&last=0", "/board.json?page=cto&last=201"):
            bad_code, _, bad_body = get(url, bad)
            assert bad_code == 400, (bad, bad_code, bad_body)
            assert "error" in json.loads(bad_body)

    # Populated mixed history: 5 Forge merges + 1 non-Forge merge, folded summary, CI dedup,
    # failed-review retry, skipped mechanical review, prose "Forge upgrade" preserved.
    forge_dir = team.path / ".git" / "forge"
    if forge_dir.is_dir():
        for cached in forge_dir.glob("*.json"):
            cached.unlink()
    _seed_mixed_history(team, tmp_path, monkeypatch)
    with live(team) as url:
        code, _, body = get(url, "/board.json?page=cto")
        assert code == 200, body
        data = json.loads(body)

        # 5 Forge merges + 1 non-Forge merge = 6 shipped, 83.3% gated through Forge.
        assert data["shipped_total"] == 6
        assert data["gated_pct"] == 83.3
        assert data["items_analyzed"] == 5
        # Clean-pass + retry-clean + rework-fix = 3 reviewed; unreviewed + docs-skip excluded.
        assert data["reviewed_items"] == 3
        # Clean-pass (nonblocking finding) + retry-clean (failed tool retry then clean) = 2 first-pass clean.
        assert data["first_pass_clean"] == 2
        assert data["first_pass_clean_rate"] == 66.7
        # Only rework-fix has extra rounds: folded summary (2 reviews) + round 3 = 3 -> 2 extra rounds.
        assert data["total_extra_rounds"] == 2
        # One failed CI wait recorded in CI result + CI wait timing + ci run end -> counted once.
        assert data["total_ci_failures"] == 1
        assert data["partial_history"] is True
        # Touches read from combined PR state: clean-pass (1), retry-clean (1), rework-fix (3) -> median 1.0, total 5, 2 unknown.
        assert data["median_human_touches"] == 1.0
        assert data["total_human_touches"] == 5
        assert data["unknown_human_touches"] == 2
        assert isinstance(data["median_cycle_seconds"], (int, float)) and data["median_cycle_seconds"] > 0
        assert data["categories"]["Test / proof"] >= 1
        assert data["categories"]["Correctness / bug"] >= 1
        assert data["categories"]["Docs / sync"] >= 1
        assert data["categories"]["Simpler / over-engineering"] >= 1

        assert len(data["rework_items"]) == 1
        rework = data["rework_items"][0]
        assert rework["extra_rounds"] == 2
        assert rework["ci_failures"] == 1
        assert "Forge upgrade" in rework["title"]
        assert "deadbeef" not in rework["title"]
        assert "forge close" not in rework["title"].lower()
        assert "--force" not in rework["title"]
        assert "worst" not in rework["title"].lower()

        # ?last=1 selects only the newest merged item (rework-fix).
        code_one, _, body_one = get(url, "/board.json?page=cto&last=1")
        assert code_one == 200, body_one
        newest = json.loads(body_one)
        assert newest["items_analyzed"] == 1
        assert newest["reviewed_items"] == 1
        assert newest["first_pass_clean"] == 0
        assert newest["total_extra_rounds"] == 2
        assert newest["total_ci_failures"] == 1
        assert newest["median_human_touches"] == 3.0

        # Expire prs-cache.json past 60s and simulate GitHub unavailability; stale cache still serves PR records.
        prs_cache = forge_dir / "prs-cache.json"
        if prs_cache.exists():
            saved = json.loads(prs_cache.read_text("utf-8"))
            saved["fetched_at"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
            prs_cache.write_text(json.dumps(saved), "utf-8")
        team.gh.respond("pr", "list", exit=1, stderr="simulated github outage")
        code_stale, _, body_stale = get(url, "/board.json?page=cto")
        assert code_stale == 200, body_stale
        stale = json.loads(body_stale)
        assert stale["reviewed_items"] == 3
        assert stale["first_pass_clean"] == 2
        assert stale["median_human_touches"] == 1.0
        assert stale["total_ci_failures"] == 1
