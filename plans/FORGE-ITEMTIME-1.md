# See where every minute of an item went

6 parts · Risks: none · New moving parts: none

## What changes for you

- On the board, people can see where each item spent its time and compare the totals for a date range in this repo or a client repo.

Design: docs/design/FORGE-ITEMTIME-1/ (f211b1508a075360ba418c94893a4181b4631ff6)

## Why

Only 49% of elapsed item time had a recorded cause across 168 items finished in the last seven days. Missing wait starts and run ends leave gaps or make stopped runs look active for hours.

## Done when

1. **Each newly tracked item accounts for 100% of its elapsed time, with each second counted once even when steps overlap.**
2. **The split shows building, agent reviews and cold reads, local tests, CI, laptop queue waits, waits for a person to approve, answer or merge, waits for an earlier part or failing checks on the default branch, and gaps between Forge steps.**
3. **Time after CI ends is recorded through the next build round or close result. Interrupted tests and dead runs stop accruing test or queue time when they end.**
4. **The board shows durations and percentages for each item and for a selected date range. The range totals add up the item durations without counting a story and its parts twice.**
5. **Reporting works in Forge itself, in new and newly adopted client repos, and in existing client repos after upgrade. Older time stays marked as unmeasured where records cannot establish a cause.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Use the existing interval calculation for fixes, parts and stories. Mark the start of full accounting in the existing item record. Use the recorded completion for a finished item and the snapshot time for an open one. A recorded dependency wait can begin before the part's work branch starts. Clip intervals to the item's bounds and assign overlapping seconds once, with tests and queue waits taking precedence over the build they interrupt. Apply the same calculation to a story's own intervals and its parts' intervals together. Count time between Forge steps when the records show that no step was active. Use unmeasured time where the records cannot establish a cause. Check exact sums for a fix, a part and a story with concurrent parts through `forge board --json`. Read a finished item again later and check that its total stays fixed.
2. Report build rounds, agent reviews, cold reads, local tests, CI, laptop queue time, each kind of wait for a person, earlier parts, default-branch checks and gaps. Record cold reads through the direct reader and coordinator session paths. Match starts and results to the same round and handle interrupted reads. Bound the approval wait with the passing read of the current plan and its recorded approval. Reuse the worker question and merge boundaries. Count dependency waits while the approved plan and the existing stacking rules block the part. Bound a default-branch wait with the recorded hold and its release. Check a native read and handback, plan approval, a question and its answer, merge, a blocked part that becomes runnable, and a default-branch hold through the relevant Forge commands and board JSON.
3. Match CI observations to the item's commit and the check attempt. End CI time at the recorded terminal boundary and account for the interval through the next build round or close result using the evidence for each intervening step. Check a retry and a close that finishes after CI while a review overlaps it. Separate queued time from running time using recorded lane and run identities. Close known cancellations at their recorded ends. When a run or queue entry disappears without an end, use the last confirmed activity and mark uncertain time as unmeasured. Check cancellation before admission, interruption after admission, and process loss without a normal end. Read the board again later and verify that stopped entries accrue no further test or queue time.
4. Use the same category seconds and elapsed denominator for the item display and the range report. Select by recorded completion date using inclusive UTC dates. Sum each selected item's full duration. If a story is selected, include it once and omit its parts from that total. Include eligible parts whose parent is outside the range or still open. Sum seconds before computing percentages and round only for display. Use existing git and pull request history for ranges outside the recent board views. Show incomplete source coverage separately from unmeasured time within known item durations. At the board HTTP boundary, check both date boundaries, a story and its selected parts, a part of an open story, parallel fixes, older records, an empty range and a range with missing records. Check the figures and date selection in the browser using the owner's design.
5. Use the same reporter in Forge and client repos. New and newly adopted repos get full accounting from their first newly tracked item. Existing repos get it for newly tracked items after upgrade and continue to show evidence from earlier and in-flight items. Preserve published pull request history and read it in a fresh clone. Show unsupported causes as unmeasured, including when old folded records establish only a total. Report items whose elapsed totals cannot be recovered separately. Exercise the existing earlier-release and fresh-clone checks. Use the regular board entry point in Forge, a newly initialized client and a newly adopted live client.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| ACCOUNT | Account for elapsed seconds | Establish the measurement boundary and shared report fields and span inputs. Prove exact accounting from overlapping and legacy records through the board command and published history. | 1, 5 | `src/forge/repo.py`, `src/forge/time_records.py`, `src/forge/item_time.py`, `src/forge/board.py`, `tests/test_item_time_history.py`, `tests/test_fresh_clone_preserves_time_history.py` | `tests/test_item_time_history.py` for exact sums and legacy gaps. `tests/test_fresh_clone_preserves_time_history.py` for published records with and without new fields. Run the existing `tests/test_outstanding_adopted_item_time.py` and `tests/test_upgrade_to_installed_release.py` checks. | | No | |
| WAITS | Record cold reads and blocked steps | Track cold reads and waits for people, earlier parts and default-branch checks through the board. | 2 | `src/forge/story.py`, `src/forge/native.py`, `src/forge/approval.py`, `src/forge/task.py`, `src/forge/mainred.py`, `src/forge/land.py`, `src/forge/item_time.py`, `tests/test_tools_native_reads.py`, `tests/test_board_dependency_timelines.py`, `tests/test_land_main_red.py`, `tests/test_recorded_wait_and_resume_times.py` | `tests/test_tools_native_reads.py` for read and handback. `tests/test_board_dependency_timelines.py` for approval, dependency wait and stacking. `tests/test_land_main_red.py` for hold and release. Re-run the question and merge cases in `tests/test_recorded_wait_and_resume_times.py`. | ACCOUNT | No | |
| LOCAL | End test and queue time | Record test process and lane ends and use existing liveness evidence on abrupt loss. Prove stopped time through the board command. | 3 | `src/forge/machine.py`, `src/forge/review.py`, `src/forge/fasttest.py`, `src/forge/event_log.py`, `src/forge/stops.py`, `tests/test_recorded_wait_and_resume_times.py` | `tests/test_recorded_wait_and_resume_times.py` for queued cancellation, interruption after admission and process loss without a normal end, including a later board read. | ACCOUNT | No | |
| CI | Account for time after CI | Bound check attempts by their recorded ends and account for the rest of the item's time through retry or close. | 3 | `src/forge/checks.py`, `src/forge/close.py`, `tests/test_close_overlaps_review_and_ci.py`, `tests/test_land_waits_for_running_checks.py` | `tests/test_close_overlaps_review_and_ci.py` for a later close result and overlapping review. `tests/test_land_waits_for_running_checks.py` for terminal checks followed by another build round. Check exact board time on both sides of the CI boundary. | ACCOUNT | No | |
| RANGE | Total a selected range | Serve the range totals using the same item records and existing history lookups. Prove selection, counting and source coverage through board HTTP. | 4, 5 | `src/forge/board.py`, `src/forge/board_server.py`, `src/forge/board_facts.py`, `src/forge/board_item_time.py`, `tests/test_board_server.py` | `tests/test_board_server.py` for the range cases in item 4, including a range beyond recent history and access with the board token. | ACCOUNT | No | |
| REPORT | Show time on the board | Show each item's breakdown and the selected range totals according to the supplied design. Explain the date and measurement rules in the Forge guide that ships to clients. | 4, 5 | `src/forge/board_app/app.js`, `src/forge/board_app/item.js`, `src/forge/board_app/insights.js`, `src/forge/board_app/item.css`, `src/forge/board_app/pages.css`, `src/forge/templates/skill.md`, `tests/test_board_item_page.py`, `tests/test_board_releases_insights.py` | `tests/test_board_item_page.py` for item durations and percentages. `tests/test_board_releases_insights.py` for date selection and totals, keyboard use, and empty and incomplete data. Check the regular board flow in Forge, a new client and a newly adopted live client. | WAITS, LOCAL, CI, RANGE | Yes | |

New moving parts: none

## Notes

- ACCOUNT owns the shared span inputs and report fields and proves their round trip through board JSON and published history before the later parts use them. WAITS adds the story and dependency evidence through those inputs. Any build with only part of the recording in place must leave unsupported time unmeasured. RANGE reuses the board history cache and loads older records when needed for the requested dates. Keep each part to about 400 changed lines and respect the repository's module line limit.
- Use the existing in-flight upgrade and earlier-record checks for compatibility. The added fields fit the existing records and require no migration.
- The current Insights design uses a fixed window. Link the supplied design in What changes for you before the cold read.

### Question for the owner

Could you add the board design for the item time breakdown and for choosing a date range and viewing its totals?

Owner answer (7 Dec 2026): use the designs in docs/design/FORGE-ITEMTIME-1/. The range panel goes at the top of the Insights page, with no new page. On phone width the board's small buttons are 40 px tall instead of 24 px.

