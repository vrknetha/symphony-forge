---
reader: claude (claude-sonnet-5-5)
read_at: 2026-12-04T03:39:53.814066+00:00
seconds: 13.189
read_hash: bd36d1746b3b91f2f2362b91917b3302f7587c9e
round: 3
passed: yes
doc_seen: bd36d1746b3b91f2f2362b91917b3302f7587c9e
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 78b8a5eecffeef18f5d5c9cc21b28ba6c48be6f6
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session: c4884958-efe7-4fbe-8a99-d8f50a1d508c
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

I found 4 problems in the plan. Only the first one holds it.

1. Blocking: Not done: item 2: in a repo where the person merges on GitHub (the default), the human merge never reaches the published `How it went`, so its touch is missing and the owner wait stays open.
   Disposition: keep the plan now reuses the runner and `forge next` cleanup path to refresh `How it went` after a GitHub merge, and the README requires a summary with the confirmed merge time before using its count.
   Raise: Not done
   Case: normal use - a client repo with the default `merge = "human"`. The owner merges a ready part or fix on GitHub, as `src/forge/templates/skill.md:240-242` tells them to.
   - A merged pull request's body is rewritten only by `close._refresh_record` (`src/forge/close.py:956-969`). After a merge, only `forge merge` calls it (`src/forge/merge.py:285-287`), and the agent runs `forge merge` only when `merge = "agent"`.
   - `close` and `worker` refresh only items that are still in progress (`src/forge/worker.py:258-262`, `src/forge/close.py:373`). `backfill.run` runs only when an upgrade or a `backfill-pending` marker starts it (`src/forge/close.py:101-103`).
   - After a GitHub merge, nothing in the normal flow runs `_refresh_record` with `mergedAt`. The published summary keeps the count from before the merge and an open owner wait.
   - The plan proves this only "through `forge close` or `forge merge`", but no one runs either of these after a GitHub merge. Item 2's "extra touch after a human merge" and "use the confirmed merge time to end a wait" therefore never appear in client pull requests.
   - The old count stays a known number, so item 3 would include it in the median and not mark it unknown.
   - Two ways forward:
     - Name the command in the normal flow that refreshes a merged pull request, and prove the refresh with that command.
     - Or make readers derive the merge touch from merge evidence when they read the summary.
   Gain 4, Work 2, Harm 2

2. Advisory: Split: RECORD → RECORD-CAPTURE (items 1, 4) and RECORD-SHOW (item 2).
   Raise: Plan gap
   - RECORD's Scope has 11 production files plus the new `src/forge/owner_touches.py`, and 7 test files.
   - Its work includes:
     - capture at about 8 accept points, each with stable action identities
     - telling Forge merges from human merges
     - carrying history when a fix is promoted
     - the story-level count contract
     - publication, compaction and replay through `time_records`
     - upgrade behaviour and the guide text
   - This is well over about 400 changed lines. `src/forge/time_records.py` is already 1,158 lines, close to the 1,200-line limit.
   - Split it this way:
     - CAPTURE pins the event shape and the story count field.
     - SHOW waits for CAPTURE through After, and owns `close.py`, `time_records.py` and the history tests.
   Gain 3, Work 2, Harm 2

3. Advisory: The board and the README will show two different "touches per story" medians.
   Raise: Plan gap
   - `src/forge/board.py:859` and `:874` add up the old `touches` state field.
   - `src/forge/board.py:1066-1074` then shows "a story usually needs a person N times".
   - That field counts only the approval and question hooks (`src/forge/approval.py:100-105`, `:225`). It does not count stops or human merges.
   - The plan keeps that field working and adds a second, more complete count for the README. The owner will see two different medians for the same stories.
   - Fix: base the old field, or the board's median, on the new record.
   Gain 2, Work 2, Harm 1

4. Advisory: Unproven: item 4: no task's Tests cell covers "a new client repo through setup and an actual item start".
   Raise: Test
   - The Done-when details for item 4 ask for this test.
   - RECORD's Tests cell names only the upgrade journey (`test_upgrade_to_installed_release.py`) and the history tests.
   - Fix: add the setup test to RECORD's Tests cell, and its file to Scope.
   Gain 2, Work 1, Harm 1

## Round 2

5. Blocking: The new refresh after a GitHub merge has no pull request number, body or merge time to work from. A refresh that runs without the body would replace the pull request description with the summary alone.
   Disposition: keep the existing cleanup query will supply the matching merged pull request's number, current body and merge time. The runner test will check that the rest of the description survives and that a missing body skips the edit.
   Raise: Data loss
   Case: normal use - a client repo with the default `merge = "human"`. The owner merges on GitHub, then the runner or `forge next` runs `doctor.tidy_finished`, which now refreshes `How it went` for every merged part or fix.
   - The cleanup scan gets its merged pull requests from `_cleanup_prs` (`src/forge/doctor.py:75-100`). That query asks GitHub only for `headRefOid` and `state`, and `_finished` keeps only `(branch, head, state)` (`src/forge/doctor.py:163-164`).
   - The plan tells the builder to "pass the confirmed merged pull request for that branch and head into `close._refresh_record`". The cleanup scan has no pull request record to pass.
   - `close._refresh_record` builds the new body from `pr.get("body") or ""`, ends the wait from `pr.get("mergedAt")`, then runs `gh pr edit <number> --body-file` (`src/forge/close.py:962-969`).
   - So if the builder adds the number and merge time but not the body, every GitHub merge replaces the description with only the summary.
   - The planned test checks only that the published body has one more touch and the right wait end. It would pass while the description is gone.
   - The plan needs to state one of these:
     - The cleanup query also fetches `number`, `body` and `mergedAt`.
     - Or the refresh fetches the merged pull request itself through `close._pull_request` and checks its head.
   - The runner human-merge test must also check that the description outside `How it went` stays the same.
   Gain 3, Work 1, Harm 4

## Round 3

6. Advisory: The cleanup query will now download pull request bodies for every finished worktree on every `forge next`, even though only merged pull requests need them.
   Raise: Scale
   - `forge next` calls `doctor.tidy_finished(top)` with `all_prs=True` (`src/forge/nextstep.py:157`). The runner does the same after each merge (`src/forge/runner.py:746`).
   - In that mode, `_finished` queries every branch that has a Forge worktree (`src/forge/doctor.py:158-162`). The GraphQL query asks for up to 25 pull requests per branch, and each one will now include its `body`.
   - A managed summary can be up to about 20,000 bytes (`RECORD_BUDGET`, `src/forge/time_records.py:25`), plus the description. With 10 worktrees that is a few hundred KB on every scan, and most of those bodies belong to open pull requests the scan does not edit.
   - The query has a 10-second timeout, and any failure returns `[]` (`src/forge/doctor.py:90-92`). A slow response therefore stops both the new refresh and the existing worktree cleanup, with no message.
   - Simpler: keep the existing light query, and fetch `number`, `body` and `mergedAt` only for the `MERGED` pull requests whose branch and head match.
   Gain 2, Work 1, Harm 2
