# Keep Forge fast as finished work grows

3 parts · Risks: omitting work or changing a reported number · New moving parts: none

## What changes for you

- A cold run of `forge next` stays fast as completed work accumulates. The board keeps showing the same history and metrics, and finished plans remain available by release.

Design: none (the queue, board and Plan tab keep their existing screens and flows)

## Why

The measured default-branch snapshot has 1,659 files in `.factory`, including 1,056 landed fix records. The clone had 1,323 start tags. Across 1,036 first-parent commits with timing records, the median timing and history JSON totals 13.4 KiB. Forge loads finished state before filtering it out of the active queue.

## Done when

1. **First, measure cold forge next on the verified snapshot and capture its queue output, board history, and metrics for comparison.**
2. **Teach the queue to recognize merged fixes without loading old fix records that it does not display.**
3. **Finished plans are retrievable by release, and the board shows the same history and metrics in fresh clones and upgraded repos.**
4. **The repeat benchmark shows that adding finished work leaves the active queue unchanged and keeps cold forge next within the measured baseline range.**

## Risks

- A fix hidden from the active queue may still belong in a recent merge or release message. Compare full output against the baseline with recent merges, unreleased work, retained remote branches and older records with missing facts.
- The numbers line uses history beyond the active queue. Compare each number and its missing-data wording with the full calculation before switching the read path.

## For the builders

### Done-when details

1. Pin the source and default-branch tree used for the baseline. Record the actual `forge-start/*` refs, file and timing-record counts, tool versions and fixture inputs. Use disposable full clones and a local remote. Freeze the clock and GitHub responses, disable the background runner, and use a new process with no prior Forge cache for each timed run. Start each run with equivalent local worktrees and disk-cache conditions. Capture the active queue, full board export (`forge board --out`) and displayed metrics, with a written list of any volatile output fields excluded from comparison. Run 15 samples and retain all elapsed times, the minimum, median, 95th percentile and maximum. Save the manifest, output and timings outside the checkout. Link the evidence and record the times and reproduction command in the baseline pull request so later parts can use them from another worktree or machine.
2. Confirm merged fix identities from the authoritative default-branch tree before selecting record bodies. Reuse the existing recent-merge display window and release membership rules when deciding which finished items still need detail. The queue can read path names, merge dates and release membership in bulk. Keep older released fixes' JSON and merge commit bodies and their start-tag contents out of the detail reads, including calls from `ideas.next_lines`. Preserve active fixes, unreleased titles and counts, and the treatment of retained remote branches. Test a human-merged fix, a fix merged by Forge and an obsolete remote fix branch that adds a migration. Its confirmed landed record must still keep it out of the migration warning check.
3. Leave board and plan readers on their existing sources. Use a released multi-part story completed by a merge trailer, an unreleased story and a fix with saved kept review findings and timing facts. Compare the full board export, the trimmed board response and the existing Plan endpoint with the baseline. Verify the approved plan at the containing release tag. Check a fresh clone without `.git/forge` history, including a board export with GitHub unavailable. Run the existing installed-release upgrade test without adding a conversion case.
4. On the `forge next` path, replace the call through `board.numbers_line` to `_gather` with the facts its three calculations need. Reuse the exact median and formatting rules. Read approved stories and touch counts, task starts and the check results required to determine their green times, and the latest 25 merged changes and their Forge file classification. Preserve the existing handling of missing checks, missing GitHub data and duplicate branches. Read those facts in bulk and share them with the queue where applicable. This path can read historical story and task facts needed for an exact median. It must skip the full board build, the general `_gather` scan and per-item reads of historical fix bodies, start tags and merge messages. Keep the full board and its metric calculations available through their existing entry points. Preserve queue order and readiness, review and approval waits, and check and release messages. Repeat the harness on the same snapshot and on a fixture with at least twice its finished-fix count and additional released plans. Use real merge commits and release tags for the added history. Keep active work and recent changes fixed. Check that the active queue matches and that only the expected history and metric values change with the added work. In both runs the median and 95th percentile must be at or below the original maximum. Record all samples. Exercise cold `forge next` with Git and GitHub test doubles that record the reads. Prove that adding old released fixes does not add their body, tag or per-item merge reads, without a stopwatch threshold in CI.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| BASELINE | Measure the current queue and board | Record the verified starting point and a repeatable command to collect the same outputs and timings. Pin the harness inputs for the final comparison. | 1 | `scripts/bench_forge_next.py` | Run `python3 scripts/bench_forge_next.py` against the pinned tree. Check the snapshot counts and complete queue and board output before taking the timing sample. | | No | |
| QUEUE-HISTORY | Read only the fix details the queue can use | Select active, recent and unreleased items before loading their details. Share the default-branch evidence with the ideas lines. | 2 | `src/forge/board.py`, `src/forge/board_facts.py`, `src/forge/nextstep.py`, `src/forge/ideas.py`, `tests/test_fix_forge_next_lists_already_merged_fixes_an.py`, `tests/test_idea_list.py`, `tests/test_next_finished_history_cost.py` | Extend the two existing command tests for current output. Add the read check in `tests/test_next_finished_history_cost.py` with real merge commits, release tags and a retained remote fix branch. | BASELINE | Yes | |
| FAST-NEXT | Read just the facts needed for the numbers line | Use the smaller history read for the numbers shown in `forge next`. Prove board and plan parity and run the final timings. | 3, 4 | `src/forge/board.py`, `src/forge/board_facts.py`, `src/forge/nextstep.py`, `scripts/bench_forge_next.py`, `tests/test_next_finished_history_cost.py` | Extend `tests/test_next_finished_history_cost.py` for the numbers and the full command's history reads. Run `tests/test_fresh_clone_preserves_time_history.py`, `tests/test_release_tracking.py`, `tests/test_board_server.py` and `tests/test_upgrade_to_installed_release.py`. Use `python3 scripts/bench_forge_next.py` for the paired output comparisons and timings. | QUEUE-HISTORY | Yes | |

