# Easier command help and fast offline status

2 parts · Risks: none · New moving parts: none

## What changes for you

- People can find everyday and advanced commands in separate sections of Forge help.
- Coordinators can check runner status and see what needs their attention while offline.

Design: none (both changes fit the existing help and status steps)

## Why

Forge help mixes everyday commands with internal commands in one list, and the current status command queries GitHub even when the coordinator only needs local status.

## Done when

1. **`forge --help` shows Everyday and Advanced sections and omits internal commands such as `hook` and `handback`, which remain callable.**
2. **`forge next --offline` prints runner status and locally recorded open owner stops in under one second with zero GitHub calls.**
3. **Plain `forge next` still shows the full report, including GitHub status.**
4. **New and upgraded client repos get guidance on when to use offline status.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Show `start`, `next`, `board`, `lanes`, `ask`, `work`, `test`, `close`, `land` and `merge` under Everyday. Put the other public commands and groups under Advanced. List each public name once across the two sections. Hide `hook` and `handback` from the whole root help output, including usage, while keeping their routes and direct help. Use the existing command registry and preserve lazy loading, nested help and command errors. Keep the command-count check and reference page check covering the full callable inventory.
2. Take the offline path before the online report does any cleanup or remote work. Use `runner.active()` for the runner and `stops.open_list()` for the current repo's saved open stops. Label the report as offline. Show paused when the live runner record contains the `paused` key, including `"paused": []`. Show running for a live record without that key and stopped when `runner.active()` returns no live record. Show each open stop's saved reason and next step, and say when there are no open stops. Apply the existing local rules for stops that have cleared. Skip repo registration and runner wake in the command's exit path. Refuse `--offline --wait` with a nonzero usage error that names both flags. Prove all three runner states, including an idle paused runner with `"paused": []`, and the refusal through the command on a new client repo. Also prove that a saved stop is visible from a linked worktree and a locally cleared stop is omitted. Use a configuration where the command would normally wake the runner, then verify offline status starts no runner. Disable network access and record any GitHub CLI invocation, even one whose failure Forge would catch. Time the normal launcher from process start to exit, after setup, with a saved stop and with no open stops. Record both times under one second and the count of GitHub calls as builder proof. Keep the wall-clock threshold out of pytest assertions.
3. Exercise plain `forge next` with the established GitHub test fixture. Verify that the report includes the current pull request and its check status, and that the command makes the expected GitHub calls. Run the existing `--wait` coverage as well.
4. Add the guidance to the shipped Forge guide and refresh the checked-in guides and command reference from their sources. Explain when to use `forge next --offline` for local runner state and saved owner stops, and when to use plain `forge next` for current GitHub status. Check that a new client repo receives the wording through init and that the existing upgrade-to-installed-release test proves both client guides receive it on upgrade.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| T1 | Offline runner status | A quick local report, the existing full GitHub report, and guidance shipped to clients | 2, 3, 4 | `src/forge/cli.py`, `src/forge/nextstep.py`, `src/forge/stops.py`, `src/forge/templates/skill.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/SKILL.md`, `docs/commands.md`, `tests/test_next_offline.py`, `tests/test_split_commands.py` | Add and run `tests/test_next_offline.py` with `STORY = "FORGE-CLI-OFFLINE-1"`. Its `test_2_*` proves the offline command cases in item 2, including running, idle paused, stopped, and the combined-flags refusal. Its `test_4_*` checks both guides after init. Run `tests/test_runner_wait_for_stop.py` for the existing `--wait` coverage. Update the direct `next --help` expectation in `tests/test_split_commands.py` and run it through `tests/test_commands_load_only_their_owner.py::test_3_root_groups_and_commands_keep_their_help`. Run `tests/test_next_local_progress.py::test_4_failed_checks_override_next_only_for_the_current_pull_request_head` and `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`. Record the offline timing and zero-call proof from item 2. | | yes | |
| T2 | Group the top-level help | Separate Everyday and Advanced help while keeping internal commands callable | 1 | `src/forge/cli.py`, `tests/test_split_commands.py`, `tests/test_tools_questions.py`, `tests/test_rules.py`, `tests/test_standards.py` | Update the root expectation in `tests/test_split_commands.py` and run it through `tests/test_commands_load_only_their_owner.py::test_3_root_groups_and_commands_keep_their_help`. Run that file's `test_4_command_help_parses_only_its_owner_and_builds_only_its_command` and `test_1_new_clients_git_commit_and_push_build_only_their_hook`, plus `tests/test_reprint_intake_prompt.py::test_1_start_and_next_print_the_saved_offer_and_its_handback_command_runs`. Update and run `tests/test_tools_questions.py::test_2_questions_use_the_session_explorer_in_new_and_earlier_adopted_repos`, `tests/test_rules.py::test_5_forge_stays_small` and `tests/test_standards.py::test_36_client_apps_simple` for the new root help. | T1 | yes | |

New moving parts: none

## Notes

- T1 owns the command dispatch and the generated files. T2 follows T1 because both touch `src/forge/cli.py`. T2 changes only the help presentation there and keeps T1's command behavior. In `tests/test_split_commands.py`, they update the direct `next` and root expectations respectively.
- `src/forge/nextstep.py` is already at the 1,200-line cap. Keep the offline dispatch small and put the report alongside the existing stop reader in `src/forge/stops.py`. Run the repo's two required rule checks in each builder round.
- New clients get the command changes with their installed Forge and the guide at init or adoption. Existing clients get the same command changes with the upgraded Forge and the guide through upgrade's sync step. Both use the runner and stop records they already have. The offline report reflects the last locally recorded state.

### Choices made while answering notes

- Treat the presence of the `paused` key on a live runner record as paused because Forge writes an empty list when it pauses an idle runner. Check running, idle paused, and stopped through the command so a hardcoded status cannot pass.
- Refuse `--offline --wait` with a usage error naming both flags because offline status returns a snapshot and `--wait` asks the command to stay open for a new stop.
- Give the offline command and new-client guide checks their own story test file because the existing `--wait` file already uses another story's rule numbers. Run that existing file as regression coverage for `--wait`.
- Keep the one-second limit in the recorded timing proof because machine load can make a wall-clock assertion unreliable in pytest.
