"""One real queue is shared by `forge next --queue` and the live Now page.

Test-audit:
1. Contract: every approved story part and started fix appears once in the same order, with its
   readiness reason, in the command and board; filters preserve places and the page is keyboard,
   label, contrast, and phone usable. Credible regressions include duplicate published/local rows,
   missing remote-only or cleanup rows, stale checks presented as a test group, and filters that
   renumber the queue.
2. Closest tests are `test_machine_views::test_2_next_and_board_share_the_mod_contract` and
   `test_board_now_screen::test_12_the_first_screen_fits_a_laptop_window_and_keeps_every_item_reachable`.
   New; those tests cover existing mod output and the Stages view, not a shared ordered queue or
   queue controls. The named contract needs one owning end-to-end test through the real command
   and live board.
3. New; closest `tests/test_machine_views.py::test_2_next_and_board_share_the_mod_contract` and
   `tests/test_board_now_screen.py::test_12_the_first_screen_fits_a_laptop_window_and_keeps_every_item_reachable`.
   They do not prove one ordered list from local and published evidence or queue filters.
4. No test-only production seam is needed; the existing GitHub command boundary is the only fake.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from conftest import REAL_UV
from test_board_server import client, live, snapshot

STORY = "FORGE-WORKQUEUE-1"


@pytest.mark.timeout(600)
def test_1_views_share_the_work_queue(client, gh, tmp_path, monkeypatch):
    """The command and live board expose one ordered queue to the person using Forge."""
    client.git("config", "core.hooksPath", (client.path.parent / "no-hooks").as_posix())
    merged_key, merged_branch = "QUEUE-DONE/MERGED", "task/QUEUE-DONE-MERGED"
    merged_title = "Keep merged work until cleanup"
    # The approved plan supplies seven story parts; two started rows are duplicated in GitHub,
    # one exists only on the published branch, and a started fix shares an active legacy train.
    names = {
        "PICK": "Build the first useful part",
        "LOCAL": "Keep the local and published part once",
        "REMOTE": "Show work without a local checkout",
        "HELD": "Wait for the default branch run",
        "ASK": "Show the worker question",
        "STALE": "Wait for current checks",
        "PAUSED": "Leave the paused part in place",
    }
    doc = f"""# One work queue

## What changes for you

See each approved part and started fix once, in order, with its next step.

## Why

The team needs one ordered view of its work.

## Done when

