# Keep open work moving after a Forge upgrade

2 parts · Risks: open work may need conflict resolution · New moving parts: none

## What changes for you

- People can recover older fixes and tasks with the installed Forge while keeping their current local settings.
- After an upgrade merges, Forge brings eligible open branches up to date and resumes their next step automatically.
- People can retry an interrupted drop when the staged changes match the intended drop record.

Design: none (Recovery uses the same commands. Forge runs the existing work and close steps in the background.)

## Why

Git hooks on older branches can run a Forge release that rejects current local settings, leaving a failed drop staged. Close also stops when the default branch has a newer Forge version and tells the owner to run work and close by hand. [GitHub issue 297](https://github.com/vrknetha/symphony-forge/issues/297)

## Done when

1. **After an upgrade merges, an open fix and an open task merge the default branch and resume under its Forge version without a manual work or close command.**
2. **Recovery on an older branch succeeds with local settings that its old Forge release rejects.**
3. **Retrying an interrupted drop with only the matching record staged completes the drop, while unrelated changes still block it.**

## Risks

An upgrade can conflict with edits on an open branch. Forge keeps the work and uses its existing conflict instructions. A drop publishes the fix branch before removing its local worktree and keeps the worktree if it holds local files that would otherwise be lost.

## For the builders

### Done-when details

1. Reuse the runner’s scan and bounded merge polling. Wake the installed runner when the upgrade opens its pull request so it can detect a human merge on GitHub, even if it went idle during installation and the local default checkout still has the old version. Compare the pins in the fetched default commit and each item’s committed settings. When the fetched default pins the installed release and the item is behind, choose the shared recovery path before handing the command to the old checkout. Merge the default branch before the next recorded build or close step. An already built branch needs that merge even when GitHub reports a clean merge or the item has no pull request yet. Run the next step with the merged pin and settings, using existing rules for review and test evidence, round budgets, and who can merge.

   Use the runner’s current eligibility rules for open fixes and approved, started tasks. Keep explicit stops, owner questions, pending rounds and merge waits under their existing guards. Keep local edits safe and use the existing conflict handling. Reconsider a parked item only when its saved stop was the old close refusal that asked the owner to update the pin by hand and the fetched default now allows recovery.

   Start with a pending upgrade and an open fix and task on the old version. Give the fix the old version stop and leave the task ready for its next build step. Use the runner fixtures to control the scan and verify the upgrade is absent from both branches while its pull request is open. Merge upstream while the runner watches, using real Git and fixtures for GitHub and model calls. Check that both branches contain the upstream commit and take their expected next step under the new release with no manual work or close command. Include an explicitly stopped item as a control. Update the direct close case that currently expects the manual version refusal and covers the distinct no-pull-request path.

2. Run `forge work` for an older fix and task and `forge fix drop` for an older fix from the installed release with local settings the earlier Forge rejects. Select the release before reading settings or handing recovery to the older checkout. Carry that selection through the Git operations, including the generated Forge source shim that launches the checkout’s code directly. Use the shared hooks installed by the normal upgrade and honor any existing client hooks and their refusals. Preserve the local settings file byte for byte. Keep ordinary pin checks for other commands.

   Use real Git hooks and an older release fixture that rejects the same settings. Prove that work merges the default branch and reaches the builder, and drop commits and publishes its intended record. Exercise a client’s normal hook and the Forge source dispatch that would otherwise select the older code.

3. Accept a retry only when the index contains a single content change to the fix record and the worktree has no unrelated edits. Compare the staged record with the drop that Forge would make from the committed fix record, including the previous status, requested reason, pull request and new drop step. Reuse the staged author and times after validating those fields, and preserve every other field. Refuse a mismatch, extra staged or unstaged changes, untracked files, and an upstream change that makes the record stale. Keep the existing allowance for an unstaged legacy size-stop rewrite and the checks for busy, merged and stacked fixes. Commit and publish the accepted record once, then use the normal pull request close and worktree cleanup.

   Make a real commit hook fail after Forge stages the record. Retry with a different reason, an extra staged change, and an unrelated unstaged or untracked edit. Each must refuse without changing the index, branch or pull request. With only the matching change staged, the original command commits the same record, publishes it and closes the pull request.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RECOVERY | Recover older work and retry a drop | Share release selection for recovery. Keep local settings and hooks in use. Retry a drop from its matching staged record. Update the coordinator guide. | 2, 3 | `src/forge/cli.py`, `src/forge/repo.py`, `src/forge/land.py`, `src/forge/worker.py`, `src/forge/githooks.py`, `src/forge/sync.py`, `src/forge/task.py`, `src/forge/fix_drop.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_old_branches_explain_their_forge_pin.py`, `tests/test_fix_drop.py` | `tests/test_old_branches_explain_their_forge_pin.py::test_2_recovery_uses_installed_forge_with_current_local_settings`, `tests/test_fix_drop.py::test_7_fix_drop_retries_only_the_matching_staged_record` | none | no | |
| RESUME | Continue open work after an upgrade | Use the shared recovery path to refresh eligible branches and continue build or close when the upgrade merges. Update the worker brief. | 1 | `src/forge/runner.py`, `src/forge/stops.py`, `src/forge/upgrade.py`, `src/forge/land.py`, `src/forge/close.py`, `src/forge/templates/brief.md`, `tests/test_runner_resumes_after_upgrade.py`, `tests/test_close_incoming_release.py` | `tests/test_runner_resumes_after_upgrade.py::test_1_runner_resumes_open_work_after_upgrade_merges`, `tests/test_close_incoming_release.py::test_1_close_merges_the_newer_default_before_checks` | RECOVERY | no | |

New moving parts: none

## Notes

- The issue records an older fix rejecting newer `forge.local.toml` settings, including `reviews = "claude"` and an Antigravity grill model. The failed drop had already staged its record, so retrying hit the dirty-worktree check. The reporter set the staged record aside, moved the local settings file temporarily, and completed the drop. [GitHub issue 297](https://github.com/vrknetha/symphony-forge/issues/297)
- New repositories get the updated hooks and behavior on setup or adoption. Existing repositories get them on the normal upgrade, including the guide refresh. Both use the same item record format.
- RECOVERY owns the source dispatch in `land.py` and proves the shared release selection through real Git in the recovery test. RESUME uses that selection before the existing build or close step. Keep the drop record comparison with the drop logic. Extract only the drop code needed to stay within the module line limit.
- The closest runner coverage is `tests/test_runner_keeps_work_moving.py`. The new runner test owns the upstream upgrade transition. Existing changed-pin tests cover round budgets and accepted owner choices. Keep the legacy rewrite, same-pin behavior, and rejected-hook checks in their current test files.
