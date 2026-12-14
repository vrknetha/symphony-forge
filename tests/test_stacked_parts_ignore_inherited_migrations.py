"""Stacked story parts compare migrations against their parent task branch.

Command-boundary regression coverage for src/forge/migration_warnings.py.
"""
import json

from test_close import env  # noqa: F401 -- pytest fixture import
from test_close_keeps_reviews_for_unchanged_branch_diffs import client

STORY = "migration-number-warning-counts-a-stacke"


def test_1_stacked_parts_compare_migrations_against_parent_branch(env):
    # Audit: real git branches, worktrees and forge next own stacked migration detection.
    # Existing migration warning tests only compare independent branches against main.
    client(env, False)
    repo = env.repo
    env.commit(repo.path, "db/migrations/0001_initial.sql", "select 1;\n")
    repo.git("push", "-q", "origin", "main")

    parent = env.tmp / "parent-worktree"
    repo.git("worktree", "add", "-q", "-b", "task/STACK-A", str(parent), "origin/main")
    env.commit(parent, ".factory/stories/STACK/tasks/A.json",
               json.dumps({"branch": "task/STACK-A", "status": "working"}))
    env.commit(parent, "db/migrations/0002_accounts.sql", "select 2;\n")
    repo.git("push", "-q", "origin", "task/STACK-A", cwd=parent)
    parent_tip = repo.git("rev-parse", "HEAD", cwd=parent)

    stacked = env.tmp / "stacked-worktree"
    repo.git("worktree", "add", "-q", "-b", "task/STACK-B", str(stacked), parent_tip)
    env.commit(stacked, ".factory/stories/STACK/tasks/B.json",
               json.dumps({"branch": "task/STACK-B", "stacked_on": "STACK/A",
                           "base": parent_tip, "status": "working"}))
    env.commit(stacked, "db/migrations/0003_profiles.sql", "select 3;\n")
    repo.git("push", "-q", "origin", "task/STACK-B", cwd=stacked)

    # Inherited migration 0002 from STACK/A does not warn from main or from STACK/B's worktree.
    coordinator = repo.forge("next")
    assert coordinator.returncode == 0, coordinator.stdout + coordinator.stderr
    assert "add migration number" not in coordinator.stdout, coordinator.stdout

    in_stacked = repo.forge("next", cwd=stacked)
    assert in_stacked.returncode == 0, in_stacked.stdout + in_stacked.stderr
    assert "add migration number" not in in_stacked.stdout, in_stacked.stdout

    # An independent branch adding 0003 still collides with STACK/B's own migration 0003.
    other = env.tmp / "other-worktree"
    repo.git("worktree", "add", "-q", "-b", "task/OTHER-T1", str(other), "origin/main")
    env.commit(other, ".factory/stories/OTHER/tasks/T1.json",
               json.dumps({"branch": "task/OTHER-T1", "status": "working"}))
    env.commit(other, "db/migrations/0003_orders.sql", "select 30;\n")
    repo.git("push", "-q", "origin", "task/OTHER-T1", cwd=other)

    coordinator_clash = repo.forge("next")
    assert coordinator_clash.returncode == 0, coordinator_clash.stdout + coordinator_clash.stderr
    warnings = [line for line in coordinator_clash.stdout.splitlines() if "add migration number" in line]
    assert warnings == [
        "Warning: OTHER/T1 and STACK/B add migration number 0003. Change one number before merge."
    ], coordinator_clash.stdout

    stacked_clash = repo.forge("next", cwd=stacked)
    assert stacked_clash.returncode == 0, stacked_clash.stdout + stacked_clash.stderr
    stacked_warnings = [line for line in stacked_clash.stdout.splitlines() if "add migration number" in line]
    assert stacked_warnings == [
        "Warning: STACK/B and OTHER/T1 add migration number 0003. Change one number before merge."
    ], stacked_clash.stdout

    # Independently adding another 0002 file in STACK/B still warns against STACK/A.
    env.commit(stacked, "db/migrations/0002_extra.sql", "select 20;\n")
    repo.git("push", "-q", "origin", "task/STACK-B", cwd=stacked)
    parent_clash = repo.forge("next")
    assert parent_clash.returncode == 0, parent_clash.stdout + parent_clash.stderr
    parent_warnings = [line for line in parent_clash.stdout.splitlines() if "add migration number" in line]
    assert "Warning: STACK/A and STACK/B add migration number 0002. Change one number before merge." in parent_warnings
