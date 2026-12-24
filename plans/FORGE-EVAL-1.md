# Add merged-PR failure-mode retrospective and Forge-internal eval rubrics

3 parts · Risks: none one-way · New moving parts: none

## What changes for you

- `forge board --retro` (with optional `--last <n>`, default 30, and `--json`) reads recent merged Forge pull requests from Git history on the default branch with zero model calls and prints a plain-English failure-mode retrospective: first-pass clean rate, total extra rework rounds, human touches, CI failures, top finding categories (such as missing tests or proofs, not-done or scope misses, simplification findings, and repeated findings), and the heaviest rework items. (Source: the owner's request, 24 Dec 2026)
- `forge board --retro --judge` (with optional `--model <model>` and `--effort <level>`) runs an on-demand read-only model pass over that retrospective summary and its deduplicated finding lines to group recurring root causes and propose concrete, reviewable improvements as `forge start "..."` commands or specific guide/config targets. It never edits repository files. (Source: the owner's request, 24 Dec 2026)
- Inside Forge's own repository only, a behavioral rubric sheet (`docs/evals/rubrics.md`) and comparison helper (`tools/eval_rubrics.py`) grade baseline vs. candidate model or prompt runs on crisp pass/fail checks (met Done-when, pre-fix failing proof, no scope creep, no wasted retry loops, cause-first fix, no rule regressions), flag any regression with a non-zero exit code, and print a side-by-side Markdown report. (Source: the owner's request, 24 Dec 2026)
- New client repos get `forge board --retro` (including `--json` and `--judge`) and updated command guidance at setup; existing client repos get them when they upgrade and run `forge sync`, with no changes to `forge.toml` or existing records. The comparison rubrics stay internal to Forge's own repo. (Source: the owner's request, 24 Dec 2026)

Design: none (adds CLI retrospective flags on `forge board` and Forge-internal eval scripts; no web UI screens or visual flows change)

## Why

Forge already stores detailed run history on every merged pull request (rounds, blocking findings, repeated findings, CI failures, human touches, models, and change sizes), and `forge board` already shows speed and heaviest merges. What is missing is a way to see *why* work took extra rounds across recent merges—and a repeatable pass/fail behavioral rubric for comparing Forge's own model and instruction changes before changing defaults. Adding deterministic retrospective reporting under `forge board --retro`, an opt-in read-only `--judge` pass, and an internal rubric script delivers both without adding a new root command (keeping Forge at its 27-command limit), without adding any new client config file, and without putting an LLM judge in the merge gate.

## Done when

1. **Running `forge board --retro` summarizes recent merged Forge items from Git history with zero model calls, reporting first-pass clean rate, extra rework rounds, human touches, CI failures, categorized finding counts, and the highest-rework items in plain English or JSON.**
2. **Running `forge board --retro --judge` passes the retrospective summary and deduplicated findings through Forge's existing read-only agent path to cluster recurring root causes and propose reviewable `forge start` or guide improvements without modifying any files, and updates the shipped Forge guides for new and existing client repos.**
3. **In Forge's own repository, a behavioral rubric definition and command-line scorecard comparator validate baseline vs. candidate pass/fail runs, fail loudly on any rubric regression or malformed scorecard, and render a side-by-side Markdown comparison.**

## Risks

Risks: none one-way. Each part reverts with its pull request. No LLM judge is placed on the merge gate, and `--judge` runs strictly read-only.

## For the builders

Each new test file starts with `STORY = "FORGE-EVAL-1"`. Tests invoke real commands (`repo.forge("board", ...)` or subprocess Python for `tools/eval_rubrics.py`), never import `forge` (except `from forge.score import ...` if needed), and use unique `test_<n>_...` numbers across all `FORGE-EVAL-1` test files. Every round runs `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small` to verify rule numbering, the 1,200-line module ceiling, and the 27-command ceiling (`forge board --retro` adds flags to `board`, never a new root command).

### Done-when details

