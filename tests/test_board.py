"""The plain-English board and the three success numbers (spec criterion 26)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from test_story import DESIGN_TREE, claude_plan, hook, ready, setup, worktree

DOC = """# Shoppers can save a basket

## What changes for you

Shoppers can save a basket and come back to it later.

Design: docs/design/baskets/ (<design tree>)

## Why

People lose their basket when they leave.

## Done when

1. A saved basket is still there after signing out and back in.
2. The basket page says when it was saved.
3. A shopper can send a saved basket to a friend.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| SAVE | Save a basket | Baskets are stored | 1 | `src/basket.py` | `tests/test_basket.py` | none | no |
| SHOW | Show when it was saved | The page shows the time | 2 | `src/page.py` | `tests/test_page.py` | SAVE | yes |
| SHARE | Share a basket | A basket can be sent | 3 | `src/share.py` | `tests/test_share.py` | SAVE | yes |

New moving parts: none

## Risks

Risks: none

## Notes
"""
DOC = DOC.replace("<design tree>", DESIGN_TREE)


def facts(path) -> dict:
    """Every item and part in the board's facts that `forge board --out` writes, by its key."""
    items = json.loads(path.read_text("utf-8"))["items"]
    return {row["id"]: row for item in items for row in (item, *item["children"])}


def pr(branch, title, summary, merged, checks, files):
    """A pull request as `gh pr list --json` gives it, with Forge's review block under the summary."""
    return {"headRefName": branch, "state": "MERGED", "title": title, "mergedAt": merged,
            "body": f"{summary}\n\n<!-- forge:begin -->\nForge review of 0123456789ab: clean.\n"
                    "<!-- forge:end -->\n",
            "files": [{"path": path, "additions": 1, "deletions": 0} for path in files],
            "statusCheckRollup": [{"__typename": "CheckRun", "name": name, "status": "COMPLETED",
                                   "conclusion": "SUCCESS", "completedAt": at, "extra": 1}
                                  for name, at in checks]}


