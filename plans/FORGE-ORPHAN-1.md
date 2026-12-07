# Forge finds and finishes missing work automatically

3 parts · Risks: deletes known build and test output and removes merged worktrees · New moving parts: local recovery copies and their cleanup records

## What changes for you

- `forge next` shows the same recovered work the background runner sees. The runner picks up work that can proceed without an owner reminder. (Source: the owner's request, 7 Dec 2026)
- After a merge, Forge deletes known build and test output, saves and verifies a recoverable copy of any other uncommitted files or unique commits, and removes the worktree. (Source: the owner's request, 7 Dec 2026)

Design: none (recovery runs automatically within the existing approval, check and merge steps)

## Why

The runner starts from local worktrees with recognized records, while `forge next` can also find some remote fixes with readable records. Work can fall outside both views, and existing cleanup keeps merged folders when it finds unsaved files or unique commits.

## Done when

1. **Open pull requests, worktrees without pull requests, Forge branches, and start records that were previously missed each appear once in the shared queue and are adopted using their own .factory records.**
2. **The runner resumes or finishes each recovered item through the normal checks and follows the repo’s merge setting.**
3. **A merged item stays in the queue until Forge verifies that any saved work can be recovered and the worktree folder is gone.**
4. **New and adopted repos get this behavior from setup, and existing repos recover work already present when they upgrade.**

## Risks

Deleting known generated output is permanent. A wrongly identified merge or generated file could lose work. Forge checks the merge against the item's history, verifies the copy of any other local work before clearing it, and keeps cleanup pending if either verification or folder removal fails. Recovery copies can contain private files and stay in the local Git directory.

## For the builders

### Done-when details

1. Collect local worktrees, local and published Forge branches, same-repo open pull requests, and published `forge-start` records into one inventory keyed by the item. `forge next` uses it to render an item once, including when it already has a task or fix row. Reuse the open PR read and Git ref and blob readers. Accept `story/`, `task/`, `fix/` and older `forge/` branches only with their matching state and, for stories, plan. Read a PR's exact head when its branch is unavailable. Keep a usable local worktree and its edits, or make a worktree from the verified ref without resetting an existing branch. Use a start record only when no newer live state exists and there is no evidence that the work already ended. Check the landed records and exact PR history when needed, including merges older than the board's recent history. A dropped, promoted, or completed item is never restarted from its old start record. A hold, divergent tips, an unreadable record, or an incomplete remote read stays subject to the existing wait or refusal. A branch name or a fork PR alone is insufficient evidence.

   Reuse `task.pick_up` for fixes and parts and the story checkout helper inside the existing planning lock for plans. Name the shared inventory's item identity, verified source and disposition in this part. Keep collection separate from pickup so displaying the queue does not create worktrees. Include a command test that lists overlapping sources once, lists items found only from each source, and lands an item from its recovered record with the original branch and a committed edit intact. Exercise old start records for missing and ended work and a conflicting source. Use the existing merged-worktree test to prove that the pending-cleanup disposition reaches `forge next` without offering to build. Reuse the Git fixture with a fake GitHub boundary.

2. Replace the runner's local-only list of started work with the shared inventory. A verified unfinished item can resume after the runner's recency window. Keep that window for starting new, unclaimed work. Dispatch plans through the existing plan runner, fixes and parts through `forge land`, and already merged items through cleanup. Preserve owner approval, task dependencies, developer assignment, active runs, stops, retries, check results and the existing special merge rules. In human-merge repos poll Ready pull requests without invoking merge. In agent-merge repos use the existing merge path after the checks pass. The runner handles recovery on its first eligible pass and when it rescans; the owner does not have to run `forge next` first.

   Use the real background runner with the existing worker and GitHub fixtures. With old unfinished work already present, wake it through the normal entry point and observe it pick up the same item previously listed with auto-wake off. Cover both merge settings, including a failing check followed by a passing one, one run for overlapping sources, and an already merged item whose cleanup is retried without relaunching a builder. Include a recovered planning branch that reaches the ordinary owner approval boundary.

3. Use the same cleanup for `forge merge` after finalization and for merges found by the runner or `forge next`. Match the merged PR or existing landed proof to the item's recorded history. A local branch ahead of the merged head is eligible for recovery. Keep the current protection for the primary or invoking checkout, live or locked worktrees, and closed-without-merge or unproven cases. Use the existing finished-worktree checks and safe move-and-remove path. Only discard known Forge build and test output already covered by a narrow generated-output rule, such as ignored `node_modules` or `.pytest_cache`, and exact generated hooks. An ignore rule by itself, a tracked change or a changed lockfile does not make a path disposable.

   For a dirty or advanced worktree, save enough Git history to recover its head after the branch is deleted, plus the index and working-tree changes, including ignored and untracked files. Use Git and local files under `repo.forge_dir(top) / "recovery"`. Verify the saved Git history and reconstruction of the index and working files against the source before clearing anything. Include paths, bytes, executable bits and symlinks in that check. Write the recovery record with both paths before the safe move, recheck the source after moving, clear only verified saved changes and known output, and use normal Git worktree removal. Keep the record and a single pending queue row on failure, including if Git unregisters the worktree before its folder is gone. Reuse the verified copy on retry if the source has not changed. Complete cleanup only after checking that the actual worktree folder is gone. Report where Forge saved the work and document how to restore it.

   Prove the public commands remove a cache-only checkout and that the documented restore recovers a locally advanced checkout with staged and unstaged changes, an ignored report, and an untracked file. Induce a save or verification failure and a removal failure at the filesystem or Git boundary, then check that the item remains listed and a later run can finish it. Update the existing checks that expect confirmed merged dirty folders to stay. Retain the drop, closed-PR and in-use preservation checks.

4. New repos and repos adopting an existing app get recovery from the release installed at setup. Existing repos get it on their first eligible runner pass after upgrading, with no new setting or rewrite of their existing records. Reuse the setup and upgrade wake paths, including the path where the release is already installed. Keep the upgrade command's own fix out of general runner pickup while upgrade owns it. Use the runner's existing merge polling and release handoff so the recovery pass sees the merged pin even if the local default branch has yet to be pulled. Update the shipped guide for setup, upgrade, recovery status and the local restore procedure. Exercise setup in the new-repo runner test and extend the existing installed-release upgrade test with work present before upgrade. Complete the upgrade under its usual merge rule and prove that old work is recovered without a manual `forge next` or a new start.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| FIND | Find and pick up missed work | The shared inventory, one `forge next` row per recovered item, and pickup from its verified record through the normal work commands. Establishes the pending-cleanup row interface using the existing merged-worktree evidence. | 1 | src/forge/recovery.py, src/forge/board_facts.py, src/forge/nextstep.py, src/forge/task.py, src/forge/land.py, src/forge/planrun.py, src/forge/doctor.py, src/forge/templates/skill.md | tests/test_orphan_discovery.py, tests/test_fix_forge_next_lists_already_merged_fixes_an.py | | yes | |
| CLEAN | Save local work before cleanup | One verified save and cleanup path after either kind of merge. Pending cleanup stays visible through FIND's queue interface until the folder is gone. | 3 | src/forge/worktree_recovery.py, src/forge/doctor.py, src/forge/merge.py, src/forge/templates/skill.md | tests/test_orphan_cleanup.py, tests/test_cleanup_preserves_local_files.py, tests/test_tidy_finished_folders.py, tests/test_doctor_fix.py, tests/test_runner_builds_a_started_fix.py | FIND | yes | |
| RESUME | Resume recovered work automatically | The runner consumes the shared inventory, finishes work under the repo's merge rules, and recovers earlier work after upgrade. | 2, 4 | src/forge/runner.py, src/forge/upgrade.py, src/forge/repo.py, src/forge/templates/skill.md | tests/test_orphan_runner.py, tests/test_upgrade_to_installed_release.py | FIND, CLEAN | yes | |

New moving parts: one local recovery area under Git's Forge directory for saved files, commits and interrupted cleanup records (Done-when 3).

## Notes

- The current split is between `nextstep._report` reading remote state and `runner._local_started` looking for local folders. `task.pick_up` currently fetches a branch, so an item with only a local ref or published start record can be visible in Git and still have no pickup path.
- `doctor.tidy_finished` and `forge merge` currently make separate removal decisions. Replace the duplicate merge decision and keep the existing merge finalization work. The earlier cleanup rule against force-removal still applies. An item whose PR was closed without merge keeps its existing safety rules.
- Use the existing `forge next` output and the current runner. The session-start hook and `forge next --wait` keep their local paths. Keep backups local, with no automatic expiry or upload.
- Keep each part to about 400 changed code lines. Keep `nextstep.py` and `task.py` within the 1,200-line ceiling by replacing or moving existing logic. Use separate story test files with one numbered test per Done-when rule and parameters for variants. Run the focused command tests and both cheap repo checks before ending each build round.
