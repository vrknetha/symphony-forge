# One work queue with an order the owner can change

2 parts · Risks: none · New moving parts: one shared work queue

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

Risks: none

## For the builders

### Done-when details

1. Build the queue once per view from the existing plan, worktree, Git ref, item record and pull request reads. Use the canonical `STORY/PART` or fix name to join those sources. Read the current approved plan and reconcile local and published state with the current pull request head using the existing helpers. Include unstarted approved parts, work waiting on a dependency, hold or owner decision, and published work with no local checkout. Keep a merged item while its local folder still needs cleanup, even if its story is done. Use the existing cleanup checks. For changes being tested together, keep one row per member and use the existing merge-train draft branch and title from the bulk pull request list to explain the wait when that evidence is available. Leave the draft itself out of the queue. Use existing readiness rules for row advice. A missing check result leaves the wait in place. Pin the shared row contract in `workqueue.py` with `id`, `position`, `title`, `state`, and the next action or blocker, plus the shared `ordered_ids(top, ids)` function. Both views render that order. Keep the existing plan and approval advice and the machine-readable next-step contract. In `test_1_views_share_the_work_queue`, compare the actual `forge next` rows with the live board's rendered rows for a mixed repo, including duplicate sources, a held part, a combined check and a merged item with a folder that cleanup must keep. Confirm the cleaned-up item disappears from both views.
2. Support `forge next --move ITEM --before OTHER` and `forge next --move ITEM --after OTHER`. Resolve both operands against the same live queue. Use the existing clone's shared Git config record to store only the ordered item keys in `forge.queueOrder`. With no saved order, compare canonical item keys. After a move, keep the relative order of the other visible items and put newly discovered items after the saved ones. Skip missing keys in the view and keep their saved place so a temporary loss of published evidence cannot erase their priority. Reject a missing, unknown or identical operand, conflicting directions, or a mix with `--wait`, and leave the saved order intact. Keep the move out of the ordinary `next` cleanup path. In `test_2_move_saves_only_the_order`, run both forms from linked worktrees, check the live board refresh, and verify failed moves leave the order unchanged and successful moves leave work records, refs and checkout contents intact.
3. Use the shared ordering for one set of runner candidates across unstarted parts and started local work. Keep the existing eligibility, dependency, check, hold, retry, capacity and merge rules at dispatch. Skip blocked candidates and leave their rows visible with the reason. Use the same eligibility facts for the next automatic action shown to the owner, including when a part needs a person or is outside the runner's current work window. Existing running work carries on. Read the saved order again each pass. Make the live board watch the shared Git config through its existing snapshot refresh. In `test_3_restart_picks_eligible_work_in_saved_order`, move a blocked part ahead of an eligible started fix and an eligible unstarted part. Restart the runner and the board, compare `forge next` with the restarted board, and assert the real runner dispatches the fix before the eligible part in the saved order. Check that the blocked part stays waiting until its original gate clears.
4. New repos and live apps adopted on this release get the views, command and guide at setup. Existing repos get them through the installed-release upgrade and its guide sync. Use the current records directly, with the default order when there is no saved order. In `test_4_setup_ships_the_work_queue`, prove this through fresh init and live-app adoption. In the earlier-adoption case in `tests/test_upgrade_to_installed_release.py`, give the existing published part its approved plan via `History.story()` before pinning the old version. Confirm the part is still visible in the queue after upgrade and both hosts receive the reorder instructions. Regenerate the tracked guides and command reference from the shipped sources.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| VIEW | Show one work queue | One row per item in `forge next` and on the board, with the same order and reason for waiting | 1 | `src/forge/workqueue.py`, `src/forge/nextstep.py`, `src/forge/board.py`, `src/forge/board_app/now.js`, `src/forge/board_app/now.css`, `src/forge/board_app/app.js`, `src/forge/board_app/shell.html`, `tests/test_work_queue.py`, `tests/test_next_batches_ready_merges.py` | `tests/test_work_queue.py::test_1_views_share_the_work_queue` and the existing next-step, batch and board checks in Notes | | yes | |
| ORDER | Save and follow the owner's order | A relative move, live refresh, runner selection in saved order, and the guide at setup and upgrade | 2, 3, 4 | `src/forge/workqueue.py`, `src/forge/nextstep.py`, `src/forge/cli.py`, `src/forge/board_server.py`, `src/forge/runner.py`, `src/forge/templates/skill.md`, `docs/commands.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/SKILL.md`, `tests/test_work_queue.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_work_queue.py::test_2_move_saves_only_the_order`, `tests/test_work_queue.py::test_3_restart_picks_eligible_work_in_saved_order`, `tests/test_work_queue.py::test_4_setup_ships_the_work_queue`, `tests/test_upgrade_to_installed_release.py` and the existing runner checks in Notes | VIEW | yes | |

New moving parts: one shared work queue derived on read (1–3).

## Notes

- The saved order applies to this clone and its linked worktrees. Plans still own dependencies. Git and GitHub still own work and check state. The queue adds no database, background job or extra GitHub call per item.
- Keep both parts near 400 changed code lines. In VIEW, reuse existing status and readiness logic and make room in `nextstep.py` and `board.py`, which are already at or near the file size limit. In ORDER, reuse the runner's current dispatch and retry code with one ordered candidate pass. ORDER owns the shipped guide and the generated copies.
- Set `STORY = "FORGE-WORKQUEUE-1"` in `tests/test_work_queue.py`. Exercise the real commands, runner and board using the existing GitHub and worker test doubles.
- For VIEW, rerun `tests/test_machine_views.py`, `tests/test_next_batches_ready_merges.py`, `tests/test_board_now_screen.py`, `tests/test_board_github_once.py`, and `tests/test_machine_views_stay_fast.py`. For ORDER, rerun `tests/test_board_server.py`, `tests/test_runner_keeps_work_moving.py`, and `tests/test_runner_restart_repeats_nothing.py`. Both parts run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.

### Question for the owner

Can you add the work queue design, showing how it fits with the board's current stage view and what people see in the terminal when they view the queue or move an item?

Owner answer (7 Dec 2026): use the designs in docs/design/FORGE-WORKQUEUE-1/. The queue view is a Stages / Queue switch on the Now page. In the terminal, `forge next --queue` shows the queue and `forge next --move <item> --before <other>` (or `--after`) moves an item; there is no new command. On phone width the board's small buttons are 40 px tall instead of 24 px.

