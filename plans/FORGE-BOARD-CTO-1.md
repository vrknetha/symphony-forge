# Add CTO executive metrics and retro quality card to SymphonyForge board with website demo capture

3 parts · Risks: none one-way · New moving parts: none

## What changes for you

- The live board header shows the **SymphonyForge** wordmark and official Monolith emblem (in light and dark mode) instead of the old "Forge" text. (Source: the owner's request, 24 Dec 2026)
- The **Insights** page opens with an **Executive summary** strip designed for engineering leaders and CTOs: shipped items and share gated through SymphonyForge, median start-to-merge cycle time, median human touches per merged item, first-pass clean review rate, and reported AI spend per merged item (showing "unavailable" when pricing data is absent rather than guessing). (Source: the owner's request, 24 Dec 2026)
- Directly below the executive strip, **Insights** adds a **Quality and rework** panel backed by `FORGE-EVAL-1`'s deterministic retrospective data: first-pass clean count, total extra rework rounds, CI failures, categorized finding counts, and the highest-rework items in plain English without command text or commit hashes. (Source: the owner's request, 24 Dec 2026)
- Inside Forge's own repository only, `tools/board_demo.py` serves the real board web app on localhost against a curated, realistic SaaS engineering demo dataset for clean website video recording (`serve`) and captures 2× retina (1440×900) PNG screenshots of Now, Insights, and an open item drawer in light and dark themes (`capture`). (Source: the owner's request, 24 Dec 2026)
- New client repos get the updated SymphonyForge board branding, executive summary strip, and quality panel at setup; existing client repos get them on upgrade. The demo runner and screenshot capture tool stay internal to Forge's own repository. (Source: the owner's request, 24 Dec 2026)

Design: none (updates the existing board header mark and adds an executive KPI strip and quality panel to the existing Insights screen using the approved design tokens in `src/forge/board_app/tokens.css`; adds no new screen and changes no navigation flow)

## Why

The SymphonyForge website and product demo videos need high-resolution screenshots and live footage of the real board answering the five metrics a CTO evaluates first: throughput through a gated pipeline, cycle time, human touches per merge, review quality / rework, and AI spend. Today the board header still says "Forge" without the Monolith emblem, human touches and review quality live only inside individual item records or the CLI retrospective, and capturing clean public website visuals without exposing internal repository names or noisy dev state requires a repeatable demo harness against the real board frontend.

## Done when

1. **The live board header renders the SymphonyForge wordmark and official Monolith emblem in both light and dark themes, and the board backend exposes an executive summary and retrospective quality payload reusing `retro.analyze()` without exceeding module limits or adding a new root command.**
2. **The Insights page displays the executive summary strip (throughput and gated share, median cycle time, median human touches per merge, first-pass clean rate, and AI spend per merge or "unavailable") and the quality and rework breakdown in plain English, passing keyboard and axe accessibility checks in light and dark mode.**
3. **In Forge's own repository, `tools/board_demo.py` serves the real `src/forge/board_app/` assets against realistic demo data with live status and interactive Now, Insights, and item-drawer views, and captures crisp 2× retina PNG screenshots for light and dark themes.**

## Risks

Risks: none one-way. Each part reverts with its pull request. Demo data lives strictly inside `tools/board_demo.py` in Forge's own repo and is never shipped to client repos or mixed with real repo data.

## For the builders

