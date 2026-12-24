"""`forge board`'s Insights page renders the Executive summary KPI strip and Quality and rework
panel from /board.json?page=cto in real Chrome, in light and dark themes at laptop and phone widths.
Reuses the board seeding helper from test_board_cto_metrics.py and the Playwright/axe launcher from
test_board_releases_insights.py. Only GitHub is a stub.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_board_counts import github
from test_board_cto_metrics import _seed_mixed_history, team  # noqa: F401 -- pytest fixture imported for this test
from test_board_releases_insights import PRELUDE, browse
from test_board_server import live

STORY = "FORGE-BOARD-CTO-1"

CTO_HELPERS = PRELUDE + r"""
import os
from axe_playwright_python.sync_playwright import Axe

CATEGORIES = [
    'Test / proof',
    'Not done / scope',
    'Simpler / over-engineering',
    'Correctness / bug',
    'Docs / sync',
    'Other',
]

def assert_cards(summary, expected_cards):
    cards = summary.locator('.cto-card')
    expect(cards).to_have_count(len(expected_cards), timeout=30000)
    for i, (label, value, sub) in enumerate(expected_cards):
        card = cards.nth(i)
        expect(card.locator('.cto-label')).to_have_text(label)
        expect(card.locator('.cto-value')).to_have_text(value)
        expect(card.locator('.cto-sub').first).to_have_text(sub)

def assert_categories(quality, expected_cats):
    rows = quality.locator('.cto-categories li')
    expect(rows).to_have_count(len(expected_cats))
    for i, (name, count) in enumerate(expected_cats):
        row = rows.nth(i)
        expect(row.locator('.cto-cat-name')).to_have_text(name)
        expect(row.locator('.cto-cat-count')).to_have_text(str(count))

def assert_rework(quality, expected_rework):
    items = quality.locator('.cto-rework-list li')
    expect(items).to_have_count(len(expected_rework))
    for i, (title, meta) in enumerate(expected_rework):
        item = items.nth(i)
        expect(item.locator('.cto-rework-title')).to_have_text(title)
        expect(item.locator('.cto-rework-meta')).to_have_text(meta)

def tab_to(page, target, limit=30):
    for _ in range(limit):
        page.keyboard.press('Tab')
        if target.evaluate('el => el === document.activeElement'):
            assert target.evaluate('el => getComputedStyle(el).outlineStyle') != 'none', target.inner_text()
            return
    raise AssertionError('Could not reach target button with Tab')
"""

CTO_EMPTY_SCRIPT = CTO_HELPERS + r"""
with sync_playwright() as p:
    browser = p.chromium.launch(
        channel='chrome',
        executable_path=os.environ.get("PLAYWRIGHT_CHROME_EXECUTABLE_PATH"),
        headless=True,
        args=['--no-sandbox'],
    )
    try:
        page = opened(browser, 'light', 'insights')
        expect(page).to_have_title('SymphonyForge board')
        expect(page.locator('header .brand')).to_contain_text('SymphonyForge')
        expect(page.locator('header svg.brand-mark')).to_be_visible()

        summary = page.get_by_role('region', name='Executive summary')
        ai_spend = page.get_by_role('region', name='AI spend and efficiency')
        quality = page.get_by_role('region', name='Quality and rework')
        assert_cards(summary, [
            ('Delivery pace · last 6 weeks', '0 PRs merged', '0/wk'),
            ('Start to merge', 'unknown', 'No cycle times yet'),
            ('Autonomy & catches', 'unknown', '0 blocking issues caught before merge'),
            ('AI cost', 'unavailable', 'usage unavailable'),
        ])
        expect(ai_spend).to_contain_text('No AI token usage reported in the analyzed merges.')
        expect(quality.locator('.cto-summary')).to_have_text(
            'unknown first-pass clean (0 of 0) · 0 blocking issues caught before merge · 0 extra rounds · 0 CI failures'
        )
        assert_categories(quality, [(cat, 0) for cat in CATEGORIES])
        expect(quality).to_contain_text('No rework rounds or CI failures in the analyzed merges.')
        expect(quality.get_by_role('heading', name='Most rework')).to_be_visible()

        text = page.locator('main').inner_text()
        assert not COMMANDS.search(text), text
        assert not re.search(r'\b(rank|ranked|top|best|worst)\b', text, re.I), text
        found = Axe().run(page).response['violations']
        assert not found, [('empty', v['id'], v['nodes'][0]['target']) for v in found]
        page.close()
    finally:
        browser.close()
"""

CTO_INSIGHTS_SCRIPT = CTO_HELPERS + r"""
from pathlib import Path