1. The command and board show the same queue.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
""" + "\n".join(
        f"| {part} | {title} | The part is clear | 1 | `queue/{part.lower()}.txt` | `tests/test_work_queue.py` | none | no |"
        for part, title in names.items()
    ) + "\n\nNew moving parts: none\n\n## Risks\n\nRisks: none\n"

    client.write(f"plans/{STORY}.md", doc)
    client.write(f".factory/stories/{STORY}/story.json",
                 json.dumps({"doc": f"plans/{STORY}.md", "title": "One work queue", "status": "approved"}))
    client.write("plans/roadmap.json", json.dumps({"items": [
        {"key": STORY, "title": "One work queue"},
        {"key": "QUEUE-DONE", "title": "Completed story"},
        {"key": "QUEUE-UNAPPROVED", "title": "Planning stays outside"},
        {"key": "QUEUE-LATER", "title": "Held for later stays outside"},
    ]}))
    client.write("plans/QUEUE-DONE.md", _small_plan("Completed story", "MERGED", merged_title))
    client.write("plans/QUEUE-UNAPPROVED.md", _small_plan("Planning stays outside"))
    client.write(".factory/stories/QUEUE-UNAPPROVED/story.json", json.dumps({
        "doc": "plans/QUEUE-UNAPPROVED.md", "title": "Planning stays outside", "status": "planning"}))
    client.write("plans/QUEUE-LATER.md", _small_plan("Held for later stays outside"))
    client.write(".factory/stories/QUEUE-LATER/story.json", json.dumps({
        "doc": "plans/QUEUE-LATER.md", "title": "Held for later stays outside", "status": "approved"}))
    client.git("add", "-A")
    client.git("commit", "-qm", "Add the approved queue plan")
    client.git("push", "-q", "origin", "main")

    # Save-for-later goes through the real command and publishes the held story record.
    held_later = client.forge("story", "drop", "QUEUE-LATER", "--later")
    assert held_later.returncode == 0, held_later.stdout + held_later.stderr

    worktrees: dict[str, Path] = {}

    def branch(branch_name: str, state_path: str, state: dict, *, local: bool = True,
               marker: str | None = None) -> tuple[str, str]:
        folder = client.path.parent / f"queue-{branch_name.replace('/', '-')}-{len(worktrees)}"
        client.git("worktree", "add", "-q", "-b", branch_name, str(folder), "main")
        worktrees[branch_name] = folder
        target = folder / state_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(state), encoding="utf-8")
        label = branch_name.removeprefix("fix/") if branch_name.startswith("fix/") else branch_name.rsplit("-", 1)[-1]
        change = folder / "queue" / f"{label.lower()}.txt"
        change.parent.mkdir(parents=True, exist_ok=True)
        change.write_text(branch_name + "\n", encoding="utf-8")
        client.git("add", "-A", cwd=folder)
        client.git("commit", "-qm", "Save queue work", cwd=folder)
        head = client.git("rev-parse", "HEAD", cwd=folder)
        client.git("push", "-q", "-u", "origin", branch_name, cwd=folder)
        if marker:
            (folder / marker).write_text("keep until cleanup\n", encoding="utf-8")
        if not local:
            client.git("worktree", "remove", "--force", str(folder))
            del worktrees[branch_name]
        return head, str(folder)

    heads: dict[str, str] = {}
    for part, status in (("LOCAL", "waiting for checks"), ("HELD", "ready"),
                         ("ASK", "started"), ("STALE", "waiting for checks")):
        branch_name = f"task/{STORY}-{part}"
        head, _ = branch(branch_name, f".factory/stories/{STORY}/tasks/{part}.json",
                         {"branch": branch_name, "status": status, "round": 1})
        heads[branch_name] = head
    remote_branch = f"task/{STORY}-REMOTE"
    heads[remote_branch], _ = branch(
        remote_branch, f".factory/stories/{STORY}/tasks/REMOTE.json",
        {"branch": remote_branch, "status": "reviewing", "round": 1}, local=False)

    # One started fix has its own published record and active checks with LOCAL.
    fix_branch = "fix/queue-fix"
    heads[fix_branch], _ = branch(fix_branch, ".factory/fixes/queue-fix.json", {
        "kind": "fix", "branch": fix_branch, "title": "Fix the shared queue issue",
        "why": "Fix the shared queue issue", "done_when": "The queue issue is fixed",
        "status": "waiting for checks", "round": 1,
    })
    merged_path = ".factory/stories/QUEUE-DONE/tasks/MERGED.json"
    merged_state = {"branch": merged_branch, "status": "merged", "round": 1}
    merged_head, _ = branch(merged_branch, merged_path, merged_state, marker="keep-until-cleanup.txt")
    client.write(merged_path, json.dumps(merged_state))
    client.write(".factory/stories/QUEUE-DONE/story.json", json.dumps({
        "doc": "plans/QUEUE-DONE.md", "title": "Completed story", "status": "done",
        "finished": "2026-11-27T10:00:00Z"}))
    client.git("add", "-A")
    client.git("commit", "-qm", "Record the completed story")
    client.git("push", "-q", "origin", "main")
    client.write(".git/forge/events.jsonl", json.dumps({
        "id": "queue-question", "item": f"{STORY}/ASK", "event": "worker question",
        "question": "Which option should the worker use?", "at": "2026-12-07T08:00:00Z"}) + "\n")
    client.write(".git/forge/runner.json", json.dumps({"stopped": [f"{STORY}/PAUSED"]}))
    ready = client.path / ".git" / "forge" / "ready" / STORY / "HELD.json"
    ready.parent.mkdir(parents=True, exist_ok=True)
    ready.write_text(json.dumps({"commit": heads[f"task/{STORY}-HELD"], "review": "clean"}), encoding="utf-8")

    # Both active group members and the deliberately stale member use bulk GraphQL check data.
    active_group = "forge-merge-train/aaaaaaaaaaaa"
    group_head = "a" * 40
    check = {"__typename": "CheckRun", "name": "tests", "status": "IN_PROGRESS",
             "conclusion": None, "startedAt": "2026-12-07T08:00:00Z", "completedAt": None}
    good_prs = []
    for branch_name, head in heads.items():
        if branch_name == f"task/{STORY}-HELD":
            continue
        label = "queue-fix" if branch_name == fix_branch else branch_name.rsplit("-", 1)[-1]
        good_prs.append(_open_pr(branch_name, head, title=names.get(label, label)))
    group_pr = _open_pr(active_group, group_head, title=f"Forge merge train: {STORY}/LOCAL, queue-fix (do not merge)", draft=True)
    stale_group = "forge-merge-train/000000000000"
    stale_group_pr = _open_pr(
        stale_group, "c" * 40,
        title=f"Forge merge train: {STORY}/STALE, {STORY}/LOCAL (do not merge)", draft=True)
    all_prs = [*good_prs, stale_group_pr, group_pr]
    # The fix and LOCAL have a running current-head check; STALE has an old commit in the same bulk response.
    graphql = [_graphql_pr(pr, check if pr["headRefName"] in
                           (f"task/{STORY}-LOCAL", "fix/queue-fix", f"task/{STORY}-STALE", active_group)
                           else _passed_check(),
                           commit_oid=("b" * 40 if pr["headRefName"] in
                                       (f"task/{STORY}-STALE", stale_group) else pr["headRefOid"]))
               for pr in all_prs]

    # The already merged item has a current merged pull request and still has an untracked file.
    merged = {"headRefName": merged_branch, "headRefOid": merged_head,
              "state": "MERGED", "title": merged_title, "mergedAt": "2026-11-27T10:00:00Z",
              "number": 81, "body": "", "files": []}
    opened_inventory = [{k: pr[k] for k in ("headRefName", "headRefOid", "body", "url", "isDraft")}
                        for pr in all_prs]
    gh.respond("pr", "list", "--state", "open", stdout=json.dumps(opened_inventory))
    gh.respond("pr", "list", "--state", "merged", stdout=json.dumps([merged]))
    gh.respond("api", "graphql", "-F", "query=@-",
               stdout=json.dumps(_cleanup_response(worktrees, merged, ("story/QUEUE-LATER",))))
    gh.respond("api", "graphql", "-F", "owner={owner}", "-F", "name={repo}",
               stdout=json.dumps({"data": {"repository": {"pullRequests": {"nodes": graphql}}}}))
    gh.respond("pr", "edit", "81", stdout="")

    failure = {"id": 41, "workflow_id": 1, "name": "Forge", "event": "schedule",
               "conclusion": "failure", "run_attempt": 1, "head_branch": "main",
               "path": ".github/workflows/forge.yml", "created_at": "2026-12-07T03:00:00Z",
               "html_url": "https://example.test/run/41"}
    runs = json.dumps({"workflow_runs": [failure]})
    gh.respond("api", "repos/{owner}/{repo}/actions/workflows/forge.yml/runs", stdout=runs)
    gh.respond("api", "repos/{owner}/{repo}/actions/runs", stdout=runs)
    gh.respond("run", "view", "41", "--log-failed", stdout="")
    monkeypatch.setenv("FORGE_NOW", "2026-12-08T09:00:00Z")

    expected = [
        _row(1, f"{STORY}/PICK", names["PICK"], "Story part", "Can start now", "Start building."),
        _row(2, f"{STORY}/LOCAL", names["LOCAL"], "Story part", "Testing together",
             "Wait for the shared checks to finish.", "A"),
        _row(3, f"{STORY}/REMOTE", names["REMOTE"], "Story part", "In review",
             "Act on the review when it finishes."),
        _row(4, f"{STORY}/HELD", names["HELD"], "Story part", "Held",
             "Wait for the full test run to pass on the default branch."),
        _row(5, f"{STORY}/ASK", names["ASK"], "Story part", "Needs you",
             "Answer the worker’s question."),
        _row(6, f"{STORY}/STALE", names["STALE"], "Story part", "Waiting",
             "Wait for the checks to finish."),
        _row(7, f"{STORY}/PAUSED", names["PAUSED"], "Story part", "Held", "You paused this work."),
        _row(8, merged_key, merged_title, "Story part", "Merged",
             "Remove its finished work folder."),
        _row(9, "queue-fix", "Fix the shared queue issue", "Fix", "Testing together",
             "Wait for the shared checks to finish.", "A"),
    ]
    shown = client.forge("next", "--queue")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    assert shown.stdout.splitlines() == _terminal_rows(expected), shown.stdout
    assert "Forge starts the highest item that can start" in shown.stdout

    refused = client.forge("next", "--queue", "--wait")
    assert refused.returncode != 0
    assert "Use --queue on its own. Remove --wait or --offline" in refused.stderr

    machine = client.forge("board", "--json")
    assert machine.returncode == 0, machine.stdout + machine.stderr
    assert json.loads(machine.stdout)["queue"] == expected

    preview = client.forge("next")
    assert preview.returncode == 0, preview.stdout + preview.stderr
    preview_lines = _terminal_rows(expected[:5], count=len(expected))
    for line in preview_lines:
        assert line in preview.stdout.splitlines(), preview.stdout
    assert "forge next --queue shows all 9." in preview.stdout

    with live(client) as url:
        assert snapshot(url)["queue"] == expected
        _look_at_queue(url, expected)

        # The queue leaves even a now-clean merged worktree for the ordinary cleanup path.
        folder = worktrees[merged_branch]
        assert (folder / "keep-until-cleanup.txt").exists()
        (folder / "keep-until-cleanup.txt").unlink()
        retained = client.forge("next", "--queue")
        assert retained.returncode == 0, retained.stdout + retained.stderr
        assert merged_key in retained.stdout

        # Ordinary `forge next` then removes the merged worktree. Both views omit that row.
        ordinary = client.forge("next")
        assert ordinary.returncode == 0, ordinary.stdout + ordinary.stderr
        assert not folder.exists(), ordinary.stdout + ordinary.stderr
        after_queue = client.forge("next", "--queue")
        assert after_queue.returncode == 0, after_queue.stderr
        assert merged_key not in after_queue.stdout
        assert merged_key not in {row["key"] for row in snapshot(url)["queue"]}


def _row(place: int, key: str, title: str, kind: str, state: str, action: str,
         group: str | None = None) -> dict:
    return {"place": place, "key": key, "title": title, "kind": kind,
            "state": state, "action": action, "group": group}


def _terminal_rows(rows: list[dict], *, count: int | None = None) -> list[str]:
    total = count if count is not None else len(rows)
    lines = [f"{total} {'item' if total == 1 else 'items'} · Forge starts the highest item that can start"]
    for row in rows:
        group = f" · Group {row['group']}" if row["group"] else ""
        lines.append(f"{row['place']:>2} {row['title']} [{row['key']}] · {row['state']} · {row['action']}{group}")
    return lines


def _cleanup_response(worktrees: dict[str, Path], merged: dict, extra_branches: tuple[str, ...] = ()) -> dict:
    pages = {}
    for branch in (*worktrees, *extra_branches):
        nodes = [merged] if branch == merged["headRefName"] else []
        pages["head_" + branch.encode("utf-8").hex()] = {
            "nodes": nodes, "pageInfo": {"hasNextPage": False, "endCursor": None}}
    return {"data": {"repository": pages}}


_BROWSER = r"""
import json, sys
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import expect, sync_playwright

