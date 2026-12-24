"""`forge board`'s Releases and Insights pages in real Chrome: Releases shows the next release, past
releases from the repo's tags and the problems kept for later by file; Insights shows merged work per
week stacked by person in alphabetical order, and each person's open items, stories owned and
unranked share of the team. Their own words carry no command text, say unknown where Forge has no
record, work from the keyboard, and pass an axe check in light and dark. Only GitHub is a stub."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from conftest import REAL_UV
from test_board import DOC
from test_board_counts import github
from test_board_dependency_timelines import _client
from test_board_server import client, clone, get, live, pushed  # noqa: F401
from test_live_adopt import ANSWERS as ADOPT_ANSWERS, _live_app

STORY = "FORGE-BOARD-4"

KEPT = [{"outcome": "follow-up", "file": "src/basket.py", "line": 3, "title": "Basket total rounds down",
         "gain": 2, "work": 1, "harm": 1},
        {"outcome": "lived with", "file": "src/basket.py", "line": 9, "title": "Basket name is not trimmed",
         "gain": 1, "work": 1, "harm": 1},
        {"outcome": "follow-up", "file": "src/page.py", "line": 1, "title": "`forge next` names the wrong page --json",
         "gain": 1, "work": 1, "harm": 1}]

PRELUDE = r"""
import json, re, sys
from playwright.sync_api import expect, sync_playwright
url, expected = sys.argv[1], json.loads(sys.argv[2])
# A title ending in Forge above a fix label, or plain prose "Forge was ...", is not a command.
COMMANDS = re.compile(r"\bforge[ \t]+(?!was\b)[a-z]|`|(^|\s)--[a-z]", re.I)

def opened(browser, scheme, page_name):
    page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme=scheme)
    page.goto(url + '#' + page_name)
    expect(page.get_by_role('status')).to_have_text('Live', timeout=60000)
    expect(page.locator('main')).to_have_attribute('aria-busy', 'false')
    return page
"""

RELEASES_AND_INSIGHTS = PRELUDE + r"""
import os
with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', executable_path=os.environ.get("PLAYWRIGHT_CHROME_EXECUTABLE_PATH"),
                                headless=True, args=['--no-sandbox'])
    try:
        page = opened(browser, 'light', 'releases')
        upcoming = page.get_by_role('region', name='Next release')
        past = page.get_by_role('region', name='Past releases')
        kept = page.get_by_role('region', name='Known issues by file')
        if expected['releases'] is None:  # no release facts: unknown, never a guess
            expect(upcoming).to_contain_text('unknown')
            expect(past).to_contain_text('unknown')
        else:
            for title in expected['releases']['next']:
                expect(upcoming).to_contain_text(title)
            if expected['releases']['tags']:
                expect(past.get_by_role('row')).to_have_count(1 + len(expected['releases']['tags']))
                for tag in expected['releases']['tags']:
                    expect(past).to_contain_text(tag)
            else:
                expect(past).to_contain_text('No releases tagged yet')
        rows = kept.get_by_role('listitem')
        expect(rows).to_have_count(2)  # by file, the file with most kept problems first
        assert [' '.join(rows.nth(n).inner_text().split()) for n in range(2)] == ['src/basket.py 2', 'src/page.py 1']

        if expected['people'] is not None:
            page.get_by_role('link', name='Insights').click()
            weekly = page.get_by_role('region', name='Merged per week')
            legend = weekly.get_by_role('listitem')
            # Each person's merges through Forge, stacked in alphabetical order, and the team's around Forge.
            names = [p['name'] for p in expected['people']] + ['around Forge']
            expect(legend).to_have_count(len(names))
            assert [legend.nth(n).inner_text().strip() for n in range(legend.count())] == names
            for week, total in expected['weeks']:
                expect(weekly.get_by_role('img', name=re.compile(rf'^Week of {week}: {total}\b'))).to_have_count(1)
            people = page.get_by_role('region', name='People', exact=True)
            cells = people.locator('tbody tr')
            expect(cells).to_have_count(len(expected['people']))
            shown = [[' '.join(c.split()) for c in cells.nth(n).locator('th, td').all_inner_texts()]
                     for n in range(cells.count())]
            assert all(len(row) == 9 for row in shown), shown
            assert [[row[0], row[1], row[2], row[4]] for row in shown] == [
                [f"{p['name']} @{p['login']}", str(p['open']), str(p['owned']), p['share']]
                for p in expected['people']
            ], shown
            assert not re.search(r'\b(rank|ranked|top|best|worst)\b', page.locator('main').inner_text(), re.I)
        page.close()
    finally:
        browser.close()
