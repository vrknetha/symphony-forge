# Check ready pull requests together before merging

4 parts · Risks: none · New moving parts: one temporary Git branch per batch

## What changes for you

- The runner automatically groups ready pull requests that merge cleanly into one combined automated check in GitHub Actions (CI) and follows the repo’s existing merge permissions. (Source: your request of 12 Dec 2026)
- A clean catch-up reuses passing checks when the default branch changed only unrelated files and the repo allows it. (Source: your request of 12 Dec 2026)

Design: none (the runner works in the background and the steps for reviewing and merging stay the same)

## Why

The runner starts ready items one at a time, so each merge can move the default branch and make waiting pull requests run CI again. Naming several items together still checks each separately. That costs time and can miss a problem that appears only when the changes run together.

## Done when

1. **First, trace two ready pull requests through the runner and record which commits CI checks on the direct merge path and the GitHub merge queue path.**
2. **Two or more compatible ready pull requests share one combined CI run, and a failed combined check blocks the batch from merging.**
3. **A clean catch-up with only unrelated incoming changes reuses passing checks. Overlapping files, shared config, lockfiles, workflows, templates, and branch rules that require fresh checks trigger a new CI run.**
4. **Forge uses the same behavior in its own repo. New clients receive it at setup or adoption, and existing clients receive it automatically on upgrade, across macOS, Linux, and Windows.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Before changing behavior, start two ready fixes from the same default commit in the runner fixture. Follow both through land and merge with the queue off and on. Record the sequence in the trace test and the observed calls and commit relationships in its pull request. Distinguish the reviewed head, the pull request event’s test checkout, the commit whose checks Forge waits for, any refreshed head after the first squash and the head submitted to GitHub. Follow queue admission through the generated workflow’s merge-group base and checkout. Identify who chooses group membership. Label simulated events and use distinct commits so the test can detect a wrong checkout.

2. Before reserving items require `test_place = "ci"`, `tests` in `checks` and the batch push trigger in the fetched `origin/<default>:.github/workflows/forge.yml`. Otherwise use the ordinary individual path until the workflow lands. A local or proposed workflow cannot enable batching.

   Take eligible ready items for the same target in land order. Respect locks, stops, dependencies, pending work, review receipts and merge authority. Keep an incompatible change out without losing a compatible pair. Unreserved single items keep their normal path. Human-only items stay ready for the human. Leave already queued heads alone.

   CI owns the shared contract. Publish a clean combination of the fetched default and ordered ready heads on a unique temporary branch under `forge-batch/`. A push there starts one run of the generated Forge workflow testing the combined checkout with the configured setup and groups. For non-deletion batch pushes use the generated tests job even with a custom `full_suite_workflow`. Check out the event commit, resolve origin’s default branch and run `forge test --full` with the full command’s group count and list, including fixed splits. Cover single and matrix variants. Bypass docs, record and parent reuse shortcuts. In `fullrun.py` accept a generated batch push only under `refs/heads/forge-batch/` with a clean checkout matching `GITHUB_SHA`. Reject a mismatch. Preserve grouped execution and require every expected group to pass. Keep ordinary pushes and default-branch status reporting unaffected. Verify the producer and workflow agree on the ref, commit and successful test jobs. Clean up only the temporary ref created for this run.

   RUNNER reserves all members before launching the check. Wait for success from that workflow on that exact ref and commit before the first direct merge or queue admission. Failed, cancelled, missing or stale results authorize none. Never fall through to individual merges on failure. Recheck heads, permissions and target before acting. Accept the expected results of the batch’s own ordered merges. Rebuild the remaining combination if outside changes invalidate it.

   Save a failed set’s target commit and ordered (item, head) pairs together in the existing locked `runner.json` state. Compare each held set with the fetched target and current member heads before individual parking or singleton selection. An unchanged failure stays held across wakes and restarts without another push. Keep the existing retry action for transient results. When any head or the target changes, reconsider the entire set together, waiting for all remaining members to be eligible. Replace the saved signature on another failure and clear it on success. Respect independent owner stops throughout.

   After success preserve per-item land checks, expected heads, outcomes and cleanup after confirmed merge. GitHub controls its queue groups and required runs. Checking the set before admission protects all members even if GitHub separates them. Exercise two individually green changes that fail together, then a corrected set, on both paths. Count combined runs and observe merge or enqueue calls, including a changed head during the wait.

3. Extend the existing direct-merge reuse decision in `merge.py`. Keep the original passing head without a push only when the merge is clean, incoming files are independent and branch rules permit it. Compare both sides from their common base on every default move. Preserve related-test and import checks. Include shared templates even when the pull request edits another file. Exercise a clean overlap, shared settings, locks, workflows, templates and strict protection in the existing parameterized command case. Require a fresh checked head before merge and no merge on a failed refresh. Keep local retests, queue checks and late permission changes intact. Apply this rule between batch members too.

