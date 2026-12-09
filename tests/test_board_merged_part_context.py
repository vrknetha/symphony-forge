"""Merged parts and their stories as a reader sees them on the live Now page."""
import hashlib
import subprocess

import pytest

from conftest import REAL_UV
from test_board import DOC
from test_board_server import client, clone, live  # noqa: F401
from test_machine_views_recent_finished_items import landed

STORY = "the-merged-list-can-make-a-partly-merged"
NOW = "2026-11-22T12:00:00+00:00"
EARLIER = "2026-11-21T12:00:00+00:00"


@pytest.fixture
def merged_board(client, monkeypatch, tmp_path):
    monkeypatch.setenv("FORGE_NOW", NOW)
    partial = DOC.replace("Shoppers can save a basket", "Shoppers keep their baskets", 1)
    finished = DOC.replace("| Save a basket |", "| Store a basket |")
    approved_scope = [finished.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0].strip()
                      for heading in ("What changes for you", "Done when")]
    approval = {"hash": hashlib.sha256("\n".join(approved_scope).encode()).hexdigest()}
    teammate = clone(client, tmp_path)
    landed(teammate, monkeypatch, EARLIER, {
        "plans/SHOP.md": partial,
        "plans/FINISH.md": finished,
        ".factory/stories/SHOP/story.json": {"status": "approved", "title": "Shoppers keep their baskets"},
        ".factory/stories/FINISH/story.json": {
            "status": "approved", "title": "Shoppers can save a basket", "approval": approval},
        **{f".factory/stories/FINISH/tasks/{part}.json": {"status": "waiting for checks"}
           for part in ("SAVE", "SHOW", "SHARE")},
        ".factory/stories/SHOP/tasks/SHOW.json": {"status": "waiting for checks"},
    })
    landed(teammate, monkeypatch, NOW, {
        "plans/SHOP.md": "\n".join(line for line in partial.splitlines() if not line.startswith("| SHOW |")),
        ".factory/stories/SHOP/tasks/SAVE.json": {"status": "waiting for checks"},
    })
    client.git("fetch", "-q", "origin")
    draft = tmp_path / "outcome-draft"
    client.git("worktree", "add", "-qb", "story/FINISH", str(draft), "origin/main")
    (draft / "plans/FINISH.md").write_text(
        finished.replace("Shoppers can save a basket and come back to it later.",
                         "Shoppers can save two baskets and come back to them later.").replace(
            "New moving parts: none", "| RESTORE | Restore another basket | Restore a saved basket | "
            "1 | `src/restore.py` | `tests/test_restore.py` | SAVE | no |\n\nNew moving parts: none"),
        encoding="utf-8")
    with live(client) as url:
        yield url


BROWSER = r"""
import os
import re, sys
from datetime import datetime
from playwright.sync_api import expect, sync_playwright

url, now, check = sys.argv[1:]
with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', executable_path=os.environ.get("PLAYWRIGHT_CHROME_EXECUTABLE_PATH"),
                                headless=True, args=['--no-sandbox'])
    try:
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
        page.clock.set_fixed_time(datetime.fromisoformat(now))
        page.goto(url)
        if check == 'finished':
            stories = page.get_by_role('region', name='Stories')
            stories.get_by_role('button', name=re.compile('Shoppers can save a basket')).click()
            drawer = page.get_by_role('complementary', name='Shoppers can save a basket')
            expect(drawer.get_by_text('All approved parts merged', exact=True)).to_be_visible()
            expect(drawer.get_by_text('Merged', exact=True).first).to_be_visible()
        else:
            merged = page.get_by_role('region', name='Merged', exact=True)
            more = merged.get_by_role('button', name='and 2 more')
            expect(more).to_be_visible()
            if check == 'position':
                part = merged.get_by_role('button', name=re.compile('Save a basket'))
                expect(part).to_contain_text('Part 1 of 2')
                expect(part).to_contain_text('Story in progress')
            more.press('Enter')
            full = page.get_by_role('dialog', name='Merged, all 5')
            if check == 'position':
                part = full.get_by_role('button', name=re.compile('Save a basket.*SHOP'))
                expect(part).to_contain_text('Part 1 of 2')
                expect(part).to_contain_text('Story in progress')
                page.keyboard.press('Escape')
                expect(more).to_be_focused()
            else:
                part = full.get_by_role('button', name=re.compile('Show when it was saved.*SHOP'))
                expect(part).to_contain_text('Part 2 of 3')
                expect(part).to_contain_text('Removed from plan')
    finally:
        browser.close()
"""


def assert_merged_page(url, check):
    shown = subprocess.run(
        [REAL_UV or "uv", "run", "--no-project", "--python", "3.11", "--with", "playwright==1.55.0",
         "python", "-c", BROWSER, url, NOW, check],
        capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert shown.returncode == 0, shown.stdout + shown.stderr


def test_1_both_merged_lists_show_part_position_and_story_status(merged_board):
    assert_merged_page(merged_board, "position")


def test_2_a_removed_merged_part_keeps_its_name_and_position(merged_board):
    assert_merged_page(merged_board, "removed")


def test_3_all_approved_parts_merged_reads_as_merged_while_the_outcome_is_open(merged_board):
    assert_merged_page(merged_board, "finished")