"""

WORDS_KEYS_AND_CONTRAST = PRELUDE + r"""
import os
from axe_playwright_python.sync_playwright import Axe
with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', executable_path=os.environ.get("PLAYWRIGHT_CHROME_EXECUTABLE_PATH"),
                                headless=True, args=['--no-sandbox'])
    try:
        for scheme in ('light', 'dark'):
            for name in ('releases', 'insights'):
                page = opened(browser, scheme, name)
                expect(page.locator('main section').first).to_be_visible()
                text = page.locator('main').inner_text()
                assert not COMMANDS.search(text), (name, text)
                if name == 'releases':
                    # Release facts now distinguish a known empty list from missing facts.
                    expect(page.get_by_role('region', name='Past releases')).to_contain_text('No releases tagged yet')
                found = Axe().run(page).response['violations']
                assert not found, (scheme, name, [(v['id'], v['nodes'][0]['target']) for v in found])
                page.close()
        # The keyboard reaches every control on both pages with a visible focus, and Enter on a page tab opens it.
        page = opened(browser, 'light', 'releases')
        reached = []
        for _ in range(12):
            page.keyboard.press('Tab')
            label = page.evaluate('document.activeElement.textContent.trim()')
            assert page.evaluate("getComputedStyle(document.activeElement).outlineStyle") != 'none', label
            reached.append(label)
            if label == 'Insights':
                break
        assert reached[-1] == 'Insights', reached
        # Past the header, each file's kept problems open with Enter and close with Escape, in plain words.
        while not page.evaluate("document.activeElement.textContent.trim().startsWith('src/page.py')"):
            page.keyboard.press('Tab')
            assert page.evaluate("getComputedStyle(document.activeElement).outlineStyle") != 'none'
            assert len(reached) < 30, reached
            reached.append(page.evaluate('document.activeElement.textContent.trim()'))
        kept = page.get_by_role('region', name='Known issues by file')
        page.keyboard.press('Enter')
        expect(kept.get_by_text("Forge's next step names the wrong page")).to_be_visible()
        assert not COMMANDS.search(page.locator('main').inner_text())
        page.keyboard.press('Escape')
        expect(kept.get_by_text("Forge's next step names the wrong page")).to_be_hidden()
        assert page.evaluate("document.activeElement.tagName") == 'SUMMARY'
        page.get_by_role('link', name='Insights').focus()
        page.keyboard.press('Enter')
        expect(page.get_by_role('region', name='Merged per week')).to_be_visible()
        # A page whose facts cannot be read says so in plain words and keeps the header working.
        page.route('**/board.json?*page=releases*', lambda route: route.fulfill(
            status=500, content_type='application/json',
            body=json.dumps({'error': 'The board could not read the work. The terminal that runs it shows why.'})))
        page.get_by_role('link', name='Releases').click()
        problem = page.locator('main .problem')
        expect(problem).to_contain_text('could not read the work')
        assert not COMMANDS.search(problem.inner_text())
        page.close()
    finally:
        browser.close()
