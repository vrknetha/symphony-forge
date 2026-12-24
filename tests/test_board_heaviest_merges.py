"""Published merge usage through the real board, with only GitHub stubbed."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from test_board_counts import github
from test_board_releases_insights import PRELUDE, browse as assert_in_browser
from test_board_server import client, get, live  # noqa: F401 -- reuse the shared client fixtures

STORY = "FORGE-HEAVYMERGES-1"
NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
PR_URL = "https://github.com/acme/shop/pull/"


def merge(number, report, *, at=NOW, title=None, state="MERGED"):
    return {"number": number, "title": title or f"Change {number}", "body": report,
            "state": state, "mergedAt": at.isoformat(), "headRefName": f"change-{number}",
            "url": f"{PR_URL}{number}", "author": {"login": "ana", "name": "Ana Silva"}}


def run(stage, model, inp=None, out=None, **extra):
    return {"event": "run end", "kind": stage, "model": model, "at": NOW.isoformat(),
            "input_tokens": inp, "output_tokens": out, **extra}


def report(lines, events=None):
    if events is None:
        return f"## How it went\n\n{lines}\n"
    record = json.dumps({"events": events, "timings": [], "state": {}, "summary": None})
    return f"<!-- forge:begin -->\n## How it went\n\n{lines}\n<!-- forge:time-record {record} -->\n<!-- forge:end -->"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setenv("FORGE_NOW", NOW.isoformat())


BROWSER = PRELUDE + r"""
import os
with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', executable_path=os.environ.get('PLAYWRIGHT_CHROME_EXECUTABLE_PATH'),
                                headless=True, args=['--no-sandbox'])
    try:
        page = opened(browser, expected.get('scheme', 'light'), 'insights')
        panel = page.get_by_role('region', name='Heaviest merges')
        if 'message' in expected:
            expect(panel).to_contain_text(expected['message'])
        if 'groups' in expected:
            tables = panel.get_by_role('table')
            expect(tables).to_have_count(len(expected['groups']))
            for name, rows in expected['groups']:
                table = panel.get_by_role('table', name=name, exact=True)
                shown = table.locator('tbody tr')
                expect(shown).to_have_count(len(rows))
                for n, (number, title, stage, tokens, coverage) in enumerate(rows):
                    row = shown.nth(n)
                    expect(row.get_by_role('link', name=title, exact=True)).to_have_attribute(
                        'href', f'https://github.com/acme/shop/pull/{number}')
                    for value in (stage, tokens, coverage):
                        expect(row.get_by_text(value, exact=True)).to_be_visible()
            if len(expected['groups']) > 1:
                first_cols = [
                    tables.nth(0).locator('thead th').nth(i).bounding_box()['x']
                    for i in range(4)
                ]
                for idx in range(1, len(expected['groups'])):
                    other_cols = [
                        tables.nth(idx).locator('thead th').nth(i).bounding_box()['x']
                        for i in range(4)
                    ]
                    assert all(abs(a - b) <= 1.5 for a, b in zip(first_cols, other_cols)), (first_cols, other_cols)
            assert panel.get_by_role('heading', level=3).all_text_contents() == [name for name, _ in expected['groups']]
            assert not COMMANDS.search(panel.inner_text())
            assert not re.search(r'\b(rank|ranked|top|best|worst)\b', panel.inner_text(), re.I)
        if expected.get('desktop'):
            sections = page.locator('main section')
            # FORGE-ITEMTIME-1 places "Where time went" at the top of Insights above the existing panels.
            assert sections.locator('h2').all_text_contents() == [
                'Executive summary', 'AI spend and efficiency', 'Quality and rework', 'Where time went',
                'Merged per week', 'People', 'Heaviest merges']
            assert page.locator('.chart').bounding_box()['height'] == 180
            panel.get_by_role('link').last.scroll_into_view_if_needed()
            expect(panel.get_by_role('link').last).to_be_in_viewport()
        if expected.get('keyboard'):
            page.set_viewport_size({'width': 720, 'height': 700})
            link = panel.get_by_role('link').first
            for _ in range(20):
                page.keyboard.press('Tab')
                if link.evaluate('(link) => link === document.activeElement'):
                    break
            expect(link).to_be_focused()
            expect(link).to_be_in_viewport()
            assert link.evaluate("(link) => getComputedStyle(link).outlineStyle !== 'none'")
    finally:
        browser.close()
