# Runner progress and alerts across hosts

2 parts · Risks: none · New moving parts: one Windows notification helper

## What changes for you

- People can watch runner progress live in the runner terminal view on Windows, macOS, or Linux. (Source: the owner's story brief, 6 Dec 2026)
- Windows owners get a desktop notification when the runner needs their attention. (Source: the owner's story brief, 6 Dec 2026)
- Codex and Antigravity coordinators follow the same wait and resume steps as Claude Code. (Source: the owner's story brief, 6 Dec 2026)

Design: docs/design/FORGE-RUNVIEW-1/ (9fa3782b310d59e23056a86fb1183ff330b43427)

## Why

The live pane and background wait guidance are specific to Claude Code, and the desktop notification code skips Windows.
Outside Claude Code, people have to check again to see whether work has moved or needs their attention.

## Done when

1. **First, prove in Codex and Antigravity that the existing forge next --wait command reports a new runner event and can be restarted after handling it, then ship those steps in the shared coordinator guide for new and upgraded repos.**
2. **On Windows, macOS, and Linux, the terminal view updates as builds, tests, and reviews change and shows when the owner needs to act.**
3. **On a Windows desktop, a new owner stop produces one notification naming the repo, the work item, and the next step.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Before changing the guide, use the existing `forge next --wait` in a live Codex coordinator session and a live Antigravity coordinator session. In each host, start one background wait while disposable Forge work is active. Trigger a new owner stop, let the host surface the command's completed output with the reason and next step, then handle the stop. Start a fresh wait before triggering the second, distinct stop. Capture the host versions, steps and both results. The existing command ignores stops that were already open when the wait began and returns `No work is left.` when there is no active work or open stop. Retain the existing command tests for both behaviors. If either host cannot surface the result in the coordinator session, report where the proof stopped before publishing its instructions. Update the shared guide with the proven host steps and verify the Antigravity adapter uses the Codex copy. Use the existing new-repo guide test and the existing upgrade test for distribution.
2. Add a foreground watch mode to `forge lanes` and follow the owner's terminal design for entry, display and exit. Reuse its existing machine-wide run snapshot and read the runner's current owner stops through `stops.open_list` for remembered repos and the current Forge repo. Keep the repo and item paired when showing a stop. Read fresh facts on each refresh using a fresh command cache. Opening, refreshing and closing the view only reads state. It does not wake a runner, remove a work folder or query GitHub. Preserve the one-shot command and its JSON output for the Claude Code pane. One CLI test should keep the view open across real Forge build, test, review and owner-stop transitions in a disposable repo, then resolve the stop and check that it clears. The model and GitHub can use the existing test doubles. Run the command test and check the approved display and exit in a native terminal on Windows, macOS and Linux. Keep that evidence distinct from the automated output check.
3. Send the Windows desktop notification from the existing new-stop path after Forge records the stop and checks for duplicates. Use the existing repo and work item labels and put the recorded next step first in the body so a long stop reason cannot hide it. Pass those values as literal text to one short-lived helper using the built-in Windows notification API. Keep delivery best effort when there is no interactive desktop. Extend the existing runner stop test to capture Windows delivery, including the repo, work item and next step, and check that a wake or restart does not send the same notification again. Retain the macOS and Linux cases. In a signed-in Windows desktop with notifications enabled, trigger a stop from the normal background runner and observe one readable notification and no extra console. Wake or restart the runner against that same open stop and check that it does not notify again. Record the native result separately from the test at the delivery boundary. [Windows notification API](https://learn.microsoft.com/en-us/windows/desktop/api/shobjidl_core/nn-shobjidl_core-iusernotification)

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| ALERTS | Deliver runner stops across hosts | Proves and documents waiting and resuming in both coordinators and sends one Windows desktop notice for a new owner stop. | 1, 3 | `src/forge/stops.py`, `src/forge/windows_notice.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_wait_for_stop.py`, `tests/test_runner_stops_one_item_and_tells_the_owner.py` | `tests/test_runner_wait_for_stop.py::test_5_wait_returns_on_first_new_stop`, `tests/test_runner_wait_for_stop.py::test_6_wait_keeps_saved_stops_on_a_new_repo`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`, `tests/test_runner_stops_one_item_and_tells_the_owner.py::test_3_4_runner_stops_one_item_and_tells_the_owner`. Live Codex and Antigravity wait and resume and signed-in Windows desktop checks in Done-when details. | | yes |
| VIEW | Show live progress in a terminal | Watches build, test and review progress and shows current owner stops. | 2 | `src/forge/machine.py`, `src/forge/cli.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `docs/commands.md`, `tests/test_runner_terminal_view.py` | `tests/test_runner_terminal_view.py::test_2_terminal_view_follows_runner_activity`, `tests/test_pane_data.py::test_3_lanes_say_who_needs_the_person_and_what_runs_now`. Native terminal checks in Done-when details. | ALERTS | yes |

New moving parts: one short-lived Windows desktop notification helper (item 3).

## Notes

- New client repos get the behavior and guides when Forge initializes a repo or adopts an app. Existing client repos get the behavior on upgrade and the guides through the upgrade's `forge sync`. No settings or saved records need to change.
- `ALERTS` extends the existing wait and notice flow. Windows delivery is for new owner stops. The end-of-run summary continues to use the existing platform behavior.
- `VIEW` follows `ALERTS` so the proven wait instructions are in the shared guide before adding the terminal command.
- The earlier pane design applies inside Claude Code. The standalone terminal view needs its own design in `docs/design/FORGE-RUNVIEW-1/` before the plan can go to cold read. [Claude Code pane design](../docs/design/FORGE-PANE-1/SCREENS.md)

### Question for the owner

Can you add the design for the standalone terminal view, showing how it opens and closes and what people see when work is running, nothing is running, or an item needs their attention?

Owner answer (7 Dec 2026): use the design in docs/design/FORGE-RUNVIEW-1/. The view opens with `forge next --watch`; there is no new command.

