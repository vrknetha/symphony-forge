# One work queue with an order the owner can change

2 parts · Risks: saved order is local to this clone · New moving parts: one shared work queue

## What changes for you

- See one row per approved story part or started fix, with its position, title, state, and next automatic action or named blocker.
- Move an item before or after another with one command. The move changes its priority while preserving its state, dependencies, and required checks.

Design: docs/design/FORGE-WORKQUEUE-1/ (305d6f22cd039ad07ce5851499872c0813e1f9c1)

## Why

Forge next lists work by story and then by fix, the board groups work by stage, and the runner separately filters what it can start. Owners have no single list that shows what is waiting, why it is waiting, and which eligible item Forge will pick next.

## Done when

1. **First, verify the same queue in Forge next and the board using a mix of approved parts, local and published work, and pull requests. Each item appears once, including held, combined, and merged items that still need cleanup.**
2. **Moving an item before or after another persists only the owner's order in the existing record. Forge derives the rows from plans, local and published records, worktrees, and pull requests without a new database.**
3. **After a restart, Forge next and the board show the saved order, and the runner picks eligible work in that order while blocked items remain visible.**
4. **New and adopted repos get the queue at setup, and existing repos get it on upgrade with their current work intact. The shipped Forge guide explains how to reorder items.**

## Risks

- A move is shared across this clone's linked worktrees. A separate clone has its own order.
- Pull request and check data can lag. Keep a row waiting when evidence for its current commit is missing, and let the runner check eligibility again before acting.

## For the builders

### Done-when details

1. Use `workqueue.py` to build ordered rows from the plan, worktree, Git refs, work records and bulk pull request data the views already read. Join by `STORY/PART` or fix name. Reconcile local and published records against the current pull request head. Include unstarted approved parts, held items, and published work without a local checkout. Keep a merged item until its worktree is removed through the existing cleanup path, even if its story is done. Use existing readiness rules for the next action or named blocker. Where the bulk evidence identifies changes being tested together, give each member its own row with the same group mark. An older merge-train draft can supply that evidence through its branch and title. Check current GitHub queue evidence for newer work and use the ordinary checks wait when group membership is unknown. Keep the group itself out of the rows.

   Follow the approved design. Plain `forge next` adds the first five rows and points to `forge next --queue` for the full list, where the existing item keys let the owner identify the move operands. Keep the existing planning and approval advice and the machine-readable next-step output. Add the Stages / Queue switch to Now, with the current Stages view and the read-only Queue view. Show place, title, kind, state and action or blocker. All, Story parts and Fixes filter without renumbering. Make the small Now controls 40 px tall at phone width.

   In `test_1_views_share_the_work_queue`, check expected rows and blockers in terminal output and the live board. Use a mixed repo with duplicate local and published evidence, a published item without a checkout, a held part, a combined check, a stale check result, and a merged item whose worktree cleanup must keep. Check the preview, the filters and phone controls. Run ordinary cleanup once the worktree can be removed and verify that the row disappears from both views.

2. Support `forge next --move ITEM --before OTHER` and `forge next --move ITEM --after OTHER`. Resolve both keys against the same queue and validate before writing. Store the ordered keys in the existing clone's shared Git config under `forge.queueOrder`, with a mark on each key the owner has explicitly moved so the board can show “Moved by you” on that row. Use canonical key order when nothing is saved. Preserve the order of other visible items and put newly discovered keys after the saved keys. Hide missing keys and keep their saved place for when they return.

   Report the old and new positions and explain whether the moved item still waits and which item is next eligible. Add the move instruction to the read-only Queue view. Reject missing, unknown or identical operands, extra or conflicting directions, and moves combined with `--queue`, `--wait` or `--offline`. Keep moves and full queue reads outside the ordinary `next` cleanup path. In `test_2_move_saves_only_the_order`, run both move forms from linked worktrees. Check the live board updates without a reload and marks only the explicitly moved rows. Check the order of new and returning items, confirm failed moves preserve the order, and compare work records, refs and checkout contents before and after successful moves.

