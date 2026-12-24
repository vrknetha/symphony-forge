"""Regression tests for clamped board card text and the hosted origin repo name in the header.

1. Long Needs-you card details on Now clamp to three lines so the pipeline stays visible above
   the fold, and long Most-rework titles on Insights clamp to two lines with the full title kept
   in the tooltip attribute.
2. The board header and snapshot `repo_name` show the hosted `origin` repository name (HTTPS,
   SCP/SSH, and subgroup URLs) and fall back to the main worktree folder name for local bare
   paths, `file://` URLs, or a missing `origin` remote while leaving `repo_root` unchanged.
"""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import PurePath
from types import SimpleNamespace

import pytest

from conftest import REAL_UV
from test_board_counts import github
from test_board_cto_metrics import _record_body, team  # noqa: F401 -- pytest fixture imported for this test
from test_board_server import client, clone, fix, live, pushed, snapshot  # noqa: F401 -- pytest fixtures imported for this test

STORY = "FIX-BOARD-CARD-CLAMP-AND-REPO-NAME"

CLAMP_SCRIPT = r"""
import json, os, sys
from playwright.sync_api import expect, sync_playwright

url, expected = sys.argv[1], json.loads(sys.argv[2])

with sync_playwright() as p:
    browser = p.chromium.launch(
        channel='chrome',
        executable_path=os.environ.get("PLAYWRIGHT_CHROME_EXECUTABLE_PATH"),
        headless=True,
        args=['--no-sandbox'],
    )
    try:
        # 1. Now: long Needs-you detail clamps to 3 lines so In flight stays visible above the fold.
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.goto(url)
        expect(page.get_by_role('status')).to_have_text('Live', timeout=60000)
        needs = page.get_by_role('region', name='Needs you')
        why = needs.locator('.ask-why').first
        expect(why).to_be_visible()
        ask_metrics = why.evaluate('''el => {
            const style = getComputedStyle(el);
            const lh = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.4;
            const rect = el.getBoundingClientRect();
            return {
                height: rect.height,
                lineHeight: lh,
                clamp: style.webkitLineClamp,
                scrollHeight: el.scrollHeight,
                clientHeight: el.clientHeight,
                overflow: style.overflow,
            };
        }''')
        assert ask_metrics['scrollHeight'] > ask_metrics['clientHeight'], ask_metrics
        assert ask_metrics['height'] <= ask_metrics['lineHeight'] * 3 + 1.5, ask_metrics
        assert ask_metrics['clamp'] == '3', ask_metrics

        pipeline = page.get_by_role('region', name='In flight')
        expect(pipeline).to_be_visible()
        pipeline_box = pipeline.bounding_box()
        assert pipeline_box is not None and pipeline_box['y'] + 120 < 900, pipeline_box
        assert page.evaluate('document.documentElement.scrollHeight <= innerHeight'), 'Now page overflows vertically'
        page.close()

        # 2. Insights: long Most-rework title clamps to 2 lines and keeps full text in title attribute.
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.goto(url + '#insights')
        expect(page.get_by_role('status')).to_have_text('Live', timeout=60000)
        rework = page.get_by_role('region', name='Quality and rework').locator('.cto-rework-title').first
        expect(rework).to_be_visible(timeout=30000)
        expect(rework).to_have_text(expected['rework_title'])
        assert rework.get_attribute('title') == expected['rework_title'], rework.get_attribute('title')
        rework_metrics = rework.evaluate('''el => {
            const style = getComputedStyle(el);
            const lh = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.4;
            const rect = el.getBoundingClientRect();
            return {
                height: rect.height,
                lineHeight: lh,
                clamp: style.webkitLineClamp,
                scrollHeight: el.scrollHeight,
                clientHeight: el.clientHeight,
                overflow: style.overflow,
            };
        }''')
        assert rework_metrics['scrollHeight'] > rework_metrics['clientHeight'], rework_metrics
        assert rework_metrics['height'] <= rework_metrics['lineHeight'] * 2 + 1.5, rework_metrics
        assert rework_metrics['clamp'] == '2', rework_metrics
        page.close()
    finally:
        browser.close()
"""

HEADER_SCRIPT = r"""
import json, os, sys
from playwright.sync_api import expect, sync_playwright

url, expected_repo = sys.argv[1], sys.argv[2]

with sync_playwright() as p:
    browser = p.chromium.launch(
        channel='chrome',
        executable_path=os.environ.get("PLAYWRIGHT_CHROME_EXECUTABLE_PATH"),
        headless=True,
        args=['--no-sandbox'],
    )
    try:
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.goto(url)
        expect(page.get_by_role('status')).to_have_text('Live', timeout=60000)
        expect(page.locator('header [data-repo]')).to_have_text(expected_repo)
        page.close()
    finally:
        browser.close()
"""


