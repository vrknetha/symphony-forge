---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-18T18:14:03.121038+00:00
seconds: 66.166
read_hash: 7ef0d3d544615e6fd259d031d6baada1c708ca46
round: 2
passed: yes
doc_seen: 7ef0d3d544615e6fd259d031d6baada1c708ca46
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 334a4620d4c7da049d9af127d3fadad909801521
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a28a4f-0be2-7081-b3b7-4915649c1b7f
session:
loop_choice:
loop_reason:
read_bar: narrow
run_started_at: 2026-12-18T18:12:56.804798+00:00
run_ended_at: 2026-12-18T18:14:02.960653+00:00
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the edit only removes or narrows plan text;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

If a repair would add a table, column, flow, sign-in or question, defer it or ask the owner.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: Not done: item 1 reverses an owner's explicit move after another item.
   Raise: Functional. `src/forge/workqueue.py:239-245` marks only the moved item. Moving A after B saves `B *A`. The starred-first rule in `plans/FORGE-THROUGHPUT-1.md:34` puts A before B again. Preserve the requested relative order and prove it through the actual move command.
   Case: normal use - The owner moves a ready pull request behind another ready pull request.
   Gain 5, Work 2, Harm 3
   Disposition: keep Amended MERGES to preserve saved relative order in forge.queueOrder whenever any item is starred (so B *A keeps B before A) and prove it through workqueue.move without changing row["moved"].

2. Blocking: Not done: item 1 orders worker launches without guaranteeing merge order.
   Raise: Functional. `src/forge/runner.py:972-1096` launches independent land processes for ready items outside a batch. `src/forge/merge.py:389-421` serializes direct merges only when each process reaches submission. GitHub queue submissions have no such lock. Replacing the sort at `runner.py:972` lets a lower-priority process finish its checks and submit first. Enforce priority at admission and test the observed submission order.
   Case: normal use - Two ready pull requests have different check durations in a repository without shared batch checks.
   Gain 5, Work 3, Harm 3
   Disposition: keep Amended MERGES to admit only one non-batch merge_ready item at a time in priority order (deferring lower-priority ones via waiting) and prove observed submission order with different check durations.

3. Blocking: Item 1 counts children that cannot start after their prerequisite merges.
   Raise: Plan gap. `plans/FORGE-THROUGHPUT-1.md:35` counts unstarted parts with one remaining prerequisite. `src/forge/workqueue.py:533-546` also excludes owner holds and plan waits. A parent with three paused children would outrank one that releases two runnable children. Reuse the eligibility information already obtained at `src/forge/runner.py:821-827` and exclude those waits.
   Case: normal use - The owner pauses an approved story while another story has work waiting on a merge.
   Gain 4, Work 2, Harm 3
   Disposition: keep Amended MERGES to reuse the runner's existing eligibility.parts (lines 821/878) instead of re-reading plans, excluding children with hold or plan_wait.

4. Blocking: Item 2 gives contradictory rules for documentation-only pull requests.
   Raise: Plan gap. `src/forge/templates/review-tests.py:334-351` emits `docs-only=true`, `reuse=true`, and an empty parent conclusion together. `plans/FORGE-THROUGHPUT-1.md:41-43` requires that combination to pass and to fail. Give documentation-only skips an explicit exception and require a successful parent conclusion for all other reuse. Test the actual selector outputs against the generated gate.
   Case: normal use - A documentation-only pull request has no required tests.
   Gain 5, Work 2, Harm 3
   Disposition: keep Amended CI-REUSE to exempt docs-only=true with skipped tests from the parent-conclusion check while requiring parent-conclusion=success for all non-docs-only reuse, and test actual review-tests.py outputs against the gate.