"""


def browse(script, url, expected):
    shown = subprocess.run([REAL_UV or "uv", "run", "--no-project", "--python", "3.11", "--with", "playwright==1.55.0",
                            "--with", "axe-playwright-python==0.1.8", "python", "-c", script, url, json.dumps(expected)],
                           capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert shown.returncode == 0, shown.stdout + shown.stderr


def landed(client, tmp_path, monkeypatch, tags=(), merged_days_ago=9):
    """A story ana owns, and a fix that landed with three kept problems `merged_days_ago` days ago,
    after the given tags; GitHub saw ana merge that fix and ben merge a change around Forge."""
    teammate = clone(client, tmp_path)
    for tag in tags:
        teammate.git("tag", "-a", tag, "-m", f"Release {tag}")
        teammate.git("push", "-q", "origin", tag)
    at = datetime.now(timezone.utc) - timedelta(days=merged_days_ago)
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", at.isoformat())
        dated.setenv("GIT_COMMITTER_DATE", at.isoformat())
        pushed(teammate, "Plan a basket and fix the readers", {
            "plans/SHOP.md": DOC.replace("## What changes", "Owner: ana\n\n## What changes"),
            "plans/roadmap.json": json.dumps({"items": [{"key": "SHOP"}]}),
            # The kept problems' files are on the default branch; the board leaves out deleted files.
            "src/basket.py": "total = 0\n", "src/page.py": "page = 1\n",
            ".factory/fixes/old.json": json.dumps({"kind": "fix", "branch": "fix/old", "why": "Readers see old",
                                                   "done_when": "Readers see it", "status": "merged", "known": KEPT})})
    client.git("fetch", "-q", "--tags", "origin")
    client.git("merge", "-q", "--ff-only", "origin/main")

    def pr(number, branch, who):
        return {"number": number, "headRefName": branch, "state": "MERGED", "title": "A change", "body": "",
                "isDraft": False, "mergedAt": at.isoformat(), "mergedBy": {"login": who["login"]}, "author": who,
                "url": f"https://github.com/acme/shop/pull/{number}"}

    github(SimpleNamespace(repo=client, gh=client.gh), [pr(1, "fix/old", {"login": "ana", "name": "Ana Silva"}),
                                                       pr(2, "hotfix", {"login": "ben", "name": "ben Ode"})])
    return at


@pytest.fixture
def team(client, gh, tmp_path, monkeypatch):
    client.gh = gh
    return client


def test_14_releases_show_kept_problems_by_file_and_insights_show_unranked_shares(team, tmp_path, monkeypatch):
    at = landed(team, tmp_path, monkeypatch)
    with live(team) as url:
        view = json.loads(get(url, "/board.json?page=releases")[2])
        weeks = view["team"]["trends"]["weeks"]
        week = max(w for w in weeks if w <= at.date().isoformat())
        day = datetime.fromisoformat(week)
        browse(RELEASES_AND_INSIGHTS, url, {
            # Release facts come from the releases part of the previous story; until then they are unknown.
            "releases": None if "releases" not in view else {"next": ["Readers see old"], "tags": []},
            "weeks": [[f"{day.day} {day:%b}", 2]],
            # Alphabetical ignoring case; three open parts and one story are ana's; each merged one of two.
            "people": [{"name": "Ana Silva", "login": "ana", "open": 3, "owned": 1, "share": "50%"},
                       {"name": "ben Ode", "login": "ben", "open": 0, "owned": 0, "share": "50%"}]})


def test_15_a_week_github_could_not_count_leaves_its_counts_and_the_shares_unknown(team, tmp_path, monkeypatch):
    at = landed(team, tmp_path, monkeypatch)
    capped = at - timedelta(weeks=1)  # a week of 1,000 merges, more than one search returns
    many = [{"number": 100 + n, "headRefName": f"bulk-{n}", "state": "MERGED", "title": "A change", "body": "",
             "isDraft": False, "mergedAt": capped.isoformat(), "mergedBy": {"login": "cara"},
             "author": {"login": "cara", "name": "Cara Lee"}, "url": f"https://github.com/acme/shop/pull/{100 + n}"}
            for n in range(1000)]
    shown = json.loads(team.gh.responses.read_text("utf-8"))[-1]["stdout"]
    github(SimpleNamespace(repo=team, gh=team.gh), json.loads(shown) + many)
    with live(team) as url:
        view = json.loads(get(url, "/board.json?page=releases")[2])
        week = max(w for w in view["team"]["trends"]["weeks"] if w <= capped.date().isoformat())
        day = datetime.fromisoformat(week)
        browse(RELEASES_AND_INSIGHTS, url, {
            "releases": None if "releases" not in view else {"next": ["Readers see old"], "tags": []},
            "weeks": [[f"{day.day} {day:%b}", "unknown"]],
            "people": [{"name": "Ana Silva", "login": "ana", "open": 3, "owned": 1, "share": "unknown"},
                       {"name": "ben Ode", "login": "ben", "open": 0, "owned": 0, "share": "unknown"}]})


def test_16_the_next_release_carries_unreleased_work_since_the_last_tag(team, tmp_path, monkeypatch):
    landed(team, tmp_path, monkeypatch, tags=("v1.0.0",), merged_days_ago=56)
    with live(team) as url:
        view = json.loads(get(url, "/board.json?page=releases")[2])
        if "releases" not in view:
            pytest.skip("The board has no release facts until the previous story's releases part lands")
        browse(RELEASES_AND_INSIGHTS, url, {
            "releases": {"next": ["Readers see old"], "tags": ["v1.0.0"]}, "people": None})


def test_17_releases_and_insights_words_keyboard_and_contrast(team, tmp_path, monkeypatch):
    landed(team, tmp_path, monkeypatch)
    with live(team) as url:
        browse(WORDS_KEYS_AND_CONTRAST, url, {})


RANGE_INSIGHTS = PRELUDE + r"""
import os
from axe_playwright_python.sync_playwright import Axe

