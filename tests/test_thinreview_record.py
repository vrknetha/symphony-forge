"""Plan-read decisions reach the builder brief through Forge's command boundary."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import prepared_npm_environment
from test_close import CLEAN, GREEN, approve_story, blocked, body, env, finding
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


@pytest.mark.timeout(360)
def test_1_accepted_notes_reach_only_their_assigned_builder(env, monkeypatch):
    # Test audit:
    # 1. Contract: decisions reach the assigned brief, both review templates, and close; close
    #    checks flow results, leaf routing, pytest, Vitest and Playwright outcomes.
    # 2. Regression: accepted notes leak into a brief, owed checks go to the wrong part, or close
    #    accepts missing or skipped evidence.
    # 3. Choice: extend this command-level test; closest is tests/test_close.py::test_19_functional_check,
    #    which covers general close proof but not plan-note routing or JS runner results.
    # 4. No production seam: use forge read, task start, work, and close.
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
    config = (branch_path / "forge.toml").read_text(encoding="utf-8")
    env.commit(branch_path, "forge.toml", config + "# Keep this generated-only proof fixture.\n")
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

    _docs_only_note(env, monkeypatch)
    _light_review_prompt(env)
    _all_notes_route(env, log)
    _javascript_note_proof(env, monkeypatch)


def _approve_with_note(env, key, doc, title, disposition):
    repo = env.repo
    approve_story(repo, doc, key=key)
    plan = worktree(repo, f"story/{key}")
    path = f"plans/{key}.read.md"
    header = (plan / path).read_text("utf-8").partition("\n## Round 1")[0]
    env.commit(plan, path, header + "\n\n## Owner decisions\n\n"
               f"1. {title}\n   Disposition: keep - {disposition}\n\n"
               "## Round 1\n\nNo findings.\n", "Assign the plan check")
    repo.git("merge", "-q", "--ff-only", f"story/{key}")
    repo.git("push", "-q", "origin", "main")


def _docs_only_note(env, monkeypatch):
    """A document change with a named plan test runs it in local close and the generated CI job."""
    repo = env.repo
    config = (repo.path / "forge.toml").read_text("utf-8")
    config = "\n".join(line for line in config.splitlines()
                       if line.partition("=")[0].strip() not in ("checks", "test", "fast_test", "test_place"))
    command = f'"{Path(sys.executable).as_posix()}" -m pytest -q -p no:cacheprovider tests/test_note_docs.py'
    config += f'\nchecks = ["tests", "forge-pr-check"]\ntest = {json.dumps(command)}\n'
    config += f'fast_test = {json.dumps(command + " -k unrelated")}\n'
    env.commit(repo.path, "forge.toml", config + 'test_place = "ci"\n')
    repo.git("switch", "-qc", "fix/note-ci-setup")
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    repo.git("config", "core.hooksPath", (env.tmp / "fixture-hooks").as_posix())
    workflow = (repo.path / ".github/workflows/forge.yml").read_text("utf-8")
    excludes = re.search(r"^ +DOCS_ONLY_EXCLUDES: '(.*)'$", workflow, re.M)[1]
    env.commit(repo.path, "forge.toml", config + 'test_place = "local"\n')
    receipt = env.tmp / "docs-plan-test-ran"
    env.commit(repo.path, "tests/test_note_docs.py",
               "import os\nfrom pathlib import Path\nimport pytest\n\n"
               "def test_example_runs():\n"
               f"    Path({json.dumps(receipt.as_posix())}).touch()\n"
               "    if os.environ.get('CI_NOTE_SKIP'):\n"
               "        pytest.skip('the example was not exercised')\n")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/note-ci-setup")
    doc = (RECORD_DOC.replace("src/basket.py", "docs/new-basket-example.md")
           .replace("src/page.py", "docs/returning-shopper.md")
           .replace("tests/test_plan_note.py", "tests/test_note_docs.py"))
    _approve_with_note(env, "NOTEDOCS", doc, "Prove the example runs.",
                       "must prove A: run the basket example")
    started = repo.forge("task", "start", "NOTEDOCS/A")
    assert started.returncode == 0, started.stdout + started.stderr
    part = worktree(repo, "task/NOTEDOCS-A")
    named = "tests/test_note_docs.py::test_example_runs"
    head = env.commit(part, "docs/new-basket-example.md", "# Save a basket\n",
                      f"Document the example\n\nProof list:\n- 1: check: read the example\n- note 1: `{named}`")
    base = repo.git("rev-parse", "origin/main")
    outputs = env.tmp / "note-docs-ci-outputs"
    selection = subprocess.run([sys.executable, ".forge/review-tests.py"], cwd=part,
        env={**os.environ, "BASE_SHA": base, "HEAD_SHA": head, "DOCS_ONLY_EXCLUDES": excludes,
             "GITHUB_OUTPUT": str(outputs), "GITHUB_EVENT_NAME": "pull_request",
             "PR_REUSE": "true", "PR_PARENT_CONCLUSION": "success"},
        capture_output=True, text=True, timeout=30)
    assert selection.returncode == 0, selection.stderr
    chosen = dict(line.split("=", 1) for line in outputs.read_text("utf-8").splitlines())
    with monkeypatch.context() as ci:
        ci.setenv("GITHUB_ACTIONS", "true")
        ci.setenv("FORGE_GROUPS", "1")
        ci.setenv("FORGE_GROUP", "1")
        ci.setenv("CI_NOTE_SKIP", "1")
        tested = repo.forge("test", "--change", cwd=part)
    ran_in_ci = receipt.is_file()
    receipt.unlink(missing_ok=True)
    closed = env.close("NOTEDOCS/A")
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert receipt.is_file()
    assert chosen.get("docs-only") != "true" and chosen["reuse"] == "false", chosen
    assert chosen["one-group"] == "true", chosen
    assert tested.returncode == 1, tested.stdout + tested.stderr
    assert f"{named} was skipped in this test run" in tested.stdout + tested.stderr
    assert ran_in_ci


def _light_review_prompt(env):
    repo = env.repo
    original = (repo.path / "forge.toml").read_text("utf-8")
    config = "\n".join(line for line in original.splitlines()
                       if line.partition("=")[0].strip() not in ("repo", "stage", "signoff", "test_place", "fast_test"))
    config = ('repo = "client"\nstage = "prototype"\n'
              'signoff = "docs/decisions/9999-client-signoff.md"\n'
              'test_place = "local"\n' + config + "\n")
    env.commit(repo.path, "forge.toml", config)
    repo.git("push", "-q", "origin", "main")
    env.checks(GREEN)
    env.reviews(CLEAN)
    item, _ = env.start_fix(allow_large="Prototype before sign-off")
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    prompt = env.prompt()
    section = prompt.split("## Checks the plan owes", 1)[1].split("\n## ", 1)[0]
    assert section.strip().splitlines()[0] == "- none"
    assert "Review this unsigned working prototype." in prompt
    env.commit(repo.path, "forge.toml", original)
    repo.git("push", "-q", "origin", "main")


ROUTED_DOC = f"""# The whole route is checked

