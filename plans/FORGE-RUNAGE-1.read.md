---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-10T08:06:35.417845+00:00
seconds: 313.703
read_hash: a5dc0b25f4a8ed8c511ceabab4864f8a382d9bf1
round: 2
passed: yes
doc_seen: a5dc0b25f4a8ed8c511ceabab4864f8a382d9bf1
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: b0c2f7f0099563e3b5c50218390d7610eaeca6dc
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

1. Blocking: Bare test names in PICKUP's `Tests` column are skipped by `forge test` under `test_select = "small"` and omit file paths for unmodified tests
   Raise: Plan gap
   `plans/FORGE-RUNAGE-1.md:38` lists seven bare pytest function names in the `Tests` column with no `.py` file paths. This repo sets `test_select = "small"` in `forge.toml:10`, and `src/forge/fasttest.py:965-983` extracts task tests from the `Tests` cell only when a `.py` file path is present (as `tests/test_task_test_notes_select_tests.py:22` verifies); bare function names produce `named = []`. As written, worker `forge test` runs skip both unmodified regression tests (`tests/test_story_hold.py:49` `test_1_dropped_story_does_not_run_its_started_part` and `tests/test_fix_drop.py:108` `test_1_drop_hides_a_fix_and_preserves_its_remote_commits`) because neither file is in `Scope`, and the plan never names those two filenames even though the commit `Proof list:` (`src/forge/proof.py:17-18`) requires `path.py::node` IDs. Prefix every test in the `Tests` cell with its `tests/<file>.py::` path.
   Case: normal use - running bare `forge test` on `FORGE-RUNAGE-1/PICKUP` in this repo selects none of the tests named in the `Tests` column and skips both unmodified hold/drop regression tests.
   Gain 4, Work 1, Harm 2
   Disposition: keep Every planned test now has its file path and test name so Forge can select it, including the unchanged hold and drop checks.

2. Blocking: Extending `tests/test_upgrade_to_installed_release.py` contradicts the repo's Review rules when upgrade converts no records
   Raise: Plan gap
   `plans/FORGE-RUNAGE-1.md:45` states that upgrade uses existing records and settings with no data conversion, yet `plans/FORGE-RUNAGE-1.md:32` instructs the builder to extend the `earlier-adoption` case of `tests/test_upgrade_to_installed_release.py:31-44` with a held story and a dropped fix, and `plans/FORGE-RUNAGE-1.md:38` adds that file to `Scope`. This repo's Review rules require testing ordinary rules on new repos only and state: "Extend `tests/test_upgrade_to_installed_release.py` only when an upgrade converts existing records" (`plans/FORGE-NEWESTONLY-1.md:86`). Leave `tests/test_upgrade_to_installed_release.py` unchanged (remove it from `Scope`, keeping it only as an unmodified check if needed) and verify that `forge sync` preserves a held story and a dropped fix on a fresh repo in `tests/test_runner_wait_for_stop.py:117-147` (`test_6_wait_keeps_saved_stops_on_a_new_repo`), which already runs `forge init` and `forge sync` and checks saved stops and both host guides.
   Case: normal use - a builder following Done-when details item 3 adds earlier-adoption assertions to `tests/test_upgrade_to_installed_release.py` for a non-converting change, tripping the repo's Review rule at close.
   Gain 4, Work 1, Harm 2
   Disposition: keep The fresh-repo test checks that sync preserves the hold and drop. The existing upgrade test already checks delivery of both guides and stays outside edit scope.