Each new test file starts with `STORY = "FORGE-BOARD-CTO-1"`. Tests invoke real commands (`repo.forge("board", ...)` or subprocess Python for `tools/board_demo.py`), never import `forge` (except `from forge.score import ...` if needed), and use unique `test_<n>_...` numbers across all `FORGE-BOARD-CTO-1` test files. Every round runs `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.

### Done-when details

1. Branding and CTO metrics payload (part `BRAND-METRICS`, after `FORGE-EVAL-1/RETRO`):
   - Update `src/forge/board_app/shell.html` (`<title>SymphonyForge board</title>` and `.brand` containing the official inline Monolith SVG from `docs/assets/logo/mark-dark.svg` scaled cleanly to 20×20 beside `SymphonyForge <span class="repo" data-repo></span>`) and `src/forge/board_app/tokens.css` (inline flex alignment for `.brand` and its SVG mark, honoring strict CSP with zero external requests).
   - Add `src/forge/workflows/board_cto.py` (new module, well under 1,200 lines; do not bloat `board_facts.py` which is near 1,200 lines) with `summary(top: Path, view: dict[str, Any], *, last: int = 30) -> dict[str, Any]`:
     - Calls `retro.analyze(top, last=last)` (from `FORGE-EVAL-1/RETRO`) for `first_pass_clean`, `first_pass_clean_rate`, `total_extra_rounds`, `total_ci_failures`, `total_human_touches`, `unknown_human_touches`, `categories`, `top_rework_items`, and `items_analyzed`.
     - Computes `shipped_total` and `gated_pct` from `view["team"]["trends"]["team"]` (merged through Forge vs. around Forge across the visible weeks, or `None` when trends are unavailable).
     - Computes `median_cycle_seconds` from merged items in `view["items"]` that carry `total_seconds` (or `None` when none exist) and `median_human_touches` from merged items with known integer touches (or `None` when none exist).
     - Computes `cost_per_merge_usd` from merged items that report numeric cost (compatible with `FORGE-COST-1` when present, else `None` so UI honestly displays `unavailable`).
   - Wire `/board.json?page=cto` in `src/forge/workflows/board_server.py` (using `snapshots.untrimmed(summary=True)` + `board_cto.summary(snapshots.top, ...)` under `snapshots.lock` and `repo.command_cache()`). Keep all existing `/board.json` endpoints unchanged.
   - Tests in `tests/test_board_cto_metrics.py` (`STORY = "FORGE-BOARD-CTO-1"`):
     - `test_1_board_serves_symphonyforge_brand_and_cto_metrics_json`: starts the real `forge board` server on a repo with merged Forge commits (clean + multi-round rework + known touches) and asserts `/` returns `<title>SymphonyForge board</title>` and the inline Monolith `<svg` mark with CSP intact, and `/board.json?page=cto` returns accurate `first_pass_clean_rate`, `median_human_touches`, `median_cycle_seconds`, `categories`, `top_rework_items`, and `cost_per_merge_usd: null` when no pricing exists.
2. Insights executive strip and quality panel (part `INSIGHTS-UI`, after `BRAND-METRICS`):
   - Update `src/forge/board_app/insights.js` and `src/forge/board_app/pages.css` to fetch `board.json?token=...&page=cto` alongside `item-time` (using the same `Board.read` + `Board.patch` pattern and graceful loading/error/empty states) and render two regions at the top of Insights:
     - **Executive summary** (`aria-labelledby="executive-summary"`): 5 responsive KPI cards in a clean grid using existing `--surface`, `--line`, `--ink`, `--ink-2`, `--ready`, `--moving`, `--needs-you` tokens and `tabular-nums`:
       1. Shipped (count + `% through Forge` or `unknown`)
       2. Median cycle time (formatted `Xh Ym` or `unknown`)
       3. Human touches / merge (e.g. `1.4` with `target ≤ 3` subtitle, or `unknown`)
       4. First-pass clean rate (`XX%` with clean/total subtitle, or `unknown`)
       5. AI spend / merge (`$X.XX` when reported, else `unavailable`)
     - **Quality and rework** (`aria-labelledby="quality-and-rework"`): categorized finding counts bar/list (`Test / proof`, `Not done / scope`, `Simpler / over-engineering`, `Correctness / bug`, `Docs / sync`, `Other`), extra rounds and CI failures summary, and top rework items (plain-English titles only — zero commit hashes, zero `forge` CLI command text, matching existing `COMMANDS` guard in `tests/test_board_releases_insights.py`).
   - Update `tests/test_board_releases_insights.py` if any existing assertion assumes the exact heading/region order on Insights, while keeping all existing Insights assertions, keyboard checks, and axe checks green.
   - Tests in `tests/test_board_cto_ui.py` (`STORY = "FORGE-BOARD-CTO-1"`):
     - `test_2_insights_renders_cto_kpis_and_quality_panel_accessible_in_light_and_dark`: opens the real `forge board` `#insights` page in headless Chromium via Playwright in both `light` and `dark` color schemes (1440×900), verifies the SymphonyForge header mark, Executive summary KPI values, Quality and rework categories, zero command text or commit hashes, empty-history graceful fallback, and zero axe violations.