def cause_cells(breakdown, label):
    row = breakdown.locator('tbody tr', has=breakdown.page.locator('th[scope="row"]', has_text=label))
    return [cell.inner_text().strip() for cell in row.locator('td').all()]

with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', executable_path=os.environ.get("PLAYWRIGHT_CHROME_EXECUTABLE_PATH"),
                                headless=True, args=['--no-sandbox'])
    try:
        page = opened(browser, 'light', 'insights')
        panel = page.get_by_role('region', name='Where time went')
        weekly = page.get_by_role('region', name='Merged per week')
        people = page.get_by_role('region', name='People', exact=True)
        expect(panel.locator('.range-summary')).to_contain_text('10 h across 3 items (1 story, 1 part, 1 fix)', timeout=30000)
        assert panel.bounding_box()['y'] < weekly.bounding_box()['y'] < people.bounding_box()['y']
        expect(panel.get_by_role('button', name='Last 7 days')).to_have_attribute('aria-pressed', 'true')
        expect(panel).to_contain_text('4 Dec 2026 to 10 Dec 2026')
        expect(panel).to_contain_text('Dates are UTC and both end days count.')
        expect(panel).to_contain_text('Each item counts once.')
        total_box = panel.locator('> .time-breakdown')
        expect(total_box.locator('.time-bar')).to_be_visible()
        assert cause_cells(total_box, 'Building') == ['6 h', '60%']
        assert cause_cells(total_box, 'Reviews and plan reads') == ['2 h', '20%']
        assert cause_cells(total_box, 'Not measured') == ['2 h', '20%']
        expect(total_box.locator('tfoot')).to_contain_text('10 h')
        expect(total_box.locator('tfoot')).to_contain_text('100%')

        # Newest-first expandable rows: verify independent durations, story counted once, Enter/Escape focus.
        rows = panel.locator('.range-item')
        expect(rows).to_have_count(3)
        titles = [rows.nth(n).locator('.range-item-title').inner_text().strip() for n in range(3)]
        assert titles == ['Recent fix', 'Save a basket', 'Basket total'], titles
        row_totals = [rows.nth(n).locator('.range-item-total').inner_text().strip() for n in range(3)]
        assert row_totals == ['2 h', '2 h', '6 h'], row_totals
        first_summary = rows.first.locator('summary')
        first_summary.focus()
        page.keyboard.press('Enter')
        expect(rows.first).to_have_attribute('open', '')
        assert cause_cells(rows.first.locator('.time-breakdown'), 'Building') == ['2 h', '100%']
        expect(rows.first.locator('.time-breakdown tfoot')).to_contain_text('2 h')
        page.keyboard.press('Escape')
        expect(rows.first).not_to_have_attribute('open', '')
        assert page.evaluate("document.activeElement.tagName") == 'SUMMARY'

        # Expand the finished story (SHOP): overlapping parts counted once (4 h building, 2 h unmeasured = 6 h).
        story_row = rows.nth(2)
        story_row.locator('summary').click()
        assert cause_cells(story_row.locator('.time-breakdown'), 'Building') == ['4 h', '67%']
        assert cause_cells(story_row.locator('.time-breakdown'), 'Not measured') == ['2 h', '33%']
        expect(story_row.locator('.time-breakdown tfoot')).to_contain_text('6 h')

        # Coalesce live background refreshes without cancelling the in-flight read, and retain results if a refresh fails.
        from pathlib import Path
        probe = Path(expected['probe'])
        bg_routes = []
        hold_bg = lambda route: bg_routes.append(route)
        page.route('**/board.json?*page=item-time*', hold_bg)
        with page.expect_request(lambda r: 'page=item-time' in r.url, timeout=15000):
            probe.write_text('refresh-1', encoding='utf-8')
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        assert len(bg_routes) == 1, len(bg_routes)
        # Second live snapshot while the first background read is still in flight must NOT start a second concurrent read.
        with page.expect_response(lambda r: 'page=insights' in r.url, timeout=15000):
            probe.write_text('refresh-2', encoding='utf-8')
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        assert len(bg_routes) == 1, f"expected coalesced background read, got {len(bg_routes)}"
        # Release the first background read: UI updates to 11 h and one coalesced follow-up read starts.
        first_bg = bg_routes.pop(0)
        resp = first_bg.fetch()
        updated = resp.json()
        updated['total_seconds'] = 11 * 3600
        updated['seconds']['building'] = 7 * 3600
        with page.expect_request(lambda r: 'page=item-time' in r.url, timeout=15000):
            first_bg.fulfill(response=resp, body=json.dumps(updated))
        expect(panel.locator('.range-summary')).to_contain_text('11 h across 3 items', timeout=15000)
        assert len(bg_routes) == 1, len(bg_routes)
        # If the coalesced background refresh fails, keep the 11 h totals, breakdown and rows visible with a warning.
        bg_routes.pop(0).fulfill(status=500, content_type='application/json',
                                 body=json.dumps({'error': 'Temporary GitHub failure'}))
        expect(panel.locator('.range-refresh-alert')).to_contain_text('Could not refresh this range.', timeout=15000)
        expect(panel.locator('.range-summary')).to_contain_text('11 h across 3 items')
        expect(panel.locator('.range-item')).to_have_count(3)
        assert cause_cells(total_box, 'Building') == ['7 h', '64%']
        page.unroute('**/board.json?*page=item-time*', hold_bg)
        panel.locator('.range-refresh-alert').get_by_role('button', name='Try again').click()
        expect(panel.locator('.range-summary')).to_contain_text('10 h across 3 items', timeout=15000)
        expect(panel.locator('.range-refresh-alert')).to_have_count(0)

        # Last 30 days adds the older unmeasured fix (12 h total: 6 h/50% building, 2 h/17% review, 4 h/33% not measured).
        panel.get_by_role('button', name='Last 30 days').click()
        expect(panel.locator('.range-summary')).to_contain_text('12 h across 4 items (1 story, 1 part, 2 fixes)', timeout=30000)
        expect(panel).to_contain_text('11 Nov 2026 to 10 Dec 2026')
        assert cause_cells(total_box, 'Building') == ['6 h', '50%']
        assert cause_cells(total_box, 'Reviews and plan reads') == ['2 h', '17%']
        assert cause_cells(total_box, 'Not measured') == ['4 h', '33%']
        older = rows.last
        older.locator('summary').click()
        assert cause_cells(older.locator('.time-breakdown'), 'Not measured') == ['2 h', '100%']

        # This release starts on the latest release tag date.
        panel.get_by_role('button', name='This release').click()
        expect(panel).to_contain_text('1 Dec 2026 to 10 Dec 2026', timeout=30000)
        expect(panel.locator('.range-summary')).to_contain_text('10 h across 3 items (1 story, 1 part, 1 fix)')

        # Custom dates: reversed dates show an alert; empty range offers a longer range.
        panel.get_by_role('button', name='Custom').click()
        from_input = panel.get_by_label('From (UTC)')
        to_input = panel.get_by_label('To (UTC)')
        expect(from_input).to_be_visible()
        from_input.fill('2026-12-10')
        to_input.fill('2026-12-01')
        expect(panel.get_by_role('alert')).to_contain_text('earlier date first', timeout=15000)
        from_input.fill('2026-10-01')
        to_input.fill('2026-10-03')
        expect(panel.locator('.range-summary')).to_contain_text('0 min across 0 items', timeout=15000)
        expect(panel).to_contain_text('No work finished between 1 Oct and 3 Oct')
        panel.get_by_role('button', name='Show the last 30 days').click()
        expect(panel.locator('.range-summary')).to_contain_text('12 h across 4 items', timeout=15000)

        # Loading state shows while waiting for the range request, and incomplete empty data shows unreadable.
        pending = []
        hold = lambda route: pending.append(route)
        page.route('**/board.json?*page=item-time*', hold)
        panel.get_by_role('button', name='Last 7 days').click()
        expect(panel).to_contain_text('Reading finished work for this range', timeout=5000)
        assert pending
        pending.pop().fulfill(status=200, content_type='application/json', body=json.dumps({
            'from': '2026-12-04', 'to': '2026-12-10', 'total_seconds': 0, 'seconds': {},
            'counts': {'story': 0, 'task': 0, 'fix': 0}, 'items': [],
            'incomplete': True, 'missing_elapsed_count': 0}))
        expect(panel.get_by_role('alert')).to_contain_text('The board could not read the records.', timeout=15000)
        page.unroute('**/board.json?*page=item-time*', hold)

        # Incomplete with readable rows and missing elapsed totals shows both notices beside the row.
        def partial(route):
            route.fulfill(status=200, content_type='application/json', body=json.dumps({
                'from': '2026-12-04', 'to': '2026-12-10', 'total_seconds': 0, 'seconds': {},
                'counts': {'story': 0, 'task': 0, 'fix': 1},
                'items': [{'id': 'legacy', 'kind': 'fix', 'title': 'Older fix', 'merged_at': '2026-12-05T10:00:00Z',
                           'item_time': {'total_seconds': None, 'seconds': None}}],
                'incomplete': True, 'missing_elapsed_count': 1}))
        page.route('**/board.json?*page=item-time*', partial)
        panel.get_by_role('button', name='Try again').click()
        expect(panel).to_contain_text('Some finished work in this range could not be read.', timeout=15000)
        expect(panel).to_contain_text('1 item in this range has no recorded start or end time')
        page.unroute('**/board.json?*page=item-time*', partial)
        panel.get_by_role('button', name='Last 7 days').click()
        expect(panel.locator('.range-summary')).to_contain_text('10 h across 3 items', timeout=15000)

        assert not COMMANDS.search(page.locator('main').inner_text())
        page.close()

        # Light and dark contrast + phone button height (>= 40 px) and no horizontal overflow.
        for scheme in ('light', 'dark'):
            page = opened(browser, scheme, 'insights')
            panel = page.get_by_role('region', name='Where time went')
            expect(panel.locator('.range-summary')).to_contain_text('10 h across 3 items', timeout=30000)
            found = Axe().run(page).response['violations']
            assert not found, (scheme, 'desktop', [(v['id'], v['nodes'][0]['target']) for v in found])
            page.set_viewport_size({'width': 375, 'height': 812})
            for label in ('Last 7 days', 'Last 30 days', 'This release', 'Custom'):
                height = panel.get_by_role('button', name=label).evaluate('e => e.getBoundingClientRect().height')
                assert height >= 40, (scheme, label, height)
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), scheme
            found = Axe().run(page).response['violations']
            assert not found, (scheme, 'phone', [(v['id'], v['nodes'][0]['target']) for v in found])
            page.close()
    finally:
        browser.close()
