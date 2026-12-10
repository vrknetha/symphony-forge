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

1. Reuse the runner’s scan and bounded merge polling. Before rejecting a repository for its older local default pin, look for the generated upgrade fix for the installed release. Keep the installed runner pending while that fix’s existing `land-<item>.lock` is held, with the same time limit used for merge polling. The upgrade command still owns the fix. Once the lock is free, watch its open pull request or recognize the merge from the fetched default pin if it already landed. End the wait when the fix has no pull request after the lock is released, the pull request closes without a merge, or the polling limit expires. Use the usual retry for a failed fetch or GitHub read. The stale local pin permits watching the upgrade and recovering eligible work once it lands. The existing rules still govern other runner work.

   When this release runs the upgrade command, wake or nudge the installed runner through the existing `forge lanes` path after the upgrade close attempt releases the fix lock. Keep the upgrade’s suppression of wakes from the old process and its sync and close steps. Remove only that temporary suppression from the wake command’s environment and honor a caller’s `FORGE_NO_RUNNER`. Let the runner check the actual pull request and fetched pin, since close can fail after opening the pull request. The lock wait also covers earlier upgrade commands that wake the new runner before sync and have no wake after close.

   Use the release selection in detail 2 for each eligible item. Merge the fetched default branch before the next recorded build or close step, even for a built branch with no pull request or one GitHub reports as clean. Use the existing merge and conflict handling and carry forward the rules for review and test evidence, round budgets, and who can merge.

   Use the runner’s current eligibility rules for open fixes and approved, started tasks. Check explicit stops, owner questions, pending rounds and merge waits before reconsidering a parked item. Only lift a notice whose saved reason and next step match the old close refusal and whose branch now qualifies for recovery. When the runner takes the item, use `stops.lift` with `keep_stop=True` and the matched notice signature. If the merge conflicts, use the existing conflict instructions and park the new notice without retrying the conflict on the next scan.

   Start with an open fix parked on the old version refusal and an open task ready for its next build. Run the published v1.2.56 `forge upgrade` command with the installed-release fixture. Hold sync at the existing test seam so the new runner scans before the pull request exists. Verify neither branch takes the upgrade while the pull request is open. Merge upstream with real Git and the GitHub fixture while the local default checkout still has the old pin. Verify both branches contain the upstream commit and take their expected next step under the installed release with no manual work or close. Include a stopped control. In a conflict case, keep the fix’s head and record unchanged, show the new conflict notice in place of the old one, and verify a later scan does not attempt the merge again.

   Extend the upgrade runner test to verify both the wake of an idle installed runner and the nudge of an active one after close. Include a case with the caller’s suppression set. Update the direct close test to use a built fix with no pull request. Verify close from a stale default checkout merges the newer fetched default before running checks, without starting the old Forge.

2. Put the shared release selection in `src/forge/recovery.py` as `select_release`. It takes the repository and named item, reads the item’s committed `forge.toml` pin, and selects the installed release only when the item pins an older one. For `work`, named `land`, and `close`, fetch `origin/<default>` before comparing pins and require its committed pin to match the installed release. Reuse a fetch already done for the command. Keep ordinary error handling if the fetch fails. `fix drop` can use the installed release for an older fix without merging the default branch. Leave normal pin routing for other commands, batch land, `close --show`, and restoring a dropped fix.

   RECOVERY owns the selector and common dispatch. Select before loading local settings or forwarding to source checkout code, and retain the selection across `check_pin` and source dispatch even if the calling checkout is stale or work preparation reports a conflict. Carry the selected version in `FORGE_RECOVERY_RELEASE` only for the recovery command and its Git subprocesses so the shared pre-commit and pre-push shims use that release, including in a Forge source checkout. Keep the client’s existing hook order and refusals and preserve its local settings file byte for byte. RESUME uses that dispatch for named land and close when it adds their refresh step.

   Use real Git hooks and an older release fixture that rejects the same settings. Prove that work merges the default branch and reaches the builder, and drop commits and publishes its intended record. Run work from the stale default checkout and exercise a client hook and the Forge source dispatch that would otherwise select the older code.

