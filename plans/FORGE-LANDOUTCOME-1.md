# Send routine stops back to the builder

3 parts · Risks: resuming work that still needs you · New moving parts: none

## What changes for you

- Forge sends routine repairs back to the builder and alerts you as soon as a builder question needs your answer. (Source: your story request, 7 Dec 2026)
- After an upgrade, Forge checks items already marked as needing you and resumes any that can proceed automatically. (Source: your story request, 7 Dec 2026)

Design: none (Forge uses the existing desktop notice and the same steps for answering a question or merging a pull request.)

## Why

The background runner reads forge land’s printed messages to decide what to do, so a repairable problem can be parked as an owner decision and a blocking question can wait for a desktop notice.

## Done when

1. **`forge land` runs its existing build and repair steps and gives the runner explicit wait, owner choice, merged, and cleanup outcomes. Changing the printed wording leaves the runner’s actions the same.**
2. **In background runs, failing checks, conflicts with the default branch, empty branches, uncommitted builder edits, and missing Tasks rows go back to the builder when the existing plan and permissions allow the repair. A direct `forge land` keeps its existing behavior.**
3. **A blocking builder question that requires the owner sends one desktop notice as soon as Forge records the hold, where desktop notices are supported.**
4. **New repos get this behavior at setup. Upgraded repos reclassify existing owner stops, resume routine work, and preserve explicit owner pauses and the repo’s merge policy.**

## Risks

Resuming the wrong item could start work you paused or make a change you have yet to approve. Forge resumes an item only when it can verify that the repair is already allowed. It keeps your pauses, any unanswered choices and the repo’s merge policy. The change needs no destructive migration or new vendor.

## For the builders

### Done-when details

1. Give the background runner an explicit result from each single-item `forge land` child. Use a private result file beside the existing per-run log and keep it tied to that invocation and item. Publish the result at the decision and consume it when the child finishes. Carry only the reason and data the runner needs, such as the repair it must wait for, the pull request link, or the open builder question’s identity. Land keeps the worker and close steps and the existing one-fix-round limit inside the same command. `wait` covers work in progress, locks, dependencies, a default-branch repair or full test run, and human merge. `owner choice` identifies the actual decision. `merged` reports a verified merge from the run for the runner’s merge summary. `cleanup` is for an item confirmed merged when land opened it. It uses the existing finished-work cleanup, keeps folders with local changes, and adds no merge to the summary. Preserve the ready-to-merge notice and polling and reporting when a person merges.

   Remove routing by `Stopped`, `Next:`, ready, and wait messages from the background runner’s task and fix path. Use the existing refusal identities at the command boundary and report verified outcomes from the code that makes each decision. Put the result record and its reader and writer in `src/forge/land_outcome.py`, with land limited to calls at existing decision points. Preserve the current pin handoff, direct command output and exit status, and `forge land --all` queue behavior. A child that crashes or runs an older release may leave no usable result. Use the existing bounded retry and merge verification paths for that case, without inferring a decision from its output. Prove the four results through the runner with the land child’s printed wording replaced. Include an already merged item that goes to cleanup without increasing the merge count. Check that a missing result cannot reuse an earlier result or cause a merge or cleanup by itself.

2. Apply the new repair routes only inside a single-item land child started by the runner with its per-run result request. Direct land and the land queue keep their existing routes, including the refusal of an interrupted fix with only Forge record commits and untracked edits. Return a failed branch check with actionable evidence, a conflict with the current default branch, a branch with no approved work committed, or approved work left uncommitted to the existing builder. Use what the check, close, merge and worker steps already know. Keep the current repair limit and check reruns. A failing default branch still uses its own repair and wait path. Reuse the worker’s default-branch conflict instructions and carry the relevant checks, files and approved scope into the brief. Keep staged, unstaged and untracked work available to its builder. Never clean, discard or include unrelated edits in the repair. Return through normal commit, review and test gates before merging. Record an owner wait for a conflict only if it really needs the owner.

   For a missing Tasks row, use the current approved plan from Forge’s normal story source to verify that the same started part and its scope still exist. Repair a stale or damaged item copy through the existing plan and checkout rules. Keep the stop if the current plan removed the row, approval or scope cannot be verified, or the repair would overwrite unrelated edits or need permission the builder lacks. Never invent a row or widen approval. Put shared repair eligibility in `src/forge/land_repair.py` so land and the upgrade task can call the same checks. Limit land and review changes to calls and reuse of existing evidence. Prove each repair through the runner’s land child, a builder round and a normal close. Include cases that preserve out-of-scope edits, respect an exhausted repair limit and keep a removed row stopped. Run the existing direct-land refusal test unchanged.

3. Use the open question recorded by the builder and the same wait rules that select its answer step. Keep Forge’s existing attempt to answer from approved sources when eligible. If that step cannot settle the question, record the owner hold and send the existing desktop notice at that point, while other work is still running. Use the recorded question identity to send one notice for the same open question across repeated wakes and restarts. A later question gets its own notice. Recheck the live question after an answer attempt so a closed question cannot send a notice and a new question uses its own text. Update the shipped guide and its two tracked copies for the new behavior. Prove the notice reaches the platform notifier before an unrelated held test process is released, with no duplicate on wake or restart. Keep tests for a source-backed answer, other kinds of owner stops and platforms without a desktop notifier.

