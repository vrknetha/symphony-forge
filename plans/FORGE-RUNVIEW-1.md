# Runner progress and alerts across hosts

2 parts · Risks: live wait delivery needs proof in both hosts · New moving parts: one Windows notification helper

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

Codex and Antigravity still need to show that a background wait returns its result to the same open chat. If either host fails that check, the wait and resume work remains incomplete.

## For the builders

### Done-when details
1. Before changing the guide, use the existing `forge next --wait` in live Codex and Antigravity coordinator sessions. In each host, start one background wait while disposable Forge work is active. Trigger a new owner stop, see the reason and next step in the same open chat, then handle the stop. Start a fresh wait before triggering a second, distinct stop. Record the host versions, the exact steps and both results. Both hosts must pass before the guide update ships.

   Update the wait instructions in the shared guide with the proven steps. Verify Antigravity gets the instructions through the Codex skill path registered in `.agents/skills.json`. Extend the existing new-repo test, `tests/test_runner_wait_for_stop.py::test_6_wait_keeps_saved_stops_on_a_new_repo`, to check the shipped host instructions. Run the existing full-guide comparison in `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` without adding a second upgrade case. Keep the existing command proof in `tests/test_runner_wait_for_stop.py::test_5_wait_returns_on_first_new_stop` and the saved-stop test. Together they cover what happens when a stop is already open and when the wait returns `No work is left.`.
   Owner's split choice for ALERTS: Owner chose split (8 Dec 2026): merge the Windows notice now; Codex and Antigravity wait-and-resume moves to its own fix, starting with Antigravity's .git/forge guard permission error.
2. Add `--watch` to the existing `next` command declaration in `src/forge/nextstep.py` and keep the terminal loop in `src/forge/runner_view.py`. Require a Forge checkout and an interactive terminal for both input and output. Refuse `--wait` with `--watch` and tell the person to choose one. If the checkout or terminal is missing, tell them to run `forge next --watch` in a terminal from a Forge repo. Follow the approved design for the five-second refresh, section order, owner stops at the top, idle and last-merge display, failed refresh, and narrow terminal. Use existing run titles, timing, progress and capacity data where available. Read the latest recorded Forge merge in the current repo from local Git history. Omit the last-merge line when there is no such merge. Keep the last good display and report its age when the snapshot fails. Resume normal updates on the next successful read. Both `q` and Ctrl+C close the view and restore the terminal. Document the command, where it runs, and the exit keys in the shared guide and regenerate `docs/commands.md`.

   Reuse the machine-wide run and capacity snapshot behind `forge lanes --json` through a read-only path. The current queue reader can write back pruned entries and record lane events, so watch must skip both. Use `stops.open_list` as the sole source of owner stops. Read it once per main checkout across remembered repos and the current Forge repo, with a fresh command cache on each refresh. Keep the recorded reason and next step with their repo and item. Use the existing title lookup in the item's worktree. When a plain title is unavailable, show `Work item` with the repo and recorded next step. If a stop read raises an error, use the failed-refresh display so the previous stops stay visible. Route watch before the CLI's normal report and post-command work so opening, refreshing and closing it leave the runner, repo registry and work folders alone. All data comes from the laptop, with no GitHub call. Preserve plain `forge next`, `forge next --wait` and the one-shot lanes command and JSON for the Claude Code pane.

   Use the existing runner fixtures to exercise the CLI through a pseudo-terminal on Linux. Keep the view open across build, test, review and owner-stop transitions. Check the stop's title, repo and next step, then resolve it and check that it clears. Check the idle view before and after a local Forge merge. After a good frame, fail one local Git history read with a test double at the Git command boundary. Check that the last good frame and its age appear during the failed refresh and that the next successful refresh clears the error. At a narrow width, check that long titles end in `…`, each run stays on two lines, and the capacity line drops.

   Check the read-only contract with the runner stopped, the current repo absent from the registry and a dead entry still saved in the machine queue. Open, refresh and close the view. Confirm the dead entry is omitted from the display, the queue and event log stay unchanged, no repo is registered, no runner starts or receives a wake, a finished worktree stays in place, and the GitHub test double records no calls. Check the refusals for conflicting flags, a location outside a Forge repo, and piped input or output at the CLI boundary. Reuse `tests/test_pane_data.py::test_3_lanes_say_who_needs_the_person_and_what_runs_now` to check the one-shot JSON. In a native terminal on Windows, macOS and Linux, check all four design states, the narrow layout and both exit keys while work continues. Record the native results in the task's live proof.