"""


def _time_body(kind, start, end):
    events = [{"id": "run", "event": "run start", "kind": kind, "at": start},
              {"id": "end", "event": "run end", "kind": kind, "run_id": "run", "at": end}]
    return "<!-- forge:begin -->\n<!-- forge:time-record " + json.dumps({"events": events}) + " -->\n<!-- forge:end -->"


def test_98_insights_range_panel_shows_totals_controls_expandable_rows_and_states(team, tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_NOW", "2026-12-10T12:00:00Z")
    teammate = clone(team, tmp_path)
    with monkeypatch.context() as dated:
        dated.setenv("GIT_AUTHOR_DATE", "2026-12-01T00:00:00Z")
        dated.setenv("GIT_COMMITTER_DATE", "2026-12-01T00:00:00Z")
        teammate.git("tag", "-a", "v1.0.0", "-m", "Release v1.0.0")
        teammate.git("push", "-q", "origin", "v1.0.0")

    def finished(start, end, title):
        return {"status": "merged", "why": title, "done_when": title, "finished": end,
                "steps": [{"step": "start", "at": start}]}

    pushed(teammate, "Finish range items", {
        "plans/SHOP.md": DOC,
        "plans/OPEN.md": DOC.replace("Basket total", "Open story"),
        ".factory/stories/SHOP/story.json": json.dumps({
            "status": "done", "title": "Basket total", "finished": "2026-12-08T18:00:00Z"}),
        ".factory/stories/SHOP/tasks/SAVE.json": json.dumps(
            finished("2026-12-08T12:00:00Z", "2026-12-08T15:00:00Z", "Save a basket")),
        ".factory/stories/SHOP/tasks/SHOW.json": json.dumps(
            finished("2026-12-08T14:00:00Z", "2026-12-08T18:00:00Z", "Show totals")),
        ".factory/stories/OPEN/story.json": json.dumps({"status": "approved", "title": "Open story"}),
        ".factory/stories/OPEN/tasks/SAVE.json": json.dumps(
            finished("2026-12-09T09:00:00Z", "2026-12-09T11:00:00Z", "Save open part")),
        ".factory/fixes/recent.json": json.dumps(
            finished("2026-12-09T12:00:00Z", "2026-12-09T14:00:00Z", "Recent fix")),
        ".factory/fixes/earlier.json": json.dumps(
            finished("2026-11-25T08:00:00Z", "2026-11-25T10:00:00Z", "Older fix")),
    })
    team.git("fetch", "-q", "--tags", "origin")
    team.git("merge", "-q", "--ff-only", "origin/main")
    github(SimpleNamespace(repo=team, gh=team.gh), [
        {"number": 1, "state": "MERGED", "headRefName": "task/SHOP-SAVE",
         "mergedAt": "2026-12-08T15:00:00Z",
         "body": _time_body("worker", "2026-12-08T12:00:00Z", "2026-12-08T15:00:00Z")},
        {"number": 2, "state": "MERGED", "headRefName": "task/SHOP-SHOW",
         "mergedAt": "2026-12-08T18:00:00Z",
         "body": _time_body("worker", "2026-12-08T14:00:00Z", "2026-12-08T16:00:00Z")},
        {"number": 3, "state": "MERGED", "headRefName": "task/OPEN-SAVE",
         "mergedAt": "2026-12-09T11:00:00Z",
         "body": _time_body("review", "2026-12-09T09:00:00Z", "2026-12-09T11:00:00Z")},
        {"number": 4, "state": "MERGED", "headRefName": "fix/recent",
         "mergedAt": "2026-12-09T14:00:00Z",
         "body": _time_body("worker", "2026-12-09T12:00:00Z", "2026-12-09T14:00:00Z")},
        {"number": 5, "state": "MERGED", "headRefName": "fix/earlier",
         "mergedAt": "2026-11-25T10:00:00Z", "body": "Merged"},
    ])
    with live(team) as url:
        report = json.loads(get(url, "/board.json?page=item-time&preset=last-7-days")[2])
        assert report["total_seconds"] == 10 * 3600
        assert report["seconds"]["building"] == 6 * 3600
        assert report["seconds"]["reviewing"] == 2 * 3600
        assert report["seconds"]["unmeasured"] == 2 * 3600
        probe = team.path / ".git/forge/live-refresh-probe"
        browse(RANGE_INSIGHTS, url, {"probe": probe.as_posix()})


CLIENT_MODES_BROWSER = PRELUDE + r"""
import os
def cause_cells(breakdown, label):
    row = breakdown.locator('tbody tr', has=breakdown.page.locator('th[scope="row"]', has_text=label))
    return [cell.inner_text().strip() for cell in row.locator('td').all()]