4. New repos get the behavior from the runner that setup already starts. For existing repos, run reclassification on the scan after `FORGE-UPGRESUME-1/RESUME` confirms that the fetched default branch pins the installed release. Reuse that part’s upgrade wake, pull request watch and release selection, including its installed-release path for named land from an old checkout. Inspect the old entries that parked items as needing the owner, including started items outside the usual recent-work window. Use current approved plans, item state, Git and check results with the same repair eligibility rules as item 2. An entry’s old log text is only for display. When the evidence shows routine work can proceed under the installed release, clear only that item’s matching owner notice entry and put it back into normal scheduling. Keep explicit pauses, actual owner choices, uncertain cases and notices already sent for open questions. Use the existing stop-record lock and recheck the item before resuming under the normal item locks. Respect `merge = "human"` and `merge = "agent"` as read from the default branch.

   Extend the existing installed-release upgrade test with earlier-release stop state. Prove there is no reclassification while the upgrade pull request is open, that the next runner pass sends an eligible parked item from an old checkout to the installed release’s repair path after merge, and that explicit pauses and genuine unanswered choices stay parked. Cover the human merge boundary with the resumed item going ready without a merge call. Prove agent merge on a newly set up repo in the ordinary runner tests. A repeat wake must neither repeat a completed repair nor send another notice for the same question.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RESULT | Use explicit outcomes in the runner | Define the result and make land and the runner use it for existing actions. | 1 | `src/forge/land_outcome.py`, `src/forge/land.py`, `src/forge/runner.py`, `src/forge/stops.py`, `tests/test_runner_uses_land_outcomes.py` | Add `tests/test_runner_uses_land_outcomes.py` for the four results with changed wording, cleanup without a second merge count, and a missing result. Run `tests/test_land_merged_means_merged.py`, `tests/test_land_takes_exactly_the_named_items.py` and `tests/test_running_commands_follow_changed_forge_pin.py`. | — | no | |
| REPAIR | Send routine stops to the builder | Add the allowed repair cases to background land and share eligibility with resumed work. | 2 | `src/forge/land_repair.py`, `src/forge/land.py`, `src/forge/close.py`, `src/forge/task.py`, `src/forge/worker.py`, `src/forge/review.py`, `tests/test_runner_returns_routine_repairs.py` | Add `tests/test_runner_returns_routine_repairs.py` for the five background stops and their limits. Run `tests/test_land_recovers_routine_stops.py`, `tests/test_close_prefers_clean_default_merge.py` and the unchanged `tests/test_fix_requires_product_changes.py`. | RESULT | yes | |
| RESUME | Send notices and revisit old stops | Notify as soon as Forge records a question for the owner and resume eligible work after upgrade. | 3, 4 | `src/forge/runner.py`, `src/forge/stops.py`, `src/forge/owner_choices.py`, `src/forge/nextstep.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_runner_stops_one_item_and_tells_the_owner.py`, `tests/test_runner_answers_builder_questions.py`, `tests/test_upgrade_to_installed_release.py` | Extend the listed notice, answer and installed-release upgrade tests. Check the notice before unrelated work ends, duplicates after restart, and eligible and protected legacy stops on both sides of the upgrade merge. Run `tests/test_running_commands_follow_changed_forge_pin.py` and check both generated guide copies against `forge sync`. | REPAIR, FORGE-UPGRESUME-1/RESUME | yes | |

New moving parts: none

## Notes

- `land.py` already uses refusal identities for some repairs. `runner.py` reads the printed output to choose other actions. The first part fixes that boundary and proves both sides before the repair and upgrade parts use it. The result file travels with the existing child log. It adds no setting or durable store.
- `stops.py` records explicit pauses and notice signatures separately in the existing runner record. Reclassification updates the notice entry alone. There is no change to story approvals, pull request history or how people merge.
- Builders run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small` before handback. `land.py`, `review.py`, `close.py`, `task.py` and `nextstep.py` are already near or at the size limit. Use the named result and repair modules and reuse or replace checks at existing call sites to keep each module within 1,200 lines.

### Out of scope

- Upgrade pull request tracking and waking the installed runner after upgrade close belong to `FORGE-UPGRESUME-1/RESUME`, which already plans for a repo with a stale local pin and no other runnable work.
- Selecting the installed release from stale checkouts belongs to `FORGE-UPGRESUME-1/RECOVERY` and `FORGE-UPGRESUME-1/RESUME`. Changing finished-work cleanup to accept a stale local default checkout is deferred. The existing cleanup pin rule still applies.

### Choices made while answering notes

- Keep builds, repairs and the one-fix-round limit inside land because land already runs the builder and close. The runner consumes the four terminal results. Cleanup of an already merged item adds nothing to the merge summary because the cleanup run completed no merge.
- Enable the new repairs only for a named runner child with a result request. This keeps the direct refusal for an interrupted, record-only fix and preserves the queue’s existing behavior. Use the existing approval, edit and repair-limit checks so the builder gets only work Forge can verify is allowed.
- Reuse the upgrade story’s wake, merge watch and installed-release selection. That story already owns those steps. This story rechecks old stops only after the fetched default pin matches the installed release, which keeps an open upgrade from changing parked items. Defer stale-checkout cleanup because it is independent of choosing and running an eligible repair.
- Put the result record and shared repair checks in their own small modules and limit changes in land and review to calls and existing evidence. This gives resumed work the same eligibility checks and keeps the files within the 1,200-line limit.
