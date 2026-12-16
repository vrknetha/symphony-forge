"""Next groups merge-ready work into the existing named land command.

Test audit: the command must combine ready tasks and fixes, leave one ready
item unchanged, and exclude unfinished work under either merge policy. The
checkout pin must support the suggested command, and a stacked child's advice
must not repeat a batch member's merge command. The original case covered only
agent merges without a child or old pin. Real close produces readiness; only
external services use stubs. No production seam is needed.
"""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest

from test_close import STORY_DOC, env  # noqa: F401
from test_machine_views import github, pull
from test_story import worktree

STORY = "suggest-named-land"


def ready_pull(number, branch, head):
    pr = pull(number, branch)
    pr["headRefOid"] = head
    checks = pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
    # Both configured checks passed on the same commit that close approved.
    checks.append({**checks[0], "name": "tests"})
    return pr


def open_pulls(gh, *prs):
    gh.respond("pr", "list", "--state", "open", stdout=json.dumps([
        {field: value for field, value in pr.items() if field != "commits"} for pr in prs
    ]))


@pytest.mark.parametrize("merge", ["human", "agent"])
@pytest.mark.parametrize("pin", ["v1.2.42", "v1.2.43"])
def test_1_next_suggests_one_land_command_for_ready_tasks_and_fixes(env, merge, pin, monkeypatch):
    repo = env.repo
    config = repo.path / "forge.toml"
    env.commit(repo.path, "forge.toml", config.read_text("utf-8") + f'merge = "{merge}"\n')
    repo.git("push", "-q", "origin", "main")
    item, folder = env.start_approved_task(STORY_DOC)
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    task_pr = ready_pull(7, "task/SHOP-T1", repo.git("rev-parse", "HEAD", cwd=folder))
    github(env.gh, [task_pr])
    child = repo.forge("task", "start", "SHOP/T2")
    assert child.returncode == 0, child.stdout + child.stderr
    env.commit(worktree(repo, "task/SHOP-T2"), "show.py", "print('saved basket')\n")
    closed = env.close("SHOP/T2")
    assert closed.returncode == 0, closed.stdout + closed.stderr
    open_pulls(env.gh, task_pr)
    now = datetime.now(timezone.utc)
    monkeypatch.setenv("FORGE_NOW", now.isoformat())
    single = repo.forge("next")
    assert single.returncode == 0, single.stderr
    merge_step = (f"Next: forge merge {item}" if merge == "agent" else
                  f"Next: merge {task_pr['url']}, then forge next")
    assert merge_step in single.stdout.splitlines(), single.stdout
    assert "SHOP/T2 is built and waits for SHOP/T1 to merge." in single.stdout
    assert "Next: forge land " not in single.stdout

    fix, fix_folder = env.start_fix(changes={"greeting.py": "print('hello')\n"})
    closed = env.close(fix)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    fix_pr = ready_pull(8, f"fix/{fix}", repo.git("rev-parse", "HEAD", cwd=fix_folder))
    github(env.gh, [task_pr, fix_pr])
    open_pulls(env.gh, task_pr, fix_pr)
    started = repo.forge("fix", "start", "Repair the footer", "--done", "The footer works",
                         "--slug", "footer")
    assert started.returncode == 0, started.stderr
    # Next runs the installed release, but an action runs this checkout's pin.
    config.write_text(re.sub(r'(?m)^version = .*$', f'version = "{pin}"',
                             config.read_text("utf-8")), encoding="utf-8")
    # Show what Next reports once the new pull request is in its check snapshot.
    monkeypatch.setenv("FORGE_NOW", (now + timedelta(minutes=2)).isoformat())
    batch = repo.forge("next")
    assert batch.returncode == 0, batch.stderr
    lines = batch.stdout.splitlines()
    if pin == "v1.2.42":
        assert [line for line in lines if line.startswith("Next: forge land ")] == [
            "Next: forge land footer"], batch.stdout
        assert merge_step in lines, batch.stdout
        fix_step = (f"Next: forge merge {fix}" if merge == "agent" else
                    f"Next: merge {fix_pr['url']}, then forge next")
        assert fix_step in lines, batch.stdout
    else:
        assert lines.count(f"Next: forge land {item} {fix}") == 1, batch.stdout
        assert f"Runner's next action: check and merge {item}, {fix}." in lines, batch.stdout
        assert not any(line.startswith(("Next: forge merge ", "Next: merge "))
                       for line in lines), batch.stdout
    assert "Next: forge land footer" in lines, batch.stdout
    assert "SHOP/T2 is built and waits for SHOP/T1 to merge." in lines, batch.stdout
    assert sum("is ready to merge" in line for line in lines) == 2, batch.stdout
    assert not env.gh_calls("pr", "merge"), "Advice must not merge a pull request"
