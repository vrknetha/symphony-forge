"""`forge board`'s Insights page renders CTO executive v2 KPI cards, the AI spend and efficiency
panel, keyboard-accessible Quality and rework disclosures, and the alphabetical People efficiency
table in real Chrome, in light and dark themes at laptop (1440x900) and phone (375x812) widths.
"""
from __future__ import annotations

import json
from pathlib import Path

from test_board_cto_metrics import _seed_mixed_history, team  # noqa: F401 -- pytest fixture imported for this test
from test_board_releases_insights import PRELUDE, browse
from test_board_server import live

STORY = "FORGE-BOARD-CTO-2"

LONG_REWORK_TITLE = (
    "Retry queue backed up whenever a slow review webhook returned partial headers "
    "during high-concurrency merges across multiple active story branches"
)

CTO_V2_PAYLOAD = {
    "trends_incomplete": False,
    "shipped_total": 12,
    "weeks_counted": 6,
    "merges_per_week": 2.0,
    "gated_pct": 83.3,
    "pace_delta_pct": 50.0,
    "active_devs": 2,
    "merges_per_active_dev_week": 1.0,
    "merge_mix": {"parts": 5, "fixes": 3, "stories": 2, "outside_forge": 2},
    "completed_stories_6w": 1,
    "median_cycle_seconds": 2100.0,
    "median_active_seconds": 1200.0,
    "median_wait_seconds": 900.0,
    "median_unknown_seconds": 3600.0,
    "flow_efficiency_pct": 57.1,
    "measured_flow_items": 1,
    "partial_flow_items": 1,
    "median_human_touches": 1.0,
    "total_human_touches": 4,
    "unknown_human_touches": 0,
    "tracked_touch_items": 4,
    "zero_touch_pct": 25.0,
    "autonomous_merge_pct": 75.0,
    "median_story_touches": 2.0,
    "stories_with_touches": 1,
    "items_analyzed": 5,
    "reviewed_items": 4,
    "first_pass_clean": 3,
    "first_pass_clean_rate": 75.0,
    "unknown_review_outcome": 0,
    "total_extra_rounds": 2,
    "total_ci_failures": 1,
    "blocking_findings_caught": 3,
    "unknown_blocking_dispositions": 1,
    "blocking_findings_incomplete": True,
    "partial_history": True,
    "categories": {
        "Test / proof": 2,
        "Not done / scope": 1,
        "Simpler / over-engineering": 0,
        "Correctness / bug": 2,
        "Docs / sync": 0,
        "Other": 0,
    },
    "rework_items": [
        {"title": LONG_REWORK_TITLE, "extra_rounds": 2, "ci_failures": 1},
    ],
    "ai_cost": {
        "status": "partial",
        "total_cost_usd": 12.5,
        "cost_per_merge_usd": 1.42,
        "priced_items": 3,
        "plan_only_items": 1,
        "measured_usage_items": 4,
        "usage_coverage_pct": 80.0,
        "story_reads_tokens": 22000,
        "story_reads_cost_usd": 1.1,
        "story_reads_cost_status": "complete",
        "total_tokens": 180000,
        "tokens_per_merge": 39500,
        "by_activity": [
            {
                "activity": "build",
                "tokens": 110000,
                "cost_usd": 8.2,
                "cost_status": "partial",
                "attempts": 5,
                "plan_attempts": 1,
            },
            {
                "activity": "review",
                "tokens": 48000,
                "cost_usd": 3.2,
                "cost_status": "complete",
                "attempts": 4,
                "plan_attempts": 0,
            },
            {
                "activity": "read",
                "tokens": 22000,
                "cost_usd": 1.1,
                "cost_status": "complete",
                "attempts": 2,
                "plan_attempts": 0,
            },
        ],
        "by_model": [
            {
                "model": "claude-sonnet-5-6",
                "tokens": 140000,
                "cost_usd": 12.5,
                "cost_status": "complete",
                "attempts": 8,
                "billing": "api_key",
            },
            {
                "model": "custom-unpriced-model",
                "tokens": 40000,
                "cost_usd": None,
                "cost_status": "unavailable",
                "attempts": 3,
                "billing": "unknown",
            },
        ],
        "first_pass_tokens": 89280,
        "rework_tokens": 25920,
        "round_tagged_tokens": 115200,
        "rework_tax_pct": 22.5,
        "rework_tax_coverage_pct": 64.0,
        "rework_tax_measured_items": 3,
    },
    "people": [
        {
            "name": "Ana Silva",
            "login": "ana",
            "open": 0,
            "stories_owned": 0,
            "shipped_6w": 5,
            "merges_per_week": 0.8,
            "share_pct": 83.3,
            "median_cycle_seconds": 1500.0,
            "reviewed_items": 3,
            "first_pass_clean": 3,
            "first_pass_clean_rate": 100.0,
            "median_human_touches": 1.0,
            "tokens_per_merge": 31000,
            "cost_per_merge_usd": 1.12,
            "cost_status": "complete",
        },
        {
            "name": "Ben Ode",
            "login": "ben",
            "open": 0,
            "stories_owned": 0,
            "shipped_6w": 1,
            "merges_per_week": 0.2,
            "share_pct": 16.7,
            "median_cycle_seconds": 3600.0,
            "reviewed_items": 1,
            "first_pass_clean": 0,
            "first_pass_clean_rate": 0.0,
            "median_human_touches": 3.0,
            "tokens_per_merge": 48000,
            "cost_per_merge_usd": None,
            "cost_status": "on_plan",
        },
    ],
}

