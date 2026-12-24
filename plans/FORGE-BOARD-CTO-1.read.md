---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-24T06:14:33.712132+00:00
seconds: 143.218
read_hash: 6e1460ec3fd6877e0579b1ab2e14e081bc72aaa3
round: 2
passed: yes
doc_seen: 6e1460ec3fd6877e0579b1ab2e14e081bc72aaa3
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: a267128959f56ad30fbade77672f1699ff811267
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a2a6ad-b977-7ca3-bc19-4c3af074e11d
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-24T06:12:10.207132+00:00
run_ended_at: 2026-12-24T06:14:33.170059+00:00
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

1. Blocking: Trap: the new endpoint deadlocks on its first request: item 1.
   Raise: Functional
   Case: normal use - opening Insights requests the executive summary.
   `plans/FORGE-BOARD-CTO-1.md:48` puts `snapshots.untrimmed()` under `snapshots.lock`. `src/forge/workflows/board_server.py:108,244–254` creates a non-reentrant lock and acquires it inside `untrimmed()` already. The request waits forever and blocks other board reads. Acquire the lock only once.
   Gain 5, Work 1, Harm 3
   Disposition: keep Call `snapshots.untrimmed()` outside `snapshots.lock` and acquire `snapshots.lock` + `repo.command_cache()` only for `board_cto.summary()`.

2. Blocking: The selected board snapshot omits the records needed for cycle time and review quality.
   Raise: Plan gap
   Case: normal use - a merged task has recorded elapsed time and several review rounds.
   `plans/FORGE-BOARD-CTO-1.md:37–48` requires `total_seconds` and `rounds` from `untrimmed(summary=True)`. `src/forge/workflows/board_item_time.py:362–368` returns finished rows before calculating either field. The full calculation runs at lines 577–612. Use the existing full view or combine the saved records for selected items through `time_records.combined()` as the range report does at lines 85–99.
   Gain 5, Work 2, Harm 3
   Disposition: keep Switched `/board.json?page=cto` to full `snapshots.untrimmed()` (`summary=False`) and combined selected items via `time_records.combined()`.

3. Blocking: First-pass quality lacks a reliable outcome source and a shared denominator.
   Raise: Plan gap
   Case: normal use - a teammate opens the board with published reviews but no local review log, including a clean review with a nonblocking finding and an item without review evidence.
   `plans/FORGE-BOARD-CTO-1.md:40–44,57` requires a clean outcome and a clean/reviewed subtitle, but never returns `reviewed_items`. `src/forge/workflows/time_records.py:503–510` omits the outcome from round entries. `src/forge/state/score.py:347–353` records clean outcomes even with findings. `src/forge/workflows/review_cause.py:481–492` gives repository-wide totals without item identities. Use the selected items’ combined review events and timings, define how missing outcomes affect the denominator, and return `reviewed_items` explicitly. Prove the subtitle with an unreviewed item in the sample.
   Gain 5, Work 2, Harm 3
   Disposition: keep Resolved review outcomes from combined review events/timings (`review disposition` superseding `review result`, handling clean reviews with nonblocking findings), excluded missing/unreviewed items from `reviewed_items`, returned `reviewed_items` and `unknown_review_outcome`, and added unreviewed + nonblocking-clean cases to tests.

4. Blocking: One failed CI run can be counted twice.
   Raise: Functional
   Case: normal use - a required check fails during close and succeeds on retry.
   `plans/FORGE-BOARD-CTO-1.md:45,50` accepts both failed timing rows and failed run-end events without a rule for matching them. `src/forge/workflows/checks.py:196–223` writes the failed timing inside the same run that `src/forge/workflows/event_log.py:405–417` ends with a failed event. Count each wait once and make the fixture contain both records for one failure.
   Gain 4, Work 2, Harm 3
   Disposition: keep Deduplicated failed `CI result` events and `CI wait` timings by `(round, start)` without counting `run end` separately, and required all three records for one failure in `test_1`.

5. Blocking: The extra-round formula undercounts shortened review histories.
   Raise: Functional
   Case: normal use - a long-running item’s pull request has folded several earlier reviews into one entry.
   `plans/FORGE-BOARD-CTO-1.md:44` counts entries. `src/forge/workflows/time_records.py:52–75` explicitly preserves the number of reviews represented by each folded entry. The board already uses that count in `src/forge/board_app/item.js:147–164`. Sum represented reviews before subtracting one so the quality panel agrees with item details.
   Gain 4, Work 2, Harm 3
   Disposition: keep Summed `time_records._reviews(entry)` across `rounds` before subtracting 1 and added a folded-summary fixture to `test_1`.

