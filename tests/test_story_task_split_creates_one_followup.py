"""Splitting a story task at the review round limit creates one FOLLOWUP task row and no follow-up fix."""
STORY = "splitting-a-story-task-at-the-review-rou"

from test_close import GREEN, STORY_DOC, blocked, env, finding  # noqa: F401 -- env is a pytest fixture
from test_hotspot_stop import saved, seed
from test_setup import _fresh_client


def test_1_story_task_split_creates_only_one_followup_task(env, tmp_path):
    client, initialized = _fresh_client(env.repo, env.gh, tmp_path)
    assert initialized.returncode == 0, initialized.stderr
    env.repo.path = client
    env.repo.git("config", "core.hooksPath", (tmp_path / "setup-hooks").as_posix())
    env.checks(GREEN)
    seed(env, "src/a.py")
    item, where = env.start_approved_task(STORY_DOC)
    defect = {
        **finding("P0", "Basket save drops items", "src/a.py"),
        "body": "Gain 5, Work 1, Harm 5\nEvidence for the open defect.",
    }
    for number in (1, 2):
        env.commit(where, "src/a.py", f"pass  # round {number}\n")
        env.reviews(blocked(defect))
        held = env.close(item)
        assert held.returncode == 1, held.stdout + held.stderr
    assert "One more round, split or accept?" in held.stderr

    branches_before = set(env.repo.git("branch", "--format=%(refname:short)").splitlines())
    reason = "Handle basket save edge case in follow-up"
    split = env.close(item, "--resolve", "split", "--reason", reason)
    assert split.returncode == 0, split.stdout + split.stderr

    branches_after = set(env.repo.git("branch", "--format=%(refname:short)").splitlines())
    new_fix_branches = [b for b in (branches_after - branches_before) if b.startswith("fix/")]
    assert new_fix_branches == [], f"unexpected follow-up fix branches: {new_fix_branches}"

    published = env.repo.git("show", "origin/story/SHOP:plans/SHOP.md")
    followup_rows = [line for line in published.splitlines() if line.startswith("| T1-FOLLOWUP")]
    assert len(followup_rows) == 1, published
    assert reason in followup_rows[0]
    assert "Basket save drops items (src/a.py:1)" in followup_rows[0]
    assert "| T1 |" in followup_rows[0]

    state = saved(where, item)
    assert not state["stop"].get("fixes"), state["stop"]
    assert state["stop"].get("follow_up_task") == "SHOP/T1-FOLLOWUP"
    assert "Follow-up task: SHOP/T1-FOLLOWUP owns the split findings." in split.stdout
    assert "Follow-up fix:" not in split.stdout

    # The original task resumes cleanly without a new review or the split finding.
    before = len(env.review_calls())
    resumed = env.close(item)
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert "Ready:" in resumed.stdout
    assert len(env.review_calls()) == before

    # A later stop with new findings reusing the same reason must create its own follow-up task
    # rather than silently matching the earlier split row and dropping the new findings.
    later_defect = {
        **finding("P0", "Cart total overflows", "src/a.py"),
        "body": "Gain 5, Work 1, Harm 5\nEvidence for the later defect.",
    }
    env.commit(where, "src/a.py", "pass  # later work\n")
    env.reviews(blocked(later_defect))
    held_again = env.close(item)
    assert held_again.returncode == 1, held_again.stdout + held_again.stderr
    assert "One more round, split or accept?" in held_again.stderr

    split_again = env.close(item, "--resolve", "split", "--reason", reason)
    assert split_again.returncode == 0, split_again.stdout + split_again.stderr

    branches_final = set(env.repo.git("branch", "--format=%(refname:short)").splitlines())
    new_fix_branches = [b for b in (branches_final - branches_before) if b.startswith("fix/")]
    assert new_fix_branches == [], f"unexpected follow-up fix branches: {new_fix_branches}"

    published_again = env.repo.git("show", "origin/story/SHOP:plans/SHOP.md")
    first_rows = [line for line in published_again.splitlines() if line.startswith("| T1-FOLLOWUP |")]
    second_rows = [line for line in published_again.splitlines() if line.startswith("| T1-FOLLOWUP-2 |")]
    assert len(first_rows) == 1 and "Basket save drops items (src/a.py:1)" in first_rows[0]
    assert len(second_rows) == 1, published_again
    assert reason in second_rows[0]
    assert "Cart total overflows (src/a.py:1)" in second_rows[0]
    assert "| T1 |" in second_rows[0]

    state_again = saved(where, item)
    assert not state_again["stop"].get("fixes"), state_again["stop"]
    assert state_again["stop"].get("follow_up_task") == "SHOP/T1-FOLLOWUP-2"
    assert "Follow-up task: SHOP/T1-FOLLOWUP-2 owns the split findings." in split_again.stdout
    assert "Follow-up fix:" not in split_again.stdout

    before_again = len(env.review_calls())
    resumed_again = env.close(item)
    assert resumed_again.returncode == 0, resumed_again.stdout + resumed_again.stderr
    assert "Ready:" in resumed_again.stdout
    assert len(env.review_calls()) == before_again
