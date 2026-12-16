"""Story part code reviews receive accepted, cut and advisory cold-read notes."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from test_close import CLEAN, GREEN, approve_story, env  # noqa: F401 -- pytest fixture import
from test_story import worktree
from test_thinreview_record import RECORD_DOC

STORY = "accepted-notes-to-review"


def test_1_story_part_review_receives_accepted_cut_and_advisory_cold_read_notes(env):
    # Test audit:
    # 1. Contract: `forge close <STORY>/<PART>` passes the story's accepted, deferred,
    #    cut (narrowed away) and advisory cold-read notes to the reviewer under
    #    `## Known and accepted`, excludes assigned `must prove` checks from that section,
    #    and tells the reviewer not to raise them again as blocking findings.
    # 2. Regression: `Disposition: cut`, `Advisory:` notes, or round-2 non-holding notes
    #    are omitted from `## Known and accepted`, or `must prove` notes leak into it.
    # 3. Choice: new fix test file; closest is
    #    `tests/test_thinreview_record.py::test_1_accepted_notes_reach_only_their_assigned_builder`,
    #    which covers `Disposition: keep` and `must prove` routing but not `cut`, `Advisory:`,
    #    or round-2 non-holding notes, and belongs to story FORGE-THINREVIEW-1.
    # 4. No production seam: exercised end-to-end through `forge task start` and `forge close`.
    config = env.repo.path / "forge.toml"
    config_lines = [line for line in config.read_text(encoding="utf-8").splitlines()
                    if line.partition("=")[0].strip() not in ("checks", "test", "test_place")]
    test_command = f'"{Path(sys.executable).as_posix()}" -m pytest -q -p no:cacheprovider tests/test_plan_note.py'
    config_lines.extend(['checks = ["forge-pr-check"]', 'test_place = "local"',
                         f"test = {json.dumps(test_command)}"])
    config.write_text("\n".join(config_lines) + "\n", encoding="utf-8")
    probe = env.repo.path / "tests/test_plan_note.py"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text(
        "from pathlib import Path\n\n"
        "def test_saved_basket_is_visible():\n"
        "    assert Path('src/basket.py').read_text(encoding='utf-8').strip() == 'BASKET = True'\n",
        encoding="utf-8",
    )
    env.repo.git("add", "forge.toml", "tests/test_plan_note.py")
    env.repo.git("commit", "-q", "-m", "Configure local plan test")

    approve_story(env.repo, RECORD_DOC)
    story_branch = worktree(env.repo, "story/SHOP")
    notes = story_branch / "plans/SHOP.read.md"
    header, _, _ = notes.read_text(encoding="utf-8").partition("\n## Round 1")
    notes.write_text(
        header.replace("round: 1", "round: 2")
        + "\n## Round 1\n\n"
        "1. The page might lose a basket on refresh.\n"
        "   Gain 4, Work 1, Harm 3\n"
        "   Disposition: keep - owner accepts the chance\n\n"
        "2. Offline basket sync across devices.\n"
        "   Gain 4, Work 2, Harm 2\n"
        "   Disposition: defer - moved to Out of scope\n\n"
        "3. Multi-currency totals in saved baskets.\n"
        "   Gain 4, Work 1, Harm 3\n"
        "   Disposition: cut - narrowed to GBP only\n\n"
        "4. Advisory: Consider caching the basket lookup.\n"
        "   Gain 2, Work 2, Harm 1\n\n"
        "5. The page must preserve a saved basket.\n"
        "   Gain 4, Work 1, Harm 3\n"
        "   Disposition: keep - must prove A: run the saved-basket test\n\n"
        "## Round 2\n\n"
        "6. A printed basket takes an extra page.\n"
        "   Gain 4, Work 1, Harm 3\n",
        encoding="utf-8",
    )
    env.repo.git("add", "plans/SHOP.read.md", cwd=story_branch)
    env.repo.git("commit", "-q", "-m", "Record cold-read dispositions and advisory notes", cwd=story_branch)
    env.repo.git("merge", "-q", "--ff-only", "story/SHOP")
    env.repo.git("push", "-q", "origin", "main")

    started = env.repo.forge("task", "start", "SHOP/A")
    assert started.returncode == 0, started.stdout + started.stderr
    branch_path = worktree(env.repo, "task/SHOP-A")
    src = branch_path / "src/basket.py"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("BASKET = True\n", encoding="utf-8")
    env.repo.git("add", "src/basket.py", cwd=branch_path)
    env.repo.git(
        "commit", "-q", "-m", "Save the basket", "-m",
        "Proof list:\n"
        "- 1: `tests/test_plan_note.py::test_saved_basket_is_visible` "
        "(new; closest none; proves the saved basket is stored)\n"
        "- note 5: `tests/test_plan_note.py::test_saved_basket_is_visible`\n",
        cwd=branch_path,
    )

    env.reviews(CLEAN)
    env.checks(GREEN)
    closed = env.close("SHOP/A")
    assert closed.returncode == 0, closed.stdout + closed.stderr

    prompt = env.prompt()
    accepted = prompt.split("## Known and accepted", 1)[1].split("## Checks the plan owes", 1)[0]
    owed = prompt.split("## Checks the plan owes", 1)[1].split("## Scores", 1)[0]

    assert "Do not raise them again as blocking findings" in accepted
    assert "Plan read note 1: The page might lose a basket on refresh." in accepted
    assert "Plan read note 2: Offline basket sync across devices." in accepted
    assert "Plan read note 3: Multi-currency totals in saved baskets." in accepted
    assert "Plan read note 4: Advisory: Consider caching the basket lookup." in accepted
    assert "Plan read note 6: A printed basket takes an extra page." in accepted
    assert "Plan read note 5" not in accepted
    assert "Plan read note 5: The page must preserve a saved basket." in owed