3. Extend the shared `ordered_ids(top, ids)` ordering to one runner dispatch pass across unstarted parts and started local work. Read the saved order on each pass. Apply existing eligibility, dependency, check, hold, retry, capacity and merge rules at dispatch. Leave blocked candidates visible with their reasons, including owner decisions and work outside the runner's current work window. Existing running work carries on. Have the board watch the common Git config through its existing snapshot refresh.

   In `test_3_restart_picks_eligible_work_in_saved_order`, save an order with a blocked part above an eligible started fix and an eligible unstarted part, with the eligible pair reversed from their default order. Restart the runner and board. Compare the saved order in the terminal and the board. Observe the real runner dispatching the fix before the eligible part, and verify that the blocked part dispatches only after its original gate clears.

4. Deliver the views, move command and coordinator guide through existing init, adoption and installed-release upgrade paths. Reuse current work records and start with the default order when nothing is saved. In `test_4_setup_ships_the_work_queue`, exercise the queue and move command after fresh init and live-app adoption, and verify the guide in both hosts. Extend the existing earlier-to-installed journey in `tests/test_upgrade_to_installed_release.py`. Give its existing published part an approved plan via `History.story()` before pinning the old version. After upgrade, find the same part by key in the live queue and verify that both host guides explain reordering. Keep the existing upgrade evidence. Update the canonical guide and regenerate the tracked command reference from the CLI.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| VIEW | Show one work queue | One row per item in `forge next` and on the board, with the same order and reason for waiting | 1 | `src/forge/workqueue.py`, `src/forge/nextstep.py`, `src/forge/cli.py`, `src/forge/board.py`, `src/forge/board_app/now.js`, `src/forge/board_app/now.css`, `tests/test_work_queue.py` | `tests/test_work_queue.py::test_1_views_share_the_work_queue` and the next-step, batch and board checks in Notes | | yes |
| ORDER | Save and follow the owner's order | A relative move, live refresh, runner selection in saved order, and the guide at setup and upgrade | 2, 3, 4 | `src/forge/workqueue.py`, `src/forge/nextstep.py`, `src/forge/cli.py`, `src/forge/board_app/now.js`, `src/forge/board_server.py`, `src/forge/runner.py`, `src/forge/templates/skill.md`, `docs/commands.md`, `tests/test_work_queue.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_work_queue.py::test_2_move_saves_only_the_order`, `tests/test_work_queue.py::test_3_restart_picks_eligible_work_in_saved_order`, `tests/test_work_queue.py::test_4_setup_ships_the_work_queue`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` and the runner checks in Notes | VIEW, FORGE-SOURCES-1/GUIDE | yes |

New moving parts: one shared work queue derived on read and one Git config entry for the owner's order (1–3).

## Notes

- Plans own dependencies. Git and GitHub own work and check state. Use the existing bulk reads for the queue, including combined-check evidence where available. The runner only needs to rank the candidates it already reads.
- Keep both parts near 400 changed code lines. Share the row and ordering logic in `workqueue.py` and reuse the existing readiness logic. `nextstep.py` and `board.py` are at or near the file size limit. Reuse the runner's dispatch and retry code in ORDER.
- VIEW can start alongside the other stories. ORDER owns the queue instructions in `src/forge/templates/skill.md` and `docs/commands.md`. The shared-inputs part owns its test instructions. Wait for the source guide part before extending the existing upgrade test so its canonical-guide assertions carry forward. The source guide part owns the two host entry files. Client setup and upgrade still render both full guides.
- Agent build files and shared test input files are outside both parts. Use the current subprocess and browser fixtures with the existing GitHub and worker test doubles. The test setup part owns shared fixture and tool changes. Set `STORY = "FORGE-WORKQUEUE-1"` in `tests/test_work_queue.py` and keep the new cases in that file and the named upgrade test.
- For VIEW, rerun `tests/test_machine_views.py`, `tests/test_next_batches_ready_merges.py`, `tests/test_board_now_screen.py`, `tests/test_board_github_once.py`, and `tests/test_machine_views_stay_fast.py`. For ORDER, rerun `tests/test_board_server.py`, `tests/test_runner_keeps_work_moving.py`, and `tests/test_runner_restart_repeats_nothing.py`. Both parts run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.

### Owner's answer

Can you add the work queue design, showing how it fits with the board's current stage view and what people see in the terminal when they view the queue or move an item?

Owner answer (7 Dec 2026): use the designs in docs/design/FORGE-WORKQUEUE-1/. The queue view is a Stages / Queue switch on the Now page. In the terminal, `forge next --queue` shows the queue and `forge next --move <item> --before <other>` (or `--after`) moves an item; there is no new command. On phone width the board's small buttons are 40 px tall instead of 24 px.