5. Blocking: Unproven: item 2 cannot promise that rerunning failed jobs executes the matrix.
   Raise: Plan gap. `src/forge/land.py:816` uses `gh run rerun --failed`. [GitHub reruns failed jobs and their dependents](https://docs.github.com/en/rest/actions/workflow-runs#re-run-failed-jobs-from-a-workflow-run). After a reused failure, only the result job failed. The successful selector and skipped matrix are upstream. The attempt check at `src/forge/templates/review-tests.py:206-208` therefore never executes. The proposed selector test would pass while this retry repeats the inherited failure. Distinguish full reruns from failed-job reruns and pin the recovery behavior.
   Case: normal use - A developer reruns failed jobs after a record-only commit inherits a failed result.
   Gain 4, Work 2, Harm 3
   Disposition: keep Amended CI-REUSE to distinguish full reruns (GITHUB_RUN_ATTEMPT > 1 runs matrix) from failed-job reruns (repeats inherited failure), print a full-rerun message in tests-passed, pin land._interruption returning False, and keep tests skipped on reused failures.

6. Blocking: Item 2 incorrectly defines when a single-group workflow can collapse.
   Raise: Plan gap. `plans/FORGE-THROUGHPUT-1.md:43` uses group counts alone. `src/forge/prcheck.py:838-859` also requires the same runner and no database tests. Removing those conditions would bypass database selection or allocate a separate test runner before documentation detection. Retain both exceptions.
   Case: normal use - A client configures one test group and a separate test machine or database tests.
   Gain 4, Work 1, Harm 3
   Disposition: keep Amended CI-REUSE to retain the exact single-group collapse guard (groups == shared_groups == 1 and test_runner == regular_runner and not db_tests).

7. Blocking: Trap: the proposed workflow change breaks existing verification: item 4.
   Raise: Gate. `tests/test_fix_gate_on_split_checks.py:124-129` compares the generated jobs with `.github/workflows/forge.yml:57-59,138-150`, which the task omits. Also, `tests/workflow_expression.py:11-18` cannot evaluate the new reuse output referenced by the condition exercised at `tests/test_pr_group_cancellation.py:25-28`. Include the synchronized workflow and expression helper in CI-REUSE, preserving both checks.
   Case: normal use - The builder changes the template and runs the existing workflow tests.
   Gain 4, Work 2, Harm 2
   Disposition: keep Added .github/workflows/forge.yml to CI-REUSE Scope and tests/workflow_expression.py and tests/test_pr_group_cancellation.py to its Tests, preserving both checks.

8. Blocking: Unproven: item 3 misses the common unchanged-base round with new task commits.
   Raise: Test. `src/forge/box_ssh_rounds.py:379` fetches both HEAD and the default-branch ref. When the remote already has the current base, the incremental bundle omits that ref. Resolving `base_tip` locally as specified at `plans/FORGE-THROUGHPUT-1.md:45` does not fix the remote fetch. Tests with an older remote base and an empty delta can both pass while every unchanged-base build retries with a full bundle. Prove a successful incremental-only transfer with an unchanged base and a newer task HEAD.
   Case: normal use - A second build round starts before another pull request merges.
   Gain 4, Work 2, Harm 2
   Disposition: keep Amended SSH-BUNDLE to omit +{base}:{base} from the remote fetch when the incremental bundle omits base, and added a test proving single-transfer incremental bundle creation with an unchanged base and newer task HEAD.

9. Advisory: A retried batch retains its old priority order.
   Raise: Functional. `src/forge/runner_batch.py:136-156` rebuilds held batches in saved member order, regardless of the new candidate sort. `src/forge/runner.py:967-968` submits the first saved member. Apply current priorities when preparing a fresh shared check while preserving the order of an already checked combination.
   Case: normal use - The owner changes priority after a failed shared check and retries the batch.
   Gain 3, Work 2, Harm 3

## Round 2

10. Advisory: The new ordering helper receives unstarted tasks that have no local checkout.
    Raise: Plan gap. `plans/FORGE-THROUGHPUT-1.md:33-36` replaces the ordering of `[*local, *to_start]` at `src/forge/runner.py:942` but requires `local[item][1]` for age. Unstarted tasks enter `to_start` at `runner.py:827` and acquire their checkout only at `runner.py:982-1016`. Applying the proposed sort to every item can raise `KeyError` and prevent builds from starting. Apply merge ordering only to ready items and preserve the existing order for other work.
    Case: normal use - An approved task can start while another pull request is ready to merge.
    Gain 4, Work 2, Harm 3

11. Advisory: A ready pull request that cannot proceed can hold up independent merges.
    Raise: Functional. `plans/FORGE-THROUGHPUT-1.md:37` defers every lower-priority ready item before the runner checks whether the selected item can proceed. `src/forge/runner.py:1040-1055` can subsequently skip it because of a lock, active work or a CI conflict. `src/forge/git/github.py:684-686` specifically rejects changes overlapping work waiting for CI. Select the highest-priority admissible item while retaining priority for an already running merge.
    Case: normal use - The first ready change overlaps a change waiting for CI, while another ready change is independent.
    Gain 3, Work 3, Harm 3

12. Advisory: The proposed CI test requires selector outputs that the selector cannot produce.
    Raise: Test. `plans/FORGE-THROUGHPUT-1.md:49` requires actual selector outputs for non-documentation reuse with a missing or unknown conclusion. `src/forge/templates/review-tests.py:256-265,334-349` returns `reuse=false` for those conclusions. Test the real selector's fallback to running tests separately from the generated gate's rejection of deliberately malformed reuse inputs.
    Case: normal use - The builder implements the specified missing-conclusion test against the unchanged selector.
    Gain 3, Work 2, Harm 2

13. Advisory: The new full-rerun recovery step is missing from the shipped guidance.
    Raise: Gate. `plans/FORGE-THROUGHPUT-1.md:44-45` introduces a developer recovery step requiring all jobs to rerun, while line 79 says no steps change. `AGENTS.md:52` requires matching guidance for changed builder or coordinator steps. `src/forge/templates/skill.md:844-854` contains the existing CI guidance and lacks this distinction. Include the inherited-failure recovery instruction there.
    Case: normal use - A developer needs to recover from a failed result inherited by a record-only commit.
    Gain 3, Work 2, Harm 2
