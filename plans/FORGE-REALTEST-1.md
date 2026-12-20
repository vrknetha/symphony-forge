# Strengthen real-world test scenarios and assertions from planning to ship

2 parts · Risks: none · New moving parts: none

## What changes for you

- Every new story plan for Forge and client repositories spells out real-world test scenarios and concrete observable assertions up front — including one to two mid-flow transition or failure cases — and cold reads flag happy-path-only or vague test plans before coding starts (Source: owner request, 20 Dec).
- Builders and reviewers in new and upgraded client repositories enforce strong product assertions (persisted state after reload or re-query, refusal reason plus unchanged state on failure, multi-step journeys), edge-only fakes instead of internal monkeypatching, and a built-artifact or production-build smoke check when packaging, build, or app-shell files change (Source: owner request, 20 Dec).
- Selective CI in Forge always runs a fast static symbol and attribute check over Forge's own runtime code, so broken module references fail on the pull request that introduces them instead of waiting for a full test run (Source: owner request, 20 Dec).

## Why

Recent bugs in Forge and client apps escaped past implementation because plans described only the happy path, tests used hollow checks or internal-module monkeypatches (such as patching `machine.sys`, which stayed green on macOS while failing on Linux), and selective CI in Forge missed broken module attributes (`resources.FULL_ACCESS`, `autoreview.STANDARDS`, `fasttest.source_root`) until a 40-minute full suite ran. Stronger upfront test scenarios, observable product assertions, and a fast static check catch these bug classes early for both Forge and client repos.

## Done when

1. **A fast always-run static check over Forge's runtime code fails when any module imports a missing symbol from another Forge module or accesses a missing attribute on an imported Forge module, and passes cleanly on the current tree.**
2. **Forge's shipped testing standards, test-audit guide, story template, story-planning guide, and cold-read checklist require concrete real-world test scenarios and observable product assertions — including one to two mid-flow transition or failure cases, edge-only fakes instead of internal monkeypatching, and a built-artifact or production-build smoke check when packaging, build, or app-shell files change.**
3. **New client repositories receive these updated rules at init or adoption, and existing client repositories receive them when they upgrade and sync.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Extend `scripts/check_forge_imports.py --check` (which already runs on every PR via `tests/test_forge_import_layers.py` in `.forge/always-tests.txt`) so it also checks static symbol and attribute references across all runtime Python files under `src/forge/` (excluding `templates/` and `__pycache__/`):
   - Check every `from forge.<mod> import <name>` (and relative import inside `src/forge/`) resolves `<name>` against `<mod>`'s exported symbols: top-level `def`/`async def`/`class`/assignments/annotated assignments, imported names/re-exports, child submodules of `<mod>`, or canonical targets when `<mod>` is a simple `sys.modules[__name__] = target` forward. Skip missing-symbol failure when the target module defines `__getattr__` (or sets a dynamic `ModuleType` subclass on `sys.modules[__name__].__class__`, such as `repo.py`, `github.py`, `machine.py`) so dynamic compatibility wrappers produce zero false positives.
   - Check every `<alias>.<attr>` attribute lookup where `<alias>` is bound to a `forge.*` module (via `import forge.<mod> [as alias]` or `from forge[...] import <mod> [as alias]`) in the enclosing scope (module or function), respecting local variable shadowing so a local variable reusing a module's short name does not cause false positives.
   - Print every missing reference with `rel.as_posix():line` (portable to Windows), the source module, and the missing symbol/attribute name; print `Missing symbol references: <N>` in the summary and exit non-zero when `N > 0`.
   - Keep runtime fast (under ~3 seconds on `src/forge/`) using only the Python standard library (`ast`). Keep `scripts/check_forge_imports.py` under 1,200 lines and preserve `0` import cycles and `0` upward layer violations.
   - **Test scenarios and assertions (`tests/test_forge_import_layers.py`):**
     - Scenario 1 (missing `from` import): fixture where `forge.workflows.caller` runs `from forge.state.a import missing_fn` → assert non-zero exit, POSIX path `workflows/caller.py:line`, missing symbol name `missing_fn`, and `Missing symbol references: 1`.
     - Scenario 2 (missing module attribute through alias & simple forward shim): fixture where `forge.workflows.caller` runs `from forge.workflows import resources as sync; sync.FULL_ACCESS` and accesses a missing attribute through a root simple-forward shim → assert non-zero exit and both offending `file:line` and attribute names reported.
     - Scenario 3 (mid-flow / shadowing & dynamic wrapper transition): fixture with valid re-exports, submodule attribute access, a function-local variable shadowing an imported module alias (`sync = object()`), and a `__getattr__` wrapper module → assert exit 0 and `Missing symbol references: 0`.
     - Scenario 4 (real tree): `test_7_real_tree_has_no_import_violations` asserts exit 0 and `Missing symbol references: 0` on `src/forge/`.
   - Update `.test_durations` for every added test function so `tests/test_always_tests_durations.py` and `tests/test_ci_timing_inventory.py` pass, and document the static symbol check in `docs/notes/forge-import-layers.md`.
