# Add CTO executive metrics and retro quality card to SymphonyForge board

2 parts · Risks: none one-way · New moving parts: none

## What changes for you

- The live board header shows the **SymphonyForge** wordmark and official Monolith emblem (in light and dark mode) instead of the old "Forge" text. (Source: the owner's request, 24 Dec 2026)
- The **Insights** page opens with an **Executive summary** strip designed for engineering leaders and CTOs: shipped items and share gated through SymphonyForge, median start-to-merge cycle time, median human touches per merged item, first-pass clean review rate, and reported AI spend per merged item (showing "unavailable" when pricing data is absent rather than guessing). (Source: the owner's request, 24 Dec 2026)
- Directly below the executive strip, **Insights** adds a **Quality and rework** panel backed by a deterministic retrospective summary of merged work from Forge's existing records: first-pass clean count, total extra rework rounds, CI failures, categorized finding counts, and the items with the most rework in plain English without command text, commit hashes, or ranking words. (Source: the owner's request, 24 Dec 2026)
- New client repos get the updated SymphonyForge board branding, executive summary strip, and quality panel at setup; existing client repos get them on upgrade. (Source: the owner's request, 24 Dec 2026)

Design: none (updates the existing board header mark and adds an executive KPI strip and quality panel to the existing Insights screen using the approved design tokens in `src/forge/board_app/tokens.css`; adds no new screen and changes no navigation flow)

## Why

Engineering leaders, CTOs, and website/demo recordings of a real client board need the real SymphonyForge board to answer the five metrics a CTO evaluates first: throughput through a gated pipeline, cycle time, human touches per merge, review quality and rework, and AI spend. Today the board header still says "Forge" without the Monolith emblem, and human touches and review quality live only inside individual item records and event logs rather than at the top of Insights.

## Done when

1. **The live board header renders the SymphonyForge wordmark and official Monolith emblem in both light and dark themes, and the board backend exposes an executive summary and retrospective quality payload from Forge's existing records without exceeding module limits or adding a new root command.**
2. **The Insights page displays the executive summary strip (throughput and gated share, median cycle time, median human touches per merge, first-pass clean rate, and AI spend per merge or "unavailable") and the quality and rework breakdown in plain English, passing keyboard and accessibility checks in light and dark mode.**

## Risks

Risks: none one-way. Each part reverts with its pull request.

## For the builders

Each new test file starts with `STORY = "FORGE-BOARD-CTO-1"`. Tests invoke real commands (`repo.forge("board", ...)`), never import `forge` (except `from forge.score import ...` if needed), and use unique `test_<n>_...` numbers across all `FORGE-BOARD-CTO-1` test files. Every round runs `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.

### Done-when details

1. Branding and CTO metrics payload (part `BRAND-METRICS`):
   - Update `src/forge/board_app/shell.html` (`<title>SymphonyForge board</title>` and `.brand` containing the official inline Monolith SVG from `docs/assets/logo/mark-dark.svg` scaled to `width="20" height="20"` with `aria-hidden="true"` beside `SymphonyForge <span class="repo" data-repo></span>`) and `src/forge/board_app/tokens.css` (inline flex alignment for `.brand` and its SVG mark, honoring strict CSP with zero external requests and zero `style` attributes). Use `mark-dark.svg` in both light and dark themes because `.bar` stays dark (`--bar: #15171A` light, `#0C0D0E` dark).
   - Add `src/forge/workflows/board_cto.py` (new read-only module, well under 1,200 lines; keep `board_facts.py` untouched at 1,118 lines) with `summary(top: Path, view: dict[str, Any], *, last: int = 30) -> dict[str, Any]` built strictly from existing repo modules and records:
     - **Throughput and gated share**: computes `shipped_total` and `gated_pct` (`round(100 * through / shipped_total, 1)`) from complete weeks in `view["team"]["trends"]["team"]` (or `None` when trends are unavailable or total is 0).
     - **Median cycle time**: computes `median_cycle_seconds` across merged `task` and `fix` rows in `view["items"]` (flattened parent + children) that carry numeric `total_seconds` (or `None` when none exist).
     - **Median human touches per merge**: because `board_item_time.py` strips `state` and `events` from `view["items"]`, reads saved state records from `board_reads._machine_history(top)["states"]`, local events from `board_reads._event_history(top)`, and cached PR bodies (if present) from `board_facts.cached_prs(top)` without issuing extra per-item `gh` calls. Reuses `owner_touches.evidence()` and `time_records.view_body()` (matching `time_records.how_it_went()`) to count touches only for merged items where `touch_tracking is True` and `touch_merge` is resolved; returns `median_human_touches` (or `None` when none are tracked), `total_human_touches`, and `unknown_human_touches`.
     - **AI spend per merge**: computes `cost_per_merge_usd` as the mean across merged `task`/`fix` rows carrying a numeric `cost_usd` or `estimated_cost_usd` field (compatible with `FORGE-COST-1` once merged, without importing or editing `FORGE-COST-1/PUBLISH` files), else `None` so the UI displays `unavailable`.
     - **Quality and rework (last `last` merged `task`/`fix` items, newest first by `merged_at`)**: derives deterministically from each item's `rounds`, local `event_log`/`timings`, and `view["review_repeats"]`:
       - `items_analyzed`: count of analyzed merged items.
       - `first_pass_clean`: count with review evidence, a clean review outcome, and zero extra rework rounds.
       - `first_pass_clean_rate`: `round(100 * first_pass_clean / reviewed_items, 1)` when at least one analyzed item has review evidence, else `None`.
       - `total_extra_rounds`: sum of `max(0, len(reviewed_rounds) - 1)` across analyzed items (never double-counting repeat reviews already inside `reviewed_rounds`).
       - `total_ci_failures`: count of failed CI runs (`outcome == "failed"` on `step == "CI wait"` or `kind == "ci"` run-end events) for analyzed items.
       - `categories`: counts for all 6 plain-English buckets (`Test / proof`, `Not done / scope`, `Simpler / over-engineering`, `Correctness / bug`, `Docs / sync`, `Other`) via deterministic keyword classification of finding titles in analyzed items' `rounds`.
       - `rework_items`: up to 5 items with `extra_rounds > 0` or `ci_failures > 0`, sorted descending by `(extra_rounds, ci_failures, title)`, with plain-English titles stripped of commit hashes and CLI command text (`COMMANDS`-safe).
   - Wire `/board.json?page=cto` in `src/forge/workflows/board_server.py` (parsing optional `last` query parameter, defaulting to `30`, returning HTTP 400 JSON error for non-integer values or values outside `1..200`, then running `snapshots.untrimmed(summary=True)` and `board_cto.summary(snapshots.top, view, last=last)` under `snapshots.lock` and `repo.command_cache()`). Keep all existing `/board.json` endpoints unchanged.
   - Tests in `tests/test_board_cto_metrics.py` (`STORY = "FORGE-BOARD-CTO-1"`):
     - `test_1_board_serves_symphonyforge_brand_and_cto_metrics_json`: starts the real `forge board` server on (a) a repo with merged Forge commits (one clean first-pass item, one multi-round rework item with CI failure and findings, known `touch_tracking`/`touch_ids`/`touch_merge`, and merged PR bodies carrying time records) and (b) an empty repo with no merged history, plus an invalid `?last=abc` and `?last=0` query. Asserts `/` returns `<title>SymphonyForge board</title>` and the inline Monolith `<svg` mark with strict CSP intact; `/board.json?page=cto` returns accurate `first_pass_clean`, `first_pass_clean_rate`, `total_extra_rounds`, `total_ci_failures`, `median_human_touches`, `median_cycle_seconds`, `categories`, `rework_items`, and `cost_per_merge_usd: null`; empty history returns `null` rates/medians/cost with zero counts and no division error; invalid `last` returns HTTP 400 JSON error.
2. Insights executive strip and quality panel (part `INSIGHTS-UI`, after `BRAND-METRICS`):
   - Update `src/forge/board_app/insights.js` and `src/forge/board_app/pages.css` to fetch `board.json?token=...&page=cto` alongside `item-time` (using the same `Board.read` + `Board.patch` pattern, snapshot-version background refresh coalescing, and graceful loading/error/empty states) and render two regions above **Where time went** (keeping `Where time went` above `Merged per week` above `People`):
     - **Executive summary** (`aria-labelledby="executive-summary"`): 5 responsive KPI cards in a clean grid using existing `--surface`, `--line`, `--ink`, `--ink-2`, `--ready`, `--moving`, `--needs-you` tokens and `tabular-nums`:
       1. Shipped (count + `% through Forge` or `unknown`)
       2. Median cycle time (formatted `Xh Ym` or `unknown`)
       3. Human touches / merge (e.g. `1.4` with `target ≤ 3` subtitle, or `unknown`)
       4. First-pass clean rate (`XX%` with clean/reviewed subtitle, or `unknown`)
       5. AI spend / merge (`$X.XX` when reported, else `unavailable`)
     - **Quality and rework** (`aria-labelledby="quality-and-rework"`): categorized finding counts bar/list (`Test / proof`, `Not done / scope`, `Simpler / over-engineering`, `Correctness / bug`, `Docs / sync`, `Other`), extra rounds and CI failures summary, and items with the most rework (heading `Most rework`, plain-English titles only — zero commit hashes, zero `forge` CLI command text, and zero forbidden ranking words `rank`, `ranked`, `top`, `best`, `worst` so existing guards in `tests/test_board_releases_insights.py` remain green).
   - Keep `tests/test_board_releases_insights.py` green (update only if an existing assertion conflicts with the new regions, preserving all existing assertions, keyboard checks, phone overflow checks, and axe checks).
   - Tests in `tests/test_board_cto_ui.py` (`STORY = "FORGE-BOARD-CTO-1"`):
     - `test_2_insights_renders_cto_kpis_and_quality_panel_accessible_in_light_and_dark`: opens the real `forge board` `#insights` page in headless Chromium via Playwright (same `uv run --no-project --python 3.11 --with playwright==1.55.0 --with axe-playwright-python==0.1.8` launcher as `tests/test_board_releases_insights.py`) in both `light` and `dark` color schemes at `1440×900` and phone width `375×812`. Verifies the SymphonyForge header mark, Executive summary KPI values (including `unavailable` for AI spend), Quality and rework categories and `Most rework` list, zero command text or commit hashes, zero `rank`/`ranked`/`top`/`best`/`worst` words, empty-history graceful fallback, simulated `/board.json?page=cto` HTTP 500 plain-English error state keeping other Insights panels intact, no horizontal overflow on phone, and zero axe violations.
### New and existing repos

- **New client repos** (`forge init`): receive the rebranded SymphonyForge board header, executive summary strip, and quality panel when running `forge board`.
- **Existing client repos** (`forge upgrade`): receive the same updated board UI and `/board.json?page=cto` endpoint with no changes to `forge.toml` or `.factory/` records.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| BRAND-METRICS | Rebrand board header and add CTO metrics endpoint | SymphonyForge header + Monolith SVG in `shell.html`/`tokens.css`, plus `board_cto.py` and `/board.json?page=cto` reading Forge's existing records. | 1 | `src/forge/board_app/shell.html`, `src/forge/board_app/tokens.css`, `src/forge/workflows/board_cto.py`, `src/forge/workflows/board_server.py`, `tests/test_board_cto_metrics.py` | `tests/test_board_cto_metrics.py`, `tests/test_board_server.py` | | yes | |
| INSIGHTS-UI | Render CTO KPI strip and quality panel on Insights | Executive summary KPI cards and Quality & rework panel at the top of `insights.js`/`pages.css` in light and dark themes, accessible and jargon-free. | 2 | `src/forge/board_app/insights.js`, `src/forge/board_app/pages.css`, `tests/test_board_cto_ui.py`, `tests/test_board_releases_insights.py` | `tests/test_board_cto_ui.py`, `tests/test_board_releases_insights.py` | BRAND-METRICS | yes | |

New moving parts: none

## Notes

- Ruling: Removed the `FORGE-EVAL-1/RETRO` dependency and `retro.analyze()` reference from the previous stopped draft - neither `plans/FORGE-EVAL-1.md`, a roadmap entry, nor any `retro.py` module exists in this repo, and `plan_records.parse()` hard-fails on unknown `After` targets. `src/forge/workflows/board_cto.py` instead computes the retrospective quality summary directly from Forge's existing local and published records (`rounds`, `event_log`/`timings`, `owner_touches`, `time_records`, `board_reads`, and cached PR bodies).
- Keep `board_facts.py` untouched (currently 1,118 lines, close to the 1,200-line module limit) by placing CTO metric aggregation in `src/forge/workflows/board_cto.py`.
- Keep CSP strict in `board_server.py` (`default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:`) by embedding the Monolith emblem (`docs/assets/logo/mark-dark.svg`) as inline `<svg>` in `shell.html` with no inline scripts, no `style` attributes, and no external fonts.
- Scope check against unmerged parts: zero overlap with `FORGE-COST-1/PUBLISH` (`src/forge/time_records.py`, `src/forge/item_usage.py`, `src/forge/usage_rates.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`) or `FORGE-LEANINSTR-1/COMPARE` (`plans/FORGE-LEANINSTR-1-comparison.md`). No coordinator skill update is needed because no CLI command, option, setting, or workflow step changes.
- Insights copy avoids both the `COMMANDS` regex (`\bforge[ \t]+(?!was\b)[a-z]|`|(^|\s)--[a-z]`) and the unranked-words guard (`\b(rank|ranked|top|best|worst)\b`) in `tests/test_board_releases_insights.py`.