1. Deterministic retrospective (part `RETRO`):
   - Add `src/forge/workflows/retro.py` (new module, well under 1,200 lines) and wire `--retro`, `--last` (int, default 30), and `--json` (already on `board`) in `src/forge/workflows/board.py` (`COMMANDS`) and `src/forge/workflows/board_server.py` (`board()`). When `--retro` is passed, `board()` runs offline against local Git history (`git log -n <window>` on `origin/<default>` if present, falling back to `HEAD`) without starting the HTTP server, without fetching tags or calling GitHub, and without calling any model.
   - Parse merged Forge commits whose commit message contains `<!-- forge:begin -->` (and `## How it went` and/or `<!-- forge:time-record ... -->`), up to `--last N` merged Forge items (scanning enough commits on the default branch to find `N` Forge items, bounded safely e.g. `max(N * 5, 200)` commits).
   - Extract per-item facts from the commit's `<!-- forge:time-record ... -->` JSON when present and fall back cleanly to the `## How it went` text lines (`Human touches:`, `Round <n>:`, `Build:`, `Size:`) so older and newer merge records both parse accurately.
   - Compute deterministic metrics:
     - `items_analyzed`, `first_pass_clean` (items that merged in 1 review round with 0 blocking findings and 0 CI failures), `first_pass_clean_rate` (percentage), `total_extra_rounds`, `total_human_touches` (counting known integer touches separately from `unknown`), `total_ci_failures`, `total_findings`, `repeated_findings`.
     - Categorize each recorded finding (from `review result` events or `Round N:` `— P...` lines) into stable buckets: `Test / proof` (matches test, proof, assertion, coverage), `Not done / scope` (matches not done, missing, done-when, scope, requirement), `Simpler / over-engineering` (matches simpler, cut, unused, dead, over-engineered, approach-before-code), `Docs / sync` (matches doc, guide, skill, sync, readme, release note), `Correctness / bug` (other P0/P1 findings), and `Other` (remaining P2/P3/advisory findings).
     - `top_rework_items`: up to 5 items ranked by `(extra_rounds, ci_failures, human_touches)` descending, with title, commit short SHA (in JSON only; keep plain-English text free of hashes/IDs per Principle 11), rounds, CI failures, human touches, and top finding summary.
     - Deduplicated `finding_samples` (bounded list of unique finding texts with counts) for downstream judge consumption.
   - Validation and empty states:
     - Refuse `--last <= 0` with a clear plain-English refusal and exit code 1.
     - Refuse `--last` or `--judge` without `--retro` (or clarify `--last` requires `--retro`) with exit code 1 and a clear next-step line.
     - When no merged Forge commits exist in history, print a clear plain-English message (`No merged Forge items found in recent history.`) and exit 0 (and valid JSON with `items_analyzed: 0` for `--retro --json`).
   - Tests in `tests/test_eval_retro.py` (`STORY = "FORGE-EVAL-1"`):
     - `test_1_board_retro_summarizes_merged_items_offline_in_text_and_json`: creates a real repo with squashed Forge commits covering (a) a clean round-1 merge, (b) a multi-round merge with P1 Test, P1 Not done, repeated findings, CI failure, and human touches, and (c) a non-Forge commit (skipped). Runs `forge board --retro` and `forge board --retro --json` and verifies zero model/network calls, accurate counts, category totals, first-pass rate, top rework ranking, and plain-English text without commit hashes.
     - `test_2_board_retro_handles_empty_history_and_invalid_options`: verifies empty history exits 0 in both text and JSON modes, and `--last 0` or `--last 5` without `--retro` exits 1 with a clear refusal and no repo mutation.
2. Optional on-demand judge pass and guides (part `JUDGE`, after `RETRO`):
   - Add `src/forge/workflows/retro_judge.py` and wire `--judge`, `--model`, and `--effort` flags on `forge board` (valid only with `--retro`; `--model`/`--effort` require `--judge`, refusing clearly otherwise).
   - Build a bounded, plain-text prompt from `retro.analyze()` (totals, category table, top rework items, model/effort mix, and up to 40 deduplicated finding lines, capped to <= 24 KB) asking the judge to:
     1. Cluster the top 3–5 recurring root causes across the window with exact counts from the supplied summary (never inventing numbers).
     2. Propose concrete, reviewable improvements as ready-to-run `forge start "<idea>"` lines or specific guide/config targets (`src/forge/templates/brief.md`, `src/forge/templates/skill.md`, `forge.toml`), explicitly noting that nothing is edited automatically.
   - Invoke `ask.read_answer(top, prompt, requested=args.model, effort=args.effort, keep_context=False, new=True)` so it reuses Forge's existing read-only agent path, model selection, and health checks without duplicating driver code and without writing any files.
   - If `items_analyzed == 0`, skip calling the model and print the empty-history message (never waste a model call on empty history).
   - In text mode (`forge board --retro --judge`), print the deterministic retrospective followed by a `## Judge clusters and proposals` section with the model's reply. In JSON mode (`forge board --retro --judge --json`), include `"judge": <reply>` alongside the deterministic payload.
   - Update `src/forge/templates/skill.md` and `src/forge/templates/settings-reference.md` (and regenerate `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/settings-reference.md`, `.codex/skills/forge/settings-reference.md` via `forge sync`, staying well under `tests/test_prompt_template_byte_limits.py`!).
   - Tests in `tests/test_eval_retro_judge.py` (`STORY = "FORGE-EVAL-1"`):
     - `test_3_board_retro_judge_clusters_findings_read_only_and_keeps_repo_clean`: uses Forge's real Claude/Codex read-only stub (same edge stub pattern as `tests/test_ask_command.py`) on a repo with merged Forge commits; runs `forge board --retro --judge` and `forge board --retro --judge --json`, asserts the prompt carries the deterministic counts and deduplicated findings, asserts the judge output appears in both text and JSON, and verifies `git status --porcelain` is unchanged.
     - `test_4_board_retro_judge_skips_model_on_empty_history_and_validates_flags`: verifies `--retro --judge` on empty history invokes zero model calls, `--judge` without `--retro` or `--model` without `--judge` exits 1 with a refusal, and a newly initialized client repo (`forge init`) receives the updated `forge board --retro` guidance in its synced Forge skill files.