3. Website demo server and screenshot capture tool (part `DEMO-CAPTURE`, after `INSIGHTS-UI`):
   - Create `tools/board_demo.py` (Forge-internal only; not packaged into client repos):
     - Holds a curated, realistic SaaS engineering demo dataset (`acme/billing-platform`, stories like "Usage-Based Billing", "SSO & SAML Audit Trail", "Checkout Webhook Reliability", realistic `Now` pipeline cards across Planned/Building/Review/Ready/Merged, `Insights` weekly velocity, `Where time went` breakdown, CTO KPIs including realistic cycle time, `1.3` human touches/merge, `78%` first-pass clean rate, `$2.45` AI spend/merge, `Quality and rework` findings, and rich clickable item drawers).
     - `python tools/board_demo.py serve [--host 127.0.0.1] [--port 0]`: serves the exact live `src/forge/board_app/` files (`shell.html`, `*.js`, `*.css`) with live `/board.json` (handling `now`, `insights`, `releases`, `item-time`, `cto`, `item`, `status`) and `/events` SSE so the status pill stays `Live` and the user can click cleanly through Now → Insights → Item Drawer while recording website videos.
     - `python tools/board_demo.py capture --out <dir> [--views now,insights,drawer] [--themes light,dark]`: spins up the local demo server on an ephemeral port and uses Playwright Chromium at `1440×900` (`device_scale_factor=2` -> `2880×1800` PNGs) after waiting for `Live` status and `aria-busy="false"`, writing crisp PNGs (e.g., `board-insights-light.png`, `board-insights-dark.png`, `board-now-light.png`, `board-now-dark.png`, `board-drawer-dark.png`) and failing loudly with a clear message if Playwright/Chromium is missing or any page shows an error/loading state.
   - Tests in `tests/test_board_demo_capture.py` (`STORY = "FORGE-BOARD-CTO-1"`):
     - `test_3_board_demo_serves_real_app_and_captures_retina_pngs`: runs `tools/board_demo.py capture --out <tmp_path> --views now,insights --themes light,dark` as a subprocess, verifies all 4 PNG files exist, are valid PNGs with `2880×1800` dimensions (2× retina at 1440×900), and verifies `serve` responds 200 with valid JSON on `/board.json?page=cto` and `/board.json?page=now` without mutating the repo.

### New and existing repos

- **New client repos** (`forge init`): receive the rebranded SymphonyForge board header, executive summary strip, and quality panel when running `forge board`.
- **Existing client repos** (`forge upgrade`): receive the same updated board UI and `/board.json?page=cto` endpoint with no changes to `forge.toml` or `.factory/` records.
- **Forge-internal only**: `tools/board_demo.py` lives only in Forge's own repository for website screenshots and demo video recording.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| BRAND-METRICS | Rebrand board header and add CTO metrics endpoint | SymphonyForge header + Monolith SVG in `shell.html`/`tokens.css`, plus `board_cto.py` and `/board.json?page=cto` reusing `retro.analyze()`. | 1 | `src/forge/board_app/shell.html`, `src/forge/board_app/tokens.css`, `src/forge/workflows/board_cto.py`, `src/forge/workflows/board_server.py`, `tests/test_board_cto_metrics.py` | `tests/test_board_cto_metrics.py`, `tests/test_board_server.py` | FORGE-EVAL-1/RETRO | yes | |
| INSIGHTS-UI | Render CTO KPI strip and quality panel on Insights | Executive summary KPI cards and Quality & rework panel at the top of `insights.js`/`pages.css` in light and dark themes, accessible and jargon-free. | 2 | `src/forge/board_app/insights.js`, `src/forge/board_app/pages.css`, `tests/test_board_cto_ui.py`, `tests/test_board_releases_insights.py` | `tests/test_board_cto_ui.py`, `tests/test_board_releases_insights.py` | BRAND-METRICS | yes | |
| DEMO-CAPTURE | Add website demo server and 2x retina PNG capture tool | Forge-internal `tools/board_demo.py` serving the real `board_app/` with curated SaaS demo data for video recording and capturing 2880×1800 Light/Dark PNGs. | 3 | `tools/board_demo.py`, `tests/test_board_demo_capture.py` | `tests/test_board_demo_capture.py` | INSIGHTS-UI | no | |

New moving parts: none

## Notes

- Keep `board_facts.py` untouched (currently 1,118 lines, close to the 1,200-line module limit) by placing CTO metric aggregation in `src/forge/workflows/board_cto.py`.
- Keep CSP strict in `board_server.py` (`default-src 'none'; img-src 'self' data:`) by embedding the Monolith emblem as inline `<svg>` in `shell.html` and using no inline scripts or external fonts.
- `BRAND-METRICS` waits on `FORGE-EVAL-1/RETRO` so `board_cto.py` reuses `retro.analyze()` directly without duplicating Git merge-record parsing.