3. Blocking: Marking `PICKUP` `User-facing: yes` triggers screen/UI review and brief gates on a CLI-only change
   Raise: Plan gap
   `plans/FORGE-RUNAGE-1.md:10` sets `Design: none (...)` for terminal text output with no screens, but `plans/FORGE-RUNAGE-1.md:38` sets `User-facing` to `yes`. Even in `forge-source`, `src/forge/worker.py:645-646,690-691,765-768,831-836` and `src/forge/review.py:398,414-417,437-439` check `User-facing` directly, injecting `impeccable`/`emil-design-eng`, Playwright browser rules, `DESIGN.md` theme checks, and the blocking `Gate: functional check` review block (`src/forge/templates/review.md:77-104`, which requires a `Functional check:` commit paragraph and checks keyboard shortcuts, tablet widths, offline state, and detail screens). Comparable CLI-only stories changing `forge next` and the runner (`plans/FORGE-IDEATRACK-1.md:94-95`, `plans/FORGE-STORYHOLD-1.md:61-63`, `plans/FORGE-RUNNER-2.md:60-62`) use `User-facing: no`. Change `User-facing` to `no` in `plans/FORGE-RUNAGE-1.md:38` and omit the `Design:` line (`src/forge/templates/story.md:21-22`).
   Case: normal use - `forge work` and `forge close` on `FORGE-RUNAGE-1/PICKUP` apply UI/screen brief instructions and `Gate: functional check` / `DESIGN.md` review gates to a Python CLI change.
   Gain 4, Work 1, Harm 2
   Disposition: cut Remove the design line and exclude screen review because the task changes only the terminal and runner.

4. Blocking: Unproven: item 2: a dropped fix with a retained worktree stays out of the runner
   Raise: Test
   Done-when 2 (`plans/FORGE-RUNAGE-1.md:19`) promises "Explicitly held or dropped items stay paused", but Done-when details item 2 (`plans/FORGE-RUNAGE-1.md:31`) relies on `tests/test_story_hold.py:49-106` (which wakes the runner only for a held story, exercising `src/forge/runner.py:193,217`) and `tests/test_fix_drop.py:108-148` (which runs under `FORGE_NO_RUNNER=1`, deletes the clean worktree, and never wakes the runner). When a fix checkout holds an ignored file such as `.env`, `forge fix drop` keeps the local worktree and branch on disk (`tests/test_fix_drop.py:160-168`), so `runner._local_started` (`src/forge/runner.py:181-196`) and `stops.wait_for_stop` (`src/forge/stops.py:204-208`) still inspect it and rely on `state.get("status") != "dropped"` (`src/forge/runner.py:195`). Without a runner case that drops a fix whose worktree is retained and wakes the runner, a regression in local-fix filtering after removing `_current` would pass every named test while building and merging a dropped fix. Add a dropped-fix case with a retained worktree to `tests/test_runner_keeps_work_moving.py::test_1_runner_takes_recent_work` (and list it under item 2).
   Case: normal use - dropping a fix in a repo with ignored local files (such as `.env`) keeps its worktree on disk where `runner._local_started` scans it, and no planned test wakes the runner for a dropped fix.
   Gain 4, Work 1, Harm 3
   Disposition: keep The runner test covers a recent dropped fix with a retained checkout because another eligibility rule could otherwise hide a drop-filter regression.

## Round 2

5. Advisory: `test_8_ready_changes_keep_their_place_in_the_runner[outside_current_items]` also asserts the seven-day runner cutoff and breaks when it is removed
   Raise: Plan gap
   `plans/FORGE-RUNAGE-1.md:28` instructs the builder to replace `older_started_fix_left_alone` (`tests/test_runner_moves_approved_work_to_merge.py:634-646`) and lists only `test_1_runner_moves_approved_work_to_merge` in `Tests` (`plans/FORGE-RUNAGE-1.md:36`). However, `tests/test_runner_moves_approved_work_to_merge.py:524-580` (`test_8_ready_changes_keep_their_place_in_the_runner`, `case == "outside_current_items"`) also dates a ready fix (`b-ready`) eight days back (`timedelta(days=8)` at line 545) and asserts at line 579 (`assert branches == [f"fix/{older}"]`) that the runner skips it so `merge_ready` (`src/forge/runner.py:819-825`) does not starve `a-unready` on a ready item the runner will not act on. Removing the seven-day cutoff makes `b-ready` eligible and breaks that case. Update `outside_current_items` to exclude `b-ready` via a remaining non-runnable state (such as `forge stop b-ready`) so `merge_ready`'s exclusion check keeps its coverage, and run `tests/test_runner_moves_approved_work_to_merge.py::test_8_ready_changes_keep_their_place_in_the_runner`.
   Gain 3, Work 1, Harm 2
