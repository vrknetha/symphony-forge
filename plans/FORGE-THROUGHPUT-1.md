# Faster client repo merges, CI runs, and build boxes

3 parts · Risks: none · New moving parts: none

## What changes for you

- Ready pull requests and merge batches that unblock the most waiting child tasks merge first, while still respecting explicit owner order and breaking ties by age.
- Generated multi-group CI workflows collapse to a single lightweight result job when earlier test results are proven reusable, preserving required check names and carrying failures through as failures.
- Remote SSH build boxes receive incremental Git bundles when the remote clone shares a verified common default-branch ancestor, falling back to a full bundle otherwise.
- New client repos receive the updated CI workflow on setup, and existing client repos receive it on upgrade.

Design: none (no new screen or changed flow; internal merge ordering, generated CI workflow execution, and SSH bundle transfer only).

## Why

Client-repo delivery is slowed down by merges that do not prioritize unblocking waiting work, CI matrices that spin up full runner groups even when earlier test results can be reused, and SSH build boxes that upload full Git bundles on every round.

## Done when

1. **Ready pull requests and batch candidates are ordered by explicit owner order, then by how many eligible waiting children they unblock, then by age.**
2. **Multi-group CI workflows run a single lightweight result job when test results are reusable, keeping required check names intact and failing whenever reused results failed.**
3. **SSH build box rounds send incremental Git bundles when the remote default-branch commit is a verified common ancestor and fall back cleanly to a full bundle when it is not.**
4. **New and upgraded client repos get the updated CI workflow template and pass verification.**

## Risks

Risks: none

## For the builders

### Done-when details

1. In `src/forge/runner_batch.py`, add an ordering helper (for example `order_ready(top, items, local)`) used by both `runner_batch.select()` (replacing the age-only sort of `candidates`) and `src/forge/runner.py` when ordering `merge_ready` items. Sort key order:
   - Explicit owner order first: items with `*` (value `True`) in `workqueue._saved(top)` (`forge.queueOrder`) appear first in their saved order; unstarred entries are not explicit owner order and fall through to the unblock count and age rules.
   - Eligible waiting children unblocked (descending): read local plans and merge state without GitHub calls, reusing `story.landed_ref`, `story.stories_here`, `board._blob_texts`, `work_queue.read_plan`, `plan_scope.after_parts`, and `task.waits_for` (the same data source as `machine._unblocks`). Count distinct unstarted, unmerged parts in unfinished approved stories whose remaining unmerged prerequisites equal `{item}` (i.e., merging `item` directly unblocks them).
   - Age (ascending): `land.land_order(local[item][1], item)` (commit timestamp ascending, then item name ascending).
   - Edge cases: keep existing fallback behavior when an item has no waiting children, when `forge.queueOrder` has unstarred historical entries alongside newly ready items, and when a waiting child waits on two unmerged prerequisites (it is not counted as directly unblocked by either alone). Keep `src/forge/runner.py` at or under 1,200 lines (currently 1,198 lines — replace the inline sort expression rather than adding lines). Prove all three priority tiers, ties, unstarred queue entries, and two-blocker waiting children in `tests/test_runner_batch_order.py`.

2. In `src/forge/prcheck.py` (`WORKFLOW`), skip the `tests` matrix job on `pull_request` when `needs.docs-check.outputs.reuse == 'true'` (`&& needs.docs-check.outputs.reuse != 'true'`), keeping `push` (`forge-batch/**`) and `merge_group` behavior unchanged. In `tests-passed` (keeping its required job check name `name: ${{ (<test-event>) && 'tests' || 'Pull request tests inactive' }}`), wire `REUSE: ${{ needs.docs-check.outputs.reuse }}` and `PARENT_CONCLUSION: ${{ needs.docs-check.outputs.parent-conclusion }}`, and update the bash gate so it passes only when `DOCS_CHECK = success` and one of:
   - `TEST_GROUP_RESULT = success`
   - `DOCS_ONLY = true` and `TEST_GROUP_RESULT = skipped`
   - `REUSE = true`, `PARENT_CONCLUSION = success`, and `TEST_GROUP_RESULT = skipped`
   Any other combination — including `REUSE = true` with `PARENT_CONCLUSION = failure`, empty, or unexpected, or `TEST_GROUP_RESULT = cancelled`/`failure` — must fail closed. Update `src/forge/pr_database.py` (`apply_workflow`) so its exact string replacement on `tests-passed` matches the updated `WORKFLOW` line and preserves both the reuse rule and the database job gate. Do not change `src/forge/templates/review-tests.py` (it already returns `reuse=false` on `GITHUB_RUN_ATTEMPT > 1`, so reruns execute the matrix). Single-group workflows (`groups == shared_groups == 1`) remain a single `tests` job. Keep `src/forge/prcheck.py` at or under 1,200 lines (currently 1,188 lines). Prove skipped matrix + green gate on `reuse=true`/`parent-conclusion=success`, skipped matrix + failing gate on `reuse=true`/`parent-conclusion=failure` or missing/unknown conclusion, active matrix on `reuse=false` or `GITHUB_RUN_ATTEMPT > 1`, and database-workflow compatibility in `tests/test_record_only_failed_results.py`, `tests/test_docs_only_runner_allocation.py`, `tests/test_fix_gate_on_split_checks.py`, and `tests/test_pr_database_tests.py`.

