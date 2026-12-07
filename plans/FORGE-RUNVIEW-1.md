# Runner progress and alerts across hosts

2 parts · Risks: none · New moving parts: one Windows notification helper

## What changes for you

- People can open a live runner view in their terminal on Windows, macOS, or Linux with `forge next --watch`. (Source: the owner's story brief, 6 Dec 2026, and design choice, 7 Dec 2026)
- Windows owners get a desktop notification when the runner needs their attention. (Source: the owner's story brief, 6 Dec 2026)
- Codex and Antigravity coordinators follow the same wait and resume steps as Claude Code. (Source: the owner's story brief, 6 Dec 2026)

Design: docs/design/FORGE-RUNVIEW-1/ (9fa3782b310d59e23056a86fb1183ff330b43427)

## Why

The live pane and background wait guidance are specific to Claude Code, and the desktop notification code skips Windows.
Outside Claude Code, people have to check again to see whether work has moved or needs their attention.

## Done when

1. **First prove that a coordinator in Codex and Antigravity can use the existing wait command to hear about a new runner stop and start waiting again after handling it, then ship the proven steps in the shared guide for new and upgraded repos.**
2. **On Windows, macOS, and Linux, the terminal view updates as builds, tests, and reviews change and shows when the owner needs to act.**
3. **On a Windows desktop, a new owner stop produces one notification naming the repo, the work item, and the next step.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Before changing the guide, use the existing `forge next --wait` in live Codex and Antigravity coordinator sessions. In each host, start one background wait while disposable Forge work is active. Trigger a new owner stop, see the reason and next step in the same open chat, then handle the stop. Start a fresh wait before triggering a second, distinct stop. Record the host versions, the exact steps and both results. If a host cannot deliver the completed output to the chat, record where the proof stopped and keep that host's guide update pending.

   Update the wait instructions in the shared guide with the proven steps. Verify Antigravity gets the instructions through the Codex skill path registered in `.agents/skills.json`. Extend the existing new-repo test, `tests/test_runner_wait_for_stop.py::test_6_wait_keeps_saved_stops_on_a_new_repo`, to check the shipped host instructions. Run the existing full-guide comparison in `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` without adding a second upgrade case. Keep the existing command proof in `tests/test_runner_wait_for_stop.py::test_5_wait_returns_on_first_new_stop` and the saved-stop test. Together they cover what happens when a stop is already open and when the wait returns `No work is left.`.
2. Add `--watch` to the existing `next` command declaration in `src/forge/nextstep.py` and keep the terminal loop in `src/forge/runner_view.py`. Follow the approved design for the five-second refresh, section order, owner stops at the top, idle and last-merge display, failed refresh, and narrow terminal. Use existing run titles, timing, progress and capacity data where available, and use local Git history for the last recorded merge in the current repo. Keep the last good display and report its age when the snapshot fails. Resume normal updates on the next successful read. Both `q` and Ctrl+C close the view and restore the terminal. Document the command and exit keys in the shared guide and regenerate `docs/commands.md`.

   Reuse the machine-wide snapshot behind `forge lanes --json` through a read-only path. The current queue reader can write back pruned entries and record lane events, so the watch path must skip that writeback. Read `stops.open_list` for remembered repos and the current Forge repo, with a fresh command cache on each refresh. Keep the repo and work item together when showing a stop and its next step. Route watch before the CLI's normal report and post-command work so opening, refreshing and closing it leave the runner, repo registry and work folders alone. All data comes from the laptop, with no GitHub call. Preserve plain `forge next`, `forge next --wait` and the one-shot lanes command and JSON for the Claude Code pane.

   Use one CLI test in a disposable repo to keep the view open across real Forge build, test, review and owner-stop transitions, then resolve the stop and check that it clears. Use the existing runner and test fixtures with doubles at the model and GitHub boundaries. Reuse `tests/test_pane_data.py::test_3_lanes_say_who_needs_the_person_and_what_runs_now` to check the one-shot JSON. In a native terminal on Windows, macOS and Linux, check all four design states, the narrow layout and both exit keys while work continues. Record the native results in the task's live proof.
3. Send the Windows desktop notification from the existing new-stop path after Forge records the stop and checks for duplicates. Use the existing repo and work item labels, with the recorded next step first in the body so a long reason cannot hide it. Pass those values as literal text to one short-lived helper using a built-in Windows notification API, with no visible console. Keep delivery best effort when there is no interactive desktop. Leave the current macOS and Linux delivery and end-of-run summary paths in place.

   Extend the existing runner stop test to capture Windows delivery at the helper boundary, including the repo, item and next step, and confirm a runner wake or restart sends no duplicate. Retain the macOS and Linux cases. In a signed-in Windows desktop with notifications enabled, trigger a stop from the normal background runner and observe one readable notification and no extra console. Wake or restart the runner with that stop still open and confirm there is no second notification. Record the native result in the task's live proof. [Windows notification API](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nn-shobjidl_core-iusernotification)

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| ALERTS | Deliver runner stops across hosts | Proves and documents waiting and resuming in both coordinators and sends one Windows desktop notice for a new owner stop. | 1, 3 | `src/forge/stops.py`, `src/forge/windows_notice.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_wait_for_stop.py`, `tests/test_runner_stops_one_item_and_tells_the_owner.py` | `tests/test_runner_wait_for_stop.py::test_5_wait_returns_on_first_new_stop`, `tests/test_runner_wait_for_stop.py::test_6_wait_keeps_saved_stops_on_a_new_repo`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`, `tests/test_runner_stops_one_item_and_tells_the_owner.py::test_3_4_runner_stops_one_item_and_tells_the_owner`. Live Codex and Antigravity wait and resume and signed-in Windows desktop checks in Done-when details. | | yes |
| VIEW | Show live progress in a terminal | Opens the approved live view with `forge next --watch` and shows current work and owner stops. | 2 | `src/forge/nextstep.py`, `src/forge/cli.py`, `src/forge/machine.py`, `src/forge/runner_view.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `docs/commands.md`, `tests/test_runner_terminal_view.py` | `tests/test_runner_terminal_view.py::test_2_terminal_view_follows_runner_activity`, `tests/test_pane_data.py::test_3_lanes_say_who_needs_the_person_and_what_runs_now`. Native terminal checks in Done-when details. | ALERTS | yes |

New moving parts: one short-lived Windows desktop notification helper (item 3).

## Notes

- New client repos get the behavior and guides when Forge initializes a repo or adopts an app. Existing client repos get the behavior on upgrade and the guides through the upgrade's `forge sync`. The story requires no settings or saved-record changes.
- `VIEW` follows `ALERTS` so the proven wait instructions are in the shared guide before the terminal command is added. The Claude Code pane remains a reference for the wording and order. [Claude Code pane design](../docs/design/FORGE-PANE-1/SCREENS.md)
- The runtime paths are separate from the four started parts. The shared paths are the coordinator guides and test files. `ALERTS` owns the wait and resume paragraphs and `VIEW` owns the terminal instructions and command reference. Apply each guide edit to the current template and use `forge sync` for its tracked host files. The guide-source and pull request test parts own their guide layout and test instructions. The test setup part owns fixture and tool setup. This plan uses those fixtures and gives runner behavior assertions to the named test cases.

### Owner's answer

Can you add the design for the standalone terminal view, showing how it opens and closes and what people see when work is running, nothing is running, or an item needs their attention?

Owner answer (7 Dec 2026): use the design in docs/design/FORGE-RUNVIEW-1/. The view opens with `forge next --watch`; there is no new command.

