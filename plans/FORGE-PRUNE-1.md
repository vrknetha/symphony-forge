# Keep Forge fast as finished work grows

3 parts · Risks: omitting work or changing a reported number · New moving parts: none

## What changes for you

- A cold run of `forge next` stays fast as completed work accumulates. The board keeps showing the same history and metrics, and finished plans remain available by release. (Source: the owner's request and follow-up on 7 Dec 2026.)

Design: none (the queue, board and Plan tab keep their existing screens and flows)

## Why

The measured default-branch snapshot has 1,659 files in `.factory`, including 1,056 landed fix records. The clone had 1,323 start tags. Across 1,036 first-parent commits with timing records, the median timing and history JSON totals 13.4 KiB. Forge loads finished state before filtering it out of the active queue.

## Done when

1. **First, measure cold forge next on the verified snapshot and capture its queue output, board history, and metrics for comparison.**
2. **Teach the queue to recognize merged fixes without loading old fix records that it does not display.**
3. **Finished plans are retrievable by release, and the board shows the same history and metrics in fresh clones and upgraded repos.**
4. **The repeat benchmark shows that adding finished work leaves the active queue unchanged and keeps cold forge next within the measured baseline range.**

## Risks

- A fix hidden from the active queue may still belong in a recent merge or release message. Compare full output with recent merges, older unreleased work, retained remote branches and records with missing dates.
- The numbers line uses history beyond the active queue. Compare each value and its missing-data wording against the baseline. Compare timings on the same machine so machine differences cannot hide a slowdown.

## For the builders

### Done-when details

1. Before changing the read path, use the verified default-branch commit in Notes for both the Forge source and repository snapshot. Run against disposable full clones and a local remote. Pin the refs, including the `forge-start/*` refs, the frozen clock, worktree setup, GitHub responses, and Python, Git and Forge versions. Check the file and timing-record counts before sampling. Disable the runner with `FORGE_NO_RUNNER=1`. Start each timed sample in a new Forge process with an empty local Forge cache and the same worktree setup. Use the same disk-cache preparation for every sample. Measure the whole `forge next` command 15 times. Record all samples, the minimum, median, 95th percentile and maximum. Capture the full next output, displayed numbers, full board export (`forge board --out`), trimmed view (`forge board --json`) and plan text for the parity cases in item 3. List the volatile fields excluded from comparison.

   Keep the raw outputs and times outside the checkout. Attach a replay archive to the baseline pull request with the ref inventory, worktree setup and frozen GitHub responses. Include a Git bundle for any pinned refs whose objects cannot be recovered from the verified source history. Record the sample times, exact replay command and checksums of normalized outputs in the pull request. Verify the replay from a separate checkout. If the measurement host changes, rerun the pinned baseline there before the comparison and retain both sets of baseline times.
2. On plain `forge next`, get landed fix identities from the default-branch tree before asking for record bodies. Use that inventory separately from loaded states when deciding whether a remote fix is open. Read fix paths, first-parent merge dates and release membership in bulk. Select details for active fixes, the existing seven-day recent-merge window, unreleased work and records whose missing facts prevent safe exclusion. Check this before `board._copies` loads object bodies and before `ideas.next_lines` selects its fix blobs. Keep historical fix bodies and heavyweight merge messages out of the bulk reads as well as per-item reads. Keep any task merge trailers that `story.completed` needs. A human merge and a Forge squash merge must both count. A retained remote fix with a landed record must stay out of migration diffs even when its record body is skipped. Preserve stale-worktree cleanup advice, titles, release counts and ordering.
3. Keep board exports, board details and the existing `/plan/<KEY>` reader on their current sources. Compare baseline and candidate for a released multi-part story completed by a merge trailer, an unreleased story and a fix with saved review findings and timing facts. Compare the full board export, the trimmed board view and the plan response. Verify the approved plan using `git show <release-tag>:plans/<KEY>.md`. Check a fresh clone without prior `.git/forge` history, including a full export with GitHub unavailable. Run the existing installed-release upgrade test and replay the same command and output checks with the candidate Forge version in the upgraded repo.
4. Give the `forge next` numbers line the story and task facts already read by the queue and the GitHub fields needed by the three calculations. Preserve which copy of each story or part wins, approval and touch counts, the part start and last required green check, and the Forge-file classification of the latest 25 merged changes. Keep the existing GitHub coverage window, duplicate-branch precedence, partial-response behavior and missing-data wording. Reuse the existing calculations and formatting. Read any remaining facts in bulk without rebuilding the board, running the general `_gather` scan or asking for historical fix bodies, start-tag contents or per-item merge messages. Reuse already-read GitHub facts where their fields and completeness match.

   Repeat the harness against the pinned snapshot and a grown fixture with at least twice its finished-fix count and more released plans. Use real Git merges and release tags. Put the added history before the fixture's unchanged recent and unreleased work so the latest release and queue inputs still mean the same thing. In both comparisons keep active work, current checks and GitHub responses for recent work fixed. Require identical active order, readiness, review and approval waits, and check and release messages. On the pinned snapshot require identical metrics and board and plan results. On the grown fixture allow only the history and metric changes explained by the added records. Each candidate run's median and 95th percentile must be at or below the matched baseline maximum. Record all samples. In CI, run `forge next` on the small and grown test histories with real Git and recorded GitHub responses. Observe object requests and merge-log arguments at the Git boundary so that both a bulk body read and many single reads can fail the check. Verify that the added old released fixes contribute no body, start-tag content or per-item merge reads. Use this read check without a new stopwatch threshold.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| BASELINE | Measure the current queue and board | Record the verified starting point and a repeatable command to collect the same outputs and timings. Pin the harness inputs for the final comparison. | 1 | `scripts/bench_forge_next.py` | Run `python3 scripts/bench_forge_next.py` with the pinned inputs. Verify 15 cold samples and regenerate the same normalized outputs in another disposable checkout. | | No | |
| QUEUE-HISTORY | Read only the fix details the queue can use | Select the fix bodies plain `forge next` needs before loading them. Establish the shared queue history input for the numbers line and keep landed identities available to ideas and migration warnings. | 2 | `src/forge/board.py`, `src/forge/board_facts.py`, `src/forge/nextstep.py`, `src/forge/ideas.py`, `src/forge/migration_warnings.py`, `tests/test_next_finished_history_cost.py` | Add one command test comparing small and grown released histories before the numbers line's check date. Show that old fix blob requests stop growing and that a landed peer with a retained migration branch is skipped. Run `tests/test_fix_forge_next_lists_already_merged_fixes_an.py`, `tests/test_idea_list.py` and `tests/test_open_items_warn_on_migration_numbers.py` for existing behavior. | BASELINE, FORGE-TESTSETUP-1/TOOLS | Yes | |
| FAST-NEXT | Read just the facts needed for the numbers line | Use the smaller history read for the numbers shown in `forge next`. Prove board and plan parity and run the final timings. | 3, 4 | `src/forge/board.py`, `src/forge/board_facts.py`, `src/forge/nextstep.py`, `scripts/bench_forge_next.py`, `tests/test_next_finished_history_cost.py` | Extend the command read check to run after the numbers line's check date. Run `tests/test_board.py` for exact metrics, `tests/test_fresh_clone_preserves_time_history.py`, `tests/test_release_tracking.py`, `tests/test_board_server.py` and `tests/test_upgrade_to_installed_release.py`. Use the harness for the full board and plan comparisons and paired timings. | QUEUE-HISTORY | Yes | |

New moving parts: none

## Notes

- The story request on 7 Dec 2026 supplied the counts and timing-size evidence in Why. The planning check confirmed the 1,659 tracked `.factory` paths and 1,056 fix paths at `786b3d4839d77959915454d27f5b12a0522f0999`. The shared clone had 1,327 start tags at that check. The baseline records its exact ref inventory because tag counts vary by clone. The planning check did not collect cold-run timings.
- New and newly adopted repos get the smaller queue read at setup. Existing repos get the same read on upgrade using the Git evidence they already have. Both use their existing board and plan sources.
- Start BASELINE independently. QUEUE-HISTORY waits for the test-tool part because that part owns `tests/test_*.py` until merge. FAST-NEXT follows QUEUE-HISTORY for the shared queue and test files. Only the new command test needs an edit. Existing board, release and upgrade tests are run as written. The command, options and coordinator steps stay the same, so the ongoing guide work owns the guides.
- Keep each part to about 400 changed lines, including tests. Put shared history and GitHub reads in the existing `board_facts.py` where practical. `nextstep.py` is already at the 1,200-line ceiling and `board.py` is close to it. Use short call-site replacements there. Run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small` in each part.
- The closest cost coverage is `tests/test_next_reuses_command_work.py`. Its subprocess count can stay flat while one batched request loads every historical fix. The new command test checks that independent growth contract using the real Git boundary. The existing exact metrics assertion in `tests/test_board.py` remains the primary coverage for the numbers.

### Choices made while answering notes

- Defer tracked cleanup and the persistent rollup. Forge cannot upgrade its own repository, and an upgrade cannot do cleanup between releases. A checked cleanup route for those cases needs an owner choice. The benchmark grows retained history, so it measures the read improvement this slice can ship.
- Keep upgrade and sync free of bulk deletions. The older upgrade process passes each changed path as a command argument, which can exceed the Windows limit even when the newer sync runs correctly.
- Keep landed fix records as the board's offline source of saved review findings, including an explicitly empty list. Those records also let migration warnings recognize a retained remote branch as merged.
- Keep the existing recent-merge and release rules when selecting which fix bodies to read. An older fix can still have an unreleased title to show.
- Keep the numbers line and its exact calculations. Give the queue just the evidence it needs for each number, and allow bulk reads of older story and task facts required for the medians. Preserve the existing representation of missing evidence.
- Keep released plans at their current paths as well as in Git release history. Ideas and worktree cleanup still rely on the current plans to recognize stories completed by a merge trailer.
- Keep local and remote start tags and their current publishing behavior. Older clones can push a tag again, and the cold queue must avoid a remote cleanup pass when it has no local cache.
- Keep the existing pull request and squash commit body format. With the source records retained, a second summary marker and new truncation rules would duplicate evidence without enabling this slice.

### Owner's answer

Should this story ship the faster queue with finished records, plans and tags retained, or should it wait until we agree on a checked cleanup path that works in Forge’s own repository and in client repos between releases?

Owner answer (7 Dec 2026): Ship the faster queue first and keep finished records, plans and tags. Deleting them is a later step, once a checked cleanup works in Forge's own repo and in client repos.
