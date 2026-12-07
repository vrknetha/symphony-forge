# Keep ready work moving through merge and cleanup

3 parts · Risks: branch and folder cleanup after merge · New moving parts: none

## What changes for you

- Forge keeps ready work in its queue until the merge is confirmed and cleanup finishes.
- New and newly adopted repos get this behavior at setup, and existing repos get it on upgrade.

Design: none (the existing background runner handles these waits within the current merge flow)

## Why

Forge gives up after five moves of the default branch, treats GitHub queue waits and built parts waiting for a parent as idle, and stops watching for human merges after 24 hours.

## Done when

1. **A ready item returns to merge order when the default branch keeps moving and merges after its checks pass.**
2. **A pull request in GitHub’s merge queue stays tracked through confirmed merge and cleanup.**
3. **A human merge after more than 24 hours triggers cleanup and wakes built parts waiting for that merge.**
4. **In repos that allow Forge to merge, ready items merge without anyone running forge merge.**

## Risks

Cleanup can delete the merged branch and its local folder. Forge confirms the merge of the
matching pull request first and keeps the existing safeguards for local edits, extra commits,
folders in use, and a remote branch that moved. If a safeguard keeps a folder, Forge reports
why and continues any parts that can now proceed. Waiting for a merge can keep the background
runner active for longer, with more time between status checks.

## For the builders

### Done-when details

1. Keep each merge attempt bounded. When the default branch keeps moving and uses up that
   attempt, hand the item back to the runner through `forge merge` and `forge land`, including
   batch and merge-train callers. Release the slot and return it to normal merge order after a
   delay, without spending a failure retry or marking it merged. Recheck the current default
   branch and the head that will merge. Keep the existing checks for conflicting changes, red
   tests, changed heads, stopped work and revoked merge permission. Extend the command-level
   default-branch movement test to advance a real test repo more than five times, let another
   ready item proceed, and prove the deferred item merges after its final required checks.
2. Check GitHub's structured status for the matching pull request before refreshing its head or
   submitting it again, including one already in the merge queue when Forge first sees it. An
   accepted queue request or confirmed wait to enter the
   queue releases the merge slot and keeps the item under watch. Poll with the runner's backoff,
   including after restart. A temporary read failure keeps the wait. A confirmed removal from the
   queue or closure without merge ends that wait and gives the reason. Keep existing readiness
   and permission checks for submissions. Once GitHub confirms `MERGED`, use the existing
   cleanup path without submitting another merge. Keep recoverable cleanup eligible to retry
   even after the merge appears on the default branch. The command test holds a real test repo's
   pull request in a stubbed GitHub queue, restarts the runner, then confirms the merge and checks
   cleanup, including a retry after GitHub confirms the merge but cleanup fails once. It checks
   that the pending and unreadable states cause no second submission, branch removal or
   dependent release, and that closing or removing the pull request ends the wait.
3. Keep human-merge watches beyond 24 hours and beyond the scan cutoff for newly discovered
   work. Reconstruct a watch on restart from a valid ready record and its pull request, and recover
   a built part waiting on its parent from its existing stack and review state. Such a part stays
   pending without occupying a worker. When the parent merges, refresh the default branch, run
   normal cleanup and send the built part through the existing close path to revalidate it and
   update its pull request without rebuilding it. Honor explicit stops and drops, and end the
   watch if the pull request closes without merging. Replace the 24-hour expiry test with a
   fake-clock test that merges the parent after the cutoff, with a restart and an already built
   dependent. Assert parent cleanup, the child's updated pull request and readiness, and no
   second build. Keep the existing idle-exit test for repos with no work.