def _run_browser(script: str, *args: str) -> None:
    done = subprocess.run(
        [REAL_UV or "uv", "run", "--no-project", "--python", "3.11", "--with", "playwright==1.55.0",
         "python", "-c", script, *args],
        capture_output=True, text=True, encoding="utf-8", timeout=240,
    )
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.platform
def test_1_board_clamps_long_now_details_and_insights_rework_titles(team, tmp_path, monkeypatch):  # noqa: F811 -- pytest fixture
    now = datetime.now(timezone.utc).replace(microsecond=0)
    merged_at = now - timedelta(hours=1)
    started_at = now - timedelta(hours=2)
    long_question = " ".join([
        "Should the checkout summary keep showing the discounted subtotal line beside the shipping estimate"
        " when a returning customer switches payment methods during a partial refund review?"
    ] * 6)
    long_rework_title = " ".join([
        "Synchronize long-running background cache invalidation retries across worker restarts"
        " without dropping pending billing reconciliation updates or duplicating invoices"
    ] * 3)

    # Seed one merged fix with rework and a long title for Insights.
    rework_body = _record_body({
        "version": 1,
        "state": {"status": "merged", "steps": [{"step": "start", "at": started_at.isoformat()}]},
        "ended_at": merged_at.isoformat(),
        "events": [
            {"event": "review result", "at": (merged_at - timedelta(minutes=30)).isoformat(),
             "round": 1, "review_round": 1, "id": "rev-clamp-1", "outcome": "blocked",
             "findings": [{"score": "P1", "title": "Not done: handle retry edge case", "status": "open"}]},
            {"event": "review result", "at": (merged_at - timedelta(minutes=5)).isoformat(),
             "round": 2, "review_round": 2, "id": "rev-clamp-2", "outcome": "clean", "findings": []},
        ],
        "timings": [
            {"step": "CI wait", "start": (merged_at - timedelta(minutes=15)).isoformat(),
             "duration": 120.0, "outcome": "failed", "round": 2},
        ],
    })
    teammate = clone(team, tmp_path)
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", merged_at.isoformat())
        dated.setenv("GIT_COMMITTER_DATE", merged_at.isoformat())
        pushed(teammate, "Seed long rework title fix", {
            ".factory/fixes/long-rework.json": json.dumps({
                "kind": "fix", "branch": "fix/long-rework",
                "why": long_rework_title, "done_when": "Cache retries stay safe",
                "status": "merged",
                "steps": [{"step": "start", "at": started_at.isoformat()},
                          {"step": "merged", "at": merged_at.isoformat()}],
            }),
        })
    team.git("fetch", "-q", "origin")
    team.git("merge", "-q", "--ff-only", "origin/main")

    # Seed an open fix waiting on a long owner question for Now via the PR runner-stop record.
    where = fix(team, "long-wait")
    wait_head = team.git("rev-parse", "HEAD", cwd=where).strip()
    stop_payload = json.dumps({
        "head": wait_head, "kind": "owner", "reason": "An owner decision",
        "next_step": "Answer the question", "recipient_login": "ana",
        "question": {"text": long_question, "accepted": True},
    })
    wait_body = f"<!-- forge:begin -->\n<!-- forge:runner-stop {stop_payload} -->\n<!-- forge:end -->"
    team.git("push", "-q", "origin", "HEAD", cwd=where)

    merged_pr = {
        "number": 1, "headRefName": "fix/long-rework", "state": "MERGED", "title": long_rework_title,
        "body": rework_body, "isDraft": False, "mergedAt": merged_at.isoformat(),
        "mergedBy": {"login": "ana"}, "author": {"login": "ana", "name": "Ana Silva"},
        "url": "https://github.com/acme/shop/pull/1",
    }
    open_pr = {
        "number": 2, "headRefName": "fix/long-wait", "headRefOid": wait_head, "state": "OPEN",
        "title": "Checkout summary question", "body": wait_body, "isDraft": False,
        "isCrossRepository": False, "author": {"login": "ana"},
        "url": "https://github.com/acme/shop/pull/2",
        "commits": {"nodes": [{"commit": {"oid": wait_head, "statusCheckRollup": {
            "contexts": {"pageInfo": {"hasNextPage": False}, "nodes": []}}}}]},
    }
    github(SimpleNamespace(repo=team, gh=team.gh), [merged_pr])
    team.gh.respond("api", "graphql", stdout=json.dumps(
        {"data": {"repository": {"pullRequests": {"nodes": [open_pr]}}}}))
    team.gh.respond("pr", "list", "--state", "open", stdout=json.dumps([open_pr]))

    with live(team) as url:
        _run_browser(CLAMP_SCRIPT, url, json.dumps({"rework_title": long_rework_title}))


@pytest.mark.platform
def test_2_board_header_shows_hosted_origin_repo_name_or_folder_fallback(client):  # noqa: F811 -- pytest fixture
    folder = PurePath(client.path.resolve()).name
    original_origin = client.git("remote", "get-url", "origin").strip()
    cases = [
        ("https://github.com/acme/symphony-forge.git", "symphony-forge"),
        ("git@github.com:acme/billing-api.git", "billing-api"),
        ("https://gitlab.example.com/group/sub/portal.git/", "portal"),
        ("ssh://git@github.com:22/acme/storefront", "storefront"),
        ("file:///tmp/local-bare.git", folder),
        (original_origin, folder),
        (None, folder),
    ]
    for remote_url, expected_name in cases:
        if remote_url is None:
            client.git("remote", "remove", "origin")
        elif "origin" in client.git("remote").splitlines():
            client.git("remote", "set-url", "origin", remote_url)
        else:
            client.git("remote", "add", "origin", remote_url)

        with live(client, FORGE_BOARD_FETCH_WAIT="3600", GIT_TERMINAL_PROMPT="0",
                  GIT_ASKPASS="false", GIT_SSH_COMMAND="false") as url:
            data = snapshot(url)
            assert PurePath(data["repo_root"]).name == folder, (remote_url, data["repo_root"])
            assert data.get("repo_name") == expected_name, (remote_url, data.get("repo_name"))
            if remote_url in ("https://github.com/acme/symphony-forge.git", None):
                _run_browser(HEADER_SCRIPT, url, expected_name)
