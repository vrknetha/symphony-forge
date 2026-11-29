# Repair shared test failures once

1 part · Risks: none one-way; two accepted limits · New moving parts: none

## What changes for you

- When a branch's checks fail, Forge first runs only the failed tests on the latest default branch (usually `main`) on your machine. If a test also fails there, the branch did not cause it, so Forge does not send the branch back to its builder for that test. A builder round is hours of agent work; the local run takes about a minute. (Source: your decision of 29 Nov 2026)
- Forge starts one fix for the broken default branch. The fix names the failing tests. If a fix for the same tests is already open, Forge joins it and starts no second one. The waiting branches stay waiting. When the fix merges, Forge merges the default branch into each waiting branch and its checks run again. (Source: your decision of 29 Nov 2026)
- A test that passes on the default branch goes back to the builder as it does today. This includes a flaky test (one that sometimes fails for no reason), because the branch's own failure may be real. Forge also does as it does today when the local run cannot answer clearly: no pytest-style test command, a failure without a test name, or a run that fails before it names the tests. Forge also does as it does today when only some of the failed tests fail on the default branch: the builder gets the whole list. (Source: your decision of 29 Nov 2026)
- What each repo gets: a new repo gets this with the new release, and its coordinator guide gets one line about waiting branches from `forge init`. An existing repo gets the behavior when it upgrades and the line when it runs `forge sync`. No setting is added. The branch's record gets one small field while it waits. (Source: your decision of 29 Nov 2026)

Design: none (no screen changes)

## Why

On 29 Nov 2026 the default branch failed two tests: `tests/test_adoption_shared_input_checks.py::test_1[new-client]` (a merged fix changed brief text the test checks, and the CI selection of changed tests did not run it for that fix) and the pane speed test. Every open branch then failed CI on those tests and went back to its builder. FORGE-THINREVIEW-1 (5 hours, 15 builder turns), the fix `a-long-list-of-problem-files-hides-free` (3 h 52 m, 12 turns) and the fix `land-tries-to-install-a-release-that-has` each failed 2 to 5 CI rounds before the coordinator ran the tests on the default branch by hand.

A builder cannot repair a test that the branch did not break. Running the failed tests once on the default branch, before the builder round, finds this case and costs seconds.

## Done when

1. **When two branches fail the same test and that test also fails on the default branch, Forge starts one fix for the default branch that names the test. Neither branch gets a builder round for that test, and both stay waiting.**
2. **A test that passes on the default branch still goes back to the builder, and Forge does the same when the local run cannot name the failing tests, or when any failed check is not explained by tests that fail on the default branch.**
3. **When the fix merges, both waiting branches get the default branch merged in and continue to close and merge, with no builder round for the main test.**
4. **A new repo and an existing repo each get this as described: no setting, and one line in the coordinator guide.**

## Risks

Risks: none one-way. The change reverts with its pull request.

Accepted limits:
- A test can fail on the default branch on your machine because of your machine and not the code. Forge counts a test as failing there only when the local run names that exact test in its failure list. If the run fails earlier (setup, collecting tests) Forge acts as today. A wrong hold costs one extra fix, which a person can drop.
- Two branches can be checked at the same moment. A short lock makes the second wait for the first to start the fix, so Forge never starts two fixes for the same tests.

## For the builders

<!-- Everything from here down is for the agents. The owner doesn't see it when approving, and
tightening it needs no new approval. -->

### Done-when details

Line numbers are on this branch at `c211b2ce9` and approximate; search for the named symbol.