4. Ship through the installed runner and existing workflow generator. Verify Forge’s checked-in workflow matches sync. Check fresh init and adoption output and extend the single earlier-to-installed upgrade check for automatic delivery. No manual setting, command or record conversion. In `.github/workflows/forge-next.yml`, add the changed production modules and runner and catch-up test files to the pull request paths. In the existing `installed-forge` matrix run `uv run --frozen --python 3.11 pytest -q` with explicit test selectors for the direct and queued batch cases and the parameterized independent catch-up case on Linux, macOS and Windows. Verify all three execute the cases without skips. Keep local-test repos on their current path.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| TRACE | Follow two ready changes | The trace identifies what CI tests and what Forge submits on both paths. | 1 | `tests/test_runner_moves_approved_work_to_merge.py`, `tests/test_testplace_workflow.py` | Trace two ready fixes with the runner fixture and compare recorded calls with the generated checkout case. | — | no | |
| REUSE | Avoid an unnecessary catch-up | An unrelated move keeps the passing head. A shared input or required refresh gets new checks. | 3 | `src/forge/merge.py`, `tests/test_merge_skips_ci_without_overlap.py` | Extend the independent catch-up command case. Run the repeated default move and local retest cases. | TRACE | yes | |
| CI | Test one combined commit | Forge and clients run the grouped full suite once per combined push. | 2, 4 | `src/forge/merge_batch.py`, `src/forge/prcheck.py`, `src/forge/fullrun.py`, `.github/workflows/forge.yml`, `tests/test_testplace_workflow.py`, `tests/test_merge_batch.py`, `tests/test_live_adopt.py`, `tests/test_upgrade_to_installed_release.py` | Push two real fixture heads together and exercise the emitted workflow against their combined tree. Check differing fast and full splits, a custom full workflow, a single group, a mismatched checkout and a failed group. Compare sync, fresh setup, adoption and installed upgrade output. | TRACE, FORGE-COMPANIONS-1/CHECKS | no | |
| RUNNER | Hold merges for the shared result | The runner groups compatible changes automatically. A failed check blocks every member. A pass preserves the repo’s merge rules. | 2, 3, 4 | `src/forge/runner.py`, `src/forge/runner_batch.py`, `src/forge/stops.py`, `.github/workflows/forge-next.yml`, `tests/test_runner_moves_approved_work_to_merge.py`, `tests/test_train_land_all.py` | Run the two-fix failure and recovery through direct and queued runner cases on all three systems. Verify no rerun or merge after wake and restart, then one combined retry after changing only one head or only the target. Verify individual progress without a batch push before the upgrade lands and with custom checks lacking `tests`. Enable batching once the trigger lands. Count refresh pushes after the first merge and verify human-only, singleton and incompatible items. Run named-land and queue-removal regressions. | CI, REUSE, FORGE-LANDOUTCOME-1/RESULT | yes | |

New moving parts: One temporary Git branch per batch gives CI the combined commit to test before any member merges (2).

## Notes

- TRACE goes first. Keep its record of the original behavior when updating runner assertions. Reuse real Git fixtures and the GitHub stub in `test_queue_land_all.py`. Avoid a second scheduler and draft pull requests.
- CI owns the branch lifecycle and check result interface in `merge_batch.py`. Exercise the callable, ordered inputs, tested commit and result in a subprocess in the producer-to-workflow test. RUNNER consumes it and owns selection and per-item scheduling.
- TRACE and REUSE avoid all listed active edits. CI waits for the companion workflow changes. RUNNER waits for land outcomes and uses their per-item reporting. Use existing GitHub, checks and land interfaces. No shared fixture, coordinator guide or operator step changes.
- Estimated hand-edited production files and new test lines respectively are TRACE 0 and 80, REUSE 1 and 40, CI 3 and 175, RUNNER 4 and 220. Count the hand-edited platform workflow and exclude the generated Forge workflow. Aim for under 400 changed production lines each. Share the two-change setup and vary the GitHub responses.

### Choices made while answering notes

- Use the full test command in the tests job because it expands group settings even when a separate workflow handles default-branch runs. Restrict the checkout exception to the exact batch push so unrelated runs keep their safeguards.
- Extend the existing three-system job with named cases because its current filters and commands miss these changes.
- Check the fetched workflow before reserving items so upgrades and custom checks can keep merging individually. Once reserved, missing results cannot authorize a merge.
- Hold failed members together in the runner’s existing state because a restart loses a temporary pause and separate stops strand the unchanged partner. A change to either side invalidates the combined result.
- Use a subprocess for the producer test so it can run before runner integration without importing production code in the test module.