with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', executable_path=os.environ.get("PLAYWRIGHT_CHROME_EXECUTABLE_PATH"),
                                headless=True, args=['--no-sandbox'])
    try:
        page = opened(browser, 'light', 'insights')
        panel = page.get_by_role('region', name='Where time went')
        expect(panel.locator('.range-summary')).to_contain_text(expected['summary'], timeout=30000)
        total_box = panel.locator('> .time-breakdown')
        for cause, cells in expected['causes'].items():
            assert cause_cells(total_box, cause) == cells, (cause, cause_cells(total_box, cause))
        rows = panel.locator('.range-item')
        expect(rows).to_have_count(len(expected['rows']))
        for index, (title, cause, cells) in enumerate(expected['rows']):
            row = rows.nth(index)
            expect(row.locator('.range-item-title')).to_have_text(title)
            row.locator('summary').click()
            assert cause_cells(row.locator('.time-breakdown'), cause) == cells
        page.close()
    finally:
        browser.close()
"""


@pytest.mark.parametrize("kind", ["forge", "new-client", "adopted-live", "upgraded-client"])
def test_99_insights_range_works_in_forge_new_and_adopted_clients(repo, gh, tmp_path, kind, monkeypatch):
    monkeypatch.setenv("FORGE_NOW", "2026-12-10T12:00:00Z")
    if kind in ("forge", "new-client"):
        _client(repo, gh, tmp_path, "new")
        if kind == "forge":
            teammate = clone(repo, tmp_path)
            cfg = (teammate.path / "forge.toml").read_text("utf-8").replace('repo = "client"', 'repo = "forge"')
            pushed(teammate, "Use forge repo mode", {"forge.toml": cfg})
            repo.git("fetch", "-q", "origin")
            repo.git("merge", "-q", "--ff-only", "origin/main")
    elif kind == "adopted-live":
        _live_app(repo)
        adopted = repo.forge("init", *ADOPT_ANSWERS)
        assert adopted.returncode == 0, adopted.stdout + adopted.stderr
        repo.git("push", "-q", "origin", "fix/adopt-forge")
        teammate = clone(repo, tmp_path)
        teammate.git("merge", "-q", "origin/fix/adopt-forge")
        teammate.git("push", "-q", "origin", "main")
        repo.git("fetch", "-q", "origin")
        repo.git("merge", "-q", "--ff-only", "origin/main")
    else:
        _client(repo, gh, tmp_path, "adopted-v1.2.2")

    if kind != "forge":
        for host in (".claude", ".codex"):
            assert "Where time went" in (repo.path / host / "skills/forge/SKILL.md").read_text("utf-8")
            assert "page=item-time" in (repo.path / host / "skills/forge/run-reference.md").read_text("utf-8")

    files = {
        ".factory/fixes/tracked.json": json.dumps({
            "kind": "fix", "branch": "fix/tracked", "status": "merged",
            "why": "Tracked fix", "done_when": "Tracked fix",
            "accounting_since": "2026-12-09T10:00:00Z",
            "finished": "2026-12-09T12:00:00Z",
            "steps": [{"step": "start", "at": "2026-12-09T10:00:00Z"}],
        }),
    }
    prs = [{
        "number": 10, "state": "MERGED", "headRefName": "fix/tracked",
        "mergedAt": "2026-12-09T12:00:00Z",
        "body": _time_body("worker", "2026-12-09T10:00:00Z", "2026-12-09T12:00:00Z"),
    }]
    if kind == "upgraded-client":
        files[".factory/fixes/legacy.json"] = json.dumps({
            "kind": "fix", "branch": "fix/legacy", "status": "merged",
            "why": "Legacy fix", "done_when": "Legacy fix",
            "finished": "2026-12-08T10:00:00Z",
            "steps": [{"step": "start", "at": "2026-12-08T08:00:00Z"}],
        })
        prs.append({
            "number": 9, "state": "MERGED", "headRefName": "fix/legacy",
            "mergedAt": "2026-12-08T10:00:00Z", "body": "Merged before upgrade",
        })

    pushed(clone(repo, tmp_path / "work"), "Finish tracked work", files)
    repo.git("fetch", "-q", "origin")
    repo.git("merge", "-q", "--ff-only", "origin/main")
    github(SimpleNamespace(repo=repo, gh=gh), prs)

    with live(repo) as url:
        status, _, body = get(url, "/board.json?page=item-time&preset=last-7-days")
        assert status == 200, body
        report = json.loads(body)
        assert report["from"] == "2026-12-04" and report["to"] == "2026-12-10"
        assert report["incomplete"] is False
        if kind == "upgraded-client":
            assert report["total_seconds"] == 4 * 3600
            assert report["seconds"]["building"] == 2 * 3600
            assert report["seconds"]["unmeasured"] == 2 * 3600
            assert report["counts"] == {"story": 0, "task": 0, "fix": 2}
            expected = {
                "summary": "4 h across 2 items (2 fixes)",
                "causes": {"Building": ["2 h", "50%"], "Not measured": ["2 h", "50%"]},
                "rows": [["Tracked fix", "Building", ["2 h", "100%"]],
                         ["Legacy fix", "Not measured", ["2 h", "100%"]]],
            }
        else:
            assert report["total_seconds"] == 2 * 3600
            assert report["seconds"]["building"] == 2 * 3600
            assert report["counts"] == {"story": 0, "task": 0, "fix": 1}
            expected = {
                "summary": "2 h across 1 item (1 fix)",
                "causes": {"Building": ["2 h", "100%"]},
                "rows": [["Tracked fix", "Building", ["2 h", "100%"]]],
            }
        browse(CLIENT_MODES_BROWSER, url, expected)