6. Blocking: Unproven: item 1: shipped count and gated share with ordinary work outside Forge.
   Raise: Test
   Case: normal use - a complete week contains one Forge merge and one merge outside Forge.
   `plans/FORGE-BOARD-CTO-1.md:36,50` omits assertions for both throughput fields and supplies only Forge merges. An implementation reporting 100% for every populated week could pass. `src/forge/workflows/board_trends.py:75–77,127–139` supplies separate through and around counts. Reuse the mixed history in `tests/test_board_releases_insights.py:162–164,199–212` and assert two shipped and 50% gated. Also distinguish a known zero count from missing trends, which lines 36 and 50 currently describe differently.
   Gain 4, Work 2, Harm 3
   Disposition: keep Distinguished missing trends (`shipped_total: None`) from zero shipped (`shipped_total: 0, gated_pct: None`), and added mixed Forge + non-Forge complete-week assertions in `test_1`.

7. Blocking: The promised AI spend calculation has no established input or positive proof.
   Raise: Plan gap
   Case: normal use - recorded API usage has a price and the executive strip should show a dollar amount.
   `plans/FORGE-BOARD-CTO-1.md:39,50,58,62` assumes two possible dollar fields and tests only unavailable pricing. Neither field is produced by the current board row at `src/forge/workflows/board_item_time.py:577–612`. `plans/FORGE-COST-1.md:47,50,62–64` promises structured estimates and distinguishes partial pricing, but pins neither assumed field. Establish the actual producer and field before promising compatibility, and prove a reported amount through the endpoint and UI. Otherwise narrow this delivery to the unavailable state and defer the calculation to the pricing work.
   Gain 4, Work 2, Harm 3
   Disposition: cut Removed the unbacked AI spend card from this story and left AI spend to `FORGE-COST-1` so all 4 executive summary cards show measured data today.

8. Advisory: Unproven: item 2: live refresh of the executive summary and quality panel.
   Raise: Test
   Case: normal use - another item merges while Insights is open and a previous background request is still running.
   `plans/FORGE-BOARD-CTO-1.md:52,62` promises coalesced refreshes but tests initial rendering and a failed request only. The existing refresh exercise at `tests/test_board_releases_insights.py:305–340` intercepts only `page=item-time`. A summary fetched once and left stale would pass. Exercise the new request during the same snapshot transition and assert the updated figures.
   Gain 3, Work 2, Harm 3

9. Advisory: Split: BRAND-METRICS → board branding and executive metrics.
   Raise: Plan gap
   `plans/FORGE-BOARD-CTO-1.md:33–50,72` bundles two independently demonstrable outcomes. The header at `src/forge/board_app/shell.html:6–13` and `src/forge/board_app/tokens.css:93–101` has no dependency on the metrics endpoint. Give the header its own small part and let Insights wait on the metrics contract.
   Gain 2, Work 2, Harm 1

10. Advisory: Unproven: item 1: the installed package serves the updated board shell.
   Raise: Plan gap
   Case: normal use - a client installs or upgrades Forge and opens the board.
   `plans/FORGE-BOARD-CTO-1.md:34,50,65–66` changes the app shell but specifies only checkout-based tests. `tests/conftest.py:207–218` loads the checkout directly, while `src/forge/workflows/board_server.py:44,333–338` reads assets from the installed package. Extend the existing built-wheel check at `tests/test_companion_release.py:72–86` to open the installed board and verify the branded shell and metrics response.
   Adds work: smoke-check the installed board using the existing wheel fixture; F 2 x H 2 = 4; 2 x C = 2
   Gain 3, Work 2, Harm 3

## Round 2

11. Disputed keep 3: A skipped review counts as a clean first pass.
    Raise: Functional
    Case: normal use - a person explicitly skips review for a fix, or a documentation change passes its mechanical check.
    `src/forge/workflows/review_cause.py:296–307` records both as clean review results. `src/forge/workflows/time_records.py:503–504` counts them as reviewed. The rule at `plans/FORGE-BOARD-CTO-1.md:42–46` therefore credits work that received no model review. Exclude explicitly skipped and mechanical reviews from the clean-rate calculation and prove the exclusion using their actual records.
    Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