3. In `src/forge/box_ssh_rounds.py` (`prepare`), probe the remote clone's default-branch ref (`git -C "$clone" rev-parse --verify -q "$base^{commit}"`) before building the bundle so the commit reflects the current remote state even after waiting for capacity. Use an incremental bundle (`git bundle create input.bundle HEAD <base> ^<remote_tip>`) only when `remote_tip` is a valid hex commit ID, exists locally as a commit (`git cat-file -e`), is an ancestor of `base` (`git merge-base --is-ancestor <remote_tip> <base>`), and leaves non-empty work beyond `remote_tip` (so `git bundle create` does not refuse an empty bundle when `HEAD` and `base` are both reachable from `remote_tip`). When using an incremental bundle, preserve the remote filename `input.bundle` (existing SSH test fixtures match on it), resolve `base_tip` from local `base` (`rev-parse`) when `base == remote_tip` (since `bundle list-heads` omits excluded refs), and verify/fetch cleanly on the remote; if probing fails, `remote_tip` is missing/invalid/non-ancestor/empty-delta, or fetching the incremental bundle fails on the remote, fall back cleanly to sending a full bundle (`HEAD <base>`). Prove incremental bundle creation and transfer when the remote shares a verified ancestor, and clean fallback to a full bundle for missing ref, unknown/non-ancestor commit, equal-tip/empty-delta case, and failed incremental fetch in `tests/test_ssh_build_round.py` (sharing `_task` and SSH host fixtures).

4. Both `forge init` (new client repos) and `forge upgrade` / `forge sync` (existing client repos) generate `.github/workflows/forge.yml` from `prcheck.WORKFLOW` (plus `pr_database.apply_workflow` when `.forge/database-tests.toml` is present) with its SHA-256 digest marker. No extra migration or record conversion is needed. Verify new-repo generation and earlier-to-installed upgrade workflow output via `tests/test_upgrade_to_installed_release.py` and `tests/test_record_only_failed_results.py`, and confirm `forge.yml` keeps required check names intact.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| MERGES | Order ready merges and batches | Order ready pull requests and batch candidates by explicit owner order, then directly unblocked waiting children, then age | 1 | `src/forge/runner_batch.py`, `src/forge/runner.py` | `tests/test_runner_batch_order.py` | none | no | |
| CI-REUSE | Collapse CI matrix on reuse | Skip the multi-group `tests` matrix when `docs-check` proves reuse, fail closed in `tests-passed` (named `tests`), keep DB workflow in sync, and ship via init/upgrade/sync | 2, 4 | `src/forge/prcheck.py`, `src/forge/pr_database.py` | `tests/test_record_only_failed_results.py`, `tests/test_docs_only_runner_allocation.py`, `tests/test_fix_gate_on_split_checks.py`, `tests/test_pr_database_tests.py`, `tests/test_upgrade_to_installed_release.py` | none | no | |
| SSH-BUNDLE | Send incremental SSH Git bundles | Send incremental Git bundles when the remote default-branch ref is a verified local ancestor of `base`, falling back cleanly to a full bundle otherwise | 3 | `src/forge/box_ssh_rounds.py` | `tests/test_ssh_build_round.py` | none | no | |

New moving parts: none

## Notes

- **Scope overlap check against started, unmerged parts:**
  - `FORGE-ASKTOOL-1/PROMPTS` owns `src/forge/land.py`, `src/forge/nextstep.py`, `src/forge/story.py`, `src/forge/close.py`, `src/forge/worker.py`, `src/forge/stops.py`, `src/forge/review.py`, and coordinator guides. None of the three tasks above touch those paths.
  - `FORGE-COST-1/CODEX`, `FORGE-LEANINSTR-1/COMPARE`, and `FORGE-PROVIDER-1/INSTALL-FOLLOWUP` have zero path overlap with this story.
  - Ruling: leave `src/forge/land.py` (`forge land --all`) and `src/forge/nextstep.py` (`forge next` advice) out of Scope - both are claimed by `FORGE-ASKTOOL-1/PROMPTS` and both are within 4 lines of the 1,200-line module limit; `MERGES` delivers the ordering in `runner_batch.py` and `runner.py` (which drive automatic merges and batch checks). If `forge land --all` or `forge next` ordering also needs alignment, handle it in a small follow-up after `FORGE-ASKTOOL-1/PROMPTS` merges.
- **Module line-count headroom (1,200-line limit):**
  - `src/forge/runner.py`: 1,198 lines (keep edit to a net 0-1 line replacement calling `runner_batch.order_ready`).
  - `src/forge/prcheck.py`: 1,188 lines (keep `WORKFLOW` edit tight; at most ~10 lines net).
  - `src/forge/runner_batch.py` (188 lines), `src/forge/pr_database.py` (323 lines), and `src/forge/box_ssh_rounds.py` (469 lines) all have ample headroom.
- **What new and existing clients get:**
  - New clients get the updated `.github/workflows/forge.yml` template at `forge init` / adoption.
  - Existing clients get it on `forge upgrade` / `forge sync` (via the standard generated workflow digest check).
  - `MERGES` and `SSH-BUNDLE` take effect immediately for all clients on the installed Forge version with no config or repo-file change.
- **No guide updates required:** none of the three parts add or change commands, options, settings, or coordinator/builder steps, so `src/forge/templates/skill.md` and `src/forge/templates/brief.md` need no edits.
- **Test-line sizing:** each part stays well under 250 new hand-written test lines by extending existing parametrized cases and reusing shared fixtures (`_task`/SSH host fixtures in `test_ssh_build_round.py`, existing workflow helpers in `test_record_only_failed_results.py`, `test_docs_only_runner_allocation.py`, `test_fix_gate_on_split_checks.py`, `test_pr_database_tests.py`, and `test_upgrade_to_installed_release.py`).
