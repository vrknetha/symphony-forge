---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T15:23:06.235183+00:00
seconds: 93.667
read_hash: 52b2de2df80440be40fd1cb07d01ecaf8e5de641
round: 2
passed: yes
doc_seen: 52b2de2df80440be40fd1cb07d01ecaf8e5de641
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: dfd6743f5ffd652cd6c2cb059e9aba92e30fb2cd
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

1. Blocking: Moving Forge into four packages contradicts the unchanged 4-module and 6-module startup ceilings
   Raise: Plan gap
   Case: normal use - running `--version`, command `--help`, `git commit`, and `git push` hooks under `tests/test_commands_load_only_their_owner.py`
   Evidence: Done-when detail 2 keeps the release trace enabled and limits `--version` and help to at most four Forge modules and ordinary commit and push hooks to at most six. `tests/test_commands_load_only_their_owner.py:48, 63-64, 88, 90, 134` sets `_FORGE_MAP_TRACE` and counts every `sys.modules` entry equal to `forge` or starting with `forge.`, and `tests/test_commands_load_only_their_owner.py` is not in any task's Scope. Python adds every parent package (`forge`, `forge.state`, `forge.git`, `forge.workflows`) to `sys.modules` whenever any submodule inside it is imported. On `--version` and `<cmd> --help`, `src/forge/__init__.py:8-11` loads the trace writer (`forge` + `forge.state`, 2 modules) and `src/forge/cli.py:15, 151, 267` calls `command_cache()`, `run()`, and `_common_path()` before parsing arguments; importing `forge.git.transport` (`GIT`) adds `forge.git` and `forge.git.transport` (5 > 4), and importing `forge.workflows.commands` (`COMMANDS`) adds `forge.workflows` and `forge.workflows.commands` (6–7 > 4). On `hook pre-commit` (`src/forge/githooks.py:203-226`, exercised on a `fix/` branch in `tests/test_commands_load_only_their_owner.py:72-80`), moving `githooks` to `src/forge/workflows/githooks.py` (`SETUP`) loads at least `forge`, `forge.state`, `forge.cli`, `forge.workflows`, `forge.workflows.githooks`, `forge.git`, and `forge.git.transport` (7 > 6) before `git.settings`, `state.settings`, `git.item_records`, and `state.item_records` (10–11 modules). Folding those files into `__init__.py` packages would contradict the plan's own Scope modules and breach the 1,200-line ceiling in `tests/test_rules.py:68` (`src/forge/repo.py` is 1,125 lines and `src/forge/function_map.py` is 315 lines). Pin a package-aware startup check (and add `tests/test_commands_load_only_their_owner.py` to Scope) or keep the startup paths within 4 and 6 modules without breaching the 1,200-line limit.
   Gain 5, Work 2, Harm 3
   Disposition: keep The plan scopes the existing startup test to the moving parts, keeps four counted modules for help and version, and names the nine allowed for ordinary hooks. Only empty parent packages are exempt.

2. Blocking: Two upward imports in `repo.py` (`_config_problem` -> `box`/`aws` and `write_state` -> `time_records`) have no task whose Scope can break them
   Raise: Plan gap
   Case: normal use - moving `repo.py` settings validation to `state` and state writes to `git` under the zero-upward-import rule enforced by `CHECK`
   Evidence: `src/forge/repo.py:832-836` imports `forge.box` inside `_config_problem()`, and `src/forge/box.py:18, 30-37` reads `PROVIDERS` and imports `forge.aws` for `aws.REFUSALS["retired"]`. `STATE` moves `_config_problem` to `src/forge/state/settings.py` (layer 1) while `MACHINE-IO` moves `box` and `aws` to `src/forge/adapters/` (layer 3), but `STATE` omits `src/forge/box.py`/`src/forge/aws.py` and `MACHINE-IO` omits `src/forge/state/settings.py`, so neither task can share provider-setting data below `adapters` without duplication or an illegal `state -> adapters` edge. Similarly, `src/forge/repo.py:1078-1083` imports `forge.time_records` for `date_transitions()` inside `write_state()`. `GIT` moves `write_state` to `src/forge/git/item_records.py` (layer 2) while `STATUS` moves `time_records` to `src/forge/workflows/time_records.py` (layer 4). `date_transitions` (`src/forge/time_records.py:31-48`) only calls `repo.now()` and belongs in `src/forge/state/item_records.py`, yet neither `STATE` nor `GIT` has `src/forge/time_records.py` in Scope, `GIT` lacks `src/forge/state/item_records.py`, and `STATUS` lacks both `src/forge/state/item_records.py` and `src/forge/git/item_records.py`. Pin where both helpers live and add the missing files to the owning tasks' Scopes.
   Gain 4, Work 1, Harm 2
   Disposition: keep STATE owns provider validation and the retired setting refusal, and GIT owns moving lifecycle timestamps into state item records. Both parts now name the source files and existing tests needed to remove the back edges.

