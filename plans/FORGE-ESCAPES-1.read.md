---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-15T10:15:45.008319+00:00
seconds: 83.215
read_hash: 38a7f2544b63a539da23cfb0a6efc21a0bf680cc
round: 2
passed: yes
doc_seen: 38a7f2544b63a539da23cfb0a6efc21a0bf680cc
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: bee253c16f760800260572f55639e208b1e377b4
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a27925-8b97-7ca2-a633-1492aec00296
session:
loop_choice:
loop_reason:
read_bar: narrow
run_started_at: 2026-12-15T10:14:21.266638+00:00
run_ended_at: 2026-12-15T10:15:44.185859+00:00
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

1. Blocking: LINK omits the existing command help tests that the new options will break.
   Raise: Plan gap
   Case: normal use - the full test suite runs after adding the two options.
   `tests/test_split_commands.py:319–370,590–594` checks both commands’ complete help text. `tests/test_split_commands_rest.py:53–54` runs that check. Neither file appears in LINK’s Scope or Tests at `plans/FORGE-ESCAPES-1.md:68`. Include the expected help updates and run the existing check.
   Gain 4, Work 2, Harm 2
   Disposition: keep Added `tests/test_split_commands.py` to LINK Scope and required updating help text and running `tests/test_split_commands_rest.py`.

2. Blocking: A regression-only amendment can clear an unrelated owner decision.
   Raise: Functional
   Case: normal use - a coordinator records the regression origin while a fix is waiting for permission to exceed its size limit.
   `src/forge/task.py:905–930` allows amendments during that wait, removes the size stop and records the amendment as an answer. `src/forge/owner_choices.py:109–130` also clears worker questions naming the command. The new metadata-only path at `plans/FORGE-ESCAPES-1.md:32` must preserve unrelated waits, questions and the existing Done-when. Prove that the fix remains blocked.
   Gain 4, Work 2, Harm 3
   Disposition: keep Required metadata-only `fix amend` to leave `done_when`, unrelated stops, and worker questions untouched, and added a test proving a size-limit wait stays blocked.

3. Blocking: The promised backfill cannot update a merged fix.
   Raise: Plan gap
   Case: normal use - the board identifies an unlinked regression after its fix has merged.
   `plans/FORGE-ESCAPES-1.md:52` directs teams to backfill with `fix amend`. That command requires a work branch at `src/forge/task.py:905–909`. Merge normally removes it at `src/forge/merge.py:561–573`, and close refuses changes containing only fix records at `src/forge/task.py:860–878`. Remove the backfill promise and limit amendments to active fixes. Historical attribution would need a separate way to publish corrections.
   Gain 4, Work 1, Harm 3
   Disposition: cut Removed the post-merge backfill claim and explicitly scoped `forge fix amend` to active fixes on their work branch.

4. Blocking: Unproven: item 1: Pull request numbers on Forge’s own squash merges.
   Raise: Test
   Case: normal use - a coordinator supplies the number of a pull request merged by `forge merge`.
   `src/forge/merge.py:380–405` supplies its own commit title and body without requiring the pull request number. None of the latest 100 first-parent commit titles contains either example number format in `plans/FORGE-ESCAPES-1.md:38`. The proposed test at line 44 can pass using a numbered title while ordinary Forge merges fail. Exercise a numberless squash using the verified merge commit available from GitHub, as read at `src/forge/close.py:998–1002`.
   Gain 4, Work 2, Harm 3
   Disposition: keep Updated PR-number resolution to verify the merged PR's GitHub `mergeCommit.oid` on the default branch first (handling numberless Forge squash merges) and required testing a numberless squash merge.

5. Blocking: The revert rule counts work undone before merge as an escaped regression.
   Raise: Functional
   Case: normal use - a developer reverts an experiment on a work branch before the pull request is squash-merged.
   `plans/FORGE-ESCAPES-1.md:50–52` searches anywhere in a commit message and counts unverifiable targets as unattributed failures. The current first-parent history contains five such lines inside four squash messages, including two in “Forge lives inside Claude Code: Sync turns the mod on.” `src/forge/merge.py:380–405` preserves pull request text in squash messages. Require evidence that the landed change itself is a revert and test an embedded branch revert that must contribute nothing.
   Gain 4, Work 2, Harm 3
   Disposition: keep Restricted Git revert detection to first-parent commits whose subject line starts with `Revert "` and required testing that embedded branch reverts inside non-revert squash messages contribute zero to both confirmed and unattributed counts.