"""


def test_1_insights_limits_and_displays_reported_merge_tokens(client, gh):
    tied = "Build tokens: input 900 (cached 800), output 100"
    rows = [merge(n, report(tied, [run("work", "Zulu", 900, 100, cached_input_tokens=800)]))
            for n in range(1, 11)]
    rows += [merge(11, report(tied, [run("work", "Zulu", 900, 100, cached_input_tokens=800)]),
                   at=NOW - timedelta(days=8))]
    lines = "\n".join(f"{stage} tokens: input 1,000 (cached 0), output 100{suffix}"
                      for stage, suffix in (("Build", "; 1 of 2 runs reported tokens; on plan"), ("Review", "; on plan"), ("Plan read", "")))
    rows.append(merge(12, report(lines, [run("work", "alpha", 1000, 100), run("work", "alpha"),
                                          run("review", "alpha", 1000, 100), run("read", "alpha", 1000, 100)]),
                      title="`forge next --json` shows work"))
    rows.append(merge(13, report(tied, [run("work", "Alpha", 900, 100, cached_input_tokens=800)])))
    github(SimpleNamespace(repo=client, gh=gh), rows)
    with live(client) as url:
        assert_in_browser(BROWSER, url, {"desktop": True, "groups": [
            ["Alpha", [[13, "Change 13", "Build", "1,000", "1 of 1 runs reported"]]],
            ["alpha", [[12, "Forge's next step shows work", stage, "1,100", coverage]
                       for stage, coverage in (("Build", "1 of 2 runs reported"),
                                               ("Review", "1 of 1 runs reported"),
                                               ("Plan read", "1 of 1 runs reported"))]],
            ["Zulu", [[n, f"Change {n}", "Build", "1,000", "1 of 1 runs reported"] for n in range(10, 0, -1)]]]})


def test_2_insights_marks_missing_model_and_coverage(client, gh):
    review = "Review tokens: input 800 (cached 0), output 200"
    lines = ("Build tokens: input 450 (cached 0), output 50\n"
             "Plan read tokens: input 100 (cached 0), output 0\n"
             "<!-- forge:history-resumed -->\n"
             "Build tokens: input 450 (cached 0), output 50\n"
             "Plan read tokens: no tokens recorded\n" + review)
    mixed = report(lines, [run("work", "Actual", 450, 50), run("read", "Actual"),
                           run("review", "Actual", 400, 100), run("review", "Other", 400, 100)])
    unusable = report(review, [run("review", "Incorrect", 900, 200)]).replace('"timings": []', '"timings": null')
    requested = report("Build tokens: input 300 (cached 0), output 100",
                       [run("work", "Requested", 300, 100, requested=True)])
    github(SimpleNamespace(repo=client, gh=gh), [
        merge(1, mixed), merge(2, report(review + "; 2 of 3 runs reported tokens\nBuild tokens: no tokens recorded")),
        merge(3, unusable),
        merge(4, requested)])
    with live(client) as url:
        assert_in_browser(BROWSER, url, {"scheme": "dark", "groups": [
            ["Actual", [[1, "Change 1", "Build", "500", "1 of 1 runs reported"]]],
            ["Model unavailable", [[3, "Change 3", "Review", "1,000", "Run coverage unavailable"],
                                   [2, "Change 2", "Review", "1,000", "2 of 3 runs reported"],
                                   [1, "Change 1", "Review", "1,000", "2 of 2 runs reported"],
                                   [4, "Change 4", "Build", "400", "1 of 1 runs reported"],
                                   [1, "Change 1", "Plan read", "100", "Run coverage unavailable"]]]]})


def test_3_insights_reuses_loaded_recent_merges(client, gh):
    edge = NOW - timedelta(days=42)
    text = report("Build tokens: input 10,000 (cached 0), output 0")
    duplicate = merge(2, text)
    many = [merge(n, report("Review tokens: input 800 (cached 0), output 1"),
                  at=NOW - timedelta(weeks=3)) for n in range(100, 1100)]
    github(SimpleNamespace(repo=client, gh=gh), [
        merge(1, text, at=edge), duplicate, duplicate, merge(3, text, at=edge - timedelta(seconds=1)),
        merge(4, text, at=NOW + timedelta(seconds=1)), merge(5, text, state="OPEN"), *many])
    before = len(gh.calls("pr", "list"))
    client.enable_sdks()
    model_logs = [client.bin / name for name in
                  ("codex-app-server.jsonl", "claude-calls.jsonl", "claude-sdk-calls.jsonl")]
    model_calls = [log.stat().st_size if log.exists() else 0 for log in model_logs]
    with live(client) as url:
        status, _, body = get(url, "/board.json?page=insights")
        assert status == 200
        assert len(body) < 512 * 1024
        team = json.loads(body)["team"]
        assert team["heaviest_merges"]["partial"] is True
        groups = team["heaviest_merges"]["groups"]
        assert [row["url"] for row in groups[0]["rows"]] == [
            f"{PR_URL}{n}" for n in (2, 1, *range(1099, 1091, -1))]
        assert all(set(row) == {"stage", "tokens", "title", "url", "reported", "runs"}
                   for row in groups[0]["rows"])
        assert all(set(person) == {"name", "login", "weeks"} for person in team["trends"]["people"])
        assert len(gh.calls("pr", "list")) - before == 8
        assert [log.stat().st_size if log.exists() else 0 for log in model_logs] == model_calls
        assert_in_browser(BROWSER, url, {"message": "Some merges may be missing", "keyboard": True})
    for failed, message in ((False, "No recent merges reported tokens"),
                            (True, "The board could not read merged pull requests")):
        gh.respond("pr", "list", stdout="[]", exit=int(failed))
        # Force a fresh list after the earlier successful weekly searches.
        with live(client, FORGE_NOW=(NOW + timedelta(days=2 + 2 * failed)).isoformat()) as url:
            assert_in_browser(BROWSER, url, {"message": message})
