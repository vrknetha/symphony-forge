# Make Forge’s shared code easier to maintain

4 parts · Risks: none · New moving parts: none

## What changes for you

- Developers can find Git history, run logs and Codex process handling in focused modules while Forge commands and client settings behave as before.

## Why

`repo.py` has reached Forge’s 1,200-line limit before and is still close to it. `codex.py` is at the limit and mixes agent turns and chat migration with file locking used by other parts of Forge.

## Done when

1. **First remove the unused ticket queue left behind by the test lane change and run the existing lane tests with the shared file locks intact.**
2. **Split the two modules in small steps and move review-round validation into its only caller, preserving accepted values and error messages.**
3. **Check callers and Git history before each removal, skip findings the evidence disproves, and pass the existing behavior and module-size checks.**

## Risks

Risks: none

## For the builders

### Done-when details

1. `QUEUE` goes first. Commit `705473935` replaced close’s call to `codex.in_line` with `machine.join("test", ...)`. Recheck that `in_line` has no current callers and `_dropped_if_dead` serves only that queue. Remove those two functions. Keep the shared file locks, item guards, live test and agent lanes, and their log labels in place. The existing lane checks exercise workers and close sharing capacity, FIFO order, removal of a dead waiter, and agent lane capacity. Existing ticket files need no migration or cleanup.
2. Move code by responsibility and keep the existing `repo` and `codex` entry points available to current callers. Use the existing event log module for run records. Keep the new Git module off the lightweight help and hook paths. Keep the six-module limit for ordinary Git commit and push hooks.

   - **Git and run logs.** Move Git blob hashing and commit summaries out of `repo.py`. Keep generated-file detection and blob reads in `repo.py` for the commit hook, including checks on stacked fixes. Keep a single command cache and preserve its lifetime and invalidation, one batch reader per shared Git directory, each worktree’s own `HEAD`, and the current fallback for names the batch reader cannot handle. Move work-log path lookup and timing, event, progress, and run recording into `event_log.py`. Preserve the shared log paths, record fields and IDs, round attribution, and progress flush at run end. Timing writes remain best effort.
   - **Settings.** Keep TOML parsing, `KEYS` (including `stage`), defaults, validation, and the clone-local overlay in `repo.py`. Keep checkout, default-branch, and provider-selected reads on their current paths, including local-setting restrictions. Inline `round_limits.problem` in `_config_problem` and remove the standalone file. For both review-round keys, preserve the default of 2, accept only integers 1 and 2, and keep `<key> must be 1 or 2` in the same refusal with the same `forge doctor` next step. Keep the order and wording of other validation failures.
   - **Process handling.** Move process-group setup, process identity and liveness checks, termination, and the shared file locks out of `codex.py`. Keep Codex turns, chat migration, and item-lock ownership in `codex.py`. Preserve the process identity fields and legacy record handling, reused-PID protection, confirmation that termination completed, and the existing Windows and POSIX locking and process behavior. Use the existing stop and worker checks on each available platform and report which ran.
3. Before each removal, search the current tree for callers, including imports and indirect entry points, and read the Git history that introduced or replaced the code. Record the evidence in the worker handoff. If the evidence shows a removal would break a caller or compatibility case, skip that removal and record why. Run each row’s existing checks through the Forge commands they exercise. In every builder round, also run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`. Keep the 1,200-line module limit and the existing test expectations.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| QUEUE | Remove the unused ticket queue | Deletes the old queue after checking its last caller and proves the shared lanes still work. | 1, 3 | `src/forge/codex.py` | `tests/test_lanes_tests.py`, `tests/test_close_test_runs_wait_in_line.py`, `tests/test_lanes_agents.py` | | no | |
| GIT-LOGS | Move Git hashing, history and run records | Gives Git blob hashing and commit summaries a focused module and puts run recording with the event log. | 2, 3 | `src/forge/repo.py`, `src/forge/git_objects.py`, `src/forge/event_log.py` | `tests/test_git_process_ceiling.py`, `tests/test_signoff_hides_generated_files.py`, `tests/test_codex_worker.py::test_4_turn_log`, `tests/test_item_time_history.py::test_1_looping_item_retains_findings_ci_give_up_owner_wait_and_pull_request_history`, `tests/test_item_time_history.py::test_3_real_lane_wait_is_retained_after_the_lane_is_released`, `tests/test_commands_load_only_their_owner.py` | QUEUE | no | |
| SETTINGS | Inline round-limit validation | Folds the round-limit check into its caller with the same defaults and refusal. | 2, 3 | `src/forge/repo.py`, `src/forge/round_limits.py` | `tests/test_reviewchoice_rounds.py`, `tests/test_personal_worker_choice.py`, `tests/test_personal_review_choice.py`, `tests/test_commands_load_only_their_owner.py`, `tests/test_upgrade_command.py::test_1_one_command_upgrades_forge_and_opens_its_pull_request[_failed_release_sync_then_rerun]` | GIT-LOGS | no | |
| PROCESS | Move process control and file locks | Gives shared process and file-lock operations a focused module while keeping Codex callers working. | 2, 3 | `src/forge/codex.py`, `src/forge/process_control.py` | `tests/test_codex_record.py`, `tests/test_stop_confirms_terminated_processes.py`, `tests/test_pid_reuse_keeps_run.py`, `tests/test_waiters_share_check_status.py`, `tests/test_lanes_tests.py` | QUEUE | no | |

New moving parts: none

## Notes

- `705473935` moved the last ticket-queue caller to the shared test lane. The file locks still have independent callers in lane admission, event logs, runner coordination, and GitHub check polling.
- `59cbc8ffe` introduced `round_limits.py`. The only current caller is `_config_problem`; `routing.py` and the local overlay also use that validation path. `FORGE-FULLCAP-1` recorded `repo.py` at the ceiling. At planning time it has 1,194 lines and `codex.py` has 1,200.
- New client repos get the reorganized Forge code on init or adoption. Existing client repos get it when they upgrade. Commands, client settings, on-disk records, and the upgrade steps stay the same.

### Choices made while answering notes

- Keep the ordinary Git hooks within six Forge modules. Leave generated-file detection and blob readers in `repo.py` because pre-commit checks generated marks and can read a parent fix’s state when fixes are stacked.
- Limit settings work to inlining the round-limit check. Pre-commit uses the checkout’s TOML reader, so keep parsing, defaults, validation, and the clone-local overlay together in `repo.py`. Keep the same default, accepted values, and refusal for both round-limit keys because this is an internal cleanup.
- Keep `KEYS` and its `stage` entry where the upgrade test’s fake release can remove the entry. Name the existing failed-sync-and-retry case in the settings checks so the builder runs it directly.
