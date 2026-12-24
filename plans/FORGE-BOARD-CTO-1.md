# Add CTO executive metrics and retro quality card to SymphonyForge board

2 parts · Risks: none one-way · New moving parts: none

## What changes for you

- The live board header shows the **SymphonyForge** wordmark and official Monolith emblem (in light and dark mode) instead of the old "Forge" text. (Source: the owner's request, 24 Dec 2026)
- The **Insights** page opens with an **Executive summary** strip designed for engineering leaders and CTOs: shipped items and share gated through SymphonyForge, median start-to-merge cycle time, median human touches per merged item, and first-pass clean review rate. (AI spend per merge is left to `FORGE-COST-1` once usage pricing lands, so every card shows measured repository data rather than a placeholder.) (Source: the owner's request, 24 Dec 2026)
- Directly below the executive strip, **Insights** adds a **Quality and rework** panel backed by a deterministic retrospective summary of merged work from Forge's existing records: first-pass clean count, total extra rework rounds, CI failures, categorized finding counts, and the items with the most rework in plain English without command text, commit hashes, or ranking words. (Source: the owner's request, 24 Dec 2026)
- New client repos get the updated SymphonyForge board branding, executive summary strip, and quality panel at setup; existing client repos get them on upgrade. (Source: the owner's request, 24 Dec 2026)

Design: none (updates the existing board header mark and adds an executive KPI strip and quality panel to the existing Insights screen using the approved design tokens in `src/forge/board_app/tokens.css`; adds no new screen and changes no navigation flow)

## Why

Engineering leaders, CTOs, and website/demo recordings of a real SymphonyForge board need the board to answer the metrics a CTO evaluates first: throughput through a gated pipeline, cycle time, human touches per merge, and review quality and rework. Today the board header still says "Forge" without the Monolith emblem, and human touches and review quality live only inside individual item records and event logs rather than at the top of Insights.

## Done when

1. **The live board header renders the SymphonyForge wordmark and official Monolith emblem in both light and dark themes, and the board backend exposes an executive summary and retrospective quality payload from Forge's existing records without exceeding module limits or adding a new root command.**
2. **The Insights page displays the executive summary strip (throughput and gated share, median cycle time, median human touches per merge, and first-pass clean rate) and the quality and rework breakdown in plain English, updating on live snapshot refreshes and passing keyboard and accessibility checks in light and dark mode.**

## Risks

Risks: none one-way. Each part reverts with its pull request.

## For the builders

Each new test file starts with `STORY = "FORGE-BOARD-CTO-1"`. Tests invoke real commands (`repo.forge("board", ...)`), never import `forge` (except `from forge.score import ...` if needed), and use unique `test_<n>_...` numbers across all `FORGE-BOARD-CTO-1` test files. Every round runs `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.

### Done-when details

1. Branding and CTO metrics payload (part `BRAND-METRICS`):
   - Update `src/forge/board_app/shell.html` (`<title>SymphonyForge board</title>` and `.brand` containing the official inline Monolith SVG from `docs/assets/logo/mark-dark.svg` scaled to `width="20" height="20"` with `aria-hidden="true"` beside `SymphonyForge <span class="repo" data-repo></span>`) and `src/forge/board_app/tokens.css` (inline flex alignment for `.brand` and its SVG mark, honoring strict CSP with zero external requests and zero `style` attributes). Use `mark-dark.svg` in both light and dark themes because `.bar` stays dark (`--bar: #15171A` light, `#0C0D0E` dark).
   - Add `src/forge/workflows/board_cto.py` (new read-only module, well under 1,200 lines; keep `board_facts.py` untouched at 1,118 lines) with `summary(top: Path, view: dict[str, Any], *, last: int = 30) -> dict[str, Any]` built strictly from existing repo modules and records:
     - **Throughput and gated share**: inspects complete weeks in `view["team"]["trends"]["team"]` (using the separate `through` and `around` counts from `board_trends.py`). When `trends` or `team` is missing/empty (no complete-week trend data available), returns `shipped_total: None` and `gated_pct: None`. When complete weeks exist with `through + around == 0`, returns `shipped_total: 0` and `gated_pct: None`. When `through + around > 0`, returns `shipped_total = through + around` and `gated_pct = round(100 * through / shipped_total, 1)`.
     - **Selected merged items and combined records**: selects the newest `last` merged `task` and `fix` rows from the full `view["items"]` (flattened parent + children, ordered newest first by `merged_at`). For each selected item, combines its saved state (`board_reads._machine_history(top)["states"]`), local events (`board_reads._event_history(top)`), local timings (`time_records.read(top, "timings")`), and cached PR body (`board_facts.cached_prs(top)` without issuing extra per-item `gh` calls) via `time_records.combined(top, key, state, body, events=..., timings=..., ended_at=...)` (matching `board_item_time.report()`).
     - **Median cycle time**: computes `median_cycle_seconds` across merged `task` and `fix` rows in the full `view["items"]` carrying numeric `total_seconds` (falling back to the item's `combined()["total_seconds"]` if needed; `None` when none exist).
     - **Median human touches per merge**: reuses `owner_touches.evidence()` and `time_records.view_body()` (matching `time_records.how_it_went()`) across the combined records to count touches only for merged items where `touch_tracking is True` and `touch_merge` is resolved; returns `median_human_touches` (or `None` when none are tracked), `total_human_touches`, and `unknown_human_touches`.
     - **Quality and rework (across the selected `last` merged `task`/`fix` items)**: derives deterministically from each selected item's `time_records.combined(...)` payload (`rounds`, `events`, `timings`):
       - `items_analyzed`: count of analyzed merged items.
       - **Represented reviews per item**: sums `time_records._reviews(entry)` across `data["rounds"]` (honoring folded summary entries with `reviews` or `first`/`last`, matching `src/forge/board_app/item.js:147–164`).
       - **Reviewed denominator and first-pass clean (`reviewed_items`, `first_pass_clean`, `first_pass_clean_rate`, `unknown_review_outcome`)**:
         - Items with `represented_reviews == 0` have no review evidence and are excluded from `reviewed_items`.
         - Items with `represented_reviews > 1` are included in `reviewed_items` and are not first-pass clean (regardless of whether an older round's outcome was folded).
         - Items with `represented_reviews == 1` resolve their review outcome from the item's combined `events` (`review disposition` superseding `review result` for the same review when `outcome in ("clean", "blocked")`) and fallback `timings` (`step == "review"` with `outcome in ("clean", "blocked")`). Note `score.review_event()` sets `outcome == "clean"` even when nonblocking findings exist. If `"clean"`, increment both `reviewed_items` and `first_pass_clean`; if `"blocked"`, increment `reviewed_items` only; if outcome is missing/unknown, exclude from `reviewed_items` and increment `unknown_review_outcome`.
         - `first_pass_clean_rate`: `round(100 * first_pass_clean / reviewed_items, 1)` when `reviewed_items > 0`, else `None`.
       - `total_extra_rounds`: sum of `max(0, represented_reviews - 1)` across analyzed items.
       - `total_ci_failures`: counts each failed CI wait once per item by deduplicating failed `CI result` events (`event == "CI result" and outcome == "failed"`) and failed `CI wait` timing rows (`step == "CI wait" and outcome == "failed"`) on `(round, start)` (preferring `CI result` when `start` is absent, and never counting `run end` with `kind == "ci"` separately so one failed check wait that records all three counts once).
       - `categories`: counts for all 6 plain-English buckets (`Test / proof`, `Not done / scope`, `Simpler / over-engineering`, `Correctness / bug`, `Docs / sync`, `Other`) via deterministic keyword classification of finding titles in analyzed items' `rounds`.
       - `rework_items`: up to 5 items with `extra_rounds > 0` or `ci_failures > 0`, sorted descending by `(extra_rounds, ci_failures, title)`, with plain-English titles stripped of commit hashes and CLI command text (`COMMANDS`-safe).
   - Wire `/board.json?page=cto` in `src/forge/workflows/board_server.py`:
     - Parse optional `last` query parameter (defaulting to `30`, returning HTTP 400 JSON error for non-integer values or values outside `1..200`).
     - Call `view = snapshots.untrimmed()` (full view with `summary=False`, outside `snapshots.lock` because `untrimmed()` acquires the non-reentrant `snapshots.lock` internally — never double-lock).
     - Then run `board_cto.summary(snapshots.top, view, last=last)` under `with snapshots.lock, repo.command_cache():` and return HTTP 200 JSON. Keep all existing `/board.json` endpoints unchanged.
   - Tests in `tests/test_board_cto_metrics.py` (`STORY = "FORGE-BOARD-CTO-1"`):
     - `test_1_board_serves_symphonyforge_brand_and_cto_metrics_json`: starts the real `forge board` server on (a) a repo with a complete week containing both Forge merges and an ordinary non-Forge merge (reusing the mixed-history pattern from `tests/test_board_releases_insights.py`), including: a first-pass clean item with a nonblocking finding (`outcome: "clean"`), a multi-round rework item with a folded summary representing 2 earlier reviews plus a 3rd review (`extra_rounds == 2`), one failed CI wait recorded as both a failed `CI result` event, a matching failed `CI wait` timing, and a failed `ci` `run end` event (asserting `total_ci_failures == 1`), an unreviewed merged item (so `reviewed_items < items_analyzed`), known `touch_tracking`/`touch_ids`/`touch_merge`, and merged PR bodies carrying time records; (b) an empty repo with no merged history; and (c) invalid `?last=abc` and `?last=0` queries. Asserts `/` returns `<title>SymphonyForge board</title>` and the inline Monolith `<svg` mark with strict CSP intact; `/board.json?page=cto` returns without deadlock and reports exact `shipped_total`, `gated_pct` (proving non-Forge merges lower gated share below 100%), `reviewed_items`, `first_pass_clean`, `first_pass_clean_rate`, `total_extra_rounds`, `total_ci_failures == 1`, `median_human_touches`, `median_cycle_seconds`, `categories`, and `rework_items`; empty history distinguishes missing vs zero trends cleanly and returns `null` rates/medians with zero counts and no division error; invalid `last` returns HTTP 400 JSON error.
2. Insights executive strip and quality panel (part `INSIGHTS-UI`, after `BRAND-METRICS`):
   - Update `src/forge/board_app/insights.js` and `src/forge/board_app/pages.css` to fetch `board.json?token=...&page=cto` alongside `item-time` (using the same `Board.read` + `Board.patch` pattern, snapshot-version background refresh coalescing, and graceful loading/error/empty states) and render two regions above **Where time went** (keeping `Where time went` above `Merged per week` above `People`):
     - **Executive summary** (`aria-labelledby="executive-summary"`): 4 responsive KPI cards in a clean grid using existing `--surface`, `--line`, `--ink`, `--ink-2`, `--ready`, `--moving`, `--needs-you` tokens and `tabular-nums`:
       1. Shipped (count + `% through Forge` or `unknown`)
       2. Median cycle time (formatted `Xh Ym` or `unknown`)
       3. Human touches / merge (e.g. `1.4` with `target ≤ 3` subtitle, or `unknown`)
       4. First-pass clean rate (`XX%` with `{first_pass_clean} of {reviewed_items} reviewed` subtitle, or `unknown`)
     - **Quality and rework** (`aria-labelledby="quality-and-rework"`): categorized finding counts bar/list (`Test / proof`, `Not done / scope`, `Simpler / over-engineering`, `Correctness / bug`, `Docs / sync`, `Other`), extra rounds and CI failures summary, and items with the most rework (heading `Most rework`, plain-English titles only — zero commit hashes, zero `forge` CLI command text, and zero forbidden ranking words `rank`, `ranked`, `top`, `best`, `worst` so existing guards in `tests/test_board_releases_insights.py` remain green).
   - Keep `tests/test_board_releases_insights.py` green (update only if an existing assertion conflicts with the new regions, preserving all existing assertions, keyboard checks, phone overflow checks, and axe checks).
   - Tests in `tests/test_board_cto_ui.py` (`STORY = "FORGE-BOARD-CTO-1"`):
     - `test_2_insights_renders_cto_kpis_and_quality_panel_accessible_in_light_and_dark`: opens the real `forge board` `#insights` page in headless Chromium via Playwright (same `uv run --no-project --python 3.11 --with playwright==1.55.0 --with axe-playwright-python==0.1.8` launcher as `tests/test_board_releases_insights.py`) in both `light` and `dark` color schemes at `1440×900` and phone width `375×812`. Verifies the SymphonyForge header mark, all 4 Executive summary KPI cards (including the `{first_pass_clean} of {reviewed_items} reviewed` subtitle with an unreviewed item excluded from the denominator), Quality and rework categories and `Most rework` list, zero command text or commit hashes, zero `rank`/`ranked`/`top`/`best`/`worst` words, coalesced live refresh when a new snapshot arrives while an earlier `page=cto` request is in flight (verifying updated figures render), empty-history graceful fallback, simulated `/board.json?page=cto` HTTP 500 plain-English error state keeping other Insights panels intact, no horizontal overflow on phone, and zero axe violations.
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
