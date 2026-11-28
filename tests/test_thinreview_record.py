"""Plan-read decisions reach the builder brief through Forge's command boundary."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from test_close import CLEAN, approve_story, blocked, body, env, finding
from test_story import DESIGN_TREE, worktree
from test_worker import calls, install_claude

STORY = "FORGE-THINREVIEW-1"
RECORD_DOC = f"""# Shoppers can save a basket

## What changes for you
Shoppers can save a basket and come back to it.

Design: docs/design/baskets/ ({DESIGN_TREE})

## Why
People lose their basket when they leave.

## Done when
1. A saved basket is still there after sign-out.
2. A returning shopper can see the saved basket.

## Tasks
| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| A | Save a basket | Baskets are stored | 1 | `src/basket.py` | `tests/test_plan_note.py` | — | no |
| B | Show a basket | The saved basket returns | 2 | `src/page.py` | `tests/test_plan_note.py` | — | no |

New moving parts: none

## Risks
Risks: none
"""


def test_1_accepted_notes_reach_only_their_assigned_builder(env, monkeypatch):
    # Test audit:
    # 1. Contract: must-prove notes reach assigned briefs and close verifies the named outcome;
    #    accepted notes stay informational and after-merge notes remain pending.
    # 2. Regression: close records a must-prove note as accepted, or lets an unproved check pass.
    # 3. Choice: new; closest tests are tests/test_worker.py::test_17_worker and
    #    tests/test_close.py::test_19_functional_check; neither covers plan-note routing.
    # 4. No production seam: use forge read, task start, and forge work.
    # The command-level note parser and brief rendering have no existing behavior owner, so this
    # is the primary regression at the real worker boundary.
    log = install_claude(env.repo)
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
        "import os\nfrom pathlib import Path\nimport pytest\n\n"
        "def test_saved_basket_is_visible():\n"
        "    marker = os.environ.get('NOTE_TEST_MARKER')\n"
        "    if marker:\n"
        "        Path(marker).write_text('ran', encoding='utf-8')\n"
        "    assert Path('basket.txt').read_text(encoding='utf-8') == 'saved basket\\n'\n\n"
        "def test_returning_shopper_can_see_saved_basket():\n"
        "    if not Path('page.txt').exists():\n"
        "        pytest.skip('the page is built by the later task')\n"
        "    assert Path('page.txt').read_text(encoding='utf-8') == 'saved basket\\n'\n"
        ,
        encoding="utf-8",
    )
    env.repo.git("add", "forge.toml", "tests/test_plan_note.py")
    env.repo.git("commit", "-q", "-m", "Set the local plan proof test")
    base_before_story = env.repo.git("rev-parse", "main")
    marker = env.tmp / "plan-proof-test-ran"
    monkeypatch.setenv("NOTE_TEST_MARKER", str(marker))
    approve_story(env.repo, RECORD_DOC)
    story_branch = worktree(env.repo, "story/SHOP")
    notes = story_branch / "plans/SHOP.read.md"
    header, _, _ = notes.read_text(encoding="utf-8").partition("\n## Round 1")
    notes.write_text(header + "\n\n## Owner decisions\n\n"
        "1. The page might lose a basket.\n"
        "   Disposition: keep - owner accepts the chance\n\n"
        "2. The page must preserve a saved basket.\n"
        "   Disposition: keep - must prove A: run the saved-basket flow and observe the basket\n\n"
        "3. The basket must survive sign-out.\n"
        "   Disposition: keep - must prove all: observe the saved basket after signing out\n\n"
        "4. The saved basket needs a post-merge check.\n"
        "   Disposition: keep - must prove after merge B (owner A Person): observe the saved basket after merge\n\n"
        "## Round 1\n\nNo findings.\n",
        encoding="utf-8",
    )
    original_notes = notes.read_text(encoding="utf-8")
    notes.write_text(original_notes.replace(
        "## Round 1",
        "5. A plan check names no task.\n"
        "   Disposition: keep - must prove MISSING: run the saved-basket flow\n\n"
        "## Round 1",
        1,
    ), encoding="utf-8")
    invalid = env.repo.forge("read", "SHOP", "--resolve", "accept", "--reason",
                             "Accept the current plan notes", cwd=story_branch)
    assert invalid.returncode == 1
    assert "Finding 5 in plans/SHOP.read.md has an invalid must-prove disposition" in invalid.stdout + invalid.stderr
    assert "MISSING is not in the Tasks table" in invalid.stdout + invalid.stderr
    notes.write_text(original_notes, encoding="utf-8")
    env.repo.git("add", "plans/SHOP.read.md", cwd=story_branch)
    env.repo.git("commit", "-q", "-m", "Record plan decisions", cwd=story_branch)
    env.repo.git("merge", "-q", "--ff-only", "story/SHOP")
    env.repo.git("push", "-q", "origin", "main")

    started = env.repo.forge("task", "start", "SHOP/A")
    assert started.returncode == 0, started.stdout + started.stderr
    built = env.repo.forge("work", "SHOP/A")
    assert built.returncode == 0, built.stdout + built.stderr
    brief = calls(log)[-1]["brief"]
    assert "Plan read note 2: The page must preserve a saved basket." in brief
    assert "You must prove: run the saved-basket flow and observe the basket" in brief
    assert "Plan read note 3: The basket must survive sign-out." in brief
    assert "Plan read note 4" not in brief
    assert "The page might lose a basket" not in brief

    branch_path = worktree(env.repo, "task/SHOP-A")
    generated = env.close("SHOP/A")
    assert generated.returncode == 1
    assert "note 2" in generated.stdout + generated.stderr
    assert "note 3" in generated.stdout + generated.stderr
    assert not marker.exists(), "generated-only changes must refuse missing note proof before app tests"
    (branch_path / "basket.txt").write_text("saved basket\n", encoding="utf-8")
    env.repo.git("add", "basket.txt", cwd=branch_path)
    env.repo.git("commit", "-q", "-m", "Add the visible saved basket", "-m",
                 "Proof list:\n- 1: `tests/test_plan_note.py::test_saved_basket_is_visible` "
                 "(new; closest none; proves the saved basket is visible)\n", cwd=branch_path)

    head = env.repo.git("rev-parse", "HEAD", cwd=branch_path)
    base_checkout = env.tmp / "ci-base-checkout"
    env.repo.git("worktree", "add", "--detach", "-q", str(base_checkout), base_before_story)
    base_config = base_checkout / "forge.toml"
    ci_config = base_config.read_text(encoding="utf-8").replace(
        'checks = ["forge-pr-check"]', 'checks = ["build", "forge-pr-check"]'
    ).replace('test_place = "local"', 'test_place = "ci"')
    base_config.write_text(ci_config, encoding="utf-8")
    checked = env.repo.forge("hook", "pr-check", "--base", base_before_story, "--head", head,
                             "--branch", "task/SHOP-A", cwd=base_checkout)
    env.repo.git("worktree", "remove", "--force", str(base_checkout))
    output = checked.stdout + checked.stderr
    assert checked.returncode == 1, output
    assert "Done-when proof: Plan read note 2 has no proof line in the Proof list." in output
    assert "Done-when proof: Plan read note 3 has no proof line in the Proof list." in output

    marker.unlink(missing_ok=True)
    refused = env.close("SHOP/A")
    assert refused.returncode == 1
    assert "note 2" in refused.stdout + refused.stderr
    assert "note 3" in refused.stdout + refused.stderr
    assert marker.is_file(), "close must still run the named tests before checking note proof lines"

    env.repo.git("commit", "--allow-empty", "-q", "-m", "List the plan proof", "-m",
                 "Proof list:\n- 1: `tests/test_plan_note.py::test_saved_basket_is_visible` "
                 "(new; closest none; proves the saved basket is visible)\n"
                 "- note 2: `tests/test_plan_note.py::test_saved_basket_is_visible`\n"
                 "- note 3: `tests/test_plan_note.py::test_saved_basket_is_visible`\n",
                 cwd=branch_path)
    (branch_path / "basket.txt").write_text("lost basket\n", encoding="utf-8")
    env.repo.git("add", "basket.txt", cwd=branch_path)
    env.repo.git("commit", "-q", "-m", "Lose the saved basket", "-m",
                 "Proof list:\n- 1: `tests/test_plan_note.py::test_saved_basket_is_visible` "
                 "(new; closest none; proves the saved basket is visible)\n"
                 "- note 2: `tests/test_plan_note.py::test_saved_basket_is_visible`\n"
                 "- note 3: `tests/test_plan_note.py::test_saved_basket_is_visible`\n",
                 cwd=branch_path)
    marker.unlink(missing_ok=True)
    failed = env.close("SHOP/A")
    assert failed.returncode == 1
    assert "tests/test_plan_note.py::test_saved_basket_is_visible failed in this test run" in failed.stdout + failed.stderr
    assert marker.is_file(), "close must run a named plan test that fails"
    (branch_path / "basket.txt").write_text("saved basket\n", encoding="utf-8")
    env.repo.git("add", "basket.txt", cwd=branch_path)
    env.repo.git("commit", "-q", "-m", "Keep the saved basket", "-m",
                 "Proof list:\n- 1: `tests/test_plan_note.py::test_saved_basket_is_visible` "
                 "(new; closest none; proves the saved basket is visible)\n"
                 "- note 2: `tests/test_plan_note.py::test_saved_basket_is_visible`\n"
                 "- note 3: `tests/test_plan_note.py::test_saved_basket_is_visible`\n",
                 cwd=branch_path)
    env.reviews({"exit": 0, "report": {"findings": [], "overall_correctness": "patch is correct",
                                        "overall_explanation": "The named test checks the promised flow.",
                                        "overall_confidence": 0.9, "review_status": "scoped-clean",
                                        "usage": {"input_tokens": 1}}})
    env.checks([{"name": "tests", "status": "completed", "conclusion": "success",
                 "app": {"slug": "github-actions"}},
                {"name": "forge-pr-check", "status": "completed", "conclusion": "success",
                 "app": {"slug": "github-actions"}}])
    closed = env.close("SHOP/A")
    assert closed.returncode == 0, closed.stdout + closed.stderr
    prompt = env.prompt()
    accepted = prompt.split("## Known and accepted", 1)[1].split("## Checks the plan owes", 1)[0]
    owed = prompt.split("## Checks the plan owes", 1)[1]
    assert "Plan read note 2" in owed and "Plan read note 3" in owed
    assert "Plan read note 2" not in accepted
    assert "The page might lose a basket" in accepted
    a_create = next(call for call in reversed(env.gh_calls("pr", "create"))
                    if call[call.index("--head") + 1] == "task/SHOP-A")
    a_body = body(a_create)
    assert "After merge: Plan check 4" not in a_body
    env.repo.git("merge", "-q", "--no-ff", "--no-edit", "task/SHOP-A")
    env.repo.git("push", "-q", "origin", "main")

    started = env.repo.forge("task", "start", "SHOP/B")
    assert started.returncode == 0, started.stdout + started.stderr
    built = env.repo.forge("work", "SHOP/B")
    assert built.returncode == 0, built.stdout + built.stderr
    other = calls(log)[-1]["brief"]
    assert "The page must preserve a saved basket" not in other
    assert "Plan read note 3: The basket must survive sign-out." in other
    assert "Plan read note 4: The saved basket needs a post-merge check." in other
    assert "After merge: observe the saved basket after merge (owner A Person)" in other
    assert "The page might lose a basket" not in other

    b_worktree = worktree(env.repo, "task/SHOP-B")
    (b_worktree / "page.txt").write_text("saved basket\n", encoding="utf-8")
    env.repo.git("add", "page.txt", cwd=b_worktree)
    env.repo.git("commit", "-q", "-m", "Show the saved basket", "-m",
                 "Proof list:\n- 1: `tests/test_plan_note.py::test_saved_basket_is_visible` "
                 "(new; closest none; proves the saved basket is visible)\n"
                 "- 2: `tests/test_plan_note.py::test_returning_shopper_can_see_saved_basket` "
                 "(new; closest none; proves a returning shopper can see the saved basket)\n",
                 cwd=b_worktree)
    marker.unlink(missing_ok=True)
    refused = env.close("SHOP/B", "--no-review", "--by", "A Person", "--reason",
                        "Check plan proof without model review")
    assert refused.returncode == 1
    assert "note 3" in refused.stdout + refused.stderr
    assert "note 4" not in refused.stdout + refused.stderr
    assert marker.is_file(), "close must run the named tests even when model review is skipped"
    env.repo.git("commit", "--allow-empty", "-q", "-m", "List the plan proof", "-m",
                 "Proof list:\n- 1: `tests/test_plan_note.py::test_saved_basket_is_visible` "
                 "(new; closest none; proves the saved basket is visible)\n"
                 "- 2: `tests/test_plan_note.py::test_saved_basket_is_visible` "
                 "(new; closest none; proves a returning shopper can see the saved basket)\n"
                 "- note 3: `tests/test_plan_note.py::test_saved_basket_is_visible`\n",
                 cwd=b_worktree)
    skipped = env.close("SHOP/B", "--no-review", "--by", "A Person", "--reason",
                        "Check the pending item without model review")
    assert skipped.returncode == 0, skipped.stdout + skipped.stderr
    b_create = next(call for call in reversed(env.gh_calls("pr", "create"))
                    if call[call.index("--head") + 1] == "task/SHOP-B")
    b_body = body(b_create)
    assert "Pending after merge:" in b_body
    assert "After merge: Plan check 4" in b_body
    assert "Owner: A Person" in b_body
    assert "Check: observe the saved basket after merge" in b_body

    env.repo.git("merge", "-q", "--no-ff", "--no-edit", "task/SHOP-B")
    env.repo.git("push", "-q", "origin", "main")
    approve_story(env.repo, RECORD_DOC, key="ROUND")
    round_story = worktree(env.repo, "story/ROUND")
    round_notes = round_story / "plans/ROUND.read.md"
    header, _, _ = round_notes.read_text(encoding="utf-8").partition("\n## Round 1")
    round_notes.write_text(header + "\n\n## Owner decisions\n\n"
        "1. The basket survives a saved-basket flow.\n"
        "   Disposition: keep - must prove A: run the saved-basket test and see the basket\n\n"
        "## Round 1\n\nNo findings.\n", encoding="utf-8")
    env.repo.git("add", "plans/ROUND.read.md", cwd=round_story)
    env.repo.git("commit", "-q", "-m", "Assign a saved-basket check", cwd=round_story)
    env.repo.git("merge", "-q", "--ff-only", "story/ROUND")
    env.repo.git("push", "-q", "origin", "main")
    started = env.repo.forge("task", "start", "ROUND/A")
    assert started.returncode == 0, started.stdout + started.stderr
    built = env.repo.forge("work", "ROUND/A")
    assert built.returncode == 0, built.stdout + built.stderr
    round_branch = worktree(env.repo, "task/ROUND-A")
    code = round_branch / "src/basket.py"
    code.parent.mkdir(parents=True, exist_ok=True)
    code.write_text("def save_basket():\n    return 'saved'\n", encoding="utf-8")
    env.repo.git("add", "src/basket.py", cwd=round_branch)
    env.repo.git("commit", "-q", "-m", "Add basket save handling", "-m",
                 "Proof list:\n- 1: `tests/test_plan_note.py::test_saved_basket_is_visible` "
                 "(new; closest none; proves a saved basket is visible)\n"
                 "- note 1: `tests/test_plan_note.py::test_saved_basket_is_visible`\n",
                 cwd=round_branch)
    p0 = finding("P0", "Crash: saving a basket fails", file="src/basket.py")
    env.reviews(blocked(p0))
    first_round = env.close("ROUND/A")
    assert first_round.returncode == 1
    assert "P0" in first_round.stdout + first_round.stderr

    code.write_text("def save_basket():\n    return 'saved basket'\n", encoding="utf-8")
    env.repo.git("add", "src/basket.py", cwd=round_branch)
    env.repo.git("commit", "-q", "-m", "Repair basket saving", "-m",
                 "Proof list:\n- 1: `tests/test_plan_note.py::test_saved_basket_is_visible` "
                 "(new; closest none; proves a saved basket is visible)\n"
                 "- note 1: `tests/test_plan_note.py::test_saved_basket_is_visible`\n",
                 cwd=round_branch)
    weak = finding("P3", "Not done: Plan check 1: The basket survives a saved-basket flow",
                   file="src/basket.py")
    weak["body"] = "Gain 1, Work 1, Harm 1\nThe named test does not exercise the check."
    env.reviews(blocked(weak))
    second_round = env.close("ROUND/A")
    output = second_round.stdout + second_round.stderr
    assert second_round.returncode == 1
    assert "Not done: Plan check 1" in output
    assert "round limit" in output, output

    split = env.close("ROUND/A", "--resolve", "split", "--reason",
                      "Move this check to its own follow-up task")
    assert split.returncode == 0, split.stdout + split.stderr
    updated_plan = (round_story / "plans/ROUND.md").read_text(encoding="utf-8")
    updated_notes = (round_story / "plans/ROUND.read.md").read_text(encoding="utf-8")
    assert "A-FOLLOWUP" in updated_plan
    assert "Disposition: keep - must prove A-FOLLOWUP:" in updated_notes
    worked = env.repo.forge("work", "ROUND/A")
    assert worked.returncode == 0, worked.stdout + worked.stderr
    assert "Plan read note 1: The basket survives a saved-basket flow." not in calls(log)[-1]["brief"]
    env.repo.git("commit", "--allow-empty", "-q", "-m", "Leave the moved plan check with its follow-up",
                 "-m", "Proof list:\n- 1: `tests/test_plan_note.py::test_saved_basket_is_visible` "
                 "(new; closest none; proves a saved basket is visible)\n", cwd=round_branch)
    env.reviews(CLEAN)
    after_split = env.close("ROUND/A")
    assert after_split.returncode == 0, after_split.stdout + after_split.stderr