CTO_V2_SCRIPT = PRELUDE + r"""
import os
from pathlib import Path
from axe_playwright_python.sync_playwright import Axe

def tab_to(page, target, limit=60):
    for _ in range(limit):
        page.keyboard.press('Tab')
        if target.evaluate('el => el === document.activeElement'):
            outline = target.evaluate('el => getComputedStyle(el).outlineStyle')
            assert outline != 'none', target.inner_text()
            return
    raise AssertionError('Could not reach target element with Tab')

payload = expected['payload']
long_title = expected['long_title']
probe = Path(expected['probe'])

with sync_playwright() as p:
    browser = p.chromium.launch(
        channel='chrome',
        executable_path=os.environ.get('PLAYWRIGHT_CHROME_EXECUTABLE_PATH'),
        headless=True,
        args=['--no-sandbox'],
    )
    try:
        for scheme in ('light', 'dark'):
            state = {'payload': payload, 'fail': False}

            def handle_cto(route):
                if state['fail']:
                    route.fulfill(
                        status=500,
                        content_type='application/json',
                        body=json.dumps({'error': 'CTO summary unavailable'}),
                    )
                else:
                    route.fulfill(
                        status=200,
                        content_type='application/json',
                        body=json.dumps(state['payload']),
                    )

            page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme=scheme)
            page.route('**/board.json?*page=cto*', handle_cto)
            page.goto(url + '#insights')
            expect(page.get_by_role('status')).to_have_text('Live', timeout=60000)
            expect(page.locator('main')).to_have_attribute('aria-busy', 'false')

            summary = page.get_by_role('region', name='Executive summary')
            ai_spend = page.get_by_role('region', name='AI spend and efficiency')
            quality = page.get_by_role('region', name='Quality and rework')
            where = page.get_by_role('region', name='Where time went')
            weekly = page.get_by_role('region', name='Merged per week')
            people = page.get_by_role('region', name='People', exact=True)

            expect(summary.locator('.cto-card')).to_have_count(4, timeout=30000)
            assert (
                summary.bounding_box()['y']
                < ai_spend.bounding_box()['y']
                < quality.bounding_box()['y']
                < where.bounding_box()['y']
                < weekly.bounding_box()['y']
                < people.bounding_box()['y']
            )

            cards = summary.locator('.cto-card')
            expect(cards.nth(0).locator('.cto-label')).to_have_text('Delivery pace · last 6 weeks')
            expect(cards.nth(0).locator('.cto-value')).to_have_text('12 PRs merged')
            expect(cards.nth(0).locator('.cto-sub').nth(0)).to_have_text('2/wk · +50% vs prior 3w · 83.3% through Forge · 1/dev/wk')
            expect(cards.nth(0).locator('.cto-mix')).to_have_text('5 story parts · 3 fixes · 2 story PRs · 2 outside Forge · 1 story finished')

            expect(cards.nth(1).locator('.cto-label')).to_have_text('Start to merge · last 5 PRs')
            expect(cards.nth(1).locator('.cto-value')).to_have_text('35m median')
            expect(cards.nth(1).locator('.cto-sub').nth(0)).to_have_text(
                '20m active work · 15m waiting · 57.1% flow (1/2 fully timed) · 1h 0m unmeasured'
            )

            expect(cards.nth(2).locator('.cto-label')).to_have_text('Autonomy & catches · last 5 PRs')
            expect(cards.nth(2).locator('.cto-value')).to_have_text('75% low-touch')
            expect(cards.nth(2).locator('.cto-sub').nth(0)).to_have_text(
                '≤1 human step per PR · 2 human steps/story (target ≤ 3)'
            )
            expect(cards.nth(2).locator('.cto-mix')).to_have_text(
                '3+ blocking issues caught before merge (incomplete)'
            )

            expect(cards.nth(3).locator('.cto-label')).to_have_text('AI cost · last 5 PRs')
            expect(cards.nth(3).locator('.cto-value')).to_have_text('$1.42 / PR')
            expect(cards.nth(3).locator('.cto-sub').nth(0)).to_have_text(
                '$12.50 total · 180,000 tokens · 22.5% rework (64% of tokens tagged)'
            )
            expect(cards.nth(3).locator('.cto-mix')).to_have_text(
                'incl. $1.10 story plan reads · partial API estimate'
            )

            expect(ai_spend.locator('.cto-summary')).to_contain_text('180,000 reported tokens')
            expect(ai_spend.locator('.cto-summary')).to_contain_text('shared story cold reads: 22,000 tokens ($1.10)')
            expect(ai_spend.locator('.cto-rework-tax')).to_have_text(
                '22.5% of round-tagged tokens went to rework after round 1 · 64% of total tokens round-tagged'
            )
            stage_items = ai_spend.locator('.cto-stages li')
            expect(stage_items).to_have_count(3)
            for idx, (label, meta) in enumerate([
                ('Build', '110,000 tokens · $8.20 · partial API estimate'),
                ('Review', '48,000 tokens · $3.20 · API estimate'),
                ('Cold read', '22,000 tokens · $1.10 · API estimate'),
            ]):
                expect(stage_items.nth(idx).locator('.cto-cat-name')).to_have_text(label)
                expect(stage_items.nth(idx).locator('.cto-stage-meta')).to_have_text(meta)

            model_rows = ai_spend.locator('.cto-model-table tbody tr')
            expect(model_rows).to_have_count(2)
            assert [' '.join(c.split()) for c in model_rows.nth(0).locator('th, td').all_inner_texts()] == [
                'claude-sonnet-5-6', '8', '140,000', '$12.50 (API estimate)',
            ]
            assert [' '.join(c.split()) for c in model_rows.nth(1).locator('th, td').all_inner_texts()] == [
                'custom-unpriced-model', '3', '40,000', 'unavailable',
            ]

            expect(quality.locator('.cto-summary')).to_have_text(
                '75% first-pass clean (3 of 4) · 3+ blocking issues caught before merge (incomplete) · 2 extra rounds · 1 CI failure'
            )

            # Alphabetical People table with per-developer weekly pace and distinct efficiency cells.
            people_rows = people.locator('tbody tr')
            expect(people_rows).to_have_count(2)
            row_ana = [' '.join(c.split()) for c in people_rows.nth(0).locator('th, td').all_inner_texts()]
            row_ben = [' '.join(c.split()) for c in people_rows.nth(1).locator('th, td').all_inner_texts()]
            assert row_ana[0] == 'Ana Silva @ana', row_ana
            assert row_ana[3] == '5 (0.8/wk)', row_ana
            assert row_ana[5] == '25m', row_ana
            assert row_ana[6] == '100%', row_ana
            assert row_ana[7] == '1', row_ana
            assert row_ana[8] == '$1.12 (API estimate)', row_ana
            assert row_ben[0] == 'Ben Ode @ben', row_ben
            assert row_ben[3] == '1 (0.2/wk)', row_ben
            assert row_ben[5] == '1h 0m', row_ben
            assert row_ben[6] == '0%', row_ben
            assert row_ben[7] == '3', row_ben
            assert row_ben[8] == '48,000 tokens (on plan)', row_ben

            # People table uses fixed aligned column widths across header and all body rows.
            people_table = people.locator('.people-table')
            assert people_table.evaluate('el => getComputedStyle(el).tableLayout') == 'fixed'
            people_head_boxes = [
                people_table.locator('thead th').nth(i).bounding_box()
                for i in range(9)
            ]
            for r_idx in range(2):
                cells = people_rows.nth(r_idx).locator('th, td')
                for c_idx in range(9):
                    box = cells.nth(c_idx).bounding_box()
                    assert abs(box['x'] - people_head_boxes[c_idx]['x']) <= 1.5, (r_idx, c_idx, box, people_head_boxes[c_idx])
                    assert abs(box['width'] - people_head_boxes[c_idx]['width']) <= 1.5, (r_idx, c_idx, box, people_head_boxes[c_idx])

            main_text = page.locator('main').inner_text()
            assert not COMMANDS.search(main_text), main_text
            assert not re.search(r'\b(rank|ranked|top|best|worst)\b', main_text, re.I), main_text

            found = Axe().run(page).response['violations']
            assert not found, (scheme, 'desktop', [(v['id'], v['nodes'][0]['target']) for v in found])

            # Phone width 375x812: zero document-level overflow, keyboard rework disclosure, keyboard table scroll.
            page.set_viewport_size({'width': 375, 'height': 812})
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), scheme

            rework_summary = quality.locator('summary.cto-rework-title').first
            rework_details = quality.locator('details.cto-rework-disclosure').first
            rework_full = quality.locator('.cto-rework-full').first
            page.evaluate('document.activeElement?.blur?.()')
            tab_to(page, rework_summary, limit=80)
            page.keyboard.press('Enter')
            expect(rework_details).to_have_attribute('open', '')
            expect(rework_full).to_be_visible()
            expect(rework_full).to_have_text(long_title)
            clip = rework_full.evaluate('''el => {
                const style = getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                const panelRect = el.closest('.panel').getBoundingClientRect();
                return {
                    overflow: style.overflow,
                    textOverflow: style.textOverflow,
                    webkitLineClamp: style.webkitLineClamp,
                    scrollWidth: el.scrollWidth,
                    clientWidth: el.clientWidth,
                    scrollHeight: el.scrollHeight,
                    clientHeight: el.clientHeight,
                    fitsRight: rect.right <= panelRect.right + 1,
                };
            }''')
            assert clip['overflow'] == 'visible', clip
            assert clip['textOverflow'] != 'ellipsis', clip
            assert clip['webkitLineClamp'] in ('none', ''), clip
            assert clip['scrollWidth'] <= clip['clientWidth'] + 1, clip
            assert clip['scrollHeight'] <= clip['clientHeight'] + 1, clip
            assert clip['fitsRight'], clip
            page.keyboard.press('Escape')
            expect(rework_details).not_to_have_attribute('open', '')
            assert rework_summary.evaluate('el => el === document.activeElement')
            page.keyboard.press('Enter')
            expect(rework_details).to_have_attribute('open', '')

            table_scroll = people.locator('.table-scroll')
            assert table_scroll.evaluate('el => el.scrollWidth > el.clientWidth'), 'expected horizontal scroll on phone'
            before_scroll = table_scroll.evaluate('el => el.scrollLeft')
            tab_to(page, table_scroll, limit=120)
            max_scroll = table_scroll.evaluate('el => el.scrollWidth - el.clientWidth')
            for _ in range(40):
                page.keyboard.press('ArrowRight')
                page.evaluate("() => new Promise(r => requestAnimationFrame(r))")
                cur = table_scroll.evaluate('el => el.scrollLeft')
                if cur >= max_scroll - 1:
                    break
            page.wait_for_function(
                '([el, target]) => el.scrollLeft >= target - 2',
                arg=[table_scroll.element_handle(), max_scroll],
                timeout=5000,
            )
            after_scroll = table_scroll.evaluate('el => el.scrollLeft')
            assert after_scroll > before_scroll and after_scroll >= max_scroll - 2, (before_scroll, after_scroll, max_scroll)
            scroller_box = table_scroll.bounding_box()
            last_header = people.locator('thead th').last.bounding_box()
            last_cell_ana = people.locator('tbody tr').nth(0).locator('td').last.bounding_box()
            assert last_header['x'] >= scroller_box['x'] - 1 and last_header['x'] + last_header['width'] <= scroller_box['x'] + scroller_box['width'] + 1, (last_header, scroller_box)
            assert last_cell_ana['x'] >= scroller_box['x'] - 1 and last_cell_ana['x'] + last_cell_ana['width'] <= scroller_box['x'] + scroller_box['width'] + 1, (last_cell_ana, scroller_box)

            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), scheme
            found = Axe().run(page).response['violations']
            assert not found, (scheme, 'phone', [(v['id'], v['nodes'][0]['target']) for v in found])

            if scheme == 'light':
                # Live snapshot refresh updates Executive summary, AI spend breakdowns, and People efficiency
                # while keeping the expanded rework disclosure and focused People table intact.
                refreshed = json.loads(json.dumps(payload))
                refreshed['shipped_total'] = 15
                refreshed['merges_per_week'] = 2.5
                refreshed['ai_cost']['cost_per_merge_usd'] = 1.18
                refreshed['ai_cost']['total_cost_usd'] = 14.05
                refreshed['ai_cost']['total_tokens'] = 205000
                refreshed['ai_cost']['rework_tax_pct'] = 24.0
                refreshed['ai_cost']['rework_tax_coverage_pct'] = 70.0
                refreshed['ai_cost']['by_activity'][0]['tokens'] = 135000
                refreshed['ai_cost']['by_activity'][0]['cost_usd'] = 9.75
                refreshed['ai_cost']['by_model'][0]['tokens'] = 165000
                refreshed['ai_cost']['by_model'][0]['cost_usd'] = 14.05
                refreshed['people'][0]['shipped_6w'] = 8
                refreshed['people'][0]['merges_per_week'] = 1.3
                refreshed['people'][0]['cost_per_merge_usd'] = 0.98
                state['payload'] = refreshed
                with page.expect_request(lambda r: 'page=cto' in r.url, timeout=15000):
                    probe.write_text('cto-v2-refresh', encoding='utf-8')
                expect(summary.locator('.cto-card').nth(0).locator('.cto-value')).to_have_text('15 PRs merged', timeout=15000)
                expect(summary.locator('.cto-card').nth(3).locator('.cto-value')).to_have_text('$1.18 / PR')
                expect(summary.locator('.cto-card').nth(3).locator('.cto-sub').nth(0)).to_have_text(
                    '$14.05 total · 205,000 tokens · 24% rework (70% of tokens tagged)'
                )
                expect(ai_spend.locator('.cto-summary')).to_contain_text('205,000 reported tokens')
                expect(ai_spend.locator('.cto-stages li').nth(0).locator('.cto-stage-meta')).to_have_text(
                    '135,000 tokens · $9.75 · partial API estimate'
                )
                assert [' '.join(c.split()) for c in ai_spend.locator('.cto-model-table tbody tr').nth(0).locator('th, td').all_inner_texts()] == [
                    'claude-sonnet-5-6', '8', '165,000', '$14.05 (API estimate)',
                ]
                refreshed_ana = [' '.join(c.split()) for c in people.locator('tbody tr').nth(0).locator('th, td').all_inner_texts()]
                assert refreshed_ana[3] == '8 (1.3/wk)', refreshed_ana
                assert refreshed_ana[8] == '$0.98 (API estimate)', refreshed_ana
                refreshed_head = [people_table.locator('thead th').nth(i).bounding_box() for i in range(9)]
                refreshed_cells = people.locator('tbody tr').nth(0).locator('th, td')
                for c_idx in range(9):
                    rbox = refreshed_cells.nth(c_idx).bounding_box()
                    assert abs(rbox['x'] - refreshed_head[c_idx]['x']) <= 1.5, (c_idx, rbox, refreshed_head[c_idx])
                    assert abs(rbox['width'] - refreshed_head[c_idx]['width']) <= 1.5, (c_idx, rbox, refreshed_head[c_idx])
                expect(rework_details).to_have_attribute('open', '')
                expect(rework_full).to_be_visible()
                assert table_scroll.evaluate('el => el === document.activeElement'), 'expected .table-scroll focus preserved across refresh'

            page.unroute('**/board.json?*page=cto*', handle_cto)
            page.close()

        # All-unpriced token usage distinguishes unavailable pricing from unavailable token usage.
        unpriced = json.loads(json.dumps(payload))
        unpriced['ai_cost'] = {
            'status': 'unavailable',
            'total_cost_usd': None,
            'cost_per_merge_usd': None,
            'priced_items': 0,
            'plan_only_items': 0,
            'measured_usage_items': 2,
            'usage_coverage_pct': 100.0,
            'story_reads_tokens': 0,
            'story_reads_cost_usd': None,
            'story_reads_cost_status': 'unavailable',
            'total_tokens': 40000,
            'tokens_per_merge': 20000,
            'by_activity': [
                {'activity': 'build', 'tokens': 40000, 'cost_usd': None, 'cost_status': 'unavailable', 'attempts': 2, 'plan_attempts': 0},
            ],
            'by_model': [
                {'model': 'custom-unpriced-model', 'tokens': 40000, 'cost_usd': None, 'cost_status': 'unavailable', 'attempts': 2, 'billing': 'unknown'},
            ],
            'first_pass_tokens': 0,
            'rework_tokens': 0,
            'round_tagged_tokens': 0,
            'rework_tax_pct': None,
            'rework_tax_coverage_pct': None,
            'rework_tax_measured_items': 0,
        }
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.route('**/board.json?*page=cto*', lambda route: route.fulfill(
            status=200,
            content_type='application/json',
            body=json.dumps(unpriced),
        ))
        page.goto(url + '#insights')
        expect(page.locator('main')).to_have_attribute('aria-busy', 'false', timeout=60000)
        unpriced_card = page.get_by_role('region', name='Executive summary').locator('.cto-card').nth(3)
        expect(unpriced_card.locator('.cto-value')).to_have_text('20,000 tokens / PR', timeout=15000)
        expect(unpriced_card.locator('.cto-sub').nth(0)).to_have_text('40,000 tokens')
        expect(unpriced_card.locator('.cto-mix')).to_have_text('pricing unavailable')
        expect(unpriced_card).not_to_contain_text('usage unavailable')
        page.close()

        # Initial HTTP 500 on page=cto keeps Where time went, Merged per week, and People intact, and Try again recovers.
        fail_state = {'fail': True}

        def handle_recovery(route):
            if fail_state['fail']:
                route.fulfill(
                    status=500,
                    content_type='application/json',
                    body=json.dumps({'error': 'CTO summary unavailable'}),
                )
            else:
                route.fulfill(
                    status=200,
                    content_type='application/json',
                    body=json.dumps(payload),
                )

        page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.route('**/board.json?*page=cto*', handle_recovery)
        page.goto(url + '#insights')
        expect(page.locator('main')).to_have_attribute('aria-busy', 'false', timeout=60000)
        expect(page.get_by_role('region', name='Executive summary').get_by_role('alert')).to_contain_text('CTO summary unavailable', timeout=15000)
        expect(page.get_by_role('region', name='AI spend and efficiency').get_by_role('alert')).to_contain_text('CTO summary unavailable')
        expect(page.get_by_role('region', name='Where time went')).to_be_visible()
        expect(page.get_by_role('region', name='Merged per week')).to_be_visible()
        people = page.get_by_role('region', name='People', exact=True)
        expect(people).to_be_visible()
        expect(people.locator('tbody tr').first.locator('td').nth(7)).to_have_text('unknown')
        fail_state['fail'] = False
        with page.expect_request(lambda r: 'page=cto' in r.url, timeout=15000):
            page.get_by_role('region', name='Executive summary').get_by_role('button', name='Try again').click()
        expect(page.get_by_role('region', name='Executive summary').locator('.cto-card')).to_have_count(4, timeout=15000)
        expect(people.locator('tbody tr').first.locator('td').nth(7)).to_have_text('$1.12 (API estimate)')
        page.close()
    finally:
        browser.close()
"""


def test_3_insights_renders_cto_v2_panels_and_per_dev_efficiency_in_light_and_dark(team, tmp_path, monkeypatch):  # noqa: F811 -- pytest fixture parameter
    _seed_mixed_history(team, tmp_path, monkeypatch)
    with live(team) as url:
        probe = team.path / ".git/forge/live-refresh-probe"
        browse(
            CTO_V2_SCRIPT,
            url,
            {
                "payload": CTO_V2_PAYLOAD,
                "long_title": LONG_REWORK_TITLE,
                "probe": probe.as_posix(),
            },
        )
