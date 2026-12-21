---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-10T03:03:40.097152+00:00
seconds: 13.445
read_hash: 9e7cb1ee5341fc8c287895bad1054ce85d21e9ba
round: 2
passed: yes
doc_seen: 9e7cb1ee5341fc8c287895bad1054ce85d21e9ba
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: f7e938aa0abba1f8e667a4a7ae362a2fd947ed25
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice:
loop_reason:
read_bar: narrow
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the edit only removes or narrows plan text;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

If a repair would add a table, column, flow, sign-in or question, defer it or ask the owner.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: `COMBINE` leaves the `combine = "ask"` confirmation flow and `forge.toml` setting contract unspecified.
   Disposition: defer The draft leaves the setting and confirmation out because they need a new flow. The owner can choose whether automatic combination ships first. The split task includes the existing help and command owner checks.
   Raise: Plan gap
   Done-when 3 requires "Combine by default and ask first with `combine = "ask"` in `forge.toml`. Recheck eligibility after confirmation" and "Prove automatic and confirmed combination", but neither the plan nor `docs/design/FORGE-FILEQUEUE-1/SCREENS.md:12-29` (which shows only the automatic combine notice and `forge fix split "<title>"`) pins how `combine = "ask"` works.
   Specifically unpinned: the valid values and default for `combine` in `src/forge/repo.py:496-512` (`KEYS`, `DEFAULTS`, `CHOICES`), the command or `owner_choices` step that confirms or declines a proposed pair (no confirmation command is named in the plan or `src/forge/cli.py:26-39`), what `forge next` prints while waiting, and what stops the runner (`src/forge/runner.py:709-856`) from starting the first item solo before confirmation or re-asking after a decline.
   Adding any new `fix` subcommand (`fix split` and any confirmation command) also changes the golden `forge fix --help` output and `OWNERS["task"]` checked by `tests/test_split_commands.py:82-97` and `tests/test_split_commands_rest.py:25, 37-49`, which are absent from `COMBINE`'s Scope and Tests.
   Case: normal use - a repo sets `combine = "ask"` in `forge.toml` and queues two small unbuilt overlapping items.
   Gain 4, Work 2, Harm 3

2. Blocking: `Split: COMBINE → COMBINE-DELIVERY + COMBINE-SPLIT`.
   Disposition: cut Narrow the first part to shared delivery and the second to pairing and the approved undo. Automatic pairing starts only when undo is ready.
   Raise: Plan gap
   `COMBINE` already spans 15 production and template files (`file_queue.py`, `file_delivery.py`, `repo.py`, `cli.py`, `task.py`, `nextstep.py`, `runner.py`, `worker.py`, `proof.py`, `review.py`, `close.py`, `prcheck.py`, `merge.py`, `templates/skill.md`, `templates/brief.md`) and still omits `story.py`, `githooks.py`, and `doctor.py` (finding 3), while estimating "About 400 changed lines."
   It packs two separate subsystems into one task: joint delivery across pairing, `combine` config, dual brief/proof/review/close/`pr-check`, merge and revert; and `forge fix split "<title>"` with pre-start restoration, waiting for active rounds, saving unfinished work, isolating commits by item on a live branch, unisolatable-split refusal, and post-merge refusal.
   Three files in `COMBINE`'s Scope are already at or within 2 lines of the 1,200-line ceiling enforced by `tests/test_rules.py:64-69` (`src/forge/close.py` is 1,200 lines, `src/forge/nextstep.py` is 1,200 lines, `src/forge/task.py` is 1,198 lines).
   Split into `COMBINE-DELIVERY` (pairing, delivery links, dual build/review/proof/close/`pr-check`, merge and revert) and `COMBINE-SPLIT` (`forge fix split` pre/post-start/post-merge flow and `combine = "ask"` confirmation).
   Case: normal use - one builder round attempts to deliver both joint build/close/merge/revert and post-start git branch splitting across 15+ files.
   Gain 4, Work 2, Harm 2