1. **Where it hooks in.** In `src/forge/land.py`, `_land_one` catches `repo.Refused` from `close.close(step)` and sets `red = error.entry is checks.REFUSALS["red"]` ("Checks failed on the pull request: {names}."), then `failing = worker._failing(branch)`. Add one step right after `if red and _rerun(top, item, branch): continue` (about line 187): `if red and mainred.hold(top, item, branch, failing): return 0`. `land.py` is 1,062 lines, so put the new code in a new module `src/forge/mainred.py` (limit 1,200 lines per module) and keep the land.py change to the call, the gate in item 3 and imports.
   - Failed test IDs: `worker._failing` returns `(check name, log tail)` pairs and the tail already holds the CI block `Failed tests:` followed by `- <node id>` lines up to `Full test log:` (printed by `review.test_run`). Parse the IDs from those lines with `^- (\S+::\S+)$`. No new CI parsing. If any failing check has no such IDs (a lint check, a timeout, the `forge-pr-check` review check, or `Test names are not available`), return False: today's behavior.
   - Run on the default branch: `git fetch` the default branch, add a detached throwaway worktree at `origin/<default>` under `repo.forge_dir(top)`, and run the IDs there with `review.test_run(tree, command, base, always=True, closing=False)`, which already writes the per-test report and prints `Failed tests:`. Build `command` from `repo.config(top)["test"]` using the pytest tokenizer in `fasttest.narrow_command` (it finds the `pytest` word and its path words), replacing the path words with the IDs. If the command has no `pytest` word, or the fetch, worktree or run raises, return False. Remove the worktree in a `finally`. A test counts as failing on the default branch only when its exact ID appears in the run's `Failed tests:` list (not on a bare non-zero exit). All IDs from the branch must fail there; otherwise return False and the builder gets the whole list (a flaky test that passes on main also takes this path).
   - The machine's test lane: `review.test_run` already joins `machine` for the run; do not add another gate.
   - Find or start the fix, under one lock: take `codex._one_at_a_time(repo.forge_dir(top) / "main-red.lock")` before the local run and release it after the fix is found or started. Keep it this simple because the runner lands branches in parallel (the evidence case); the second branch waits, finds the first branch's fix and joins it. Joining needs no new record: the fix's `why` is `The default branch fails these tests: <id>, <id>`. Scan the open fixes (the same list `runner._local_started(top)` reads: started, not merged, not dropped) and join the first whose `why` starts with that text and holds every ID of this branch. Otherwise start one with `forge fix start "<why>" --done "<the IDs pass on the default branch>"`, run as a child process from the main checkout (`runner._child_cmd(["fix", "start", ...])` with `cwd` the main checkout, as the runner does for `task start`): `task.fix_start` stacks a fix on the current branch when it runs inside another item's checkout, which must not happen here. The runner starts and lands that fix itself; without a runner, print `Next: forge land <fix>`.
   - Never hold the main fix itself: if the item's own `why` starts with that text, return False (its CI fails on those tests until its build repairs them).
   - The waiting record: set `state["main_red_fix"] = "<fix name>"` on the item's state and save it with `repo.commit_state` (as `_save_tool` does in land.py). Print `<item> waits for <fix>: the default branch fails <IDs>.` and return 0 from `_land_one` without raising and without a stop line. The runner reads exit 0 with no merge as "quiet" and wakes the item again after the next merge in the repo (`record_merge` clears `quiet`), which is the resume trigger. Do not add a runner or stops change; re-check `runner.py` lines 410-420 and 575-585 and the `stops` signature when building, and if a quiet item is not woken, fix that in the smallest way and tell the coordinator.
   - **Test (the two-branch case).** New `tests/test_land_main_red.py`, `STORY = "FORGE-CIBASE-1"`, `test_1_...` on a repo made by `forge init`, using the stub `gh`, `claude` and helpers of `tests/test_land_checks.py` (`_failing`, `_red_then_green`, `_fix`, `_queue`, `PASSING`). Two fix items each get a red pull request whose failed-job log holds `Failed tests:\n- tests/test_x.py::test_1[new-client]\nFull test log: x`. Put a stub `pytest` first on `PATH`, with `test = "pytest tests -q"` in `forge.toml`; the stub prints the `Failed tests:` block for the default-branch run when asked for that ID (write it with the per-test report that `review.test_run` reads; copy what `tests/test_close.py` does for a failing test). Land both. Assert: exactly one `forge fix start` call with a `why` naming the test (the second land joins it), zero worker rounds (`calls` of the stub worker) for either item, each item's state holds `main_red_fix`, and both lands exit 0 with the waiting line.
2. **Test (back to the builder).** Same file, `test_2_...`: a test that passes on the default branch (the stub exits clean) goes to the worker as `Fix round 1 of 1: the worker fixes the failing checks.` (`FIX_ROUND` in `test_land_checks.py`); a failure with no test name, a `test` command with no `pytest`, and a failed set where only one of two IDs fails on the default branch each do the same. No fix is started in any of them.
3. **Test (resume).** Same file, `test_3_...`: after the shared fix is recorded merged on the default branch, `forge land <item>` for each waiting item clears `main_red_fix`, merges the default branch in (`close.close` already calls `_merge_default` at close.py lines 221 and 505 when the branch is behind), checks go green in the stub and the item merges, with no worker round. In `_land_one`, right after `close.check_stop(item, state, top)`, read `state.get("main_red_fix")`: if that fix is not merged (`task._merged(f"origin/{default}", fix, top)`), print the waiting line and return 0; if it is merged, clear the field with `repo.commit_state` and continue into the loop. If a stale red result from the old head can still reach the red branch before the merge-in, call `close._merge_default` first in this gate; the test decides.
4. **Clients.** No setting, command or record format changes; the field `main_red_fix` and the fix's `why` text are the only records. `src/forge/templates/skill.md` gets one line near the land and runner rules: an item that waits for a main fix prints `<item> waits for <fix>`; do nothing, it resumes when that fix merges; do not start a builder round for it. Run `forge sync` so the repo's own `.claude/skills/forge/` and `.codex/skills/forge/` copies match. `brief.md` is unchanged (workers never see this case). No earlier-adopted test case and no extension of `tests/test_upgrade_to_installed_release.py` (the repo's rule: ordinary rules are tested on a new repo only). Before each round ends run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| MAINRED | Hold branches that fail on the default branch's tests | A failed-test check on the default branch before a builder round, one shared fix for main, a waiting field on the branch's record, and a resume that merges the default branch in | 1, 2, 3, 4 | `src/forge/mainred.py` (new), `src/forge/land.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/*`, `.codex/skills/forge/*` | `tests/test_land_main_red.py` (new): 1 `test_1_...`, 2 `test_2_...`, 3 `test_3_...`; 4 `tests/test_setup.py` kept passing | | no | |

New moving parts: none

## Notes

- Why one part: the check, the shared fix, the waiting field and the resume all sit in the one red-checks path of `land`, and one test proves all of them end to end. A second part would only split a single path.
- Cost check (F x H >= 2 x C): F 3 (it happened to three items on one day, and it repeats whenever the default branch fails), H 2 (hours of builder time and wrong work on a failure the branch did not cause), C 3 (a new module of about 120 lines, a lock, a new field and a new test): 6 against 6, at the bar. The smaller choices were taken on purpose: all-or-nothing instead of splitting a mixed list, no new setting, no new record for the fix (its `why` text is the record), no runner change unless a quiet item does not wake.
- Out of scope: `forge work` and `forge close` by hand still send a red branch to the builder as today; the nightly full run's `merge.red` hold; why CI's changed-test selection missed the test (it is the cause of this default-branch failure, and a separate fix); other test runners than pytest-style commands (they fall back to today's behavior).