INITIAL_CARDS = [
    ('Delivery pace · last 6 weeks', '6 PRs merged', '1/wk · 83.3% through Forge · 0.5/dev/wk'),
    ('Start to merge · last 5 PRs', '25m median', 'under 1m active work · under 1m waiting · 25m unmeasured'),
    ('Autonomy & catches · last 5 PRs', '66.7% low-touch', '≤1 human step per PR'),
    ('AI cost · last 5 PRs', 'unavailable', 'usage unavailable'),
]
INITIAL_CATS = [
    ('Test / proof', 1),
    ('Not done / scope', 0),
    ('Simpler / over-engineering', 1),
    ('Correctness / bug', 1),
    ('Docs / sync', 1),
    ('Other', 0),
]
INITIAL_REWORK = [
    ("A Forge's upgrade step hit cache issue", '2 extra rounds · 1 CI failure'),
]

REFRESHED_CARDS = [
    ('Delivery pace · last 6 weeks', '9 PRs merged', '1/wk · 100% through Forge · 0.5/dev/wk'),
    ('Start to merge · last 8 PRs', '1h 5m median', 'under 1m active work · under 1m waiting · 25m unmeasured'),
    ('Autonomy & catches · last 8 PRs', '66.7% low-touch', '≤1 human step per PR'),
    ('AI cost · last 8 PRs', 'unavailable', 'usage unavailable'),
]
REFRESHED_CATS = [
    ('Test / proof', 3),
    ('Not done / scope', 2),
    ('Simpler / over-engineering', 0),
    ('Correctness / bug', 4),
    ('Docs / sync', 1),
    ('Other', 2),
]
REFRESHED_REWORK = [
    ('Refreshed cache retry fix', '3 extra rounds · 2 CI failures'),
    ('Refreshed docs sync task', '1 extra round · 1 CI failure'),
]

RECOVERED_BG_CARDS = [
    ('Delivery pace · last 6 weeks', '7 PRs merged', '1/wk · 83.3% through Forge · 0.5/dev/wk'),
    ('Start to merge · last 5 PRs', '25m median', 'under 1m active work · under 1m waiting · 25m unmeasured'),
    ('Autonomy & catches · last 5 PRs', '66.7% low-touch', '≤1 human step per PR'),
    ('AI cost · last 5 PRs', 'unavailable', 'usage unavailable'),
]
RECOVERED_BG_REWORK = [
    ('Recovered cache fix', '3 extra rounds · 1 CI failure'),
]