3. Blocking: Existing upgrade and chat-survival tests patch or copy flat `src/forge` files that `STATE` and `PROCESS-IO` replace with shims, without those files in Scope or Tests
   Raise: Plan gap
   Case: normal use - running the full suite after `STATE` moves `KEYS` out of `repo.py` and `PROCESS-IO` moves `codex_turn.py`
   Evidence: `tests/test_upgrade_command.py:52-54` simulates a release that rejects `stage` by replacing `'"stage": str, '` in `src/forge/repo.py` (`src/forge/repo.py:496`). When `STATE` moves `KEYS` to `src/forge/state/settings.py`, that replacement silently does nothing and `test_1_one_command_upgrades_forge_and_opens_its_pull_request[_failed_release_sync_then_rerun]` (`tests/test_upgrade_command.py:343-350`) fails; `tests/test_upgrade_command.py` is absent from `STATE`'s Scope and Tests. Likewise, `PROCESS-IO` moves `src/forge/codex_turn.py` to `src/forge/adapters/codex_turn.py` without `src/forge/codex.py` in Scope, even though `src/forge/codex.py:61, 603` executes `Path(__file__).with_name("codex_turn.py")` in the isolated Codex SDK venv where `forge` is not installed. Even with a `runpy` shim at `src/forge/codex_turn.py`, `tests/test_worker_and_reader_chats_survive_rounds.py:110-111` copies only `ROOT / "src/forge/codex_turn.py"` into `old/src/forge/codex_turn.py` (a `forge-v1.2.2` fixture with no `adapters/` directory), breaking all nine `_old_round` tests in that file; neither `src/forge/codex.py` nor `tests/test_worker_and_reader_chats_survive_rounds.py` is in `PROCESS-IO`'s Scope or Tests.
   Gain 4, Work 1, Harm 2
   Disposition: keep STATE updates the upgrade fixture's settings path. PROCESS-IO updates the SDK launch and smoke-test paths and copies the canonical driver into the old fixture under the filename its launcher expects.

4. Blocking: Moving command modules out of `src/forge/*.py` silently turns `test_9_nothing_changes_outside_a_pull_request` hollow
   Raise: Gate
   Case: normal use - moving command modules into `src/forge/workflows/*.py` without updating `tests/test_contracts.py`
   Evidence: `tests/test_contracts.py:583-593` discovers commands by scanning `SOURCE.glob("*.py")` (non-recursive) for top-level `COMMANDS = [...]` list literals. Once command modules move to `src/forge/workflows/*.py`, the root forwarding shims have no `COMMANDS` list literal, so `_commands()` returns `{}`, `changing` on `tests/test_contracts.py:684` becomes empty, and `assert not changing - ran` (`tests/test_contracts.py:685`) passes vacuously without checking any state-changing command. Add `tests/test_contracts.py` to `COMMANDS` (or `SETUP`) so `_commands()` scans `src/forge/workflows/*.py` and asserts the discovered command map is non-empty.
   Gain 4, Work 1, Harm 3
   Disposition: keep COMMANDS updates the existing contract test to look in both declaration directories and require state-changing commands before checking that it exercised them.

5. Blocking: Split: PLAN → PLAN-RECORDS + PLAN-COMMANDS, Split: RUN → RUN-AGENTS + RUN-ORCHESTRATION, and Split: STATUS → STATUS-FACTS + STATUS-BOARD
   Raise: Plan gap
   Case: normal use - each of `PLAN`, `RUN`, and `STATUS` exceeds the owner's roughly 400-line limit on edited lines and forwarding code
   Evidence: The owner's answer (7 Dec 2026) applies the roughly 400-line limit per part to edited lines and forwarding code, excluding unchanged lines moved. At the current commit, `PLAN` has 31 Scope files (15 moved root modules, 337 top-level definitions, 99 intra-`forge` import statements, 9 internal mutual-import pairs, plus new `src/forge/workflows/plan_records.py`); `RUN` has 30 Scope files (15 moved root modules including three mixed modules `codex.py`, `antigravity.py`, and `event_log.py` whose exported names must each forward to their separate owners, 411 top-level definitions, 103 intra-`forge` import statements, 13 internal mutual-import pairs, plus `src/forge/workflows/run_records.py` and `src/forge/repo.py`); and `STATUS` has 29 Scope files (13 moved root modules, 237 top-level definitions, 40 intra-`forge` import statements, 7 internal mutual-import pairs, plus `src/forge/workflows/status_facts.py`, `workflows/runner.py`, and `workflows/releases.py`). Each task's forwarding shims, import rewrites, and cycle-breaking edits substantially exceed 400 lines. Split `PLAN` into shared plan records/helpers vs story/task/approval/intake commands, `RUN` into agent/log/hook modules vs worker/runner/stops/doctor orchestration, and `STATUS` into facts/timing/metrics modules vs board/server/nextstep presenters.
   Gain 4, Work 2, Harm 2
   Disposition: keep The plan splits the three parts in the existing task table and updates their dependencies so the owner's limit on edits and forwarding code still applies.

6. Advisory: Unproven: item 4: editing moved `src/forge/workflows/prcheck.py` would skip workflow-reader tests under `small` selection
   Raise: Test
   Evidence: `src/forge/fasttest.py:436` checks `(workflows | {"src/forge/prcheck.py"}).intersection(changed)` to select `.github/workflows/*.yml` readers when `test_select = "small"`. After `TEST` moves `prcheck.py` to `src/forge/workflows/prcheck.py`, `tests/test_generated_workflow_readers.py:19` still passes because it edits `"src/forge/prcheck.py"`, while future edits to `src/forge/workflows/prcheck.py` would skip workflow-reader tests. Update `src/forge/workflows/fasttest.py` in `TEST` to include `"src/forge/workflows/prcheck.py"` and cover it in `tests/test_generated_workflow_readers.py`.
   Gain 3, Work 1, Harm 2

## Round 2

No findings.