3. Blocking: `COMBINE` omits `src/forge/story.py`, `src/forge/githooks.py`, and `src/forge/doctor.py` from Scope, breaking revert reversal, over-limit holds, and post-GitHub-merge cleanup.
   Disposition: cut Limit delivery and revert to fix records at the default branch tip. Keep the existing commit gate, with edits preserved and split offered on refusal. The delivery part names the commit hook, safe cleanup and GitHub-merge and revert checks.
   Raise: Functional
   Reverting a merged combined pull request removes both state files from the default branch's tip, so `task._merged` (`src/forge/task.py:696-698`) returns `False`, but `story.merged_at` (`src/forge/story.py:937-941`) runs `git log --first-parent --diff-filter=A -1` without checking whether the file still exists at `ref`, so `story.done` (`src/forge/story.py:524`), `story.completed` (`src/forge/story.py:956`), and `merge.py:280-281` still treat a reverted combined task as delivered.
   On any `fix/` branch, `githooks.pre_commit` (`src/forge/githooks.py:217-226, 323-357`) hard-refuses commits touching >5 code files or `cfg["interfaces"]` with the "become a story" refusal (`githooks.py:189-190`), preventing a combined fix branch from committing its work to reach close/`pr-check`'s hold-for-separate-delivery path while leaving combined `task/` branches unchecked at commit time.
   Because `forge fix start` creates a `fix/<name>` branch and worktree for every queued fix (`src/forge/task.py:861`), merging a combined pull request through GitHub (without `forge merge`) leaves the second fix's worktree orphaned because `doctor.tidy_finished` (`src/forge/doctor.py:300-328`) only removes a worktree when its own branch has a merged PR.
   Case: normal use - a combined pair exceeds five code files during build, merges via GitHub while the second fix has a worktree, or is reverted on `main`.
   Gain 4, Work 2, Harm 3

4. Blocking: `ORDER` and `STACK` contradict existing stacking and runner contracts without pinning which rule changes.
   Disposition: cut Keep existing manual stacking and runner waits for explicit prerequisites. Limit new runner stacking to one cross-story file blocker. Use the saved parent for the foreign-work check and the existing manual retarget step after a GitHub merge.
   Raise: Plan gap
   Done-when 2 (`ORDER`) states "Through the first release, overlapping items wait for a merge even if the earlier item could serve as a parent" while running `tests/test_stack_start.py`, yet `tests/test_stack_start.py:42-44, 205-214` defines `STACK/C` overlapping `STACK/A` on `app.py` with `After: A` and asserts `Started STACK/C on top of STACK/A`. The plan does not say whether release 1 keeps explicit same-story `After` stacking intact or intentionally disables it until `STACK`.
   For `STACK`, `task.stack_base` (`src/forge/task.py:648-651`) currently returns `None` whenever `os.environ.get("FORGE_RUNNER")` is set or the blocker is from another story, and `tests/test_runner_moves_approved_work_to_merge.py:776-795` (`two_part_human_merge`) explicitly asserts that with `merge = "human"` and `stack = "on"`, the runner never stacks `SHOP-1/TWO` on `SHOP-1/ONE`. `STACK` requires `tests/test_file_queue_stack.py` to start a cross-story stacked part via the runner while also promising "Keep existing coverage of explicit dependencies, the stacking setting and agent merge order" without resolving that conflict.
   In addition, `src/forge/close.py:255-256` passes `review_ref` instead of `base` to `task.check_foreign_work` when `stacked_on` is from another story, and `src/forge/close.py:706-710` refuses (`base_merged_by_hand`) after a GitHub-button parent merge if the child PR still targets the parent branch; `STACK` should pin the cross-story `check_foreign_work` fix and whether the GitHub-button merge test retargets via branch deletion or the existing `gh pr edit` step.
   Case: normal use - running `ORDER` and `STACK` against existing stacking and runner tests.
   Gain 4, Work 1, Harm 3