## What changes for you
The complete route is checked after its parts are ready.

Design: docs/design/baskets/ ({DESIGN_TREE})

## Why
The route must keep its saved state.

## Done when
1. The saved route keeps its state.

## Tasks
| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| A | Start the route | The first path is ready | 1 | `src/route_a.py` | `tests/test_note_docs.py` | — | no |
| D | Extend the route | The path after A is ready | 1 | `src/route_d.py` | `tests/test_note_docs.py` | A | no |
| B | Add the second path | The second path is ready | 1 | `src/route_b.py` | `tests/test_note_docs.py` | — | no |
| C | Check the whole route | The final route is checked | 1 | `src/route_c.py` | `tests/test_note_docs.py` | — | no |

New moving parts: none

## Risks
Risks: none
"""


def _all_notes_route(env, log):
    repo = env.repo
    settings = (repo.path / "forge.toml").read_text("utf-8")
    settings = "\n".join(line for line in settings.splitlines()
                          if line.partition("=")[0].strip() != "fast_test") + "\n"
    env.commit(repo.path, "forge.toml", settings)
    repo.git("push", "-q", "origin", "main")
    _approve_with_note(env, "ROUTED", ROUTED_DOC, "The complete route keeps its saved state.",
                       "must prove all: load the route modules and check their saved values")

    def start(part):
        started = repo.forge("task", "start", f"ROUTED/{part}")
        assert started.returncode == 0, started.stdout + started.stderr
        built = repo.forge("work", "ROUTED/" + part)
        assert built.returncode == 0, built.stdout + built.stderr
        return worktree(repo, f"task/ROUTED-{part}"), calls(log)[-1]["brief"]

    def finish(part, branch, proof_line, *, refuse=None):
        env.commit(branch, f"src/route_{part.lower()}.py", f"route = {part!r}\n",
                   f"Build route {part}\n\nProof list:\n"
                   "- 1: `tests/test_note_docs.py::test_example_runs` "
                   "(reuse; proves the route check command runs)\n" + proof_line)
        env.checks(GREEN)
        result = env.close(f"ROUTED/{part}", "--no-review", "--by", "A Person", "--reason",
                           "Check the plan route proof")
        if refuse:
            output = result.stdout + result.stderr
            assert result.returncode == 1, output
            assert refuse in output, output
            return output
        assert result.returncode == 0, result.stdout + result.stderr
        repo.git("merge", "-q", "--no-ff", "--no-edit", f"task/ROUTED-{part}")
        repo.git("push", "-q", "origin", "main")

    a, brief_a = start("A")
    assert "Plan read note 1" not in brief_a
    finish("A", a, "")

    decline = "- note 1: check: not reachable in this part - the complete route is checked by C\n"
    d, brief_d = start("D")
    assert "Plan read note 1" in brief_d and "C must still prove it" in brief_d
    finish("D", d, decline)

    b, brief_b = start("B")
    assert "Plan read note 1" in brief_b and "C must still prove it" in brief_b
    finish("B", b, decline)

    c, brief_c = start("C")
    assert "Plan read note 1" in brief_c
    unreachable = "- note 1: check: not reachable in this part - C cannot reach the complete route\n"
    finish("C", c, unreachable,
           refuse="Plan read note 1 may say it is not reachable only when a later part is named")
    finish("C", c, "- note 1: check:\n",
           refuse="Plan read note 1 has an empty check result")
    flow = subprocess.run(
        [sys.executable, "-c", "from runpy import run_path\n"
         "for part in ('A', 'D', 'B', 'C'):\n"
         "    assert run_path(f'src/route_{part.lower()}.py')['route'] == part\n"
         "print('all route parts keep their saved values')"],
        cwd=c, capture_output=True, text=True, timeout=10,
    )
    assert flow.returncode == 0, flow.stdout + flow.stderr
    finish("C", c, f"- note 1: check: ran the route check and saw: {flow.stdout.strip()}\n")


JS_DOC = f"""# The browser can show a saved basket

