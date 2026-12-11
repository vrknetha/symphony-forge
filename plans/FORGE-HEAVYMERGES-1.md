# See which recent merges used the most tokens

2 parts · Risks: none · New moving parts: none

## What changes for you

- Owners can open Insights to see the highest reported build, review and plan-read token totals from the past six weeks, grouped by model where the pull request supports that attribution. (Source: the owner's request, 11 Dec 2026)

Design: none (the read-only panel uses the existing Insights page and navigation)

## Why

Pull requests already report token use in their How it went sections, but Insights does not rank recent merges by token use, so repeated expensive work is easy to miss.

## Done when

1. **The Heaviest merges panel shows up to 10 of the highest reported totals per model, with each merge’s title, pull request link and run coverage as “X of Y runs reported” where the counts are available.**
2. **When a pull request does not identify the model for a total or give exact run counts, the panel shows that information as unavailable.**
3. **New and upgraded clients see the panel populated from qualifying pull requests already loaded by the board, including those merged before upgrade, with no extra GitHub or model calls, dollar estimates or per-person token totals.**
4. **The Forge skill documents the chat phrase “Show me the heaviest merges” and directs owners to Insights.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Consider one row per merge and reported stage. Sort within each group by input plus output
   tokens, highest first, counting cached input once. Break ties by newest merge, then highest pull
   request number, then build, review and plan read. Send and show only the first 10 rows per group,
   including Model unavailable. Show named models alphabetically, ignoring case and using the exact
   spelling to break ties. Put Model unavailable last.

   Each row shows the stage, reported total, linked pull request title and coverage. Keep `rank`,
   `ranked`, `top`, `best` and `worst` out of the panel's headings, labels and messages. Format
   linked titles with the existing `plain()` helper from `releases.js`.

   In `pages.css`, override the desktop height rule with an Insights-only selector that outranks
   the rule in `tokens.css`. Keep the three panels in a vertical stack, with Heaviest merges below
   People, and let the page scroll at every width. Give the weekly chart a 180px chart area on
   desktop so its bars stay readable as the list grows.

   Use one live Insights case to check the cap, group and tie order, links, full and partial run
   counts, plain wording with a pull request title containing a command and flag, and access to all
   three panels at desktop width.
2. Read the published numeric lines in the pull request's How it went section. Use the most recent numeric report for each stage. Keep retained and resumed totals separate so a run cannot count twice. Reuse `time_records.view_body` and `token_usage` to check whether the recorded runs match the published input and output totals. Assign a whole total to a model when matching records identify the same model for every run contributing tokens. Keep mixed totals, requested-only models and totals without that evidence in Model unavailable. Use exact counts from the matching records or the published counts. Show Run coverage unavailable when neither gives both counts. A live Insights test covers a mixed-model total, a text-only report and an unusable record, with overlapping retained and resumed reports and a stage that reported no tokens.
3. Build the panel from the merged pull requests already loaded for Insights. Use `mergedAt` and the
   board clock to include the rolling 42-day window through the current time. Count each pull
   request once. Distinguish an empty panel, unavailable GitHub data and partial results when a
   weekly search hits its limit. Reuse the existing Insights styles and keep the links reachable by
   keyboard at narrow widths.

   One board case checks the date boundary, merged state, duplicate pull requests, board request
   count and absence of model calls, costs and per-person token totals. Reuse the capped-week
   fixture pattern to check the partial-results message and the existing 512 KiB Insights response
   budget with many reports. Use the same browser setup to check the empty and unavailable messages
   and tab to a pull request link at a narrow width. Extend the existing upgrade journey with one
   check that the installed board shows a pull request merged before upgrade.
4. Add “Show me the heaviest merges” to the canonical Forge skill's owner prompts and direct owners to Insights. Check the installed skill text in both supported hosts after running the existing sync path on a scratch client.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| PANEL | Show the heaviest merges in Insights | Owners can compare published token totals from recent merges. | 1, 2, 3 | `src/forge/board_merge_usage.py`, `src/forge/board_trends.py`, `src/forge/board_app/insights.js`, `src/forge/board_app/pages.css`, `tests/test_board_heaviest_merges.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_board_heaviest_merges.py::test_1_insights_limits_and_displays_reported_merge_tokens`, `tests/test_board_heaviest_merges.py::test_2_insights_marks_missing_model_and_coverage`, `tests/test_board_heaviest_merges.py::test_3_insights_reuses_loaded_recent_merges`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` | none | yes | |
| GUIDE | Direct owners to Insights from chat | The Forge skill tells owners where to find the panel. | 4 | `src/forge/templates/skill.md` | none | PANEL | yes | |

New moving parts: none

## Notes

### PANEL

Four hand-edited production files and an estimated 180–230 new hand-written test lines. Reuse the board's existing GitHub fixtures and live Insights browser setup for the three checks. Keep the pre-upgrade pull request check in the existing upgrade journey. The panel paths are independent of the started parts listed for this plan.

- Insights shows up to 10 published token totals per model and links each total to its pull request.
- Missing models and exact run counts appear as unavailable.
- New and upgraded clients see qualifying merges using the board's existing reads.

### GUIDE

One hand-edited production file. Add the prompt after the panel merges. New and upgraded clients get the same prompt through the existing skill installation and sync paths.

- The installed skill sends “Show me the heaviest merges” to Insights.

### Choices made while answering notes

- Show up to 10 rows per model and apply the same cap to Model unavailable before sending the board data. This keeps the comparison and response small while giving each group space.
- Show named models alphabetically and Model unavailable last so owners can find a group by name. For equal totals, show newer merges and higher pull request numbers first, then build, review and plan read in work order. The same data gives the same order on each refresh.
- Use page scrolling on Insights and give the desktop weekly chart room to draw its bars. Keep the existing panel order and place Heaviest merges below People so a long list cannot squeeze the other panels.
- Use plain panel wording and the shared pull request title formatter to keep commands and flags out of Insights copy. Check both in the same browser case as the list.
- Let GUIDE start after PANEL merges. The withdrawal work edits a separate part of the shared guide and Forge exempts that guide from file overlap checks.
- Reuse board fixtures to check duplicate pull requests, the three data states and keyboard access. These are distinct behaviours already required by the plan and can share setup.
