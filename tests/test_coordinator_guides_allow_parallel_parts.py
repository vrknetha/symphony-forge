"""Shared coordinator guides and the command reference allow independent parts.

The closest start test shares a test folder and never reaches the guide rule.
The plan read and task start use the real commands with no production test seam.
"""
import pytest

from test_plan_read_names_shared_files import plan
from test_story import claude_plan, hook, new_story, setup

STORY = "FIX-FORGE-TREATS-THE-FOUR-COORDINATOR-GUIDE"
pytestmark = pytest.mark.platform


def test_1_parts_can_share_coordinator_guides(repo, claude_payload):
    setup(repo)
    path = new_story(repo, "SHOP")
    guides = ("`src/forge/templates/skill.md`, `docs/commands.md`, "
              "`.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`")
    text = plan(("A", 1, f"`src/a.py`, {guides}", "none"),
                ("B", 1, f"`src/b.py`, {guides}", "none"),
                ("C", 1, f"`src/c.py`, {guides}", "B"))
    (path / "plans/SHOP.md").write_text(text, encoding="utf-8")
    read = repo.forge("read", "SHOP")
    assert read.returncode == 0 and "Shared file:" not in read.stdout, read.stdout + read.stderr
    approved = hook(repo, claude_plan(claude_payload, text, cwd=path))
    assert approved.returncode == 0, approved.stdout + approved.stderr

    for part in ("A", "B"):
        started = repo.forge("task", "start", f"SHOP/{part}")
        assert started.returncode == 0, started.stdout + started.stderr
    blocked = repo.forge("task", "start", "SHOP/C")
    assert blocked.returncode == 1 and "SHOP/B" in blocked.stderr, blocked.stdout + blocked.stderr
