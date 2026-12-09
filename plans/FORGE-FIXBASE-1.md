# Start independent fixes from the default branch

1 part · Risks: none one-way · New moving parts: none

## What changes for you

- People can start an independent fix from any work folder and get the latest commits from the remote default branch.
- Forge names the parent branch explicitly when it splits a review finding into a follow-up fix or asks someone to repair a sign-off finding.

Design: none (the change selects the starting branch in existing commands)

## Why

Starting a fix inside an unfinished story part can bring that part’s commits into the fix and delay its merge.

## Done when

1. **Both start commands create an independent fix from the freshly fetched remote default branch when run inside an unfinished part, leaving that part’s unmerged commits out of the fix.**
2. **Split review fixes and sign-off repairs start from their named parent, and sign-off repairs retain the review history after the parent merges.**
3. **The Forge guide explains the new default and how to name a parent for new and upgraded repositories.**

## Risks

Risks: none one-way. After upgrading, anyone who intends to build a fix on another item’s unmerged commits must name that parent branch. Forge names it for review splits and sign-off repairs.

## For the builders

### Done-when details

1. In `src/forge/task.py`, use the existing `main_ref()` fetch for every independent fix. The fix path in `forge start` already calls `fix_start`, so both entry points share this choice. Use the fetched remote branch even when the caller is on an open part. Apply parent checks only when a parent is requested. Use the chosen base for checks that depend on the starting tree, including the prototype design check. In `tests/test_start_sorts_ideas.py::test_7_both_start_commands_use_fresh_default_from_an_unfinished_part`, start an approved part in a new repo and give it a commit of its own. Advance the default branch from a second clone before each command, with the first clone’s local default branch and remote-tracking ref still behind. Run both `forge fix start` and `forge start` from the part, including the real start handback that takes the fix lane. Verify each new branch starts at the corresponding remote tip, excludes the part’s commit, and leaves the part and local default branch in place.
2. Add `forge fix start --parent <branch>` to select the named local Forge work branch. Resolve its checkout and validate the item with the existing branch and worktree helpers. Use that branch’s committed tip and record its item in the existing `stacked_on` field. Refuse an unknown parent with a next step before creating a branch or worktree. Have `_start_follow_up` in `src/forge/close.py` pass the branch under review for both close and sign-off splits. In `src/forge/records.py`, quote and include the branch in the printed sign-off repair command. Honor that branch even after its pull request merges. The local tip can hold newer review rounds than the merged copy. Keep the existing start tag and close replay that carry the review record forward. Prove split ancestry in `test_1_split_moves_every_open_finding_to_one_linked_fix`. Run the printed repair command from a different checkout in `test_1_repair_checkout_keeps_rounds_settlements_and_owner_stop`, and verify that it starts at the sign-off branch tip and that rounds, settled findings and the owner’s stop survive close, squash merge and a fresh clone. Use the existing drop and restore checks for an explicitly named parent, and check an unknown branch from the new-repo start fixture.
3. In `src/forge/templates/skill.md`, explain that either start command can open an independent fix from any work folder. Show `forge fix start --parent <branch>` for an intentional follow-up and remove the old instruction to move to the default checkout before starting the Python contract cleanup fix. Update command help and refresh the tracked guides and command list with `forge sync`. Extend `test_6_the_shipped_guide_sends_every_idea_through_start` to check the new guidance in both guides installed in a fresh repo. Update the existing Python guide check for the new instruction. New client repos get the updated guides through init or adoption. Existing client repos get the same guides through the normal upgrade sync, with no record conversion or settings change.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| BASE | Choose the fix’s starting branch | Independent fixes use the latest remote default branch. Follow-ups name their parent and keep sign-off history. The shipped guide explains both. | 1, 2, 3 | `src/forge/task.py`, `src/forge/close.py`, `src/forge/records.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `docs/commands.md`, `tests/test_start_sorts_ideas.py`, `tests/test_split_keeps_review_findings.py`, `tests/test_signoff_repair_history.py`, `tests/test_gencommit_guide.py`, `tests/test_stacked_fixes_count_only_their_own_changes.py`, `tests/test_close_replays_followup_after_squash_merge.py`, `tests/test_design_first.py`, `tests/test_handback_preserves_inherited_settings.py`, `tests/test_starters_survive_replay_and_copied_plans.py`, `tests/test_board_graph.py`, `tests/test_fix_drop.py`, `tests/test_queue_land_all.py`, `tests/test_train_land_all.py`, `tests/test_land_respects_stack_order.py` | `test_7_both_start_commands_use_fresh_default_from_an_unfinished_part`, `test_1_split_moves_every_open_finding_to_one_linked_fix`, `test_1_repair_checkout_keeps_rounds_settlements_and_owner_stop`, `test_6_the_shipped_guide_sends_every_idea_through_start`, and the rejection and fixture checks in Scope. Also run `tests/test_signoff_review_rounds.py`, `tests/test_signoff_groups_blocking_findings.py`, `tests/test_rules.py::test_4_one_test_per_rule` and `tests/test_rules.py::test_5_forge_stays_small`. | | no | |

New moving parts: none

## Notes

- Use one part because the default, its explicit follow-up callers and the guide need to ship together. Reuse the existing branch lookup, state and replay paths. `src/forge/task.py` is already at the repo’s line limit, so make room in the fix-start code and check the limit in the same round.
- Make intentional parent dependencies explicit in the existing fixtures for size and replay, design, inherited settings, start ownership, the board, drop and restore, and the merge queue. Keep independent fixture starts on the default route. Add the new behavior checks on a fresh repo and reuse the existing legacy sign-off coverage and upgrade test.
