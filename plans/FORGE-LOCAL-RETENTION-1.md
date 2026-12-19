# Keep local Forge state small and fast

2 parts · Risks: older local history is permanently deleted · New moving parts: none

## What changes for you

- Forge rotates and caps the runner log, event history, and old thread logs during normal runs, with no external job or manual cleanup. (Source: your request of 12 Dec 2026)
- Forge removes leftover per-item caches, guards, and logs after the item finishes and those files are no longer in use. (Source: your request of 12 Dec 2026)

Design: none (automatic cleanup changes no screen or user steps)

## Why

The runner log and event history grow without limits and are read into memory in full, while cleanup leaves some files behind after items finish. Today you have to find and remove old files yourself or let Forge use more disk space and memory as work accumulates.

## Done when

1. **The first normal Forge run after setup, adoption, or upgrade applies the same retention limits and brings oversized local logs within those limits.**
2. **With an oversized runner log, Forge reports the latest matching stop message without loading the whole log into memory.**
3. **Cleanup removes files left by finished items while active work can still recover its state and the board can still show recent history.**

## Risks

Forge permanently discards older local log entries and finished items’ temporary files. You may lose details needed to investigate an old problem. Git history, committed work and pull requests stay intact.

## For the builders

### Done-when details

1. Use the shared Git directory across linked checkouts. Keep up to 4 MiB of runner output, 16 MiB of recent completed events and 4 MiB per inactive thread log. Keep the newest complete records that fit without accumulating backups. Remove obsolete finished threads under item 3. Live recovery data is separate from these history budgets. Defer a thread still needed for resume or archiving until it is safe. Check sizes before scanning contents. Apply limits on the first ordinary command such as `forge next` and subsequent runner passes, including an idle repo and an already running runner. No dependence on a new append, merge, doctor repair or restart. Seed oversized files before first use, verify newest entries and sizes, append again and repeat. Init, adoption and upgrade use the same installed code without a tracked record conversion.
2. Exercise open stops and runner recovery. Match the exact item and current signature, take the last valid string in file order and preserve its next step. Put the winning message before more than a full tail of unrelated output, with an older match, a changed signature and a broken final entry. Preserve outstanding messages before discarding their lines. Check the same result after rotation, existing manual-stop and missing-log fallbacks, and no duplicate notice. Measure peak memory in a fresh command with two substantially different input sizes and the same small matches. Growth must stay bounded by the read buffer and needed messages, including a long unrelated line.
3. Require exact ownership and confirmed completion for newly covered files. Cover a fix and a story part, including leftovers from before upgrade. Remove their unused review cache, pull request draft, work and review output, thread logs and idle thread and worktree guards. Resolve run IDs to their owner before dropping event evidence. Never infer item completion from age or a missing folder alone. Keep shared guards, ambiguous names, held locks, live leases, queued work, pending archives and resumable state. Retry skipped files on the next normal cleanup. Merge records `item finished` before it gathers conversation IDs and writes timing history. Prove both still work.

   When tidy confirms a human merge, clean unused files after refreshing the pull request and after any worktree guard is released. Cover every exit after confirmation, including a pending ready receipt, local edits and failed removal. Keep local edits and files still needed for pending work. Check that the same `forge next` leaves no unused draft or idle guard.

   Under the existing event lock, compact oversized input without first loading the full history. Preserve open starts, pending questions, live progress ordering and the evidence needed to finish interrupted runs once. Keep recent completed runs together, including their start and end. Publish a complete replacement before discarding the original. Through the board and a resumed run, check recent completed work, live progress spanning the cutoff, a later end and no duplicate or invented interruption. Include a partial final write.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| HISTORY | Clean local item history | Finished files disappear while active work resumes and recent board history survives. | 1, 3 | src/forge/cli.py, src/forge/event_log.py, src/forge/state/event_log.py, src/forge/state/retention.py, src/forge/merge.py, src/forge/doctor.py, tests/test_merge_command.py, tests/test_local_retention.py, tests/test_test_output_retention.py | 1. In tests/test_local_retention.py run next twice across oversized event and thread history and verify the board and resumed work. 3. Extend tests/test_test_output_retention.py with mixed finished and active items, held guards and a later cleanup. Extend the forge merge archive case in tests/test_merge_command.py to verify both archived conversations and saved timing history. Run tests/test_interrupted_run_time.py and tests/test_run_records.py. | — | yes | |
| STOPS | Keep current stops through log rotation | The latest matching reason and next step survive a bounded runner log. | 1, 2 | src/forge/runner.py, src/forge/stops.py, src/forge/ideas.py, src/forge/runner_log.py, src/forge/event_log.py, tests/test_local_retention.py, tests/test_runner_recovers_by_itself.py | 1. Reuse tests/test_local_retention.py for first and repeated rotation of all three histories with the runner disabled, offline and on runner passes. 2. Extend tests/test_runner_recovers_by_itself.py with the oversized lookup and memory comparison. Run tests/test_runner_wait_for_stop.py and tests/test_idea_notices.py. | HISTORY, FORGE-LANDOUTCOME-1/RESULT | yes | |

New moving parts: none

## Notes

- HISTORY calls `event_log.retain_local(top)` lazily before command dispatch in a Forge repo, before `next` or `board` reads history. Skip hooks, help, version and dry runs. Reuse the existing finish and tidy paths, including cleanup when no test output exists. Keep repository decisions outside the state package. Estimate 6 hand-edited production files and 210 new test lines.
- STOPS owns both runner log writers and stop lookup. Add runner log retention to `event_log.retain_local(top)` and call that shared hook on each runner repo pass. Use the existing stop state for outstanding messages. Share the bounded lookup between maintenance and the open list. Estimate 5 hand-edited production files and 120 new test lines.
- Scope comparison found only runner.py and stops.py shared with the started land outcome part. HISTORY can proceed independently. STOPS waits for that part and HISTORY. The two parts share the retention test setup. No coordinator guide edits, commands, settings or new user steps.
- The 4 MiB limit follows the existing test output limit. The larger event allowance keeps more board history. These are proposed fixed local defaults. Keep unrelated timing files, global caches, external agent histories and user files outside cleanup. No new service, scheduled job or manual migration.

### Choices made while answering notes

- Keep the existing removal rule for test logs, test results and replay results, including cached results. Removing a worktree already clears that output. It does not prove the item finished or allow removal of other files.
- Clean up after the last use of each finished item’s files even when its checkout stays. Refreshing a pull request can rewrite the draft and attempting removal can recreate the guard.
- Run all three limits together before commands read history and on runner passes. This bounds the first read even when CI, `FORGE_NO_RUNNER`, `next --offline`, `next --watch` or `test` skips runner startup.
- Reuse the merge and local retention tests to check archiving, timing and repeated rotation without starting a browser.
- Use a distinct `runner-log.lock` for writes and rotation. When both locks are needed, take runner state first, then the log, matching stop recording. Using `runner.log` as the lock name would take the same guard twice.
