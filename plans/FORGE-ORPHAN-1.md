# Forge finds and finishes missing work automatically

4 parts · Risks: deletes known build and test output and removes merged worktrees · New moving parts: local recovery copies and their cleanup records

## What changes for you

- `forge next` shows the same recovered work the background runner sees. The runner picks up work that can proceed without an owner reminder. (Source: the owner's request, 7 Dec 2026)
- After a merge, Forge deletes known build and test output, saves and verifies a recoverable copy of any other uncommitted files or unique commits, and removes the worktree. (Source: the owner's request, 7 Dec 2026)

Design: none (recovery runs automatically within the existing approval, check and merge steps)

## Why

The runner starts from local worktrees with recognized records, while `forge next` can also find some remote fixes with readable records. Work can fall outside both views, and existing cleanup keeps merged folders when it finds unsaved files or unique commits.

## Done when

1. **Previously missed open pull requests, worktrees without pull requests, Forge branches, and start records each appear once in the shared queue.**
2. **The runner resumes or finishes each recovered item through the normal checks and follows the repo’s merge setting.**
3. **A merged item stays in the queue until Forge verifies that any saved work can be recovered and the worktree folder is gone.**
4. **New and adopted repos get this behavior from setup, and existing repos recover work already present on their first eligible runner pass after their local default branch has the upgrade.**
5. **The normal work and read commands can pick up unfinished recovered work using each item's own records.**

## Risks

Deleting known generated output is permanent. A wrongly identified merge or generated file could lose work. Forge checks the merge against the item's history, verifies the copy of any other local work before clearing it, and keeps cleanup pending if either verification or folder removal fails. Recovery copies can contain private files and stay in the local Git directory.

## For the builders

### Done-when details

1. Collect local worktrees, local and published Forge branches, same-repo open pull requests, and published `forge-start` records into one inventory keyed by the item. `forge next` uses it to render an item once, including when it already has a task or fix row. Reuse the open PR read and Git ref and blob readers. Accept `story/`, `task/`, `fix/` and older `forge/` branches only with their matching state and, for stories, plan. Read a PR's exact head when its branch is unavailable. Use a start record only when no newer live state exists and there is no evidence that the work already ended. Check the landed records and exact PR history when needed, including merges older than the board's recent history. A dropped, promoted, or completed item is never restarted from its old start record. A hold, divergent tips, an unreadable record, or an incomplete remote read stays subject to the existing wait or refusal. A branch name or a fork PR alone is insufficient evidence.

   FIND-INVENTORY owns `recovery.py`. Each inventory entry carries the Forge item name, its verified branch and commit, its matching state and plan where applicable, and whether it can be picked up, must wait, or needs cleanup. Confirmed merges with worktrees still on disk qualify for cleanup before a pending record exists. Keep collection separate from pickup so displaying the queue does not create worktrees. Show a planning story without a checkout as waiting for pickup. Show the ordinary approval status after checkout using the existing checks. No part becomes startable from a worktree-less planning row.

   Pin the cleanup contract in FIND-INVENTORY. `recovery.pending_path(top, item)` names one `recovery/<item>/pending.json` under `repo.forge_dir(top)`, using the same item name as the inventory. The record holds `item`, `branch`, `head`, `original_path`, `moved_path` and `saved_copy` (a path relative to the recovery directory, or null when there is no local work to save). The two worktree paths are absolute. `recovery.pending_cleanups(top)` reads and validates these records independently of Git's worktree list. A record supplies one cleanup row keyed by item and takes precedence over that item's build row. Reject malformed or conflicting records for automatic cleanup and keep the files in place. CLEAN writes the record before moving a checkout and clears the record after completion. The saved copy remains available after the record is cleared.

   Test the inventory through `forge next`, covering overlapping sources, items found only from each source, missing and ended work from old start records, and a conflicting source. Extend the existing merged-worktree test to prove a pending record reaches the queue once without a build action, even with no registered worktree. Reuse the Git fixture with a fake GitHub boundary.

2. Replace the runner's local-only list of started work with the shared inventory. A verified unfinished item can resume after the runner's recency window. Keep that window for starting new, unclaimed work. Dispatch plans through the existing plan runner, fixes and parts through `forge land`, and newly found merged worktrees through `doctor.tidy_finished`. Retry pending records from `recovery.pending_cleanups(top)` through `worktree_recovery.finish_pending(top, record)`. Preserve owner approval, task dependencies, developer assignment, active runs, stops, retries, check results and the existing special merge rules. In human-merge repos poll Ready pull requests without invoking merge. In agent-merge repos use the existing merge path after the checks pass. The runner handles recovery on its first eligible pass and when it rescans without requiring `forge next` first.

   Use the real background runner with the existing worker and GitHub fixtures. With old unfinished work already present, wake it through the normal entry point and observe it pick up the same item previously listed with auto-wake off. Cover both merge settings, including a failing check followed by a passing one, one run for overlapping sources, and an already merged item whose cleanup is retried without relaunching a builder. Include a recovered planning branch that reaches the ordinary owner approval boundary.

3. Use the same cleanup for `forge merge` after finalization and for merges found by the runner, `forge next` or `forge doctor --fix`. Match the merged PR or existing landed proof to the item's recorded history. A local branch ahead of the merged head is eligible for recovery. Keep the current protection for the primary or invoking checkout, live or locked worktrees, and closed-without-merge or unproven cases. Use the existing finished-worktree checks and safe move-and-remove path. Only discard known Forge build and test output already covered by a narrow generated-output rule, such as ignored `node_modules` or `.pytest_cache`, and exact generated hooks. Preserve tracked changes, including staged and unstaged edits to `uv.lock`, in the verified copy. For confirmed merges, bypass the `task.worktree_files` lockfile exemption and the doctor's lockfile reset. Keep the existing closed-without-merge rules. Plain `forge doctor` reports dirty or locally advanced merged checkouts without saving, moving or removing them, and keeps its existing cleanup for clean finished folders.

   For a dirty or advanced worktree, save enough Git history to recover its head after the branch is deleted, plus the index and working-tree changes, including ignored and untracked files. Use Git and local files under `repo.forge_dir(top) / "recovery"`. Verify the saved Git history and reconstruction of the index and working files against the source before clearing anything. Include paths, bytes, executable bits and symlinks in that check. Write the pending record before the safe move, recheck the source after moving, clear only verified saved changes and known output, and use normal Git worktree removal.

   CLEAN owns `worktree_recovery.finish_pending(top, record)`. On retry, use the existing checkout protection and cleanup lock. Verify any saved copy again and leave it intact. Retry Git removal only for the recorded checkout if it remains registered at the recorded head and each index or working-tree path matches the verified copy or the clean checkout at that head, apart from known output. Leave unfamiliar state in place. If Git has already unregistered the checkout and left a folder behind, keep the folder and one pending row naming its location. Leave automatic deletion of that folder to follow-up work. Clear the row only once both recorded paths are gone and any saved copy still verifies. Report where Forge saved the work and document how to restore it. Update the shared guide's cleanup and restore instructions, and point the shipped worker brief to that guidance so workers see the new merge behavior and the existing drop rule.

   Prove the public commands remove a cache-only checkout and that the documented restore recovers a locally advanced checkout with staged and unstaged changes, including a changed `uv.lock`, an ignored report and an untracked file. Extend the existing doctor and next tests to distinguish plain doctor's inspection from automatic cleanup and `doctor --fix`. Induce a save or verification failure and a Git removal failure. Prove retry can finish a still-registered checkout and that an unregistered leftover keeps its pending row and original verified copy. Retain the drop, closed-PR and in-use preservation checks.

4. New repos and repos adopting an existing app get recovery from the release installed at setup. Existing repos get it on their first eligible pass after the merged release reaches the local default branch. Use the ordinary runner wake and pin checks, including when the release is already installed. Keep the upgrade command's own fix out of recovered work pickup. Update the shipped guide for setup and the upgrade boundary. Exercise setup in the new-repo runner test and extend the existing installed-release upgrade test with work present before upgrade. Complete the upgrade under its usual merge rule, update the local default branch as the existing test does, and prove the next normal runner pass picks up the earlier work without `forge next` or a new start.

5. Reuse `task.pick_up` for fixes and parts. Both the plan runner and named `forge read` use `story.pick_up_plan(top, key, source)` under the existing `plan-<KEY>.lock`. Recheck the verified source under the lock. Reuse a usable checkout with its edits, check out an existing local branch by name, or create the branch from the verified commit if it is absent. Refuse conflicting tips or an occupied path without resetting either. If the plan already has a valid passing read, retain it at pickup. The approval hook records approval through its existing checkout checks once pickup is complete.

   Test pickup through `forge land` with an original committed edit intact and through named `forge read` on a worktree-less local story branch. Verify the same branch and plan reach the ordinary approval gate.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| FIND-INVENTORY | Find missed work in the queue | The shared inventory, one `forge next` row per recovered item, and the pending-cleanup record and reader. | 1 | src/forge/recovery.py, src/forge/board_facts.py, src/forge/nextstep.py, src/forge/templates/skill.md | tests/test_orphan_discovery.py, tests/test_fix_forge_next_lists_already_merged_fixes_an.py | | yes | |
| FIND-PICKUP | Pick up missed work | Normal work and read commands adopt fixes, parts and plans from verified sources. | 5 | src/forge/task.py, src/forge/land.py, src/forge/planrun.py, src/forge/story.py | tests/test_orphan_pickup.py | FIND-INVENTORY | yes | |
| CLEAN | Save local work before cleanup | One verified save and cleanup path after either kind of merge. Pending cleanup stays visible until the folder is gone. | 3 | src/forge/worktree_recovery.py, src/forge/doctor.py, src/forge/merge.py, src/forge/templates/skill.md, src/forge/templates/brief.md | tests/test_orphan_cleanup.py, tests/test_cleanup_preserves_local_files.py, tests/test_tidy_finished_folders.py, tests/test_doctor_fix.py, tests/test_runner_builds_a_started_fix.py | FIND-INVENTORY | yes | |
| RESUME | Resume recovered work automatically | The runner consumes the shared inventory, finishes work under the repo's merge rules, and recovers earlier work after upgrade. | 2, 4 | src/forge/runner.py, src/forge/templates/skill.md | tests/test_orphan_runner.py, tests/test_upgrade_to_installed_release.py | FIND-PICKUP, CLEAN | yes | |

New moving parts: one local recovery area under Git's Forge directory for saved files, commits and interrupted cleanup records (Done-when 3).

## Notes

- The current split is between `nextstep._report` reading remote state and `runner._local_started` looking for local folders. `task.pick_up` currently fetches a branch, so an item with only a local ref or published start record can be visible in Git and still have no pickup path.
- `doctor.tidy_finished` and `forge merge` currently make separate removal decisions. Replace the duplicate merge decision and keep the existing merge finalization work. The earlier cleanup rule against force-removal still applies. An item whose PR was closed without merge keeps its existing safety rules.
- Use the existing `forge next` output and the current runner. The session-start hook and `forge next --wait` keep their local paths. Keep backups local, with no automatic expiry or upload.
- Keep each part to about 400 changed code lines. Keep `nextstep.py`, `task.py` and `story.py` within the 1,200-line ceiling by replacing or moving existing logic. Use separate story test files with one numbered test per Done-when rule and parameters for variants. Run the focused command tests and both cheap repo checks before ending each build round.

### Choices made while answering notes

- Use one pending record per item and read it alongside Git's worktree list. Git can stop listing a folder that is still on disk. CLEAN owns `doctor.py` so one part controls how cleanup changes files.
- Pick up plans through the named read command or the plan runner under the existing planning lock. Keep the queue free of checkout creation, and take approval after pickup so the existing hook checks the plan on disk.
- Keep verified copies on retry. Retry removal through Git for registered worktrees only, and leave unregistered leftovers visible. Automatically deleting an unregistered folder would add a second removal path.
- Save changed tracked lockfiles with other local work. Plain `forge doctor` reports dirty or advanced merged folders so inspection leaves those files and commits in place.
- Start upgrade recovery once the local default branch pins the new release. Recovery before that point would add a handoff for the already-installed release and change which version can run work.
- Put the cleanup and restore instructions in the shared guide and point the worker brief there so both readers use the same rule.
- Split discovery from pickup so each part fits the size guidance and can prove its own command behavior. Keep the 1,200-line ceiling for the modules already at or near it.