4. On a normal runner wake in an agent-merge repo, a valid ready item goes through the existing
   merge path without someone issuing `forge merge`, including work already closed before the
   runner woke. Keep the default-branch merge setting and the existing owner-only exceptions.
   Extend the runner command test to prove it picks up an already-ready item and merges it with
   no manual merge command or extra build. Retain direct merge and human-permission coverage.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| REQUEUE | Keep ready work moving | Define the shared pending outcome at the merge, land and runner boundary. Requeue on repeated default-branch movement and merge ready work automatically where allowed. | 1, 4 | `src/forge/cli.py`, `src/forge/land.py`, `src/forge/merge.py`, `src/forge/runner.py`, `src/forge/templates/skill.md`, `tests/test_merge_rechecks_new_default_commits.py`, `tests/test_runner_moves_approved_work_to_merge.py` | Extend `test_merge_rechecks_new_default_commits.py` and the agent-ready case in `test_runner_moves_approved_work_to_merge.py`. Run `test_merge_ready.py` and `test_land_merged_means_merged.py`. | | Yes | |
| HUMAN | Finish after a human merge | Extend the pending outcome to built parts waiting on a parent. Keep and restore the human merge watch, clean up after confirmation, and resume the waiting parts. | 3 | `src/forge/land.py`, `src/forge/runner.py`, `src/forge/templates/skill.md`, `tests/test_runner_moves_approved_work_to_merge.py` | Replace the 24-hour expiry case in `test_runner_moves_approved_work_to_merge.py`. Run `test_land_respects_stack_order.py`, `test_cleanup_preserves_local_files.py` and `test_runner_ends_when_idle.py`. | REQUEUE | Yes | |
| GITHUB | Follow GitHub's merge queue | Extend the merge watch to GitHub queue status and send confirmed merges to the existing merge cleanup. | 2 | `src/forge/doctor.py`, `src/forge/github.py`, `src/forge/land.py`, `src/forge/merge.py`, `src/forge/runner.py`, `src/forge/templates/skill.md`, `tests/test_merge_queue_wait.py` | Add `test_merge_queue_wait.py` through `forge land` and the background runner. Run `test_land_merged_means_merged.py`, `test_cleanup_preserves_local_files.py` and `test_runner_moves_approved_work_to_merge.py`. | HUMAN | Yes | |

New moving parts: none

## Notes

- REQUEUE owns the shared pending outcome and the command test that crosses from land to the
  runner. HUMAN adds the long-lived watch and built-parent wait to that handoff. GITHUB reuses
  the watch for queue status and cleanup. The split keeps the three test setups in separate
  parts of about 400 changed lines each. Keep the existing module size limits in mind when
  extending land and the runner.
- Use the existing runner, ready records, Git refs and pull requests. Setup and upgrade use
  the released commands and shipping guide through the normal init, adoption and sync paths.
  The change needs no new setting or record conversion.
- GitHub queue coverage applies to repos that already use the queue and run their required
  checks for `merge_group`. Use the queue's structured state, such as `isInMergeQueue` and
  `mergeQueueEntry`, and use GitHub's confirmed pull request state for cleanup. GitHub owns the
  queued merge commit, so cleanup must work without Forge's merge trailers. Coordinate the merge
  finalizer and doctor cleanup so a local folder can still supply any information the finalizer
  needs, even if merge permission changes while GitHub holds the pull request. Keep the existing
  finished-story handling when the outcome is absent. Use the normal queue rules without admin
  bypass. [GitHub queue setup and checks](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue), [GitHub pull request fields](https://docs.github.com/en/graphql/reference/pulls#pullrequest), [GitHub CLI merge behavior](https://cli.github.com/manual/gh_pr_merge).
- For the late human merge test, use the real stack start and close commands with the runner
  paused while preparing the child. The child must have a clean review before the parent merges.
  Run far enough past the scan cutoff to exercise recovery of both existing waits. Use the
  existing clock fixture and GitHub stub. The queue test proves Forge's response to GitHub's
  states at the command boundary with a stubbed GitHub, and checks real Git and worktree effects.
- In each builder round, run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`. Name the exact tests for the covered items in the part's `Proof list`.

### Choices made while answering notes

- Kept the planned scope because the first round recorded only a review status update.
