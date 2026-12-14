"""forge-pr-check keeps a clean review valid when a non-blocking finding cites a .factory state file."""
from __future__ import annotations

import json

from test_close import env, finding, report  # noqa: F401 -- env is the shared fixture

STORY = "FIX-REVIEW-FINGERPRINT-SELF-INVALIDATION"


def test_1_fix_clean_review_citing_state_file_stays_valid_until_contract_or_cited_file_changes(env):
    env.commit(env.repo.path, "other.py", "value = 1\n", "Add unrelated file")
    env.repo.git("push", "-q", "origin", "main")
    base = env.repo.git("rev-parse", "HEAD")
    item, where = env.start_fix()
    env.reviews({"exit": 0, "report": report(
        finding("P2", "Minor note on fix state", ".factory/fixes/tidy-readme.json"),
        finding("P2", "Minor note on sibling file", "other.py"),
    )})

    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    reviewed_head = env.repo.git("rev-parse", "HEAD", cwd=where)

    checked = env.repo.forge("hook", "pr-check", "--base", base,
                             "--branch", "fix/tidy-readme", "--head", reviewed_head)
    assert checked.returncode == 0, checked.stdout + checked.stderr

    # Changing the fix contract (done_when) must still invalidate the clean review.
    state_file = where / ".factory/fixes/tidy-readme.json"
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    saved["done_when"] = "The readme opens with a different greeting"
    env.commit(where, ".factory/fixes/tidy-readme.json",
               json.dumps(saved, indent=2, sort_keys=True) + "\n", "Change fix done_when")
    stale_contract = env.repo.forge("hook", "pr-check", "--base", base,
                                    "--branch", "fix/tidy-readme",
                                    "--head", env.repo.git("rev-parse", "HEAD", cwd=where))
    assert stale_contract.returncode == 1 and "out of date" in stale_contract.stderr, (
        stale_contract.stdout + stale_contract.stderr)

    # Reset to the reviewed head and change the non-bookkeeping file cited by the finding.
    env.repo.git("reset", "--hard", reviewed_head, cwd=where)
    env.commit(where, "other.py", "value = 2\n", "Change cited non-bookkeeping file")
    stale_cited = env.repo.forge("hook", "pr-check", "--base", base,
                                 "--branch", "fix/tidy-readme",
                                 "--head", env.repo.git("rev-parse", "HEAD", cwd=where))
    assert stale_cited.returncode == 1 and "out of date" in stale_cited.stderr, (
        stale_cited.stdout + stale_cited.stderr)


def test_2_task_clean_review_citing_task_state_file_passes_pr_check(env):
    item, where = env.start_task()
    base = env.repo.git("rev-parse", "HEAD")
    env.reviews({"exit": 0, "report": report(
        finding("P2", "Minor note on task state", ".factory/stories/SHOP/tasks/T1.json"),
    )})

    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    head = env.repo.git("rev-parse", "HEAD", cwd=where)

    checked = env.repo.forge("hook", "pr-check", "--base", base,
                             "--branch", "task/SHOP-T1", "--head", head)
    assert checked.returncode == 0, checked.stdout + checked.stderr