def test_26_board(repo, gh, claude_payload, monkeypatch):
    setup(repo, keys=("SHOP", "WISH"))
    repo.write("forge.toml", (repo.path / "forge.toml").read_text("utf-8")
               + 'checks = ["tests", "forge-pr-check"]\n')
    repo.write("plans/roadmap.json", json.dumps({"items": [
        {"key": "SHOP", "title": "Shoppers can save a basket"},
        {"key": "WISH", "title": "Shoppers can keep a wish list"}]}))
    repo.git("commit", "-q", "-am", "Name the roadmap")
    repo.git("push", "-q", "origin", "main")

    # Planned, read and approved with the real commands on Monday 14 September.
    monkeypatch.setenv("FORGE_NOW", "2026-09-14T09:00:00+00:00")
    shop = ready(repo, "SHOP", DOC)
    monkeypatch.setenv("FORGE_NOW", "2026-09-14T10:00:00+00:00")
    assert hook(repo, claude_plan(claude_payload, DOC, cwd=shop)).returncode == 0

    # ponytail: stand-ins for `forge task start` and `forge close` (their own tests cover them): a
    # branch in its own worktree with the dated state those commands write, then a squash merge.
    def work(branch, rel, base, steps, **state):
        where = repo.path.parent / f"repo-{branch.replace('/', '-')}"
        repo.git("worktree", "add", "-q", "-b", branch, str(where), base)
        (where / rel).parent.mkdir(parents=True, exist_ok=True)
        (where / rel).write_text(json.dumps({
            "branch": branch, "touches": 0, **state,
            "steps": [{"step": step, "at": f"2026-09-{at}:00+00:00"} for step, at in steps]}), "utf-8")
        return where

    def merge(branch, at):
        repo.git("add", "-A", cwd=worktree(repo, branch))
        repo.git("commit", "-q", "-m", "Work", cwd=worktree(repo, branch))
        monkeypatch.setenv("GIT_COMMITTER_DATE", f"2026-09-{at}:00+00:00")
        repo.git("merge", "-q", "--squash", branch)
        repo.git("commit", "-q", "-m", f"Merge {branch}")
        repo.git("push", "-q", "origin", "main")
        monkeypatch.delenv("GIT_COMMITTER_DATE")

    tasks = ".factory/stories/SHOP/tasks"
    work("task/SHOP-SAVE", f"{tasks}/SAVE.json", "story/SHOP", [("start", "14T11:00"), ("review", "14T12:10")],
         status="waiting for checks")
    merge("task/SHOP-SAVE", "14T13:00")
    work("task/SHOP-SHOW", f"{tasks}/SHOW.json", "main", [("start", "15T09:00"), ("review", "15T10:00")],
         status="waiting for checks", touches=2)
    work("task/SHOP-SHARE", f"{tasks}/SHARE.json", "main", [("start", "15T09:30"), ("review", "18T10:00")],
         status="waiting for checks")
    merge("task/SHOP-SHOW", "15T11:00")
    work("fix/upgrade-forge", ".factory/fixes/upgrade-forge.json", "main",
         [("start", "16T14:00"), ("review", "16T14:20")], kind="fix",
         why="Upgrade Forge to the newest version", done_when="Forge runs its newest version")
    merge("fix/upgrade-forge", "16T15:00")
    merge("task/SHOP-SHARE", "18T11:00")

    # An existing legacy outcome branch remains readable after its worktree is removed.
    # story done now corrects the outcome in this branch rather than creating another one.
    work("fix/shop-done", ".factory/fixes/shop-done.json", "main", [("start", "18T11:30")],
         kind="story-done", why="Correct the outcome", done_when="The board describes baskets")
    monkeypatch.setenv("FORGE_NOW", "2026-09-18T12:00:00+00:00")
    done = repo.forge("story", "done", "SHOP", "Shoppers keep their basket between visits.",
                      cwd=worktree(repo, "fix/shop-done"))
    assert done.returncode == 0, done.stderr
    repo.git("push", "-q", "origin", "fix/shop-done")
    repo.git("worktree", "remove", "--force", str(worktree(repo, "fix/shop-done")))
    repo.git("branch", "-q", "-D", "fix/shop-done")
    # A fix still being built, whose state is only in its worktree.
    work("fix/readme-greets", ".factory/fixes/readme-greets.json", "main", [("start", "17T09:00")],
         kind="fix", why="Readme greets new readers", done_when="The readme opens with a greeting",
         status="working")

    listing = json.dumps([
        pr("task/SHOP-SHARE", "Share a basket", "Shoppers can send a saved basket to a friend.",
           "2026-09-18T11:00:00Z", [("tests (ubuntu-latest)", "2026-09-18T10:20:00Z"),
                                    ("tests (macos-latest)", "2026-09-18T10:15:00Z"),
                                    ("forge-pr-check", "2026-09-18T10:05:00Z")], ["src/share.py"]),
        pr("dependabot/pip/requests", "chore(deps): bump requests", "Bumps requests.",
           "2026-09-17T08:00:00Z", [], ["requirements.txt"]),
        pr("fix/upgrade-forge", "Upgrade Forge to the newest version",
           "Forge now runs its newest version here.", "2026-09-16T15:00:00Z",
           [("tests", "2026-09-16T14:40:00Z"), ("forge-pr-check", "2026-09-16T14:30:00Z")], ["forge.toml"]),
        pr("task/SHOP-SAVE", "Save a basket", "Shoppers can save their basket with one click.",
           "2026-09-14T13:00:00Z", [("tests", "2026-09-14T12:30:00Z"),
                                    ("forge-pr-check", "2026-09-14T12:25:00Z")], ["src/basket.py"]),
        pr("task/SHOP-SHOW", "Show when it was saved", "The basket page now says when it was saved.",
           "2026-09-15T11:00:00Z", [("tests", "2026-09-15T10:50:00Z"),
                                    ("forge-pr-check", "2026-09-15T10:40:00Z")], ["src/page.py"]),
    ])
    gh.respond("pr", "list", stdout=listing)

    # The board's facts, a week later: every story, fix and part with its state and its people.
    page = repo.path / ".git" / "forge" / "board.json"
    made = repo.forge("board", "--out", str(page))
    assert made.returncode == 0, made.stderr
    assert made.stdout == f"Wrote the board to {page}\n"
    expected = {
        "SHOP": ("Shoppers can save a basket", "Finished on 18 September 2026"),
        "SHOP/SAVE": ("Save a basket", "Finished on 14 September 2026"),
        "SHOP/SHOW": ("Show when it was saved", "Finished on 15 September 2026"),
        "SHOP/SHARE": ("Share a basket", "Finished on 18 September 2026"),
        "WISH": ("Shoppers can keep a wish list", "Not started yet"),
        "readme-greets": ("Readme greets new readers", "In progress"),
        "upgrade-forge": ("Upgrade Forge to the newest version", "Finished on 16 September 2026")}
    rows = facts(page)
    # Only Forge's own work is on the board: the other pull request is no item.
    assert {key: (row["title"], row["status"]) for key, row in rows.items()} == expected
    assert (rows["SHOP"]["started_by"], rows["SHOP"]["approved_by"]) == ("Forge Test", "Forge Test")

    # Without gh: the state and its dates are still there.
    gh.respond("pr", "list", exit=1)
    (repo.path / ".git/forge/prs-cache.json").unlink()  # the last minute's lists have expired
    out = repo.path.parent / "board-offline.json"
    assert repo.forge("board", "--out", str(out)).returncode == 0
    offline = facts(out)
    for key in ("SHOP", "SHOP/SHARE"):
        assert offline[key]["status"] == "Finished on 18 September 2026", offline[key]

    # forge next shows the three numbers in one line, only from the check date on.
    assert "How the factory is doing" not in repo.forge("next").stdout
    monkeypatch.setenv("FORGE_NOW", "2026-11-16T09:00:00+00:00")
    gh.respond("pr", "list", stdout=listing)
    shown = repo.forge("next")
    assert shown.returncode == 0, shown.stderr
    numbers = ("How the factory is doing: a part usually takes 1 hour 50 minutes from its start to ready "
               "(target: under 2 hours); a story usually needs a person 3 times (target: 3 times or fewer); "
               "1 of the last 5 finished changes fixed Forge itself (target: under 10%).")
    assert numbers in shown.stdout.splitlines()

    # A successful board export keeps the measurements available during a brief GitHub search failure.
    assert repo.forge("board", "--out", str(page)).returncode == 0
    current_week = gh.calls("pr", "list", "--state", "merged", query="merged:2026-11-16..2026-11-22")
    for request in current_week:
        gh.respond(*request, exit=1)
    monkeypatch.setenv("FORGE_NOW", "2026-11-16T09:00:30+00:00")
    during = repo.forge("next")
    assert during.returncode == 0, during.stderr
    assert numbers in during.stdout.splitlines()

    monkeypatch.setenv("FORGE_NOW", "2026-11-16T09:01:01+00:00")
    expired = repo.forge("next")
    assert expired.returncode == 0, expired.stderr
    assert ("How the factory is doing: the usual time from a part's start to ready isn't measured yet "
            "(target: under 2 hours); a story usually needs a person 3 times (target: 3 times or fewer); "
            "the share of finished changes that fixed Forge itself isn't measured yet "
            "(target: under 10%).") in expired.stdout.splitlines()

    # Thin re-exports keep original import paths, snapshot caching, and default callback behavior intact.
    src = str(Path(__file__).resolve().parents[1] / "src")
    script = "\n".join([
        "from pathlib import Path",
        "from forge.workflows import board_item_time, board_reads, board_server, recovery",
        "from forge.workflows.board import COMMANDS, board, machine_board",
        f"top = Path({json.dumps(repo.path.as_posix())})",
        'assert COMMANDS[0]["words"] == "board" and COMMANDS[0]["run"] == "board"',
        "assert board is board_server.board",
        "assert machine_board is board_item_time.machine_board",
        'assert hasattr(machine_board, "__wrapped__")',
        'assert not hasattr(board_reads.numbers_line, "__wrapped__")',
        'report = board_item_time.report(top, {"preset": ["last-7-days"]})',
        'assert "items" in report and "error" not in report, report',
        'entry = recovery.Entry(item="fix-check", branch="fix/fix-check", head="0" * 40, '
        'state={"status": "started", "branch": "fix/fix-check", "kind": "fix"}, path=top, action="local")',
        "lines = recovery.lines(top, entry, {}, {})",
        'assert any(line.startswith("Next: ") for line in lines), lines',
    ])
    env = {**os.environ, "PYTHONPATH": src}
    checked = subprocess.run([sys.executable, "-c", script], cwd=repo.path, env=env, capture_output=True, text=True)
    assert checked.returncode == 0, checked.stdout + checked.stderr

