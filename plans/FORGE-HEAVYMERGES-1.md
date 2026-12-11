# See which recent merges used the most tokens

2 parts · Risks: none · New moving parts: none

## What changes for you

- Owners can open Insights to see the highest reported build, review and plan-read token totals from the past six weeks, grouped by model where the pull request supports that attribution. (Source: the owner's request, 11 Dec 2026)

Design: none (the read-only panel uses the existing Insights page and navigation)

## Why

Pull requests already report token use in their How it went sections, but Insights does not rank recent merges by token use, so repeated expensive work is easy to miss.

## Done when

1. **The Heaviest merges panel ranks reported totals within each model and shows each merge’s title, pull request link and run coverage as “X of Y runs reported” where the counts are available.**
2. **When a pull request does not identify the model for a total or give exact run counts, the panel shows that information as unavailable.**
3. **New and upgraded clients see the panel populated from qualifying pull requests already loaded by the board, including those merged before upgrade, with no extra GitHub or model calls, dollar estimates or per-person token totals.**
4. **The Forge skill documents the chat phrase “Show me the heaviest merges” and directs owners to Insights.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Show one row per merge and reported stage (build, review or plan read). Rank rows within each model by input plus output tokens and count cached input once. Break ties by newest merge, then pull request number and stage. Each row shows the stage, reported total, linked pull request title and coverage. A live Insights test opens the page and checks all three stages, ordering, links and fully and partially reported run counts.
2. Read the published numeric lines in the pull request's How it went section. Use the most recent numeric report for each stage. Keep retained and resumed totals separate so a run cannot count twice. Reuse `time_records.view_body` and `token_usage` to check whether the recorded runs match the published input and output totals. Assign a whole total to a model when matching records identify the same model for every run contributing tokens. Keep mixed totals, requested-only models and totals without that evidence in Model unavailable. Use exact counts from the matching records or the published counts. Show Run coverage unavailable when neither gives both counts. A live Insights test covers a mixed-model total, a text-only report and an unusable record, with overlapping retained and resumed reports and a stage that reported no tokens.
3. Build the panel from the merged pull requests already loaded for Insights. Use `mergedAt` and the board clock to include the rolling 42-day window through the current time. Count each pull request once. Distinguish an empty panel, unavailable GitHub data and partial results when a weekly search hits its limit. Reuse the existing Insights styles and keep the links reachable by keyboard at narrow widths. A board test checks the date boundary, merged state, board request count and absence of model calls, costs and per-person token totals. Extend the existing upgrade journey with one check that the installed board shows a pull request merged before upgrade.
4. Add “Show me the heaviest merges” to the canonical Forge skill's owner prompts and direct owners to Insights. Check the installed skill text in both supported hosts after running the existing sync path on a scratch client.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| PANEL | Show the heaviest merges in Insights | Owners can compare published token totals from recent merges. | 1, 2, 3 | `src/forge/board_merge_usage.py`, `src/forge/board_trends.py`, `src/forge/board_app/insights.js`, `src/forge/board_app/pages.css`, `tests/test_board_heaviest_merges.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_board_heaviest_merges.py::test_1_insights_ranks_reported_merge_tokens`, `tests/test_board_heaviest_merges.py::test_2_insights_marks_missing_model_and_coverage`, `tests/test_board_heaviest_merges.py::test_3_insights_reuses_loaded_recent_merges`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` | none | yes | |
| GUIDE | Direct owners to Insights from chat | The Forge skill tells owners where to find the panel. | 4 | `src/forge/templates/skill.md` | none | PANEL, FORGE-PARTWITHDRAW-1/WITHDRAW | yes | |

New moving parts: none

## Notes

### PANEL

Four hand-edited production files and an estimated 150–200 new test lines. Reuse the board's existing GitHub fixtures and live Insights browser setup for the three checks. Keep the pre-upgrade pull request check in the existing upgrade journey. The panel paths are independent of the started parts listed for this plan.

- Insights orders published token totals by model and links each total to its pull request.
- Missing models and exact run counts appear as unavailable.
- New and upgraded clients see qualifying merges using the board's existing reads.

### GUIDE

One hand-edited production file. The withdrawal part owns the first edit to the shared skill. Add the prompt after that edit and the panel have merged. New and upgraded clients get the same prompt through the existing skill installation and sync paths.

- The installed skill sends “Show me the heaviest merges” to Insights.
