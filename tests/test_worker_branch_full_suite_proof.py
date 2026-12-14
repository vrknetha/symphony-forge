"""Final worker briefs steer builders away from `forge test --full` on worker branches,
and `forge test --full` refuses worker branches without telling builders to leave their branch.

Owner paths: src/forge/fullrun.py, src/forge/worker.py, src/forge/templates/brief.md,
src/forge/templates/plan-reference.md, src/forge/templates/skill.md.

Test-audit gate:
1. Protects the multi-part story final worker brief and `forge test --full` worker-branch refusal
   contract at the real `forge work` and `forge test --full` CLI boundaries.
2. Fails if the brief omits the branch-proof override or configured `test` command, or if
   `forge test --full` on a worker branch tells the worker to switch to `main`.
3. Closest existing test: `tests/test_testplace_fullrun.py::test_3_full_run_is_nightly_and_daily`,
   which checks `main` and a non-worker topic branch but does not cover multi-part final worker
   briefs or worker-branch `forge test --full` behavior.
4. No production seam: drives real `forge task start`, `forge work`, and `forge test --full`.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from test_close import approve_story, env  # noqa: F401 -- env is a pytest fixture
from test_shortplan_briefs import worker_repo
from test_worker import calls, install_claude

STORY = "FORGE-FULLRUN-BRANCH-1"

MULTI_PART_STORY = """# Repair the full suite across parts

## What changes for you
The full test suite passes after the repair parts land.

## Why
The nightly full suite fails until both repair parts merge.

## Done when
1. **First repair passes.**
2. **Combined repair proves the full suite with `forge test --full` on the final branch before close.**

## Risks
Risks: none

## For the builders

### Done-when details

1. Fix the first module.
2. After part 1 merges, run `forge test --full` on the final part's branch and leave the scheduled main run as an after-merge check.

## Tasks
| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| T1 | First repair | Fixes first module | 1 | `first.py` | `tests/test_first.py` | — | no |
| T2 | Final repair | Combines repairs and proves full suite | 2 | `second.py` | `tests/test_second.py`, `forge test --full` | T1 | no |

New moving parts: none
"""


def test_1_final_worker_brief_and_branch_full_run_behavior(env, monkeypatch):
    monkeypatch.delenv("FORGE_GROUP", raising=False)
    monkeypatch.delenv("FORGE_GROUPS", raising=False)
    worker_repo(env)

    # Configure a real full `test` command distinct from `fast_test` so both the brief and refusal name it.
    full_command = f'"{Path(sys.executable).as_posix()}" -c "print(\'full-ok\')"'
    toml = env.repo.path / "forge.toml"
    text = toml.read_text("utf-8")
    updated = [f"test = {json.dumps(full_command)}" if line.startswith("test = ") else line
               for line in text.splitlines()]
    if not any(line.startswith("test = ") for line in updated):
        updated.append(f"test = {json.dumps(full_command)}")
    env.commit(env.repo.path, "forge.toml", "\n".join(updated) + "\n")
    env.repo.git("push", "-q", "origin", "main")

    approve_story(env.repo, MULTI_PART_STORY)
    env.repo.git("merge", "-q", "--ff-only", "story/SHOP")
    env.repo.git("push", "-q", "origin", "main")

    # Complete and merge part 1 so part 2 is the unblocked final part of the multi-part story.
    first = env.repo.forge("task", "start", "SHOP/T1")
    assert first.returncode == 0, first.stderr
    first_dir = Path(first.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    env.commit(first_dir, "first.py", "VALUE = 1\n", "Finish part 1\n\nProof list:\n- 1: check: part 1")
    env.repo.git("merge", "-q", "--no-ff", "task/SHOP-T1", "-m", "Merge SHOP/T1")
    env.repo.git("push", "-q", "origin", "main")

    # Start the final part (T2), add a branch repair commit ahead of main, and inspect its worker brief.
    final = env.repo.forge("task", "start", "SHOP/T2")
    assert final.returncode == 0, final.stderr
    final_dir = Path(final.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    env.commit(final_dir, "second.py", "VALUE = 2\n", "Commit final repair\n\nProof list:\n- 2: check: part 2")

    log = install_claude(env.repo)
    worked = env.repo.forge("work", "SHOP/T2")
    assert worked.returncode == 0, worked.stderr
    brief = calls(log)[-1]["brief"]

    story_and_task = brief.split("## The story:", 1)[1].split("## Test instructions", 1)[0]
    replaced = f"`{full_command}` (branch full-suite command)"
    assert "forge test --full" not in story_and_task
    assert f"proves the full suite with {replaced} on the final branch before close." in story_and_task
    assert f"After part 1 merges, run {replaced} on the final part's branch" in story_and_task
    assert f"`tests/test_second.py`, {replaced}" in story_and_task
    assert (f"Inherited `forge test --full` branch requirements in this brief are superseded by "
            f"`{full_command}`") in brief
    assert "leave `forge test --full` for `main` after merge" in brief

    # Running `forge test --full` on the final worker branch refuses without telling the worker to switch to main.
    before_posts = [c for c in env.gh.calls() if c[:3] == ["api", "--method", "POST"]]
    refused = env.repo.forge("test", "--full", cwd=final_dir)
    assert refused.returncode == 1
    assert "not a worker branch" in refused.stderr
    assert f"run {full_command} directly on this branch" in refused.stderr
    assert "git switch main" not in refused.stderr
    assert [c for c in env.gh.calls() if c[:3] == ["api", "--method", "POST"]] == before_posts
