---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-12T15:32:22.250306+00:00
seconds: 47.235
read_hash: 9281e82ce6c9d6d3e16030198fe7dd3e96cf653b
round: 2
passed: yes
doc_seen: 9281e82ce6c9d6d3e16030198fe7dd3e96cf653b
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 0f54684b6788d9494db4ae1b268471449133deb1
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice:
loop_reason:
read_bar: narrow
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

1. Blocking: Done-when 3 forbids inferring completion from a missing folder alone, contradicting the existing `removed worktree` cases in `tests/test_test_output_retention.py`.
   Raise: Plan gap
   [FORGE-LOCAL-RETENTION-1.md](file:///plans/FORGE-LOCAL-RETENTION-1.md#L32) requires confirmed completion for all listed artifacts including test and replay output ("Never infer completion from age or a missing folder alone"), while `HISTORY` ([FORGE-LOCAL-RETENTION-1.md](file:///plans/FORGE-LOCAL-RETENTION-1.md#L40)) extends [test_test_output_retention.py](file:///tests/test_test_output_retention.py#L59-L107). Today, [event_log.py](file:///src/forge/state/event_log.py#L90-L130) and [event_log.py](file:///src/forge/event_log.py#L93-L98) delete `test-*.log`, `test-results-*.txt`, and `replay-results-*.txt` solely because the branch is absent from `story.live_worktree_entries(top)`, and the existing `removed worktree` and `removed cached worktree` cases in [test_test_output_retention.py](file:///tests/test_test_output_retention.py#L101-L107) only run `git worktree remove` on an unmerged, undropped fix and assert those files are deleted on `forge next`. Pin whether test/replay outputs keep the missing-folder rule or whether those two parametrized cases should be updated to confirmed completion.
   Case: normal use - implementing `HISTORY` under Done-when 3's no-missing-folder rule immediately fails the existing `removed worktree` and `removed cached worktree` tests in `tests/test_test_output_retention.py`.
   Gain 4, Work 1, Harm 3
   Disposition: cut Limit the new completion requirement to newly covered files so the existing removed-worktree tests still apply.

2. Blocking: `doctor.tidy_finished` cleans before `close._refresh_record` and `land.worktree_cleanup`, recreating deleted drafts and guards on human merges, and `src/forge/doctor.py` is missing from `HISTORY` Scope.
   Raise: Plan gap
   Because `forge next` does not run `git fetch origin main`, a human-merged pull request is confirmed via GitHub GraphQL inside `doctor.tidy_finished` ([doctor.py](file:///src/forge/doctor.py#L161-L167), [doctor.py](file:///src/forge/doctor.py#L279-L348)). At [doctor.py](file:///src/forge/doctor.py#L325-L326), `event_log.clean_test_output(top, name)` runs before `close._refresh_record(top, name, state_record, pr)`, which immediately rewrites `pr-body-<item>.md` ([close.py](file:///src/forge/close.py#L973-L976)) whenever the merged timing block updates the PR body, and [doctor.py](file:///src/forge/doctor.py#L335) then calls `land.worktree_cleanup`, which recreates `worktree-<item>.guard` ([land.py](file:///src/forge/land.py#L85-L86)). When the worktree stays behind (uncommitted files as in [test_test_output_retention.py](file:///tests/test_test_output_retention.py#L99), a `ready` receipt at [doctor.py](file:///src/forge/doctor.py#L328), or a failed removal), [doctor.py](file:///src/forge/doctor.py#L348) is skipped and both files remain behind. The plan scopes [merge.py](file:///src/forge/merge.py#L421-L424) for the same ordering issue, but omits `src/forge/doctor.py` from `HISTORY` Scope ([FORGE-LOCAL-RETENTION-1.md](file:///plans/FORGE-LOCAL-RETENTION-1.md#L40)).
   Case: normal use - a human merges a pull request on GitHub and runs `forge next` while its worktree has uncommitted local files or fails removal.
   Gain 4, Work 1, Harm 3
   Disposition: keep Include doctor.py and clean after refresh and guard release because either can recreate files even when the checkout remains.

3. Blocking: Putting `runner.log` retention in `runner.wake` skips rotation whenever `FORGE_NO_RUNNER` or `CI` is set, misses `forge next --offline` and `forge test`, and conflicts with `STOPS`'s `test_work_queue.py` test.
   Raise: Plan gap
   [FORGE-LOCAL-RETENTION-1.md](file:///plans/FORGE-LOCAL-RETENTION-1.md#L30) requires all three retention limits on the first ordinary command such as `forge next`, while [FORGE-LOCAL-RETENTION-1.md](file:///plans/FORGE-LOCAL-RETENTION-1.md#L48) puts `runner.log` retention "in `runner.wake` before the active-runner return." In [runner.py](file:///src/forge/runner.py#L19) and [runner.py](file:///src/forge/runner.py#L138-L157), `wake()` returns at line 141 before the active-runner check (line 150) whenever `FORGE_NO_RUNNER`, `FORGE_WORKER`, `FORGE_RUNNER`, or `CI` is set—which users set during upgrades or runner-off use ([upgrade.py](file:///src/forge/upgrade.py#L308), [upgrade.py](file:///src/forge/upgrade.py#L469)) and [conftest.py](file:///tests/conftest.py#L671) sets globally including in `tests/test_work_queue.py`. [cli.py](file:///src/forge/cli.py#L175-L188), [cli.py](file:///src/forge/cli.py#L224), and [cli.py](file:///src/forge/cli.py#L250-L252) also skip `runner.wake` on `forge next --offline`, `forge next --watch`, and `forge test`. Since `STOPS` already waits `After: HISTORY`, invoking `runner_log` retention from `event_log.retain_local(top)` (adding `src/forge/event_log.py` to `STOPS` Scope) is simpler and runs all three histories through one command and runner-pass hook.
   Case: normal use - running `forge next` with `FORGE_NO_RUNNER=1` (documented for upgrades and runner-off use, and default in `tests/test_work_queue.py`) or `forge next --offline` leaves an oversized `runner.log` unrotated.
   Gain 4, Work 1, Harm 3
   Disposition: keep Use the shared pre-command and runner-pass hook in event_log.py because runner startup can be skipped.

4. Advisory: `HISTORY`'s Tests cell names no `forge merge` test to prove conversation archiving and timing history still work after `item finished`.
   Raise: Test
   [FORGE-LOCAL-RETENTION-1.md](file:///plans/FORGE-LOCAL-RETENTION-1.md#L32) explicitly requires proving both post-`item finished` merge paths ("Merge records `item finished` before it gathers conversation IDs and writes timing history. Prove both still work." — see [merge.py](file:///src/forge/merge.py#L421), [merge.py](file:///src/forge/merge.py#L463), [merge.py](file:///src/forge/merge.py#L487), [event_log.py](file:///src/forge/event_log.py#L71-L72)), yet none of the four test files in `HISTORY`'s Tests cell ([FORGE-LOCAL-RETENTION-1.md](file:///plans/FORGE-LOCAL-RETENTION-1.md#L40)) invokes `forge merge`. Naming a `forge merge` proof in `HISTORY`'s Tests cell and running [test_merge_command.py](file:///tests/test_merge_command.py#L252-L253) closes the gap.
   Gain 3, Work 1, Harm 3

5. Advisory: `STOPS` places three-history retention tests in `tests/test_work_queue.py` (a 600-second Playwright UI test for `FORGE-WORKQUEUE-1`) instead of `tests/test_local_retention.py`.
   Raise: Plan gap
   [FORGE-LOCAL-RETENTION-1.md](file:///plans/FORGE-LOCAL-RETENTION-1.md#L41) tells `STOPS` to extend [test_work_queue.py](file:///tests/test_work_queue.py#L26-L30) with first-run and repeated rotation of all three histories. That file belongs to `STORY = "FORGE-WORKQUEUE-1"`, runs a Chromium/Playwright/Axe browser check under `@pytest.mark.timeout(600)` ([test_work_queue.py](file:///tests/test_work_queue.py#L347-L462)), and has no runner fixtures. Extending `tests/test_local_retention.py` (created by `HISTORY` for `FORGE-LOCAL-RETENTION-1`, which can be shared across tasks) avoids coupling retention tests to a browser suite and misfiling the story criterion under [test_rules.py](file:///tests/test_rules.py#L48-L65).
   Gain 3, Work 1, Harm 2

6. Advisory: `HISTORY`'s ordinary command hook in `src/forge/cli.py` should run lazily before command dispatch so the first `forge next` or `forge board` does not load an oversized `events.jsonl` into memory first.
   Raise: Plan gap
   If `cli.py` calls `event_log.retain_local(Path(top))` after `function(args)` alongside [cli.py](file:///src/forge/cli.py#L239-L245), then on the first `forge next` or `forge board` against an oversized `events.jsonl`, [nextstep.py](file:///src/forge/nextstep.py#L172) and [board.py](file:///src/forge/board.py#L59) call `event_log.read(top)` -> `history.read_bytes()` ([event_log.py](file:///src/forge/state/event_log.py#L163)) before compaction runs. Running the hook lazily before dispatch (skipping `hook *`, `--help`, `--version`, and `dry_run`) avoids loading the oversized file first while preserving the module ceilings in [test_commands_load_only_their_owner.py](file:///tests/test_commands_load_only_their_owner.py#L14-L18) and [test_commands_load_only_their_owner.py](file:///tests/test_commands_load_only_their_owner.py#L104).
   Gain 3, Work 1, Harm 2

7. Advisory: Trap: `runner.json` and `runner.log` map to the same `.guard` lock file in `_one_at_a_time` (`item 1`, `item 2`).
   Raise: Plan gap
   [locks.py](file:///src/forge/state/locks.py#L22) uses `lock.with_suffix(".guard")`, so `runner.json` and `runner.log` both resolve to `.git/forge/runner.guard`. Because `stops.ended` ([stops.py](file:///src/forge/stops.py#L21), [stops.py](file:///src/forge/stops.py#L805), [stops.py](file:///src/forge/stops.py#L814)) calls `runner._log_append` while holding `_one_at_a_time(runner.json)`, locking `runner.log` with `_one_at_a_time(folder / "runner.log")` causes a non-reentrant self-deadlock; using a distinct guard (e.g. `runner-log.lock`) also needs `runner.json` locked outside `runner-log.lock` during stop-preserving rotation to match `stops.ended`'s lock order.
   Gain 2, Work 1, Harm 2

## Round 2

No findings.