3. Accept a retry only when the index contains a single content change to the fix record and the worktree has no unrelated edits. Compare the staged record with the drop that Forge would make from the committed fix record, including the previous status, requested reason, pull request and new drop step. Reuse the staged author and times after validating those fields, and preserve every other field. Refuse a mismatch, extra staged or unstaged changes, untracked files, and an upstream change that makes the record stale. Keep the existing allowance for an unstaged legacy size-stop rewrite and the checks for busy, merged and stacked fixes. Commit and publish the accepted record once, then use the normal pull request close and worktree cleanup.

   Make a real commit hook fail after Forge stages the record. Retry with a different reason, an extra staged change, and an unrelated unstaged or untracked edit. Each must refuse without changing the index, branch or pull request. With only the matching change staged, the original command commits the same record, publishes it and closes the pull request.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RECOVERY | Recover older work and retry a drop | Share release selection for recovery. Keep local settings and hooks in use. Retry a drop from its matching staged record. Update the coordinator guide. | 2, 3 | `src/forge/recovery.py`, `src/forge/cli.py`, `src/forge/repo.py`, `src/forge/land.py`, `src/forge/worker.py`, `src/forge/githooks.py`, `src/forge/sync.py`, `src/forge/task.py`, `src/forge/fix_drop.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_old_branches_explain_their_forge_pin.py`, `tests/test_fix_drop.py` | `tests/test_old_branches_explain_their_forge_pin.py::test_2_recovery_uses_installed_forge_with_current_local_settings`, `tests/test_fix_drop.py::test_7_fix_drop_retries_only_the_matching_staged_record` | none | no | |
| RESUME | Continue open work after an upgrade | Refresh eligible branches through named land and close when the upgrade merges. Update the coordinator guide and worker brief. | 1 | `src/forge/runner.py`, `src/forge/stops.py`, `src/forge/upgrade.py`, `src/forge/recovery.py`, `src/forge/cli.py`, `src/forge/land.py`, `src/forge/close.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `src/forge/templates/brief.md`, `tests/test_runner_resumes_after_upgrade.py`, `tests/test_upgrade_pauses_the_runner.py`, `tests/test_close_incoming_release.py` | `tests/test_runner_resumes_after_upgrade.py::test_1_runner_resumes_open_work_after_upgrade_merges`, `tests/test_upgrade_pauses_the_runner.py::test_1_upgrade_waits_and_then_releases_ready_work`, `tests/test_close_incoming_release.py::test_1_close_merges_the_newer_default_before_checks` | RECOVERY | no | |

New moving parts: none

## Notes

- The issue records an older fix rejecting newer `forge.local.toml` settings, including `reviews = "claude"` and an Antigravity grill model. The failed drop had already staged its record, so retrying hit the dirty-worktree check. The reporter set the staged record aside, moved the local settings file temporarily, and completed the drop. [GitHub issue 297](https://github.com/vrknetha/symphony-forge/issues/297)
- New repositories get the updated hooks and behavior on setup or adoption. Existing repositories get them on the normal upgrade, including the guide refresh. Both use the same item record format.
- RECOVERY owns the shared release selector and source dispatch. Keep selection and fetch logic in `recovery.py` so `repo.py` needs only the dispatch change and stays within 1,200 lines. RESUME activates named land and close in the shared dispatch after adding their refresh step. Keep the drop record comparison with the drop logic. Extract only the drop code needed to stay within the module line limit.
- RESUME documents automatic resume and updates the old manual close advice in the coordinator guide and both synced host copies. Keep the guidance to merge `origin/<default>` into the branch for commands that still use ordinary pin handling. Update the worker brief in the same part.
- The closest runner coverage is `tests/test_runner_keeps_work_moving.py`. The new runner test owns the upstream upgrade transition. Existing changed-pin tests cover round budgets and accepted owner choices. Keep the legacy rewrite, same-pin behavior, and rejected-hook checks in their current test files.

### Choices made while answering notes

- Use one release selector for work, drop, named land and close. Shared selection keeps a stale checkout from sending recovery back to the old release. For commands that merge, require a fetched default pin equal to the installed release so Forge uses the rules the repository has adopted. Let drop finish on its own branch because it publishes a drop record and needs no merge. Keep ordinary routing for batch land, viewing saved reviews, restoring dropped fixes, and other commands because they are outside this repair.
- Carry the selected version through the recovery command and its Git hooks so source worktrees cannot switch it back to their own code. Keep the existing client hooks and their right to refuse. Put the logic in a small module to stay within the existing line limit.
- Update the shared coordinator guide and its synced host copies in RESUME because people first get automatic refresh with that part.
- Lift only the old close-version notice when an eligible item is taken. That lets Forge report a replacement conflict even when the branch has the same head and record. Keep explicit stops and handle a real conflict as a stop for the owner because another attempt against the same branch will hit the same conflict.
- Use the upgrade fix’s existing lock and bounded polling to keep the installed runner alive through earlier releases’ sync and close. After the lock is released, use the pull request and fetched pin to tell whether the upgrade can still merge. The updated command also nudges the installed runner after close because its own temporary suppression would otherwise silence that wake. Honor a caller’s suppression and leave merge authority with the current rules.
