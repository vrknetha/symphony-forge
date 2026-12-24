---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-24T09:07:39.850608+00:00
seconds: 150.855
read_hash: cb34a02512eabc24ef59314b562cfb71d4a9ffcb
round: 3
passed: yes
doc_seen: cb34a02512eabc24ef59314b562cfb71d4a9ffcb
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 47f77a58608fecb1b01abd432e39ed648a3644dd
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-24T09:05:08.932838+00:00
run_ended_at: 2026-12-24T09:07:33.715058+00:00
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

1. Blocking: The board polish duplicates a fix already in progress.
   Raise: Plan gap
   Case: normal use - Both workers implement the same card clamps and repository header.
   `plans/FORGE-BOARD-CTO-2.md:39–46,106–107` assigns work already recorded as working in `.factory/fixes/board-card-clamp-and-repo-name.json:4–5,15` on the local fix branch. Give the existing fix sole ownership of that outcome and remove the duplicate implementation and dependency from this story.
   Gain 4, Work 2, Harm 2
   Disposition: cut Removed `BOARD-POLISH` from this story and left card clamping and hosted header naming solely to the existing `board-card-clamp-and-repo-name` fix.

2. Blocking: Not done: Story cold reads are missing from AI spend.
   Raise: Not done
   Case: normal use - A story has two cold reads and three merged parts.
   `plans/FORGE-BOARD-CTO-2.md:58,65,89,114` promises a Cold read breakdown but collects usage only from analyzed merges. `src/forge/workflows/board_cto.py:61–67` selects tasks and fixes, while `src/forge/workflows/story.py:430–432,445–446` records reads against the story. Define how each story’s own reads enter the sample exactly once, including when only some parts are selected. Prove the totals with a multi-part story.
   Gain 5, Work 3, Harm 3
   Disposition: keep Added explicit once-per-parent-story cold-read inclusion in `CTO-COST-DATA` (even when multiple or partial parts are selected) and added a multi-part story proof to `test_2`.

3. Blocking: The billing breakdown cannot distinguish partial estimates from complete estimates.
   Raise: Plan gap
   Case: normal use - A build stage contains a priced API run and an unpriced API run.
   `plans/FORGE-BOARD-CTO-2.md:67–73,88–89` gives stages only a plan-attempt count and models only a billing category. Both runs can have `api_key` billing under `src/forge/workflows/run_usage.py:14–16`. The UI cannot tell whether the displayed subtotal covers every run. Carry the pricing calculator’s completeness status into each breakdown and developer row. Verify an unsupported model alongside a priced run.
   Gain 4, Work 2, Harm 3
   Disposition: keep Carried `usage_rates.estimate_cost()` `cost_status` (`complete|partial|on_plan|unavailable`) onto every `by_activity`, `by_model`, and `people` row and added an unsupported-model + priced-run test case in `test_2`.

4. Blocking: Blocking findings are counted by priority even when the review allowed the merge.
   Raise: Functional
   Case: normal use - A documentation change receives an advisory P1 finding.
   `plans/FORGE-BOARD-CTO-2.md:62,87,90` counts every P0 and P1 as blocking. `src/forge/workflows/review_history.py:14–20` excludes dismissed and split findings and applies the review threshold. `src/forge/state/score.py:318–340` records the actual disposition separately. Count findings that blocked the review and leave unproven historical dispositions explicit. Test a light review and a blocking review with the same priority.
   Gain 4, Work 2, Harm 3
   Disposition: keep Counted only findings whose recorded disposition blocked the review, tracked missing historical dispositions separately (`unknown_blocking_dispositions`), and added light-advisory vs blocking P1 proof in `test_1`.

5. Blocking: Developer efficiency can be credited to the wrong person.
   Raise: Functional
   Case: normal use - Ana owns a part and Ben opens its pull request.
   `plans/FORGE-BOARD-CTO-2.md:76–78` treats the author and `developer_login` as equivalent. `src/forge/workflows/board_item_time.py:561–584` derives `developer_login` from the assigned owner and `started_by_login` from the pull request author when available. Weekly totals use the author in `src/forge/workflows/board_trends.py:132–142`. Pin author-first attribution across efficiency measures and retain assignment for ownership counts. Test different authors and owners.
   Gain 4, Work 2, Harm 3
   Disposition: keep Pinned author-first attribution (`started_by_login` / PR author) for efficiency metrics while retaining assignment (`owner`/`developer_login`) for open/story ownership, and added a different-author-vs-owner test in `test_1`.