## What changes for you
The browser keeps the saved basket visible.

Design: docs/design/baskets/ ({DESIGN_TREE})

## Why
The saved basket must remain visible.

## Done when
1. The browser keeps the saved basket visible.

## Tasks
| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| A | Keep the basket visible | The browser keeps the basket visible | 1 | `libs/shared/util/src/basket.js` | `libs/shared/util/src/basket.test.ts`, `tests/basket.spec.ts` | — | no |

New moving parts: none

## Risks
Risks: none
"""


def _javascript_note_proof(env, monkeypatch):
    repo = env.repo
    config = (repo.path / "forge.toml").read_text("utf-8")
    config = "\n".join(line for line in config.splitlines()
                       if line.partition("=")[0].strip() not in ("checks", "fast_test", "test", "test_place"))
    command = ("npm exec -- vitest run --config apps/web/vitest.config.mts && "
               "node node_modules/@playwright/test/cli.js test --config playwright.config.mts")
    config += f'\nchecks = ["tests", "forge-pr-check"]\ntest_place = "local"\ntest = {json.dumps(command)}\n'
    env.commit(repo.path, "forge.toml", config)
    _approve_with_note(env, "JSNOTE", JS_DOC, "The browser must keep the saved basket visible.",
                       "must prove A: run the browser checks and see the saved basket")
    started = repo.forge("task", "start", "JSNOTE/A")
    assert started.returncode == 0, started.stdout + started.stderr
    built = repo.forge("work", "JSNOTE/A")
    assert built.returncode == 0, built.stdout + built.stderr
    branch = worktree(repo, "task/JSNOTE-A")
    npm = shutil.which("npm")
    assert npm, "The plan-note runner regression requires npm."
    for name in list(os.environ):
        if name.lower().startswith("npm_config_"):
            monkeypatch.delenv(name)
    for name, value in prepared_npm_environment(env.tmp).items():
        monkeypatch.setenv(name, value)
    for kind in ("user", "global"):
        config_file = env.tmp / f"plan-note-npm-{kind}.rc"
        config_file.write_text("", encoding="utf-8")
        monkeypatch.setenv(f"NPM_CONFIG_{kind.upper()}CONFIG", config_file.as_posix())
    package = {"name": "plan-note-runners", "private": True, "type": "module",
               "devDependencies": {"@playwright/test": "1.64.0", "vitest": "3.2.4"}}
    (branch / "package.json").write_text(json.dumps(package) + "\n", encoding="utf-8")
    ignore_file = branch / ".gitignore"
    ignore = ignore_file.read_text("utf-8") if ignore_file.exists() else ""
    if not re.search(r"^/?node_modules/?$", ignore, re.M):
        ignore_file.write_text(ignore.rstrip() + "\nnode_modules/\n", encoding="utf-8")
    ignore = ignore_file.read_text("utf-8")
    if not re.search(r"^/?test-results/?$", ignore, re.M):
        ignore_file.write_text(ignore.rstrip() + "\ntest-results/\n", encoding="utf-8")
    env.repo.git("add", "package.json", ".gitignore", cwd=branch)
    env.repo.git("commit", "-q", "-m", "Pin plan proof test runners", cwd=branch)
    installed = subprocess.run([npm, "install", "--no-audit", "--no-fund", "--no-package-lock"],
                               cwd=branch, capture_output=True, text=True, timeout=240)
    assert installed.returncode == 0, installed.stdout + installed.stderr

    vitest_case = "libs/shared/util/src/basket.test.ts::shows saved basket"
    playwright_case = "tests/basket.spec.ts::saved basket remains visible"
    for rel, contents in (
        ("apps/web/vitest.config.mts",
         'export default { root: "apps/web", test: { globals: true, '
         'include: ["../../libs/shared/util/src/**/*.test.ts"] } };\n'),
        ("playwright.config.mts", 'export default { testDir: "./tests" };\n'),
        ("libs/shared/util/src/basket.test.ts",
         'import { basket } from "./basket.js";\n'
         'if (process.env.NOTE_VITEST_STATUS === "skipped") {\n'
         '  // reason: prove that close refuses a skipped test named in the proof list\n'
         '  test.skip("shows saved basket", () => expect(basket).toBe(true));\n'
         '} else {\n'
         '  test("shows saved basket", () => expect(basket).toBe(true));\n'
         '}\n'
         'test("a separate basket example passes", () => expect(basket).toBe(true));\n'),
        ("tests/basket.spec.ts",
         'import { test, expect } from "@playwright/test";\n'
         'import { basket } from "../libs/shared/util/src/basket.js";\n'
         'test("saved basket remains visible", () => expect(basket).toBe(true));\n'),
        ("libs/shared/util/src/basket.js", "export const basket = true;\n"),
    ):
        path = branch / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
    env.repo.git("add", "-A", cwd=branch)
    env.repo.git("commit", "-q", "-m", "Build the browser basket", "-m",
                 f"Proof list:\n- 1: `{vitest_case}` "
                 "(new; closest none; proves the saved basket through Vitest)\n"
                 f"- note 1: `{vitest_case}`\n- note 1: `{playwright_case}`", cwd=branch)

    env.checks(GREEN)
    monkeypatch.setenv("NOTE_VITEST_STATUS", "skipped")
    skipped = env.close("JSNOTE/A", "--no-review", "--by", "A Person", "--reason",
                        "Check skipped named Vitest proof")
    output = skipped.stdout + skipped.stderr
    assert skipped.returncode == 1, output
    assert f"Done-when proof: {vitest_case} was skipped in this test run" in output, output

    monkeypatch.setenv("NOTE_VITEST_STATUS", "passed")
    env.checks(GREEN)
    closed = env.close("JSNOTE/A", "--no-review", "--by", "A Person", "--reason",
                       "Check passed Vitest and Playwright proof")
    assert closed.returncode == 0, closed.stdout + closed.stderr
