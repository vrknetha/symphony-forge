"""Forge next gives conflict recovery when a previous close still looks ready."""
from test_board_needs_you import share
from test_close import CLEAN, env  # noqa: F401
from test_machine_views import view

STORY = "FIX-FORGE-CAN-SAY-AN-ITEM-IS-READY-DESPITE-A"


def test_1_next_reports_conflict_after_a_ready_close(env):
    item, where = env.start_fix({"README.md": "# Work branch\n"})
    env.reviews(CLEAN)
    ready = env.close(item)
    assert ready.returncode == 0 and "Ready:" in ready.stdout, ready.stdout + ready.stderr
    prs = {}
    share(env, prs, item, 1)

    env.commit(env.repo.path, "README.md", "# Default branch\n")
    env.repo.git("push", "-q", "origin", "main")
    conflict = env.close(item)
    assert conflict.returncode == 1 and "conflicts in README.md" in conflict.stderr
    share(env, prs, item, 1)

    shown = env.repo.forge("next")
    assert shown.returncode == 0, shown.stderr
    assert f"The fix {item} has a merge conflict." in shown.stdout
    assert f"Next: forge work {item}" in shown.stdout
    assert f"The fix {item} is ready to merge" not in shown.stdout
    row = next(row for row in view(env.repo, "board")["items"] if row["id"] == item)
    assert row["status"] == "Merge conflict"

    env.repo.git("merge", "--no-edit", "-X", "ours", "origin/main", cwd=where)
    resolved = env.close(item)
    assert resolved.returncode == 0, resolved.stdout + resolved.stderr
    share(env, prs, item, 1)
    shown = env.repo.forge("next")
    assert shown.returncode == 0, shown.stderr
    assert f"The fix {item} is ready to merge" in shown.stdout
