---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-11T13:38:49.710858+00:00
seconds: 39.165
read_hash: 0e7a108abc133a3dfbee09270b9c08559a1cfcea
round: 2
passed: yes
doc_seen: 0e7a108abc133a3dfbee09270b9c08559a1cfcea
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: fdd086b3a41d82eb9dfb14abe513ab0d45e4ce3b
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

1. Blocking: PANEL leaves the per-model row cap, group ordering, stage tie-break order and fixed desktop Insights height unpinned
   Raise: Plan gap
   `plans/FORGE-HEAVYMERGES-1.md:7, 30` asks for "the highest reported ... totals" and "one row per merge and reported stage", breaking ties by newest merge, pull request number and stage, but never pins whether each model group is capped (and at what limit) or shows every qualifying row across 42 days, what order model groups appear in (including where `Model unavailable` sits), or the stage tie-break order (`build`, `review`, `plan read`).
   Leaving the list uncapped hits two repo limits at realistic six-week volume (`docs/board-design/Insights.dc.html:94-96` shows ~500 merges in three weeks): `tests/test_board_summary_speed.py:43` caps `/board.json?page=insights` at 512 KiB, and `src/forge/board_app/tokens.css:194-196` plus `src/forge/board_app/pages.css:32-45` lock `.insights` at `min-width: 1100px` to `height: calc(100vh - 96px - var(--below-bar, 0px))` using the higher-specificity selector `main > :is(.releases, .insights)` (and `tokens.css` is outside `PANEL`'s Scope), so a third panel without a cap and desktop height/scroll rule overflows the viewport or crushes `Merged per week` and `People`.
   Pin a per-model row cap, model-group order, stage tie-break order, and how `pages.css` (or `tokens.css`) handles desktop height and scrolling for the three-panel Insights layout.
   Case: normal use - opening Insights on a desktop viewport in a repo with dozens or hundreds of merges in the past six weeks
   Gain 4, Work 1, Harm 2
   Disposition: cut Limit each sorted group to 10 rows before sending the board data, specify the group and tie order, and remove fixed desktop height from Insights so all three panels have room.

2. Blocking: GUIDE adds an unnecessary cross-story After link on `FORGE-PARTWITHDRAW-1/WITHDRAW` for a coordinator guide
   Raise: Plan gap
   `plans/FORGE-HEAVYMERGES-1.md:40, 56` lists `FORGE-PARTWITHDRAW-1/WITHDRAW` in `GUIDE`'s `After` cell because "The withdrawal part owns the first edit to the shared skill."
   `src/forge/task.py:18-21, 729-730` explicitly exempts `src/forge/templates/skill.md` in `COORDINATOR_GUIDES` so concurrent parts editing it do not overlap, and `src/forge/templates/plan-reference.md:118-120, 208` states that coordinator guides do not cause Scope overlaps and `After` is only for code dependencies.
   `FORGE-PARTWITHDRAW-1/WITHDRAW` edits the removed-parts line around `src/forge/templates/skill.md:41` while `GUIDE` adds a row to the prompt table at `src/forge/templates/skill.md:92-110`; waiting on an unrelated story stalls `GUIDE` behind `FORGE-PARTWITHDRAW-1`. Drop `FORGE-PARTWITHDRAW-1/WITHDRAW` from `GUIDE`'s `After` cell, keeping only `PANEL`.
   Case: normal use - starting GUIDE after PANEL merges while FORGE-PARTWITHDRAW-1/WITHDRAW is still open
   Gain 4, Work 1, Harm 1
   Disposition: cut Remove the wait for WITHDRAW because the two edits are independent and the shared guide is exempt from file overlap checks.

3. Blocking: Trap: Insights page-wide copy regex and raw pull request titles: item 1
   Raise: Plan gap
   `tests/test_board_releases_insights.py:87` runs `assert not re.search(r'\b(rank|ranked|top|best|worst)\b', page.locator('main').inner_text(), re.I)` across the entire `<main>` of `#insights` in `test_14` and `test_15`, while `plans/FORGE-HEAVYMERGES-1.md:17, 30` describes the panel as ranking totals without warning builders to keep those words out of the rendered UI copy.
   `tests/test_board_releases_insights.py:34, 105, 182` also asserts `COMMANDS` (`forge <cmd>`, backticks, `--flag`) never appear in `#insights` text, using only the synthetic title `"A change"`; if `insights.js` renders raw GitHub pull request titles instead of reusing `plain()` from `src/forge/board_app/releases.js:31-34`, `test_17` still passes while real merged PR titles with command text violate the plain-English board rule.
   Note both constraints in Done-when detail 1 so `PANEL` avoids those words in rendered Insights text and formats PR titles with `plain()`.
   Case: normal use - rendering the Heaviest merges panel on Insights with real merged pull request titles and running existing Insights browser tests
   Gain 4, Work 1, Harm 2
   Disposition: cut Limit panel wording to the existing plain-language style and display titles in the shared plain format. The linked-title case now proves the restriction.

4. Advisory: Unproven: item 3: panel status states, duplicate pull requests and narrow-width keyboard reachability
   Raise: Test
   `plans/FORGE-HEAVYMERGES-1.md:32` requires `PANEL` to deduplicate pull requests across weekly slices, distinguish an empty panel, unavailable GitHub data (`github is None` at `src/forge/board_trends.py:80`) and partial results when a weekly search hits its 1,000-PR limit (`week["complete"]` at `src/forge/board_facts.py:415`), and keep pull request links reachable by keyboard at narrow widths.
   The test list in `plans/FORGE-HEAVYMERGES-1.md:30-32` has `test_3_insights_reuses_loaded_recent_merges` check only date boundary, merged state, board request count and absence of model calls, costs and per-person totals, and `tests/test_board_releases_insights.py:37` runs live Insights browser checks only at `1440x900`; if `insights.js` conflates offline GitHub with an empty panel, drops the partial-results notice, double-counts a duplicate PR, or loses keyboard focus on narrow widths, all four planned tests still pass.
   Gain 3, Work 1, Harm 2

## Round 2

No findings.
