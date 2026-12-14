"""A bare external story key waits for all the parts in that story."""

from test_after_another_story_task import _plans
from test_story import DOC, new_story, worktree

STORY = "forge-treats-a-bare-story-key-in-after-a"


def test_1_a_bare_story_key_waits_for_every_part_to_merge(repo, claude_payload):
    _plans(repo, claude_payload, "TURN-1", stack="off")

    cart = new_story(repo, "CART-1", "Shoppers can return to their cart")
    (cart / "plans/CART-1.md").write_text(
        DOC.replace("| none | no |", "| SHOP/SAVE | no |"), encoding="utf-8")
    read = repo.forge("read", "CART-1")
    assert read.returncode == 0 and "could not read After dependency" not in read.stderr, read.stderr

    for part in ("T4", "SHOW"):
        shown = repo.forge("next")
        assert shown.returncode == 0, shown.stderr
        assert any(line.startswith("SHOP/SAVE ") and "merge first." in line and f"TURN-1/{part}" in line
                   for line in shown.stdout.splitlines()), shown.stdout
        waiting = repo.forge("task", "start", "SHOP/SAVE")
        assert waiting.returncode == 1
        assert f"TURN-1/{part}" in waiting.stderr and "merge first" in waiting.stderr, waiting.stderr

        started = repo.forge("task", "start", f"TURN-1/{part}")
        assert started.returncode == 0, started.stderr
        branch = f"task/TURN-1-{part}"
        tree = worktree(repo, branch)
        src = tree / "src"
        src.mkdir(exist_ok=True)
        (src / ("turn.py" if part == "T4" else "turn_page.py")).write_text(
            "TURNS = 1\n", encoding="utf-8")
        repo.git("add", "-A", cwd=tree)
        repo.git("commit", "-qm", f"Build {part}", cwd=tree)
        repo.git("merge", "-q", "--no-ff", "-m", f"Build {part}", branch)
        repo.git("push", "-q", "origin", "main")

    started = repo.forge("task", "start", "SHOP/SAVE")
    assert started.returncode == 0, started.stderr
    shop = worktree(repo, "task/SHOP-SAVE")
    assert (shop / "src/turn_page.py").is_file()