6. Blocking: The delivery work mix counts a completed story and its final part as separate shipments.
   Raise: Functional
   Case: normal use - A two-part story finishes within the six-week window.
   `plans/FORGE-BOARD-CTO-2.md:56,85` combines pull request throughput with a breakdown of merged board rows. `src/forge/workflows/plan_records.py:569–599` derives story completion from the last task merge. Two pull requests therefore produce one completed story and two parts. Present completed stories as a separate count and define the merge breakdown against the same population as shipped totals, including work outside Forge.
   Gain 4, Work 2, Harm 3
   Disposition: keep Separated `completed_stories_6w` from `merge_mix` (`parts + fixes + outside_forge == shipped_total`) over the same 6-week PR population and proved it with a two-part story in `test_1`.

7. Blocking: The cycle card can present incompatible durations as one time split.
   Raise: Plan gap
   Case: normal use - A team has older long-running merges and recent merges with substantial unmeasured time.
   `plans/FORGE-BOARD-CTO-2.md:58,86` says to retain the previous cycle median while using the latest selected merges for flow. `src/forge/workflows/board_cto.py:198–200,237–246` calculates the previous median across all merges. `src/forge/workflows/time_records.py:400–406,511–516` also tracks unknown time separately. Use one sample and label independent medians clearly. A ten-hour cycle with one measured working hour and nine unknown hours must not imply fully measured 100% efficiency.
   Gain 4, Work 2, Harm 3
   Disposition: keep Aligned cycle, active, wait, and unknown medians to the same selected sample, excluded items with `unknown_seconds > 0` from `flow_efficiency_pct` (labeled as independent medians in UI), and proved the 9h-unknown case in `test_1`.

8. Blocking: Rework tax can overstate the share of total reported usage.
   Raise: Functional
   Case: normal use - A checkout has older published usage totals and newer local receipts with round numbers.
   `plans/FORGE-BOARD-CTO-2.md:71–74,89` calculates the percentage using only round-tagged receipts but describes it as a share of measured tokens. `src/forge/workflows/run_usage.py:235–240,300–305` makes round numbers optional, and `plans/FORGE-COST-1.md:42` preserves grouped totals without requiring round attribution. Label the denominator as round-tagged tokens and show its coverage. Prove a mixture of tagged and untagged usage.
   Gain 4, Work 2, Harm 3
   Disposition: keep Labeled rework tax explicitly as a share of round-tagged tokens with `rework_tax_coverage_pct`, rendered the coverage in UI, and added a mixed tagged + untagged test case in `test_2`.

9. Blocking: Not done: Total reported usage and weekly pace per developer have no display requirement.
   Raise: Not done
   Case: normal use - A CTO compares the team’s total token consumption and each developer’s weekly delivery pace.
   `plans/FORGE-BOARD-CTO-2.md:12,14,71,78` promises and computes both figures, but lines 88–91 and 95 omit them from the rendered values and browser assertions. The existing People table in `src/forge/board_app/insights.js:596–609` has no weekly pace column. Include both figures in the UI and its test.
   Gain 4, Work 2, Harm 3
   Disposition: keep Added explicit UI rendering and `test_3` browser assertions for both total reported usage (tokens & spend) and per-developer weekly pace (`/wk`) in `People`.

10. Blocking: Computing story touches across all history can trigger hundreds of GitHub requests.
    Raise: Scale
    Case: normal use - An established repository opens Insights with 200 tracked parts older than the six-week cache.
    `plans/FORGE-BOARD-CTO-2.md:51,61` requires every completed story’s part evidence without bounding the story sample. `src/forge/workflows/board_cto.py:90–108` retrieves missing bodies through `src/forge/workflows/board_facts.py:484–500`, which makes a separate lookup per missing branch. The endpoint holds the board lock during aggregation at `src/forge/workflows/board_server.py:369–371`. Bound the story sample to the reporting window and reuse available records, excluding stories with incomplete evidence.
    Gain 4, Work 2, Harm 3
   Disposition: keep Bounded `median_story_touches` strictly to stories completed in the six-week reporting window using already-loaded records (zero extra `merged_before_weeks` GitHub calls), excluding incomplete stories.