6. Blocking: One revert can appear in both confirmed and unattributed counts.
   Raise: Functional
   Case: normal use - a Forge fix says it reverts a change, has no explicit link, and its landed commit contains a verified Git revert.
   `plans/FORGE-ESCAPES-1.md:49–52` deduplicates linked fixes against Git reverts but independently counts every unlinked revert-worded fix. `.factory/fixes/revert-chained-selection.json:157` shows this wording in a real fix. Give a verified attribution precedence over the wording heuristic for the same landing and prove the unattributed count stays zero.
   Gain 4, Work 2, Harm 3
   Disposition: keep Gave verified attribution strict precedence over the unlinked wording heuristic for the same landing commit and added a test proving `unattributed` stays zero.

7. Blocking: The rate can change when GitHub becomes unavailable.
   Raise: Plan gap
   Case: normal use - two machines export the same repository, one with GitHub access and one offline.
   `plans/FORGE-ESCAPES-1.md:47` permits using merged pull requests when available while requiring a stable all-history denominator. `src/forge/board_facts.py:139–158` supplies only the newest 25 open pull requests to the board’s `prs` input. Merged records come from weekly results at lines 873–875. Pin the denominator to first-parent commits after the root for every export and compare online and offline rates over the same history.
   Gain 4, Work 2, Harm 3
   Disposition: keep Pinned `merged_changes` unconditionally to first-parent commits after the root for every export and required testing identical online and offline rates.

8. Blocking: Unproven: item 2: Older regressions can disappear from the JSON export.
   Raise: Test
   Case: normal use - a confirmed regression was fixed more than seven days ago.
   `src/forge/board.py:200–205,226–227,672–674` removes expired items from `--json` while `--out` retains them. `plans/FORGE-ESCAPES-1.md:58` can pass with only recent fixtures even if the collector uses the trimmed rows. Include an older linked fix and require identical all-history escape counts, rates and entries from both exports.
   Gain 4, Work 2, Harm 3
   Disposition: keep Required reading landed fix records directly from the full default-branch tree (not trimmed `--json` rows) and added a >7-day-old linked fix test asserting identical `--json` and `--out` outputs.

9. Blocking: Item 1 gives conflicting instructions for repositories whose default branch is not `main`.
   Raise: Plan gap
   Case: normal use - an adopted repository uses `master` as its default branch.
   `plans/FORGE-ESCAPES-1.md:33` names `main`, while lines 37–40 require the actual default branch. `src/forge/git/transport.py:403–407` discovers that branch, and `tests/test_testplace_fullrun.py:273–286` covers an adopted repository using `master`. Require the discovered branch throughout and exercise it in LINK’s origin-resolution test.
   Gain 4, Work 2, Harm 2
   Disposition: keep Replaced hardcoded `main` with the discovered default branch throughout and added an adopted `master` repo origin-resolution test to LINK.

10. Advisory: Unproven: item 3: The delivered guides can omit the new instructions.
   Raise: Test
   `plans/FORGE-ESCAPES-1.md:44,58,62` proves command and board behavior without checking that coordinators and builders receive the new guidance. `tests/test_short_guide.py:111–143` already reads both installed guides and an actual worker brief. `tests/test_upgrade_to_installed_release.py:505–534` checks upgraded guides. Extend those checks to cover the regression options and their use on confirmed regressions.
   Gain 3, Work 2, Harm 3

## Round 2

11. Advisory: A standard Git revert of a merge commit is misclassified as unattributed.
   Raise: Functional
   `plans/FORGE-ESCAPES-1.md:52–54` requires a period immediately after the reverted commit hash. Git uses a comma followed by `reversing changes made to` when reverting a merge. `tests/test_task_branch_isolation.py:47–54` already exercises this Git operation. Accept both standard message forms and prove that a verified merge revert counts as confirmed.
   Gain 3, Work 2, Harm 3

12. Advisory: Reverting a linked fix removes its earlier regression from the all-history report.
   Raise: Functional
   `plans/FORGE-ESCAPES-1.md:48–51` reads fix records from the current default-branch tree. A full revert of a squash-merged fix removes the record added with that fix. `src/forge/board.py:971–990` excludes deleted records, while `src/forge/board_facts.py:36–48` already identifies historical additions. Read the original landed record for a subsequently reverted fix and prove that both confirmed events remain visible.
   Gain 3, Work 3, Harm 3

13. Advisory: Two unverified signals can count the same landing twice.
   Raise: Plan gap
   `plans/FORGE-ESCAPES-1.md:53–54` adds an unverifiable Git revert and an unlinked revert-worded fix independently. When both describe the same landing, neither has verified attribution to trigger the exclusion. `src/forge/board_facts.py:36–48` supplies the landing commit needed to identify duplicates. Count distinct unattributed landing commits and test that overlap.
   Gain 3, Work 2, Harm 3