2. Update the canonical shipped rule sources without touching `skill.md`, `brief.md`, or `review.md` (which already embed or link to these files and stay within their byte limits):
   - `src/forge/standards.md` (`## Tests`): add concise, concrete rules for both Forge and client apps:
     - **Plan scenarios and assertions before coding:** each runtime Done-when item's details name the real end-to-end user/caller scenario, 1–2 realistic mid-flow transition or failure scenarios (such as switching a setting/role/provider mid-flow, reloading mid-form, retrying after failure, unauthorized access, or upgrading live data), and the exact observable assertions required.
     - **Assert real product outcomes, not hollow signals:** assert user-visible state and persisted state after reload or re-query (never only status codes, non-empty checks, or mock calls); failure and refusal tests must assert both the clear error/reason and that no partial state leaked or changed. For client apps, prefer a multi-step user journey across screens, API, and DB over disconnected single-step mocks.
     - **Edge-only fakes:** fake only third-party, OS, or clock boundaries at the edge (env vars, `PATH` stubs, HTTP vendor boundary, real DB), never by monkeypatching internal module globals (`module.sys`, `module.os`, internal services) that hide wiring bugs or go silently false-green.
     - **Built-artifact smoke check:** when changing packaging, build configuration, entry points, or the app shell/routing, include one smoke check against the built artifact (built wheel outside the checkout for Python packages; production `pnpm build` + Playwright smoke flow for client web apps), not only the dev tree or dev server.
   - `.codex/skills/test-audit/SKILL.md`: keep the exact `## Authoring gate` and `## Junk patterns` headings (sliced by `antigravity.py` and `design.py`); add hollow-outcome assertions (status-only/non-empty-only without persisted or visible state, failure tests that don't check unchanged state) and internal-module monkeypatching (`module.sys`, `module.os`, private module globals when an edge fake works) under `## Junk patterns`, and add scenario/assertion completeness plus built-artifact smoke proof under `## Authoring gate` / `## Retention bar`.
   - `src/forge/templates/story.md` and `src/forge/templates/plan-reference.md` (`## Planning a story`): prompt story planners to write concrete test scenarios and required observable assertions in `Done-when details` for each runtime Done-when item (primary journey + 1–2 realistic mid-flow transition or failure cases + built-artifact smoke check when changing packaging, build, or app-shell files).
   - `src/forge/templates/cold-read.md` (`## What counts` / `Check:`): add one concise check so cold readers flag a runtime story plan whose `Done-when details` omit concrete real-world scenarios, an obvious realistic mid-flow transition or failure case, or observable assertions (while keeping the existing `F x H >= 2 x C` bar so rare/contrived edge cases stay out).
   - Run `uv run --frozen forge sync` in this repository so synced copies (`.claude/skills/test-audit/SKILL.md`, `.claude/skills/forge/standards.md`, `.codex/skills/forge/standards.md`, `.claude/skills/forge/plan-reference.md`, `.codex/skills/forge/plan-reference.md`) match their canonical sources identically.
3. New client repositories receive the updated `standards.md`, `test-audit/SKILL.md`, and `plan-reference.md` during `forge init` or live adoption, and use the updated `story.md` and `cold-read.md` when planning and cold-reading stories. Existing client repositories receive the updated synced files when they upgrade to the release and run `forge sync`.
   - **Test scenarios and assertions (`tests/test_realworld_testing_rules.py` + existing sync/upgrade/wheel checks):**
     - Scenario 1 (new client init + story scaffold): run `forge init` and `forge story new` in a clean temp repo; assert `.claude/skills/forge/standards.md`, `.codex/skills/forge/standards.md`, `.claude/skills/test-audit/SKILL.md`, `.codex/skills/test-audit/SKILL.md`, `.claude/skills/forge/plan-reference.md`, `.codex/skills/forge/plan-reference.md`, and the scaffolded `plans/<KEY>.md` contain the scenario/assertion, edge-only fake, and built-artifact smoke rules (and `cold-read.md` contains the cold-read scenario/assertion check).
     - Scenario 2 (existing client upgrade + sync): verify `tests/test_upgrade_to_installed_release.py` passes so upgraded existing clients receive the updated synced files cleanly.
     - Scenario 3 (built wheel smoke check + template guardrails): build a wheel and inspect/import its packaged `standards.md`, `skills/test-audit/SKILL.md`, `story.md`, `plan-reference.md`, and `cold-read.md` from outside the checkout; verify `tests/test_trim_standards.py`, `tests/test_trim_skills.py`, `tests/test_split_ships.py`, `tests/test_prompt_template_byte_limits.py`, and `tests/test_rules.py` (`test_4`, `test_5`) all pass.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| STATIC-CHECK | Add static symbol and attribute check to Forge's always-run checker | Extend `scripts/check_forge_imports.py --check` to verify `from forge... import <name>` and `<module_alias>.<attr>` references across `src/forge/` with zero false positives on dynamic wrappers or shadowed locals, add fixture and real-tree assertions in `tests/test_forge_import_layers.py`, update `.test_durations`, and document the check in `docs/notes/forge-import-layers.md`. | 1 | `scripts/check_forge_imports.py`, `.test_durations`, `docs/notes/forge-import-layers.md` | `tests/test_forge_import_layers.py`, `tests/test_always_tests_durations.py`, `tests/test_ci_timing_inventory.py`, `tests/test_platform_sensitive_selection.py` | — | no | |
| SCENARIOS-AND-ASSERTIONS | Ship real-world scenario and assertion rules for Forge and client repos | Add upfront test-scenario and observable-assertion rules (primary journey, 1–2 mid-flow transition/failure cases, persisted-state & unchanged-on-failure assertions, edge-only fakes, built-artifact smoke checks) to `src/forge/standards.md`, `.codex/skills/test-audit/SKILL.md`, `src/forge/templates/story.md`, `src/forge/templates/plan-reference.md`, and `src/forge/templates/cold-read.md`, sync Forge's own skill copies, add a new-client behavior test, and verify wheel packaging and upgrade sync. | 2, 3 | `src/forge/standards.md`, `.codex/skills/test-audit/SKILL.md`, `.claude/skills/test-audit/SKILL.md`, `.claude/skills/forge/standards.md`, `.codex/skills/forge/standards.md`, `src/forge/templates/story.md`, `src/forge/templates/plan-reference.md`, `src/forge/templates/cold-read.md`, `.claude/skills/forge/plan-reference.md`, `.codex/skills/forge/plan-reference.md` | `tests/test_realworld_testing_rules.py`, `tests/test_trim_standards.py`, `tests/test_trim_skills.py`, `tests/test_split_ships.py`, `tests/test_prompt_template_byte_limits.py`, `tests/test_upgrade_to_installed_release.py` | — | no | |

New moving parts: none

## Notes

- Both parts are independent (`STATIC-CHECK` owns Forge's import/symbol checker and `.test_durations`; `SCENARIOS-AND-ASSERTIONS` owns shipped standards, test-audit, and planning/cold-read templates) so they can build in parallel with zero scope overlap.
- `skill.md`, `brief.md`, and `review.md` already link or embed `standards.md`, `test-audit/SKILL.md`, and `plan-reference.md`, so keeping the new wording in those canonical files avoids duplicating rules, avoids overlapping paused worktrees, and keeps all three routine prompt templates within their byte budgets.
- Client starters already intentionally run full Playwright (`test:browser`) in `test` (PR CI) and skip it in `fast_test` (fast worker rounds, enforced by `tests/test_affected_ts_starter.py`), so this story focuses on raising the quality of test scenarios and assertions across all Forge and client repo tests rather than slowing down `fast_test`.
