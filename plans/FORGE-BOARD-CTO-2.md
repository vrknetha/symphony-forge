# CTO executive insights for productivity, AI unit economics, rework tax, and per-developer efficiency

3 parts · Risks: none one-way · New moving parts: none

## What changes for you

- The **Now** board clamps long card descriptions to three lines so Planned, Building, Review, Ready, and Merged stay visible in one laptop screen, **Insights** clamps long rework item titles to two lines (with full text on hover), and the board header shows the hosted repository name (for example `symphonyforge`) instead of a local checkout folder name when `origin` points to a hosted Git repository. (Source: the owner's request, 24 Dec 2026)
- The **Insights** page opens with a four-card **Executive summary** built for a CTO answering to the business:
  1. **Delivery pace**: items shipped in the last six complete weeks, weekly pace, percentage change versus the prior three weeks, merges per active engineer per week, Stories/Parts/Fixes work mix, and share gated through SymphonyForge.
  2. **Cycle and flow**: median start-to-merge time split into active automation time versus waiting time, plus flow efficiency percentage.
  3. **Autonomy and risk**: share of merges completed with one or fewer human touches, blocking review findings caught before merge, and median human touches per completed story against the target of three or fewer per story.
  4. **AI unit cost**: estimated API spend per merged item (or reported tokens per merge when runs are billed on a sign-in plan, never inventing dollar amounts), total reported usage, and rework tax (share of measured tokens spent after round 1). (Source: the owner's request, 24 Dec 2026)
- Below the executive summary, **Insights** adds an **AI spend and efficiency** panel showing token and cost breakdowns by stage (Build, Review, Cold read) and by model with explicit billing status (`API`, `on plan`, `partial`, or `unavailable`) and rework tax, followed by the upgraded **Quality and rework** panel showing first-pass clean rate, blocking issues caught before merge, sharper finding categories, and clamped rework titles. (Source: the owner's request, 24 Dec 2026)
- The **People** table on **Insights** stays alphabetical and unranked while adding per-developer efficiency columns: shipped count and weekly pace (six complete weeks), team share, median start-to-merge cycle time, first-pass clean rate, median human touches per merge, and reported AI usage (cost or tokens) per merge so engineering leaders can spot high leverage and rework bottlenecks without punitive leaderboards. (Source: the owner's request, 24 Dec 2026)
- New client repos receive the polished Now/Insights layout, hosted repo header label, CTO executive insights, AI spend breakdown, and per-developer efficiency table at setup; existing client repos receive them on upgrade with no `forge.toml` or `.factory/` migration. (Source: the owner's request, 24 Dec 2026)

Design: none (refines the existing Now card clamping, hosted header repo name, and Insights panels using the approved tokens and layout primitives in `src/forge/board_app/tokens.css`, `now.css`, and `pages.css`; adds no new page and changes no navigation flow)

## Why

A CTO is both a technical leader and accountable to the business (CEO, CFO, and board). Today's Insights screen reports raw process counts without answering the four business questions a CTO must defend every week: (1) Is engineering throughput accelerating per developer, and is real product work shipping through a gated process? (2) Are agents or human waiting times the cycle-time bottleneck? (3) What does AI actually cost per merged change, which models and stages consume it, and how much spend is lost to round 2+ rework? (4) How effectively is each engineer leveraging SymphonyForge so leaders can coach high-rework patterns? Fixing the Now card overflow and header repo name at the same time ensures the real SymphonyForge board is immediately clear and presentation-ready for executives, README documentation, and website visuals.

## Done when

1. **Long Needs-you card details on Now clamp to three lines so the delivery pipeline stays visible above the fold, long Most-rework titles on Insights clamp to two lines, and the live board header displays the hosted repository name when `origin` is a hosted Git remote while falling back to the folder name for local repositories.**
2. **The board's executive metrics endpoint computes complete six-week delivery pace and per-engineer throughput, active-versus-waiting cycle flow efficiency, low-touch autonomy and per-story human touches, pre-merge blocking issues caught, AI unit economics and rework tax from Forge's usage and pricing records without inventing dollar amounts for plan-billed or unpriced runs, and alphabetical per-developer efficiency metrics.**
3. **The Insights page renders the upgraded four-card Executive summary, the AI spend and efficiency breakdown by stage and model, the upgraded Quality and rework panel, and the alphabetical per-developer efficiency columns in People in light and dark themes, updating cleanly on live snapshot refreshes and passing keyboard, phone-width, and accessibility checks.**

## Risks

Risks: none one-way. Every change is read-only board aggregation and frontend presentation, reverting cleanly with its pull request. Plan-billed and unpriced models stay explicitly labeled (`on plan`, `partial`, or `unavailable`) so the board never fabricates dollar figures for a CFO or CTO.

## For the builders

Each new test file starts with `STORY = "FORGE-BOARD-CTO-2"`. Tests invoke real commands (`repo.forge("board", ...)`), never import `forge` (except `from forge.score import ...` if needed), and use unique `test_<n>_...` numbers across all `FORGE-BOARD-CTO-2` test files. Every round runs `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.

### Done-when details

1. Board presentation polish and hosted repo name (part `BOARD-POLISH`):
   - `src/forge/board_app/now.css`: clamp `.ask-why` to 3 lines (`display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden; overflow-wrap: anywhere;`) while keeping `.ask-title` full-text so long review-limit prompts never push Planned/Building/Review/Ready/Merged off screen.
   - `src/forge/board_app/pages.css`: clamp `.cto-rework-title` to 2 lines (`display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden;`).
   - `src/forge/workflows/board_reads.py`: add `repo_name(top: Path) -> str | None` reading `git remote get-url origin` (cached via `repo.command_fact`), parsing hosted Git URLs (`https://host/owner/repo[.git]`, `http://...`, `ssh://...`, `git@host:owner/repo[.git]`) to return the repository slug (`repo`), and returning `None` for missing remotes or local filesystem paths (so existing local-bare-remote fixtures keep folder basename behavior and `tests/test_board_shell.py` stays green unchanged).
   - `src/forge/workflows/board_item_time.py` and `src/forge/board_app/app.js`: include `"repo_name": repo_name(top)` in `machine_board()` and render `snapshot.repo_name || snapshot.repo_root.split(/[\\/]/).pop()` into `[data-repo]`.
   - Smoke check (packaging/app-shell): build a wheel with `uv build --wheel` and verify `forge/board_app/now.css`, `forge/board_app/pages.css`, and `forge/board_app/app.js` contain the clamp rules and `repo_name` fallback; record the result in a `Smoke check:` paragraph before `Proof list:`.
   - Tests in `tests/test_board_cto_polish.py` (`STORY = "FORGE-BOARD-CTO-2"`):
     - `test_1_board_header_uses_hosted_remote_name_and_clamps_long_cards`: runs live `forge board` against (a) a repo whose `origin` is a local bare path (asserting `repo_name` is `None` and `[data-repo]` shows the checkout folder basename) and (b) a repo whose `origin` URL is `https://github.com/acme/billing-core.git` and has a long 30-line Needs-you worker question plus a long 250-character rework title. Opens `#now` and `#insights` in headless Chromium at `1440×900`, asserting `[data-repo]` renders `billing-core`, the `.needs` strip height stays compact (`<= 240px`) with the `.work` pipeline visible above the fold, `.ask-why` is visually clamped (`scrollHeight > clientHeight`), and `.cto-rework-title` is clamped cleanly without horizontal overflow.

2. CTO executive metrics, AI unit economics, rework tax, and per-developer efficiency backend (part `CTO-DATA`, after `BOARD-POLISH` and `FORGE-COST-1/STORY`):
   - Extend `src/forge/workflows/board_cto.py` and add companion read-only module `src/forge/workflows/board_cto_people.py` (keeping both modules well under 1,200 lines and leaving `board_facts.py` untouched at 1,118 lines):
   - **Carry forward two accuracy fixes from `FORGE-BOARD-CTO-1` review**:
     - Pass the looked-up PR's `mergedAt` (falling back to `row.get("merged_at")`) into `time_records.combined()` so older merges beyond the weekly cache still preserve published `touch_merge`.
     - Set `partial_history = True` whenever any non-failed round with `time_records._reviews(entry) > 0` has `entry.get("findings") is None` (covering both folded multi-round entries and shortened single-round entries).
   - **Delivery pace and work mix**:
     - Inspect all complete weeks in `view["team"]["trends"]["team"]` and `view["team"]["trends"]["weeks"]`.
     - When `trends` is missing or any week in `trends["team"]` is `None`, mark `trends_incomplete: True` and leave six-week totals/pace/delta/per-dev leverage `None` (never inventing partial six-week sums).
     - When all weeks are present: compute `shipped_total` (6w), `weeks_counted` (length of `trends["team"]`), `merges_per_week` (`round(shipped_total / weeks_counted, 1)`), `gated_pct`, `pace_delta_pct` (latest 3 complete weeks vs prior 3 complete weeks when `weeks_counted >= 6` and `prior_3 > 0`, else `None`), `active_devs` (count of people in `trends["people"]` with `> 0` merges in those weeks), `merges_per_active_dev_week` (`round(shipped_total / (active_devs * weeks_counted), 1)` when `active_devs > 0`, else `None`), and `work_mix: {"stories": int, "parts": int, "fixes": int}` for merged items whose `merged_at` falls in that six-week UTC window.
   - **Cycle time and flow efficiency**:
     - Across analyzed merged `task`/`fix` items (last `last`, default 30): compute `median_cycle_seconds` (as before) plus `median_active_seconds` (median of `working_seconds` where numeric), `median_wait_seconds` (median of `waiting_seconds` where numeric), `flow_efficiency_pct` (`round(100 * sum(working) / (sum(working) + sum(waiting)), 1)` across items where both are numeric and sum > 0, else `None`), and `measured_flow_items`.
   - **Autonomy and risk control**:
     - Keep `median_human_touches`, `total_human_touches`, `unknown_human_touches`; add `tracked_touch_items`, `zero_touch_pct` (% with `touches == 0`), and `autonomous_merge_pct` (% with `touches <= 1`).
     - Compute per-story human touches across completed stories (`kind == "story"`, `stage == "done"`) whose story approval state and every merged part have resolved touch tracking: `median_story_touches` (or `None`) and `stories_with_touches` (so `target ≤ 3 per story` matches Forge's story-level rule accurately).
     - Count `blocking_findings_caught`: count of `P0` and `P1` findings across non-mechanical, non-failed review rounds of analyzed items.
     - Tighten `_CATEGORY_RULES` in `board_cto.py` to classify common correctness/architecture/security findings (`guard`, `gate`, `cache`, `lock`, `timeout`, `order`, `retry`, `hook`, `state`, `edge case`, `security`, `permission`, `escape`, `parse`, `path`) under `Correctness / bug` so fewer real findings land in `Other`.
   - **AI unit economics and rework tax** (reusing `FORGE-COST-1`'s `item_usage` and `usage_rates` with zero duplicate pricing logic):
     - For each analyzed merged item, gather its deduplicated usage groups from `time_records.combined(...)` (published PR `usage.groups` + local `usage attempt` receipts via `item_usage`) and call `usage_rates.estimate_cost(...)`.
     - Return `ai_cost`:
       - `status`: `"complete" | "partial" | "on_plan" | "unavailable"`
       - `total_cost_usd`: float (rounded to 2 decimals) or `None` when no API-priced usage exists
       - `cost_per_merge_usd`: `round(total_cost_usd / priced_items, 2)` when `priced_items > 0` and `total_cost_usd is not None`, else `None`
       - `priced_items`, `plan_only_items`, `measured_usage_items`, `usage_coverage_pct`
       - `total_tokens` (sum of `uncached_input + cache_read + cache_write_5m + cache_write_1h + cache_write + output`, never double-counting `reasoning_tokens`), `tokens_per_merge` (int mean over `measured_usage_items`, else `None`)
       - `by_activity`: sorted list of `{"activity": "build"|"review"|"read", "tokens": int, "cost_usd": float|None, "attempts": int, "plan_attempts": int}`
       - `by_model`: up to 6 models descending by tokens: `{"model": str, "tokens": int, "cost_usd": float|None, "attempts": int, "billing": "api_key"|"plan"|"mixed"|"unknown"}`
       - `rework_tax_pct`, `first_pass_tokens`, `rework_tokens`, `rework_tax_measured_items`: computed from round-tagged measured `usage attempt` receipts (`round == 1` vs `round > 1`; `None` when total round-tagged tokens == 0).
   - **Per-developer efficiency (`people`)** in `src/forge/workflows/board_cto_people.py`:
     - Build the alphabetical, unranked list of developers from `view["team"]["trends"]["people"]` unioned with open/merged item owners and developers (case-insensitive alphabetical by `name`, tie-breaking on `login`).
     - Attribute merged items to PR `author` / `developer_login` (fallback `started_by_login`, then `owner`).
     - Return per person: `name`, `login`, `open`, `stories_owned`, `shipped_6w`, `merges_per_week`, `share_pct`, `median_cycle_seconds`, `reviewed_items`, `first_pass_clean`, `first_pass_clean_rate`, `median_human_touches`, `tokens_per_merge`, `cost_per_merge_usd`, `cost_status`.
   - Tests in `tests/test_board_cto_v2_metrics.py` (`STORY = "FORGE-BOARD-CTO-2"`):
     - `test_2_cto_endpoint_computes_pace_flow_cost_rework_tax_and_per_dev_efficiency`: starts live `forge board` on a mixed 6-week repo with two developers (`Ana Silva`, `Ben Ode`), complete weeks showing a measurable pace increase (`prior 3w` vs `recent 3w`), non-Forge merges, a completed story with tracked touches across its parts, API-priced Claude/OpenAI receipts across Round 1 and Round 2 (proving exact USD spend, `cost_per_merge_usd`, `by_activity`, `by_model`, and `rework_tax_pct`), a `plan`-billed item (proving `on_plan` does not invent dollars or dilute API `cost_per_merge_usd`), and an older merge using PR `mergedAt` + shortened single-round `partial_history`. Also exercises a capped/unknown week (proving 6-week totals and pace return `None` with `trends_incomplete: True` rather than partial sums) and verifies alphabetical per-developer metrics (`median_cycle_seconds`, `first_pass_clean_rate`, `median_human_touches`, `tokens_per_merge`, `cost_per_merge_usd`).

3. CTO Insights v2 UI (part `CTO-INSIGHTS-UI`, after `CTO-DATA`):
   - Update `src/forge/board_app/insights.js` and `src/forge/board_app/pages.css`:
     - **Executive summary** (`aria-labelledby="executive-summary"`): upgrade the 4 KPI cards to show:
       1. **Delivery pace**: `{shipped_total}` shipped (`{merges_per_week}/wk · {pace_delta} · {gated_pct}% through Forge · {merges_per_active_dev_week}/eng/wk`, omitting unavailable segments cleanly) + compact work-mix subtitle (`X stories · Y parts · Z fixes`) when non-zero.
       2. **Cycle and flow**: `{median_cycle}` (`{active} active · {wait} waiting · {flow_efficiency_pct}% flow` when measured, else `Start to merge`).
       3. **Autonomy and risk**: `{autonomous_merge_pct}%` low-touch (or `unknown`), with subtitle `{blocking_findings_caught} blocking issues caught · {median_story_touches} touches/story (target ≤ 3)` (omitting story touch target whenever `median_story_touches` is `null` so it is never applied to individual merges).
       4. **AI unit cost**: formatted `$X.XX / merge` when `cost_per_merge_usd != null`, else `{tokens_per_merge} tokens / merge` when tokens exist (`on plan` / `unpriced`), else `unavailable`; subtitle shows `{rework_tax_pct}% rework tax` (when measured) and explicit billing/completeness label (`API estimate`, `partial API estimate`, `on plan`, or `usage unavailable`).
     - **AI spend and efficiency** (`aria-labelledby="ai-spend-efficiency"`): new panel directly below Executive summary showing **Usage by stage** (`Build`, `Review`, `Cold read` horizontal meter bars with tokens + est. USD or `on plan`), **Usage by model** table (Model, Runs, Tokens, Billing, Est. cost), and a **Rework tax** callout line (`X% of measured tokens went to rework after round 1`). Handles empty/unavailable usage cleanly without error.
     - **Quality and rework** (`aria-labelledby="quality-and-rework"`): upgrade summary line to lead with `{first_pass_clean_rate}% first-pass clean ({first_pass_clean} of {reviewed_items}) · {blocking_findings_caught} blocking issues caught · {extra_rounds} extra rounds · {ci_failures} CI failures`, keeping **Findings by category** and **Most rework** (adding `title` attribute with full plain text on `.cto-rework-title` alongside its 2-line clamp).
     - **People** (`aria-labelledby="people"`): keep strictly alphabetical (`Person · alphabetical`, zero ranking words `rank`/`ranked`/`top`/`best`/`worst`), wrapped in `.table-scroll` (`overflow-x: auto`) so phone width `375×812` has zero document overflow, adding efficiency columns (`Shipped (6w)`, `Median cycle`, `First-pass clean`, `Touches / merge`, `AI usage / merge`) populated from `/board.json?page=cto` while gracefully showing `unknown` while `page=cto` loads or errors (preserving all existing `People` assertions in `tests/test_board_releases_insights.py`).
     - Keep **Where time went**, **Merged per week**, and **Heaviest merges** intact and keep `tests/test_board_releases_insights.py` and `tests/test_board_cto_ui.py` green.
   - Smoke check (packaging/app-shell): build a wheel with `uv build --wheel` and verify updated `insights.js` and `pages.css` are packaged; record in `Smoke check:` before `Proof list:`.
   - Tests in `tests/test_board_cto_v2_ui.py` (`STORY = "FORGE-BOARD-CTO-2"`):
     - `test_3_insights_renders_cto_v2_panels_and_per_dev_efficiency_in_light_and_dark`: opens live `forge board` `#insights` in headless Chromium via Playwright (`uv run --no-project --python 3.11 --with playwright==1.55.0 --with axe-playwright-python==0.1.8`) in both `light` and `dark` color schemes at `1440×900` and `375×812`. Verifies all 4 upgraded Executive summary cards (delivery pace + delta + gated %, cycle active/wait split, low-touch autonomy + blocking issues caught + per-story touches, AI unit cost + rework tax), the `AI spend and efficiency` stage/model panel, upgraded `Quality and rework`, alphabetical `People` efficiency columns (both `Ana Silva` and `Ben Ode` with distinct cycle/clean/touch/cost cells), live snapshot refresh updating figures, simulated `page=cto` HTTP 500 keeping `Where time went` / `Merged per week` / `People` intact, zero command text or commit hashes, zero `rank`/`ranked`/`top`/`best`/`worst` words, zero page-level horizontal overflow on phone, and zero axe violations.

### New and existing repos

- **New client repos** (`forge init`): receive the clamped Now/Insights card polish, hosted repo header name, CTO Executive summary, AI spend & rework tax panel, and per-developer efficiency table automatically when running `forge board`.
- **Existing client repos** (`forge upgrade`): receive the exact same board upgrade with zero changes to `forge.toml` or `.factory/` records.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| BOARD-POLISH | Clamp long board cards and show hosted repo name | Clamps `.ask-why` (3 lines) on Now and `.cto-rework-title` (2 lines) on Insights, and displays hosted `origin` repo name in header with folder fallback. | 1 | `src/forge/board_app/now.css`, `src/forge/board_app/pages.css`, `src/forge/board_app/app.js`, `src/forge/workflows/board_reads.py`, `src/forge/workflows/board_item_time.py`, `tests/test_board_cto_polish.py` | `tests/test_board_cto_polish.py`, `tests/test_board_shell.py` | | yes | |
| CTO-DATA | Compute CTO pace, flow, AI unit cost, rework tax, and per-dev efficiency | Extends `board_cto.py` and adds `board_cto_people.py` for 6w velocity/delta/leverage, active vs wait flow, autonomy & story touches, pre-merge blocking catches, `FORGE-COST-1` AI spend & rework tax, and alphabetical per-developer efficiency. | 2 | `src/forge/workflows/board_cto.py`, `src/forge/workflows/board_cto_people.py`, `tests/test_board_cto_v2_metrics.py`, `tests/test_board_cto_metrics.py` | `tests/test_board_cto_v2_metrics.py`, `tests/test_board_cto_metrics.py` | BOARD-POLISH, FORGE-COST-1/STORY | no | |
| CTO-INSIGHTS-UI | Render CTO executive v2, AI spend panel, and developer efficiency table | Upgrades `insights.js` and `pages.css` with 4-pillar Executive summary, AI spend & efficiency stage/model panel, upgraded Quality & rework, and alphabetical People efficiency columns in light and dark mode. | 3 | `src/forge/board_app/insights.js`, `src/forge/board_app/pages.css`, `tests/test_board_cto_v2_ui.py`, `tests/test_board_cto_ui.py`, `tests/test_board_releases_insights.py` | `tests/test_board_cto_v2_ui.py`, `tests/test_board_cto_ui.py`, `tests/test_board_releases_insights.py` | CTO-DATA | yes | |

New moving parts: none

## Notes

- Reuses `FORGE-COST-1`'s `item_usage.py` and `usage_rates.py` directly rather than adding a parallel pricing table or custom token parser; waiting on `FORGE-COST-1/STORY` ensures both PR and story cold-read usage receipts are in place on `main` before `CTO-DATA` builds.
- Keeps `board_facts.py` untouched (currently 1,118 lines against the 1,200-line module ceiling) and splits per-developer aggregation into `src/forge/workflows/board_cto_people.py` so `board_cto.py` stays well under 1,200 lines.
- Preserves Forge's unranked `People` policy and `tests/test_board_releases_insights.py` guards: alphabetical order only, zero `rank`/`ranked`/`top`/`best`/`worst` words, zero CLI commands or commit hashes in visible board copy.
- No coordinator skill update (`src/forge/templates/skill.md`) is needed because no CLI command, flag, setting, or workflow step changes.
