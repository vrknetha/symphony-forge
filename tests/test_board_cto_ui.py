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

CTO_EMPTY_SCRIPT = PRELUDE + r"""
import os
from axe_playwright_python.sync_playwright import Axe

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
        quality = page.get_by_role('region', name='Quality and rework')
        expect(summary.locator('.cto-card')).to_have_count(4, timeout=30000)
        expect(summary).to_contain_text('0')
        expect(summary).to_contain_text('unknown')
        expect(summary).to_contain_text('0 of 0 reviewed')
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

CTO_INSIGHTS_SCRIPT = PRELUDE + r"""
import os
from pathlib import Path
from axe_playwright_python.sync_playwright import Axe

CATEGORIES = [
    'Test / proof',
    'Not done / scope',
    'Simpler / over-engineering',
    'Correctness / bug',
    'Docs / sync',
    'Other',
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
            quality = page.get_by_role('region', name='Quality and rework')
            where = page.get_by_role('region', name='Where time went')
            weekly = page.get_by_role('region', name='Merged per week')
            people = page.get_by_role('region', name='People')

            expect(summary.locator('.cto-card')).to_have_count(4, timeout=30000)
            assert (
                summary.bounding_box()['y']
                < quality.bounding_box()['y']
                < where.bounding_box()['y']
                < weekly.bounding_box()['y']
                < people.bounding_box()['y']
            )

            # 4 Executive summary KPI cards with exact measured figures.
            expect(summary).to_contain_text('Shipped')
            expect(summary).to_contain_text('6')
            expect(summary).to_contain_text('83.3% through Forge')
            expect(summary).to_contain_text('Median cycle time')
            expect(summary).to_contain_text('Start to merge')
            expect(summary).to_contain_text('Human touches / merge')
            expect(summary).to_contain_text('target ≤ 3')
            expect(summary).to_contain_text('First-pass clean rate')
            expect(summary).to_contain_text('66.7%')
            # Unreviewed and skipped mechanical items are excluded from the denominator.
            expect(summary).to_contain_text('2 of 3 reviewed')

            # Quality and rework categories and Most rework list.
            expect(quality).to_contain_text('2 extra rounds · 1 CI failure · 5 merged items analyzed')
            expect(quality).to_contain_text('Some older rounds only record summary counts')
            for category in CATEGORIES:
                expect(quality).to_contain_text(category)
            expect(quality.get_by_role('heading', name='Most rework')).to_be_visible()
            expect(quality).to_contain_text("Forge's upgrade step hit cache issue")
            expect(quality).to_contain_text('2 extra rounds · 1 CI failure')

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
        # update figures when released, and follow up once.
        page = opened(browser, 'light', 'insights')
        summary = page.get_by_role('region', name='Executive summary')
        expect(summary.locator('.cto-card')).to_have_count(4, timeout=30000)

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
        updated['first_pass_clean'] = 4
        updated['reviewed_items'] = 4
        updated['first_pass_clean_rate'] = 100.0
        with page.expect_request(lambda r: 'page=cto' in r.url, timeout=15000):
            first_bg.fulfill(response=resp, body=json.dumps(updated))
        expect(summary).to_contain_text('9', timeout=15000)
        expect(summary).to_contain_text('100% through Forge')
        expect(summary).to_contain_text('4 of 4 reviewed')
        assert len(bg_routes) == 1, len(bg_routes)

        # Failed background refresh retains the last good figures with a plain-English alert.
        bg_routes.pop(0).fulfill(
            status=500,
            content_type='application/json',
            body=json.dumps({'error': 'Temporary summary failure'}),
        )
        expect(summary.locator('.range-refresh-alert')).to_contain_text('Could not refresh this summary.', timeout=15000)
        expect(summary).to_contain_text('4 of 4 reviewed')
        page.unroute('**/board.json?*page=cto*', hold_cto)
        page.close()

        # Simulated HTTP 500 on initial load shows plain-English error states and keeps other panels intact.
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.route(
            '**/board.json?*page=cto*',
            lambda route: route.fulfill(
                status=500,
                content_type='application/json',
                body=json.dumps({'error': 'Summary records are temporarily unavailable.'}),
            ),
        )
        page.goto(url + '#insights')
        expect(page.locator('main')).to_have_attribute('aria-busy', 'false', timeout=60000)
        summary = page.get_by_role('region', name='Executive summary')
        quality = page.get_by_role('region', name='Quality and rework')
        expect(summary.get_by_role('alert')).to_contain_text('Summary records are temporarily unavailable.', timeout=15000)
        expect(quality.get_by_role('alert')).to_contain_text('Summary records are temporarily unavailable.')
        expect(page.get_by_role('region', name='Where time went')).to_be_visible()
        expect(page.get_by_role('region', name='Merged per week')).to_be_visible()
        expect(page.get_by_role('region', name='People')).to_be_visible()
        assert not COMMANDS.search(summary.inner_text())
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