12. Advisory: Live refresh can leave executive figures stale after GitHub recovers.
    Raise: Functional
    Case: normal use - Insights opens during a GitHub outage, then the next scheduled refresh succeeds without a Git branch changing.
    `plans/FORGE-BOARD-CTO-1.md:54–55,68` relies on the untrimmed view. `src/forge/workflows/board_server.py:203–211,244–254,260–273` rebuilds the live snapshot on scheduled refreshes but caches the untrimmed view solely by Git references. The shipped count and gated share can remain unknown after recovery. Refresh the executive view when its underlying GitHub facts change and exercise this transition through the server.
    Gain 4, Work 2, Harm 3

13. Advisory: Older merged items can lose published review and touch evidence.
    Raise: Functional
    Case: normal use - a team merges fewer than 30 items in six weeks and opens the board from an upgraded checkout.
    `plans/FORGE-BOARD-CTO-1.md:37–40` selects the latest 30 items but reads published bodies only from `cached_prs()`. `src/forge/workflows/board_facts.py:329–339,355–358` limits that inventory to six complete weeks and the current week. `src/forge/workflows/board_item_time.py:172–174,200` also uses older cached bodies from `backfill.people()`. Reuse that fallback so the summary agrees with item details.
    Gain 3, Work 2, Harm 3

14. Advisory: Folded histories can make incomplete finding and CI counts look complete.
    Raise: Functional
    Case: normal use - a merged item's published history folds earlier reviews containing findings and failed checks.
    `src/forge/workflows/time_records.py:46–49,963–987,1062–1065` removes finding titles and replaces earlier events and timings with summaries. `plans/FORGE-BOARD-CTO-1.md:49–50,65` presents counts from the remaining details without indicating missing evidence. Mark these totals as partial when earlier details are unavailable and cover that state in the planned folded-history fixture.
    Gain 3, Work 2, Harm 3

15. Advisory: The human-touch card applies a story target to individual merges.
    Raise: Functional
    Case: normal use - a story has three parts requiring two human actions each.
    `plans/FORGE-BOARD-CTO-1.md:39,63` shows a target of three per merge. `AGENTS.md:71,76` and `src/forge/workflows/board_reads.py:237–251` establish that target per story. The example meets the displayed target while exceeding the established one. Remove the target subtitle from the per-merge card.
    Gain 3, Work 1, Harm 3

16. Advisory: Unproven: item 1: selecting the newest merged items.
    Raise: Test
    Case: normal use - a repository has more merged items than the requested sample.
    `plans/FORGE-BOARD-CTO-1.md:37–40,53,57` tests invalid limits and a sample smaller than the default. An endpoint that ignores valid limits or selects the oldest items would pass. `src/forge/workflows/board_item_time.py:124–125` orders completed work by parsed merge time. Request `last=1` against the existing mixed fixture and assert that only the newest item's quality and touch evidence contributes.
    Gain 3, Work 2, Harm 3

17. Not fixed 9: Split: BRAND-METRICS → board branding and executive metrics.
    Raise: Plan gap
    `plans/FORGE-BOARD-CTO-1.md:33–57,78` still combines independently demonstrable outcomes. The header changes at `src/forge/board_app/shell.html:6–13` and `src/forge/board_app/tokens.css:93–101` have no dependency on the metrics endpoint. Give branding its own part and let Insights wait on the metrics contract.
    Gain 2, Work 2, Harm 1
   Disposition: keep - must prove all: add a test that proves it

18. Not fixed 10: Unproven: item 1: the installed package serves the updated board shell.
    Raise: Plan gap
    Case: normal use - a client installs or upgrades Forge and opens the board.
    `plans/FORGE-BOARD-CTO-1.md:57,71–72,78` still specifies checkout-based tests only. `tests/conftest.py:207–218` loads source directly, while `src/forge/workflows/board_server.py:44,333–338` serves packaged assets. Extend the installed-wheel exercise at `tests/test_companion_release.py:72–86` to verify the branded shell and metrics response.
    Adds work: smoke-check the installed board using the existing wheel fixture; F 2 x H 2 = 4; 2 x C = 2
    Gain 3, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it