with sync_playwright() as p:
    browser = p.chromium.launch(
        channel='chrome',
        executable_path=os.environ.get("PLAYWRIGHT_CHROME_EXECUTABLE_PATH"),
        headless=True,
        args=['--no-sandbox'],
    )
    try:
        for scheme in ('light', 'dark'):
            page = opened(browser, scheme, 'insights')
            expect(page).to_have_title('SymphonyForge board')
            expect(page.locator('header .brand')).to_contain_text('SymphonyForge')
            expect(page.locator('header svg.brand-mark')).to_be_visible()

            summary = page.get_by_role('region', name='Executive summary')
            ai_spend = page.get_by_role('region', name='AI spend and efficiency')
            quality = page.get_by_role('region', name='Quality and rework')
            where = page.get_by_role('region', name='Where time went')
            weekly = page.get_by_role('region', name='Merged per week')
            people = page.get_by_role('region', name='People', exact=True)

            assert_cards(summary, INITIAL_CARDS)
            assert (
                summary.bounding_box()['y']
                < ai_spend.bounding_box()['y']
                < quality.bounding_box()['y']
                < where.bounding_box()['y']
                < weekly.bounding_box()['y']
                < people.bounding_box()['y']
            )

            # Quality and rework summary, per-category counts, and rework entry details.
            expect(quality.locator('.cto-summary')).to_have_text(
                '66.7% first-pass clean (2 of 3) · 0+ blocking issues caught before merge (incomplete) · 2 extra rounds · 1 failed CI wait (1 merge)'
            )
            expect(quality).to_contain_text('Some older rounds only record summary counts')
            assert_categories(quality, INITIAL_CATS)
            expect(quality.get_by_role('heading', name='Most rework')).to_be_visible()
            assert_rework(quality, INITIAL_REWORK)

            main_text = page.locator('main').inner_text()
            assert not COMMANDS.search(main_text), main_text
            assert not re.search(r'\b(rank|ranked|top|best|worst)\b', main_text, re.I), main_text

            # Axe check at desktop width.
            found = Axe().run(page).response['violations']
            assert not found, (scheme, 'desktop', [(v['id'], v['nodes'][0]['target']) for v in found])

            # Phone width: no horizontal overflow and zero axe violations.
            page.set_viewport_size({'width': 375, 'height': 812})
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), scheme
            found = Axe().run(page).response['violations']
            assert not found, (scheme, 'phone', [(v['id'], v['nodes'][0]['target']) for v in found])
            page.close()

        # Coalesced live background refresh: two snapshot updates while page=cto is in flight send one request,
        # update both Executive summary and Quality and rework when released, and follow up once.
        page = opened(browser, 'light', 'insights')
        summary = page.get_by_role('region', name='Executive summary')
        quality = page.get_by_role('region', name='Quality and rework')
        assert_cards(summary, INITIAL_CARDS)

        probe = Path(expected['probe'])
        bg_routes = []
        hold_cto = lambda route: bg_routes.append(route)
        page.route('**/board.json?*page=cto*', hold_cto)
        with page.expect_request(lambda r: 'page=cto' in r.url, timeout=15000):
            probe.write_text('cto-refresh-1', encoding='utf-8')
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        assert len(bg_routes) == 1, len(bg_routes)

        with page.expect_response(lambda r: 'page=insights' in r.url, timeout=15000):
            probe.write_text('cto-refresh-2', encoding='utf-8')
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        assert len(bg_routes) == 1, f'expected coalesced page=cto read, got {len(bg_routes)}'

        first_bg = bg_routes.pop(0)
        resp = first_bg.fetch()
        updated = resp.json()
        updated['shipped_total'] = 9
        updated['gated_pct'] = 100.0
        updated['median_cycle_seconds'] = 3900
        updated['median_human_touches'] = 2
        updated['first_pass_clean'] = 4
        updated['reviewed_items'] = 4
        updated['first_pass_clean_rate'] = 100.0
        updated['total_extra_rounds'] = 4
        updated['total_ci_failures'] = 3
        updated['ci_failed_items'] = 2
        updated['items_analyzed'] = 8
        updated['partial_history'] = False
        updated['blocking_findings_incomplete'] = False
        updated['categories'] = dict(REFRESHED_CATS)
        updated['rework_items'] = [
            {'title': 'Refreshed cache retry fix', 'extra_rounds': 3, 'ci_failures': 2},
            {'title': 'Refreshed docs sync task', 'extra_rounds': 1, 'ci_failures': 1},
        ]
        with page.expect_request(lambda r: 'page=cto' in r.url, timeout=15000):
            first_bg.fulfill(response=resp, body=json.dumps(updated))
        assert_cards(summary, REFRESHED_CARDS)
        expect(quality.locator('.cto-summary')).to_have_text(
            '100% first-pass clean (4 of 4) · 0 blocking issues caught before merge · 4 extra rounds · 3 failed CI waits (2 merges)'
        )
        expect(quality).not_to_contain_text('Some older rounds only record summary counts')
        assert_categories(quality, REFRESHED_CATS)
        assert_rework(quality, REFRESHED_REWORK)
        assert len(bg_routes) == 1, len(bg_routes)

        # Failed coalesced follow-up retains the last good figures in both panels with plain-English alerts.
        bg_routes.pop(0).fulfill(
            status=500,
            content_type='application/json',
            body=json.dumps({'error': 'Temporary summary failure'}),
        )
        expect(summary.locator('.range-refresh-alert')).to_contain_text('Could not refresh this summary.', timeout=15000)
        expect(quality.locator('.range-refresh-alert')).to_contain_text('Could not refresh this summary.')
        assert_cards(summary, REFRESHED_CARDS)
        assert_rework(quality, REFRESHED_REWORK)
        page.unroute('**/board.json?*page=cto*', hold_cto)
        page.close()

        # Initial and background HTTP 500 error states in both light and dark themes:
        # axe passes, both Try again buttons are reached by Tab with visible focus,
        # and Enter/Space activation restores/updates both panels.
        for scheme, init_panel, init_key, bg_panel, bg_key in (
            ('light', 'summary', 'Enter', 'quality', 'Space'),
            ('dark', 'quality', 'Space', 'summary', 'Enter'),
        ):
            mode = {'value': 'fail'}

            def handle_cto(route):
                if mode['value'] == 'fail':
                    route.fulfill(
                        status=500,
                        content_type='application/json',
                        body=json.dumps({'error': 'Summary records are temporarily unavailable.'}),
                    )
                elif mode['value'] == 'recovered-bg':
                    resp = route.fetch()
                    data = resp.json()
                    data['shipped_total'] = 7
                    data['total_extra_rounds'] = 3
                    data['rework_items'] = [
                        {'title': 'Recovered cache fix', 'extra_rounds': 3, 'ci_failures': 1},
                    ]
                    route.fulfill(response=resp, body=json.dumps(data))
                else:
                    route.continue_()

            page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme=scheme)
            page.route('**/board.json?*page=cto*', handle_cto)
            page.goto(url + '#insights')
            expect(page.locator('main')).to_have_attribute('aria-busy', 'false', timeout=60000)
            summary = page.get_by_role('region', name='Executive summary')
            quality = page.get_by_role('region', name='Quality and rework')
            expect(summary.get_by_role('alert')).to_contain_text('Summary records are temporarily unavailable.', timeout=15000)
            expect(quality.get_by_role('alert')).to_contain_text('Summary records are temporarily unavailable.')
            expect(page.get_by_role('region', name='Where time went')).to_be_visible()
            expect(page.get_by_role('region', name='Merged per week')).to_be_visible()
            expect(page.get_by_role('region', name='People', exact=True)).to_be_visible()
            assert not COMMANDS.search(summary.inner_text())
            assert not COMMANDS.search(quality.inner_text())

            found = Axe().run(page).response['violations']
            assert not found, (scheme, 'initial-error', [(v['id'], v['nodes'][0]['target']) for v in found])

            init_retry_summary = summary.get_by_role('button', name='Try again')
            init_retry_quality = quality.get_by_role('button', name='Try again')
            tab_to(page, init_retry_summary)
            if init_panel == 'quality':
                tab_to(page, init_retry_quality)
            mode['value'] = 'normal'
            with page.expect_request(lambda r: 'page=cto' in r.url, timeout=15000):
                page.keyboard.press(init_key)
            assert_cards(summary, INITIAL_CARDS)
            expect(quality.locator('.cto-summary')).to_have_text(
                '66.7% first-pass clean (2 of 3) · 0+ blocking issues caught before merge (incomplete) · 2 extra rounds · 1 failed CI wait (1 merge)'
            )
            assert_categories(quality, INITIAL_CATS)
            assert_rework(quality, INITIAL_REWORK)
            expect(summary.locator('.range-state')).to_have_count(0)
            expect(quality.locator('.range-state')).to_have_count(0)

            # Background refresh failure on the recovered page.
            mode['value'] = 'fail'
            probe.write_text(f'cto-bg-fail-{scheme}', encoding='utf-8')
            expect(summary.locator('.range-refresh-alert')).to_contain_text('Could not refresh this summary.', timeout=15000)
            expect(quality.locator('.range-refresh-alert')).to_contain_text('Could not refresh this summary.')
            assert_cards(summary, INITIAL_CARDS)
            assert_rework(quality, INITIAL_REWORK)
            assert not COMMANDS.search(summary.inner_text())
            assert not COMMANDS.search(quality.inner_text())

            found = Axe().run(page).response['violations']
            assert not found, (scheme, 'bg-error', [(v['id'], v['nodes'][0]['target']) for v in found])

            page.evaluate('document.activeElement?.blur?.()')
            bg_retry_summary = summary.get_by_role('button', name='Try again')
            bg_retry_quality = quality.get_by_role('button', name='Try again')
            tab_to(page, bg_retry_summary)
            if bg_panel == 'quality':
                tab_to(page, bg_retry_quality)
            mode['value'] = 'recovered-bg'
            with page.expect_request(lambda r: 'page=cto' in r.url, timeout=15000):
                page.keyboard.press(bg_key)
            assert_cards(summary, RECOVERED_BG_CARDS)
            expect(quality.locator('.cto-summary')).to_have_text(
                '66.7% first-pass clean (2 of 3) · 0+ blocking issues caught before merge (incomplete) · 3 extra rounds · 1 failed CI wait (1 merge)'
            )
            assert_rework(quality, RECOVERED_BG_REWORK)
            expect(summary.locator('.range-refresh-alert')).to_have_count(0)
            expect(quality.locator('.range-refresh-alert')).to_have_count(0)
            page.unroute('**/board.json?*page=cto*', handle_cto)
            page.close()
    finally:
        browser.close()
"""


def test_2_insights_renders_cto_kpis_and_quality_panel_accessible_in_light_and_dark(team, tmp_path, monkeypatch):  # noqa: F811 -- pytest fixture parameter
    github(SimpleNamespace(repo=team, gh=team.gh), [])
    with live(team) as url:
        browse(CTO_EMPTY_SCRIPT, url, {})

    forge_dir = team.path / ".git" / "forge"
    if forge_dir.is_dir():
        for cached in forge_dir.glob("*.json"):
            cached.unlink()
    _seed_mixed_history(team, tmp_path, monkeypatch)
    with live(team) as url:
        probe = team.path / ".git/forge/live-refresh-probe"
        browse(CTO_INSIGHTS_SCRIPT, url, {"probe": probe.as_posix()})