11. Advisory: Unproven: item 3: Keyboard access to the expanded People table and clamped titles.
    Raise: Test
    `plans/FORGE-BOARD-CTO-2.md:27,90–95` promises keyboard checks but specifies only automated accessibility scans and overflow assertions for the new content. `tests/test_board_releases_insights.py:114–140` exercises navigation and release controls. A keyboard user could still be unable to reach the rightmost efficiency columns or reveal a truncated title. Exercise those actions at phone width.
    Gain 3, Work 2, Harm 3

12. Advisory: Split: CTO-DATA → delivery and quality metrics, then AI cost and rework metrics.
    Raise: Plan gap
    `plans/FORGE-BOARD-CTO-2.md:48–80,107` bundles independently demonstrable delivery, flow, review, attribution and pricing outcomes behind the cost-story dependency. `src/forge/workflows/board_cto.py:196–334` already supplies the non-cost aggregation path. Pin the shared sample and developer identities in the first part, then add usage and pricing after the cost dependency lands. This lets the independent accuracy work proceed.
    Gain 3, Work 2, Harm 2

## Round 2

13. Disputed keep 4: The revised rule rejects every blocking disposition Forge actually records.
    Raise: Functional
    Case: normal use - A review blocks a merge over a P1 finding.
    `plans/FORGE-BOARD-CTO-2.md:54` accepts `fix` or `blocking`. `src/forge/state/score.py:326–340` writes `blocked`, as confirmed by `tests/test_mixed_review_attempt_history.py:40–55`. Count `blocked` and use the actual recorded value in the endpoint test. Otherwise genuine catches report zero.
    Gain 5, Work 1, Harm 3
   Disposition: keep - must prove all: add a test that proves it

14. Disputed keep 6: The revised merge mix has no category for a merged story branch.
    Raise: Functional
    Case: normal use - The six-week history includes a merged story pull request.
    `plans/FORGE-BOARD-CTO-2.md:47,83` requires every shipment to be a part, fix or outside Forge. `src/forge/workflows/board_trends.py:21–44` recognizes story branches separately, and `tests/test_board_trends.py:37–47` counts one through Forge. Include a separate story-PR category in the reconciliation and test it independently of completed stories.
    Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

15. Disputed keep 3: The proposed model-level pricing assertion contradicts the pricing calculator.
    Raise: Test
    Case: normal use - A priced model and an unsupported model contribute to the same build stage.
    `plans/FORGE-BOARD-CTO-2.md:69–78` expects partial status on the model row from this mixture. The dependency branch `task/FORGE-COST-1-PUBLISH` groups distinct models separately in `src/forge/workflows/item_usage.py:78–90`. Its `src/forge/workflows/usage_rates.py:213–228` returns unavailable for an entirely unpriced group. Assert complete and unavailable on the respective model rows, and use a missing-token attempt of the same priced model to prove partial status.
    Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

16. Advisory: Parent-story spending has no allocation rule for unit costs.
    Raise: Plan gap
    `plans/FORGE-BOARD-CTO-2.md:66–76` includes story reads in total spend but divides by priced merged items and assigns developer costs to authors. `src/forge/workflows/story.py:430–454` records reads against the story itself. A priced cold read followed by two plan-billed parts produces positive spend with no priced merge. Define which costs enter each per-merge numerator and denominator, including when different developers authored the parts. Prove that case without assigning the same read twice.
    Gain 4, Work 2, Harm 3

17. Advisory: Unproven: item 1: The flow card can conceal incomplete measurement in a mixed sample.
    Raise: Test
    `plans/FORGE-BOARD-CTO-2.md:49–50,61,84,93` excludes partially timed items from efficiency and permits displaying flow instead of unmeasured time. `src/forge/workflows/time_records.py:511–516` records those durations independently. One fully active measured merge alongside the ten-hour partially measured merge can still display 100% flow without revealing the excluded merge. Show the measured sample size alongside efficiency and verify both durations and coverage in that mixed case.
    Gain 3, Work 2, Harm 3

