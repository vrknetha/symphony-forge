"""Read commands apply the bar of the round that produced each note."""

import pytest

from test_fix_plan_reads_capped import _client
from test_readloop_gates import approve, dispose_all, pr_check, say
from test_story import DOC, claude_plan, hook, new_story, setup, worktree

STORY = "FORGE-THINREVIEW-1"


@pytest.mark.parametrize("first, second, outcome", [
    ("Advisory: Shorter heading.\n   Gain 5, Work 1, Harm 5", "", "pass"),
    ("Blocking: Clarify recovery.\n   Gain 3, Work 1, Harm 3", "", "pass"),
    ("Blocking: Recover old baskets.\n   Adds work: F 1 x H 2\n   Gain 5, Work 1, Harm 2", "", "pass"),
    pytest.param("Blocking: Recover old baskets.\n"
                 "   Adds work: Add a recovery check; F 1 x H 2 = 2; 2 x C = 2\n"
                 "   Gain 5, Work 1, Harm 2", "", "pass", id="rare-added-work-with-description"),
    ("Blocking: Recover old baskets.\n   Case: rare\n   Gain 5, Work 1, Harm 2", "", "pass"),
    ("Clarify the save format.\n   Gain 4, Work 1, Harm 3",
     "Clarify recovery.\n   Gain 4, Work 1, Harm 3", "gates"),
    ("Define the save format.", "Not fixed 1: Format is missing.\n   Gain 3, Work 1, Harm 3", "assign"),
    pytest.param("Define the save format.", "Blocking: Not fixed 1: Format is missing.\n"
                 "   Gain 3, Work 1, Harm 3", "assign", id="blocking-not-fixed"),
    pytest.param("Define the save format.", "Blocking: Disputed keep 1: Restoring a basket still fails.\n"
                 "   Gain 4, Work 3, Harm 3", "assign", id="blocking-disputed-keep"),
    ("Define the save format.", "A shopper loses a basket.\n   Gain 4, Work 1, Harm 4", "reread"),
])
def test_4_cold_read_uses_the_round_bar_and_passes_checks_to_builders(
        repo, gh, tmp_path, claude_payload, first, second, outcome):
    if outcome == "gates":
        setup(repo)
    else:
        _client(repo, gh, tmp_path, False)
    where = new_story(repo, "SHOP")
    (where / "plans/SHOP.md").write_text(DOC, encoding="utf-8")
    notes = where / "plans/SHOP.read.md"
    say(repo, f"1. {first}\n")
    result = repo.forge("read", "SHOP", cwd=where)
    assert result.returncode == 0, result.stdout + result.stderr
    if second:
        assert "passed: no" in notes.read_text("utf-8")
        if outcome == "gates":
            refused = hook(repo, claude_plan(claude_payload, DOC))
            assert refused.returncode == 1 and "Finding 1" in refused.stderr
        dispose_all(notes, "keep - format already defined" if "Disputed keep" in second else "cut")
        separator = "\t" if outcome == "assign" else " "
        say(repo, f"1.{separator}{second}\n")
        result = repo.forge("read", "SHOP", cwd=where)
        assert result.returncode == 0, result.stdout + result.stderr
    assert "asks the owner" not in result.stdout + result.stderr
    saved = notes.read_text("utf-8")
    if outcome == "reread":
        assert "Wrote round 2" in result.stdout and "passed: no" in saved
    else:
        assert "Next: forge next" in result.stdout and "passed: yes" in saved
        if outcome == "assign":
            assert "Disposition: keep - must prove all: add a test that proves it" in saved
            assert "Recorded the approval" in approve(repo, claude_payload, DOC)
        if outcome == "gates":
            assert "Disposition:" not in saved.split("## Round 2", 1)[1]
            approve(repo, claude_payload, DOC)
            started = repo.forge("task", "start", "SHOP/SAVE")
            assert started.returncode == 0, started.stderr
            checked = pr_check(repo, "task/SHOP-SAVE")
            assert "The committed review at the head of task/SHOP-SAVE is missing." in checked.stderr
            task = worktree(repo, "task/SHOP-SAVE")
            task_notes = task / "plans/SHOP.read.md"
            task_notes.write_text(saved.replace("   Disposition: cut\n", "", 1), encoding="utf-8")
            repo.git("commit", "-q", "-am", "Leave the first note open", cwd=task)
            checked = pr_check(repo, "task/SHOP-SAVE")
            assert "Finding 1" in checked.stderr and "disposition" in checked.stderr