3. Send the Windows desktop notification from the existing new-stop path after Forge records the stop and checks for duplicates. Use the existing repo and work item labels, with the recorded next step first in the body so a long reason cannot hide it. Start `src/forge/windows_notice.py` as a short-lived Python process using the current interpreter and the helper's absolute path. Pass the title and body as two literal arguments and start it without a shell or a visible console. The helper calls `IUserNotification::Show` while the runner continues. Keep delivery best effort when there is no interactive desktop. Leave the current macOS and Linux delivery and end-of-run summary paths in place. [Windows notification API](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-iusernotification-show)

   In native Windows pytest, extend the shared `_install_notifier` fixture to record the title and body at the launch of `windows_notice.py`, using the test harness's Python startup hook alongside existing fixtures such as the fake clock. Intercept only that subprocess launch. Exercise the real runner through the CLI. Check that one launch carries the repo, item and next step and that a wake or restart causes no second launch. Update the shared fixture's users in the builder-question and plan-stop tests that expect no Windows notice. An automatically answered question still produces no owner-stop notice. Linux pull request checks keep exercising the common stop and duplicate handling with `notify-send`. Run the Windows transport assertions on Windows and record the result, with no added CI job. On an interactive Windows desktop with notifications enabled, trigger a stop from the normal background runner and observe one readable notification and no extra console. Wake or restart the runner with that stop still open and confirm there is no second notification. Record the native result in the task's live proof.
   Owner's split choice for ALERTS: Owner chose split (8 Dec 2026): merge the Windows notice now; Codex and Antigravity wait-and-resume moves to its own fix, starting with Antigravity's .git/forge guard permission error.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| ALERTS | Deliver runner stops across hosts | Proves and documents waiting and resuming in both coordinators and sends one Windows desktop notice for a new owner stop. | 1, 3 | `src/forge/stops.py`, `src/forge/windows_notice.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_wait_for_stop.py`, `tests/test_runner_stops_one_item_and_tells_the_owner.py`, `tests/test_runner_answers_builder_questions.py`, `tests/test_runner_plans_a_story_to_approval.py`, `tests/test_runner_stops_a_plan_at_its_limit.py` | `tests/test_runner_wait_for_stop.py::test_5_wait_returns_on_first_new_stop`, `tests/test_runner_wait_for_stop.py::test_6_wait_keeps_saved_stops_on_a_new_repo`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`, `tests/test_runner_stops_one_item_and_tells_the_owner.py::test_3_4_runner_stops_one_item_and_tells_the_owner`, `tests/test_runner_answers_builder_questions.py`, `tests/test_runner_plans_a_story_to_approval.py`, `tests/test_runner_stops_a_plan_at_its_limit.py`. Live Codex and Antigravity wait and resume and native Windows checks in Done-when details. | | yes |
| ALERTS-FOLLOWUP | Follow-up for Deliver runner stops across hosts | Owner chose split (8 Dec 2026): merge the Windows notice now; Codex and Antigravity wait-and-resume moves to its own fix, starting with Antigravity's .git/forge guard permission error. | 1, 3 | `src/forge/stops.py`, `src/forge/windows_notice.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_wait_for_stop.py`, `tests/test_runner_stops_one_item_and_tells_the_owner.py`, `tests/test_runner_answers_builder_questions.py`, `tests/test_runner_plans_a_story_to_approval.py`, `tests/test_runner_stops_a_plan_at_its_limit.py` | `tests/test_runner_wait_for_stop.py::test_5_wait_returns_on_first_new_stop`, `tests/test_runner_wait_for_stop.py::test_6_wait_keeps_saved_stops_on_a_new_repo`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`, `tests/test_runner_stops_one_item_and_tells_the_owner.py::test_3_4_runner_stops_one_item_and_tells_the_owner`, `tests/test_runner_answers_builder_questions.py`, `tests/test_runner_plans_a_story_to_approval.py`, `tests/test_runner_stops_a_plan_at_its_limit.py`. Live Codex and Antigravity wait and resume and native Windows checks in Done-when details. | ALERTS | yes |
| VIEW | Show live progress in a terminal | Opens the approved live view with `forge next --watch` and shows current work and owner stops. | 2 | `src/forge/nextstep.py`, `src/forge/cli.py`, `src/forge/machine.py`, `src/forge/runner_view.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `docs/commands.md`, `tests/test_runner_terminal_view.py` | `tests/test_runner_terminal_view.py::test_2_terminal_view_follows_runner_activity`, CLI checks in the same file for read-only operation and refused inputs, `tests/test_pane_data.py::test_3_lanes_say_who_needs_the_person_and_what_runs_now`. Native terminal checks in Done-when details. | | yes |

New moving parts: one short-lived Windows desktop notification helper (item 3).

## Notes

- New client repos get the behavior and guides when Forge initializes a repo or adopts an app. Existing client repos get the behavior on upgrade and the guides through the upgrade's `forge sync`. The story requires no settings or saved-record changes.
- The Claude Code pane remains a reference for the wording and order. [Claude Code pane design](../docs/design/FORGE-PANE-1/SCREENS.md)
- The runtime paths are separate from the four started parts. The shared paths are the coordinator guides and test files. `ALERTS` owns the wait and resume paragraphs and `VIEW` owns the terminal instructions and command reference. Apply each guide edit to the current template and use `forge sync` for its tracked host files. The guide-source and pull request test parts own their guide layout and test instructions. The test setup part owns fixture and tool setup. This plan uses those fixtures and gives runner behavior assertions to the named test cases.

### Choices made while answering notes

- Round 1. Require successful wait and resume checks in both hosts before shipping the guide update. The story promises the same steps in both, and delivery to the open chat still needs live proof.
- Round 1. Remove the wait between the two parts. Their runtime code and guide paragraphs are separate, and Forge already allows the shared guide paths.
- Round 1. Use a short-lived Windows helper to keep the runner moving while Windows displays the notice. Test its launch and duplicate handling on Windows, and check actual delivery on a Windows desktop because Linux checks cannot exercise that platform path. Update the shared notice fixture's affected callers so their existing assertions still measure the right behavior.
- Round 1. Show the runner's recorded owner stops because each has a reason and a next step. Use one row per repo and item with a plain title or a neutral label when the title is unavailable. Keep the last good frame on a failed read so a refresh error cannot make an open stop appear resolved.
- Round 1. Require a Forge checkout and an interactive terminal because the view is anchored to the current repo and uses terminal controls. Make `--wait` and `--watch` exclusive because one waits for a new stop and the other keeps the view open. Omit the last-merge line until a local merge exists.
- Round 1. Extend CLI proof to cover the view's read-only and offline behavior, refresh recovery, idle display, narrow layout and refusals. The runner transition test alone could pass while the view changes local state or loses its display on a read error.

### Owner's answer

Can you add the design for the standalone terminal view, showing how it opens and closes and what people see when work is running, nothing is running, or an item needs their attention?

Owner answer (7 Dec 2026): use the design in docs/design/FORGE-RUNVIEW-1/. The view opens with `forge next --watch`; there is no new command.