18. Advisory: Historical blocking counts can appear complete when the evidence is missing.
    Raise: Functional
    `plans/FORGE-BOARD-CTO-2.md:54,85,88` collects unknown dispositions but displays only the confirmed count. `src/forge/workflows/backfill.py:147–150` restores historical findings without guaranteeing dispositions. The existing warning in `src/forge/board_app/insights.js:271–274` covers category totals alone. Mark blocking counts incomplete when dispositions or findings are missing, and verify that an upgraded repository with unknown findings does not claim zero confirmed problems without qualification.
    Gain 3, Work 2, Harm 3

19. Advisory: Not fixed 11: Keyboard access to clamped rework titles remains unproven.
    Raise: Test
    `plans/FORGE-BOARD-CTO-2.md:88,93` still allows a `title` tooltip and tests keyboard interaction only for the People table. The existing title is a non-focusable span at `src/forge/board_app/insights.js:285–287`. Require keyboard-accessible disclosure and verify that a keyboard user can reveal the full truncated title at phone width.
    Gain 3, Work 2, Harm 3

## Round 3

20. Disputed keep 13: A later dismissal can still count as a blocking issue caught.
   Raise: Functional
   Case: normal use - A reviewer raises two blocking findings and the coordinator dismisses one before merge.
   `plans/FORGE-BOARD-CTO-2.md:54,61` counts the original review result. `src/forge/state/score.py:344–354` records later decisions separately. `tests/test_simplicity_enforcement.py:360–394` demonstrates that the original result remains unchanged through two such updates. Apply the latest matching review disposition before counting findings and prove that the dismissed finding disappears from the count.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

21. Disputed keep 6: A story pull request can put completion in the wrong reporting week.
   Raise: Functional
   Case: normal use - A story pull request merged last week and its final part merged this week.
   `plans/FORGE-BOARD-CTO-2.md:47,53` uses the story row’s `merged_at` for completed stories and their touch sample. `src/forge/workflows/board_item_time.py:346–355` prefers the branch’s pull request date over the recorded finish date. `src/forge/workflows/plan_records.py:593–599` derives completion from the final part. Use the recorded completion date for both measures and prove the two dates fall on opposite sides of the reporting boundary.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

22. Disputed keep 8: Repeated usage receipts can push rework coverage above 100%.
   Raise: Functional
   Case: normal use - A Codex helper reports usage while running and again when it finishes.
   `plans/FORGE-BOARD-CTO-2.md:66,78,83` deduplicates team totals but leaves the round-tagged calculation on measured receipts. `src/forge/workflows/run_usage.py:540–581` writes both observations under the same attempt identity. Use `run_usage.attempts()` at lines 269–306 before splitting tokens by round. Verify that repeated observations contribute once to both the tax and its coverage.
   Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

23. Advisory: Unproven: item 1: Flow coverage has no defined denominator when a merge has no timing record.
   Raise: Plan gap
   `plans/FORGE-BOARD-CTO-2.md:50,90` requires `total_flow_items` in the card but defines only fully and partially timed counts. `src/forge/workflows/time_records.py:511–516` can return missing durations. One fully timed merge and one merge without timing could therefore display `1/1 fully timed`. Use `items_analyzed` from `src/forge/workflows/board_cto.py:324` as the denominator and verify `1/2` for that sample.
   Gain 3, Work 2, Harm 3

24. Advisory: Unproven: item 2: The test never checks a positive per-merge cost against its priced-item denominator.
   Raise: Test
   `plans/FORGE-BOARD-CTO-2.md:68–75,82–84` tests a null unit cost and mixed pricing statuses. Neither proves the arithmetic when priced merges, plan-only merges and paid story reads coexist. `src/forge/workflows/board_cto.py:198–200,324` already supplies the full sample count, which would incorrectly dilute the estimate if used as the divisor. Assert the exact team and developer unit costs for a mixed sample with a known paid read.
   Gain 3, Work 2, Harm 3

25. Advisory: Split: CTO-INSIGHTS-UI → executive and quality panels, then AI spend and People tables.
   Raise: Plan gap
   `plans/FORGE-BOARD-CTO-2.md:86–99,112` combines independently demonstrable card and disclosure changes with two usage breakdowns and a horizontally scrollable developer table. `src/forge/board_app/insights.js:216–301,578–611` already separates the existing rendering functions. Give the first part the shared refresh wiring and the second the table rendering and keyboard checks, with an explicit dependency for the shared files.
   Gain 3, Work 2, Harm 2