5. Blocking: `ORDER` replaces `nextstep._overlaps` and changes overlap wording without covering `src/forge/board_facts.py` or existing overlap tests.
   Disposition: cut Limit the new wording to queue waits and keep the existing changed-branch warning and board parsing. ORDER names the affected refusal tests and the warning regressions.
   Raise: Plan gap
   Notes direct builders to "replace `nextstep._overlaps` with the queue result" and Done-when 2 requires `forge next` and direct start attempts to show `"waiting for <item> on <file>"`.
   `src/forge/board_facts.py:29` parses `nextstep._overlaps`'s exact suffix (`warnings = [line for line in lines if line.endswith(". Please merge one first.")]`) for board warnings, and `board_facts.py` is absent from `ORDER`'s Scope.
   Six existing test suites assert the current exact overlap strings (`tests/test_next_warns_about_shared_files.py:38-39, 127-128, 148, 185`, `tests/test_next_shows_held_stories.py:23`, `tests/test_task.py:142-149`, `tests/test_fullcap_start.py:57`, `tests/test_task_starts_after_story_merges.py:67`, `tests/test_machine_views_recent_finished_items.py:255`). The plan does not pin whether `"waiting for <item> on <file>"` replaces those messages (updating `board_facts.py` and the tests) or coexists with them for already-started overlapping branches.
   Case: normal use - running `forge next`, `forge board`, or the existing test suite after `ORDER` replaces `nextstep._overlaps`.
   Gain 4, Work 2, Harm 2

6. Blocking: `COMBINE` does not pin which item kinds can combine, how `forge fix split "<title>"` resolves titles or story parts, or how a combined story part carries its plan.
   Disposition: cut Limit pairs to two unbuilt fixes and undo to a unique exact match for the secondary fix's recorded title. Story parts use the ordinary queue.
   Raise: Plan gap
   Done-when 3 requires "Existing dependency and story completion checks see both items as delivered" and "keep both original approvals, scopes and merge requirements," implying story parts can combine, while the undo command is `forge fix split "<title>"` and `SCREENS.md` shows only two fixes matched by their `why` text.
   In the codebase, fixes record `"why"` (no `"title"` field, `src/forge/task.py:851`), while unstarted story parts have `KEY/TASK` and a plan `Name` (`src/forge/story.py:584`) and carry `plans/<KEY>.md`, `plans/<KEY>.read.md`, and `.factory/stories/<KEY>/story.json` onto their branch (`src/forge/task.py:581-586`) so `story.check_pr_docs` (`src/forge/story.py:810-841`) validates approval.
   The plan does not pin whether combination supports fix+fix, fix+task, and task+task (including carrying a secondary task's story plan onto a fix branch and reconciling conflicting `merge` requirements), how `forge fix split` resolves a story part, the primary item's title, or duplicate/ambiguous titles, or what refusal message the user sees on invalid or ambiguous split targets.
   Case: normal use - a queued story part overlaps a queued fix on <=5 files, or the owner runs `forge fix split` with a story part key, the primary title, or a duplicate title.
   Gain 4, Work 2, Harm 2

7. Advisory: `KEEP` omits `src/forge/stops.py` from Scope, so `forge next --wait` can exit early while an aged file-blocked fix waits.
   Raise: Functional
   `src/forge/stops.py:408-421` checks whether local started fixes remain within the 7-day window by calling `runner._current(cutoff, state)` (`src/forge/stops.py:414`), which inspects only `state["steps"]` (`src/forge/runner.py:90-93`) and cannot see wait events recorded in `.git/forge/events.jsonl`. Without updating `stops.py` (or exposing a repo-aware check from `runner.py`), `forge next --wait` prints `"No work is left."` and exits while an aged file-blocked fix is still held pending.
   Gain 3, Work 1, Harm 2

8. Advisory: `ORDER`'s `After` dependency on `FORGE-PRTEST-1/SHARED-INPUTS` exists only for a coordinator guide file and can move to `COMBINE`.
   Raise: Plan gap
   The only non-test file shared by `ORDER` and `FORGE-PRTEST-1/SHARED-INPUTS` is `src/forge/templates/skill.md`, which `src/forge/task.py:18-21, 731` (`COORDINATOR_GUIDES`) already excludes from Scope overlaps. As Notes bullet 2 explains, `COMBINE` is the part that actually builds on `SHARED-INPUTS`'s `src/forge/prcheck.py`; moving `FORGE-PRTEST-1/SHARED-INPUTS` from `ORDER`'s `After` to `COMBINE`'s `After` avoids holding release 1 on a shared guide line.
   Gain 2, Work 1, Harm 1

## Round 2

9. ⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 69h53m21s.
