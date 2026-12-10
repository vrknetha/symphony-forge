# Withdraw a story part that started too early

2 parts · Risks: deletes a remote branch after saving it · New moving parts: none

## What changes for you

- An owner can withdraw a started story part with one command. Forge saves the part's local work under a saved name, removes its unmerged branch and worktree, and lets it start again from scratch once the parts it waits for have merged. (Source: the owner's request, 10 Dec 2026)
- `forge stop` says there is nothing to stop when it stops nothing, and the next startup shows no stop notice for that attempt. (Source: a client team's report on v1.2.59, 10 Dec 2026)

## Why

Forge treats an unmerged part as started while its branch exists. A part that started before its real After entries could be written keeps its claim on files, so later parts that touch the same files list it as an open blocker. No command retires it. Today an owner closes its pull request, deletes its branch on the remote and on this computer, and removes its worktree by hand. Each step needs Git knowledge, and a wrong step can lose work.

`forge stop` on such a part said "There is nothing to stop", yet the next startup notice said "You stopped this item. Next: forge land". The command recorded a stop it did not make.

## Done when

1. **Withdrawing a started part saves any local commits and changes in a recoverable location before removing its unmerged branch and worktree.**
2. **The withdrawn part releases its file claim and no longer blocks other parts on those files.**
3. **Forge shows the withdrawn part as waiting until all its After entries merge, then starts it from scratch.**
4. **When forge stop reports that there is nothing to stop, the next startup shows no stop notice for that attempt.**

## Risks

Risks: withdrawing deletes the part's branch on the remote and its worktree on this computer. Forge saves the branch's commits and the worktree's uncommitted and untracked files under a saved name on this computer first, and refuses if it cannot. Work that sits only in another computer's checkout of the same part is not saved.

## For the builders

### Done-when details

1. New command `forge task withdraw <KEY>/<TASK>`, run by a person only: refuse with the same words as `forge stop` when `FORGE_WORKER` is set. In order: (a) refuse when the part has no task branch locally or on origin, when its state is on the default branch or a pull request for it is merged (point to starting a new part), when a Forge run on this machine holds it (same held-run and lock check as `fix_drop` in `src/forge/task.py`; the step is `forge stop <part>`), when the local and origin branches have diverged (same fast-forward test and refusal as `fix_drop`), or when the command runs inside the part's own worktree; (b) save: fetch, then make one commit from the branch tip plus the files `task.worktree_files(path)` returns, using a temporary index and `git commit-tree` so no hook runs and the branch does not move, and point `refs/forge/withdrawn/<KEY>-<TASK>/<UTC time>` at it. Always save, even when the worktree is clean, so recovery has one rule. Print the saved name and the one command that brings it back as a branch; (c) only after the save succeeds, close any open pull request for the branch (the loop in `intake.story_drop`), delete the branch on origin, run `git worktree remove --force` on the part's worktree, delete the local branch with `-D`, call `antigravity.clean_item(top, item, path)`, `stops.lift(top, item)` so an old stop on the part does not outlive it, and delete the repo's `prs-cache.json` as `story_drop` does. A failed step prints what was done and the retry command; the saved name stays. Tests, in a new file with `STORY = "FORGE-PARTWITHDRAW-1"`: `test_1_withdraw_saves_local_work_then_removes_the_part` starts a part from an approved story, adds one local commit, one uncommitted edit and one untracked file in its worktree, withdraws it, and checks that the branch is gone locally and on origin, the worktree folder is gone, and the saved name holds the commit and both files. It also checks the refusals above for a part that was never started and for a part whose local and origin branches diverged, each leaving branch, worktree and files untouched.
2. Nothing new is stored for the claim: a part counts as started only while a `task/<KEY>-<TASK>` branch exists locally or on origin (`machine.started_parts`), so deleting both branches frees the files. `test_2_withdrawn_part_stops_blocking_other_parts` reuses the two-story setup in `tests/test_story_drop_frees_parked_parts.py`: the second story's part is refused while the first story's part is started, withdraw the first story's part, and the second story's part now starts. `forge next` no longer names the withdrawn branch as a blocker.
3. A withdrawn part has no branch, so `forge next` and `forge task start` already treat it as an unstarted part of an approved story, waiting on its After entries. Build no new state. `test_3_withdrawn_part_waits_for_its_after_entries_then_starts_again` follows the owner's case with the independent-parts plan in `tests/test_story_hold.py`: start the part that has no After entry, withdraw it, add an After entry on the part that is still unstarted, check that `forge next` names that part as what it waits for and `forge task start` refuses, merge that part through the existing test merge helper, then start the withdrawn part. The new branch must start from the default branch with none of the withdrawn commits. Check the saved name still holds them.
4. `forge stop` (`stop` in `src/forge/machine.py`) calls `stops.add` for every named item before it knows whether anything stopped, and `stops.open_list` then prints "You stopped this item". Record the stop only for an item whose run, lock or check wait it actually stopped; keep recording it before a live run is signalled, so the runner cannot restart the item in between. When nothing stopped, print "There is nothing to stop." and write no stop. `test_4_stop_with_nothing_to_stop_leaves_no_notice` runs `forge stop` on a started part with no run, checks the message, then checks that `forge hook context` and `forge lanes --json` show no stop for the part. The existing stop tests still prove real stops are recorded, so leave them unchanged.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| WITHDRAW | Withdraw a started part | `forge task withdraw <KEY>/<TASK>` saves local work, removes the part's branch and worktree, frees its file claim, and returns it to waiting. The forge guide tells owners about it. | 1, 2, 3 | `src/forge/withdraw.py`, `src/forge/cli.py`, `src/forge/templates/skill.md`, `src/forge/templates/plan-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/plan-reference.md`, `.codex/skills/forge/plan-reference.md`, `docs/commands.md`, `tests/test_task_withdraw.py` | `tests/test_task_withdraw.py::test_1_withdraw_saves_local_work_then_removes_the_part`, `tests/test_task_withdraw.py::test_2_withdrawn_part_stops_blocking_other_parts`, `tests/test_task_withdraw.py::test_3_withdrawn_part_waits_for_its_after_entries_then_starts_again`, `tests/test_story_drop_frees_parked_parts.py::test_1_dropped_story_with_an_unmerged_part_frees_its_files`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` | | no | |
| STOPNOTICE | Stop reports only real stops | `forge stop` records a stop only when it stopped something, so the startup notice never reports a stop that did not happen. | 4 | `src/forge/machine.py`, `tests/test_stop_with_nothing_to_stop.py` | `tests/test_stop_with_nothing_to_stop.py::test_4_stop_with_nothing_to_stop_leaves_no_notice`, `tests/test_runner_stops_one_item_and_tells_the_owner.py::test_3_4_runner_stops_one_item_and_tells_the_owner`, `tests/test_stop_releases_abandoned_item.py::test_1_stop_releases_an_item_whose_run_ended` | | no | |

New moving parts: none

## Notes

- Name and place: `forge task withdraw` goes under the existing `task` group, so the root command count stays under its ceiling. A new module `src/forge/withdraw.py` holds the code because `src/forge/task.py` is at 1,199 of its 1,200 lines. Add one `ROUTES` entry in `src/forge/cli.py` and one `COMMANDS` entry with a listing line in the new module; `forge sync` regenerates `docs/commands.md` and the checked-in guide copies.
- Simpler options considered: `forge stop --withdraw` would mix stopping a run with deleting work. Reusing `forge fix drop` or `forge story drop --later` keeps the branch, so the part would still claim its files. The new command reuses the drop pull-request loop, the finished-work file list, the item cleanup and the stop lift instead of adding new code for each.
- Saved name: one local ref under `refs/forge/withdrawn/`, shown in the command's output. Git holds it, so Forge keeps no record. It is not pushed. The fast-forward check means every commit that exists only on origin is already inside the saved commit before the remote branch is deleted.
- New and existing clients: both get the command and its guide text with the release. New repos get the guide and plan-reference text at `forge init`; existing repos get it through the normal upgrade and `forge sync`. No records or settings are converted. In `skill.md`, add the command to the line about removed parts, so owners know it frees a started part's files, and replace the line in `plan-reference.md` that says no command retires a started part. In `test_1_withdraw_saves_local_work_then_removes_the_part`, start from a freshly initialized repo and check that both guide copies name `forge task withdraw`. The installed-release upgrade test runs unchanged to show upgrade delivers the guides. This story bumps no version, so it adds no release note.
- The two tasks share no files and need no order.
- Guarding a part that other started parts wait on through After is left out: After waits for a merge, so such a part cannot be started through the normal flow.
- Run the required builder checks `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.