3. Forge-internal categorical rubric harness (part `RUBRICS`, independent):
   - Create `docs/evals/rubrics.md` documenting Forge's 6 binary (`pass`/`fail`) behavioral rubrics for evaluating model or prompt changes: `met_done_when`, `pre_fix_failing_proof`, `no_scope_creep`, `no_doom_loop`, `cause_first_fix`, and `no_rule_regression`, each with exact pass/fail criteria and required evidence.
   - Create `tools/eval_rubrics.py` (Python 3.11 standard library only, executable CLI):
     - Reads a baseline JSON/JSONL file and a candidate JSON/JSONL file of case scorecards (`{"case": str, "family": str, "rubrics": {name: "pass"|"fail"}, "notes": str (optional)}`).
     - Validates every entry against the canonical rubric names and allowed values (`"pass"` / `"fail"`), failing with exit code 2 on missing/unknown rubrics, invalid verdicts, or unreadable JSON.
     - Computes per-rubric and per-family pass rates, lists improvements (`fail` -> `pass`) and regressions (`pass` -> `fail`) on matched `(case, family)` pairs, prints a clean side-by-side Markdown report (or writes `--out <path>`), and exits 0 when there are zero regressions or 1 when any regression is detected.
   - Tests in `tests/test_eval_rubrics.py` (`STORY = "FORGE-EVAL-1"`):
     - `test_5_eval_rubrics_compares_scorecards_and_fails_on_regressions`: runs `tools/eval_rubrics.py` as a subprocess across three realistic cases: (a) clean candidate with equal/better pass rates (exit 0, Markdown summary with per-rubric and per-family rows), (b) candidate with a `pass -> fail` regression on `pre_fix_failing_proof` (exit 1, names the exact case, family, and regressed rubric), and (c) malformed scorecard with an unknown rubric name (exit 2, clear error message).

### New and existing repos

- **New client repos** (`forge init`): receive `forge board --retro` (with `--last`, `--json`, `--judge`, `--model`, `--effort`) and the updated guide entries in `.claude/skills/forge/` and `.codex/skills/forge/`.
- **Existing client repos** (`forge upgrade` + `forge sync`): receive the same `forge board --retro` behavior and updated guide entries with no changes to `forge.toml` or existing `.factory/` records. No record migration is needed, so `tests/test_upgrade_to_installed_release.py` needs no new conversion case.
- **Forge-internal only**: `docs/evals/rubrics.md` and `tools/eval_rubrics.py` live only in Forge's own repository and are not copied into client repos.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RETRO | Add deterministic merged-PR retrospective | Offline `forge board --retro [--last N] [--json]` summarizing rework rounds, human touches, CI failures, and categorized findings from Git history. | 1 | `src/forge/workflows/retro.py`, `src/forge/workflows/board.py`, `src/forge/workflows/board_server.py`, `tests/test_eval_retro.py` | `tests/test_eval_retro.py` | | yes | |
| JUDGE | Add on-demand judge pass and client guides | Opt-in read-only `forge board --retro --judge` clustering recurring findings into reviewable proposals, plus synced guide updates. | 2 | `src/forge/workflows/retro_judge.py`, `src/forge/workflows/board.py`, `src/forge/workflows/board_server.py`, `src/forge/templates/skill.md`, `src/forge/templates/settings-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/settings-reference.md`, `.codex/skills/forge/settings-reference.md`, `tests/test_eval_retro_judge.py` | `tests/test_eval_retro_judge.py`, `tests/test_prompt_template_byte_limits.py`, `tests/test_guides_agree.py` | RETRO | yes | |
| RUBRICS | Add Forge-internal categorical rubric harness | Behavioral pass/fail rubrics in `docs/evals/rubrics.md` and standard-library scorecard comparator in `tools/eval_rubrics.py`. | 3 | `docs/evals/rubrics.md`, `tools/eval_rubrics.py`, `tests/test_eval_rubrics.py` | `tests/test_eval_rubrics.py` | | no | |

New moving parts: none

## Notes

- Inspired by Warp's Factories / Scorers pattern (qualitative rubrics + offline scoring + reviewable PR proposals), adapted to Forge's principles: hard outcome gates stay on the merge path, zero new client config files, zero new root commands (stays at 27), and Git commit merge records serve as the single offline source of truth.
- `board_facts.py` is at 1,118 lines (close to the 1,200-line module limit), so keep all retrospective parsing and judge prompt code in dedicated modules `src/forge/workflows/retro.py` and `src/forge/workflows/retro_judge.py`, adding only thin flag wiring in `board.py` and `board_server.py`.
- Keep `src/forge/templates/skill.md` and `src/forge/templates/brief.md` comfortably within `tests/test_prompt_template_byte_limits.py` when adding the `forge board --retro` row.