url, rows = sys.argv[1], json.loads(sys.argv[2])
with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome', executable_path=__import__('os').environ.get('PLAYWRIGHT_CHROME_EXECUTABLE_PATH'),
                                headless=True, args=['--no-sandbox'])
    try:
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.goto(url)
        expect(page.get_by_role('status')).to_have_text('Live', timeout=60000)
        view = page.get_by_role('group', name='View')
        show = page.get_by_role('group', name='Show')
        expect(view.get_by_role('button', name='Stages')).to_have_attribute('aria-pressed', 'true')
        expect(show.get_by_role('button', name='All')).to_have_attribute('aria-pressed', 'true')

        # Tab from Stages reaches Queue in the next keyboard stop, then Enter changes the view.
        stages = view.get_by_role('button', name='Stages')
        stages.focus()
        page.keyboard.press('Tab')
        expect(view.get_by_role('button', name='Queue')).to_be_focused()
        page.keyboard.press('Enter')
        queue = page.get_by_role('region', name='Queue')
        expect(queue).to_be_visible()
        entries = page.locator('ol.queue-rows > li.queue-row')
        expect(entries).to_have_count(len(rows))
        for index, row in enumerate(rows):
            entry = entries.nth(index)
            for value in (row['title'], row['state'], row['action']):
                expect(entry).to_contain_text(value)
            expect(entry.locator('.queue-place')).to_have_text(str(row['place']))
            if row['group']:
                expect(entry).to_contain_text(f"Test group {row['group']}")

        # Filters hide rows without changing their saved positions.
        show.get_by_role('button', name='Story parts').click()
        parts = [str(row['place']) for row in rows if row['kind'] == 'Story part']
        expect(entries).to_have_count(len(parts))
        assert entries.locator('.queue-place').all_inner_texts() == parts
        show.get_by_role('button', name='Fixes').click()
        expect(entries).to_have_count(1)
        expect(entries.first.locator('.queue-place')).to_have_text(str(rows[-1]['place']))
        show.get_by_role('button', name='All').click()
        expect(entries).to_have_count(len(rows))

        # The existing stages view remains available from the same switch.
        view.get_by_role('button', name='Stages').click()
        expect(page.get_by_role('region', name='Planned')).to_be_visible()
        view.get_by_role('button', name='Queue').click()
        expect(page.get_by_role('region', name='Queue')).to_be_visible()

        violations = Axe().run(page, options={'runOnly': ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']}).response['violations']
        assert not violations, [(v['id'], [n['target'] for n in v['nodes']][:3]) for v in violations]
        page.emulate_media(color_scheme='dark')
        violations = Axe().run(page, options={'runOnly': ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']}).response['violations']
        assert not violations, [(v['id'], [n['target'] for n in v['nodes']][:3]) for v in violations]

        page.set_viewport_size({'width': 390, 'height': 844})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'page scrolls sideways at phone width'
        controls = page.locator('[aria-label="View"] button, [aria-label="Show"] button')
        expect(controls).to_have_count(5)
        assert min(controls.nth(i).bounding_box()['height'] for i in range(5)) >= 40
        expect(page.get_by_role('region', name='Queue')).to_be_visible()
    finally:
        browser.close()
"""


def _look_at_queue(url: str, rows: list[dict]) -> None:
    shown = subprocess.run([REAL_UV or "uv", "run", "--no-project", "--python", "3.11", "--with",
                            "playwright==1.55.0", "--with", "axe-playwright-python==0.1.4", "python", "-c",
                            _BROWSER, url, json.dumps(rows)], capture_output=True, text=True,
                           encoding="utf-8", timeout=300)
    assert shown.returncode == 0, shown.stdout + shown.stderr


def _small_plan(title: str, part: str = "PART", part_title: str = "Do the plan") -> str:
    return f"""# {title}

## What changes for you

The plan stays outside the queue.

## Why

This is not approved work.

## Done when

1. The plan is outside the work queue.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| {part} | {part_title} | The plan works | 1 | none | `tests/test_work_queue.py` | none | no |

New moving parts: none

## Risks

Risks: none
"""


def _open_pr(branch: str, head: str, *, title: str, draft: bool = False) -> dict:
    return {"headRefName": branch, "headRefOid": head, "body": "", "url": f"https://example.test/{branch}",
            "isDraft": draft, "title": title, "number": 99, "state": "OPEN"}


def _passed_check() -> dict:
    return {"__typename": "CheckRun", "name": "tests", "status": "COMPLETED",
            "conclusion": "SUCCESS", "startedAt": "2026-12-07T08:00:00Z",
            "completedAt": "2026-12-07T08:05:00Z"}


def _graphql_pr(pr: dict, check: dict, *, commit_oid: str) -> dict:
    return {**pr, "commits": {"nodes": [{"commit": {
        "oid": commit_oid,
        "statusCheckRollup": {"contexts": {"pageInfo": {"hasNextPage": False}, "nodes": [check]}},
    }}]}}