New moving parts: none

## Notes

- The story request on 7 Dec 2026 supplied the counts and timing-size evidence in Why. The planning check confirmed the 1,659 tracked `.factory` paths and 1,056 fix paths at `786b3d4839d77959915454d27f5b12a0522f0999`. The shared clone had 1,327 start tags at that check. The baseline records its exact ref inventory because tag counts vary by clone. The planning check did not collect cold-run timings.
- New and newly adopted repos get the smaller queue read at setup. Existing repos get the same read on upgrade using the Git evidence they already have. Both use their existing board and plan sources.
- Keep parts to about 400 changed lines each, including tests. Reuse command fixtures and the fields already published in merge commits and board results. Each part runs the two cheap repo checks in `tests/test_rules.py` required by the repo rules.

### Choices made while answering notes

- Defer tracked cleanup and the persistent rollup. Forge cannot upgrade its own repository, and an upgrade cannot do cleanup between releases. A checked cleanup route for those cases needs an owner choice. The benchmark grows retained history, so it measures the read improvement this slice can ship.
- Keep upgrade and sync free of bulk deletions. The older upgrade process passes each changed path as a command argument, which can exceed the Windows limit even when the newer sync runs correctly.
- Keep landed fix records as the board's offline source of saved review findings, including an explicitly empty list. Those records also let migration warnings recognize a retained remote branch as merged.
- Keep the existing recent-merge and release rules when selecting which fix bodies to read. An older fix can still have an unreleased title to show.
- Keep the numbers line and its exact calculations. Give the queue just the evidence it needs for each number, and allow bulk reads of older story and task facts required for the medians. Preserve the existing representation of missing evidence.
- Keep released plans at their current paths as well as in Git release history. Ideas and worktree cleanup still rely on the current plans to recognize stories completed by a merge trailer.
- Keep local and remote start tags and their current publishing behavior. Older clones can push a tag again, and the cold queue must avoid a remote cleanup pass when it has no local cache.
- Keep the existing pull request and squash commit body format. With the source records retained, a second summary marker and new truncation rules would duplicate evidence without enabling this slice.

### Question for the owner

Should this story ship the faster queue with finished records, plans and tags retained, or should it wait until we agree on a checked cleanup path that works in Forge’s own repository and in client repos between releases?

Owner answer (7 Dec 2026): Ship the faster queue first and keep finished records, plans and tags. Deleting them is a later step, once a checked cleanup works in Forge's own repo and in client repos.
