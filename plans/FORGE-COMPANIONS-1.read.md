---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T02:17:41.046549+00:00
seconds: 211.271
read_hash: b611ba5535ee3956d5bac4edb5b8eec53457b39f
round: 2
passed: yes
doc_seen: b611ba5535ee3956d5bac4edb5b8eec53457b39f
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 8d015106ccb1ad2ba0c2802c927c0ec6caea71f5
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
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

1. Blocking: Plan targets v1.2.58 codebase features that do not exist at this checkout (`v1.2.56`)
   Raise: Plan gap
   `src/forge/__init__.py:4` sets `__version__ = "1.2.56"` and `forge.toml:2` sets `version = "v1.2.56"`; only release notes up to `src/forge/release-notes/v1.2.56.md` exist (`v1.2.57.md` and `v1.2.58.md` do not exist).
   Done-when detail 1 (`plans/FORGE-COMPANIONS-1.md:39`) measures UI skills from `design_skills.required` including "web, Expo and Swift variants" (2,630,299 bytes uncompressed), and Done-when detail 3 (`plans/FORGE-COMPANIONS-1.md:52`) and `DELIVERY` (`plans/FORGE-COMPANIONS-1.md:63`) require preserving stack selection and testing the applicable stack variants. In this checkout, `src/forge/design_skills.py:1-16` defines only `ships(top, cfg)`, unconditionally shipping `impeccable` and `emil-design-eng` for `cfg.get("repo") == "client"`, with no `required` function and no Expo or Swift variants.
   Done-when detail 2 (`plans/FORGE-COMPANIONS-1.md:46`) requires keeping "UI skill selection and the UI-check command in core", but `src/forge/cli.py:25-38` (`ROUTES`) and `src/forge/ui_checks.py:1-97` define no UI-check CLI command.
   Rebase the story onto `v1.2.58` before approval, or rewrite Done-when details 1-3 and `DELIVERY` to match `v1.2.56`.
   Case: normal use - builders executing STARTERS and DELIVERY from this checkout hit missing functions, skill variants, and CLI commands required by Done-when details 1-3
   Gain 5, Work 2, Harm 4
   Disposition: keep v1.2.58 contains the measured skill variants and is on the default branch. The plan requires that base before the next read and keeps the existing UI checks in core.

2. Blocking: Separate companion import namespaces contradict task Scopes and existing `forge.*` module paths
   Raise: Plan gap
   Done-when detail 2 (`plans/FORGE-COMPANIONS-1.md:46`) requires keeping companion import namespaces separate from `forge`, resolving assets relative to each companion package, and keeping payloads out of the core wheel.
   Yet `STARTERS` and `DELIVERY` Scope (`plans/FORGE-COMPANIONS-1.md:62-63`) list only `companions/*/pyproject.toml` plus files under `src/forge/` (including nonexistent `src/forge/feature_build.py` and `src/forge/design_payload.py`) and zero companion package source paths.
   The listed modules currently import each other under `forge.*` (`src/forge/feature_api.py:483`, `src/forge/feature_python_tools.py:7`, `src/forge/feature_python_tests.py:101`) and resolve assets relative to `src/forge/` (`src/forge/feature.py:18`, `src/forge/feature_api.py:9`, `src/forge/feature_python.py:10`, `src/forge/aws.py:15`), while `src/forge/aws.py:84,95,103` embeds `forge/templates/aws/forge-setup-policy.json` in refusal messages.
   Pin the three companion top-level package names, how Hatch maps tracked sources into those namespaces without duplicating them, and how editable source runs load the same modules and assets within Scope.
   Case: normal use - STARTERS and DELIVERY builders cannot package separate-namespace companion wheels from tracked sources without either editing outside Scope or violating the namespace rule
   Gain 4, Work 2, Harm 3
   Disposition: keep Hatch can map the tracked sources into three named namespaces. The plan specifies the mappings, imports, editable paths and setup-policy path.

3. Blocking: Core-only offline workflows still hit `sync.files()` outside `DELIVERY` Scope, and `init.py` reads starter files before input validation
   Raise: Functional
   Done-when detail 2 (`plans/FORGE-COMPANIONS-1.md:50`) requires a clean core install with the companion index unavailable to take a story task and a small fix through close without companion lookups, and Done-when detail 3 (`plans/FORGE-COMPANIONS-1.md:52`) restricts companion rendering in hook and close checks to managed paths.
   `src/forge/design.py:55` (`has_app_code`) calls `sync.files(top, repo.config(top), check_syntax=False)` during every prototype `forge close` (`src/forge/close.py:302`), even though `src/forge/design.py:56-60` excludes `.claude/` and `.codex/`. Because `src/forge/design.py` is omitted from `DELIVERY` Scope (`plans/FORGE-COMPANIONS-1.md:63`), closing work in a prototype client repo offline will trigger UI companion loading.
   `src/forge/doctor.py:675` (exercised on client repos by `tests/test_design_skills.py:79-82`) and `src/forge/migrate.py:192` (including `--dry-run`) also call `sync.files()` unconditionally, are outside Scope, and have no rule for core-only installs without the UI wheel.
   `src/forge/init.py:403` calls `_starter_files(args.starter)` before validating `origin` (`src/forge/init.py:406`), `gh` (`src/forge/init.py:408`), and `repo.check_pin(top)` (`src/forge/init.py:412`), contradicting Done-when detail 3 (`plans/FORGE-COMPANIONS-1.md:52`: "Preload any required companion after inputs are validated and before setup or sync writes files").
   Case: normal use - closing a story or fix in a prototype client repo offline, running forge doctor without the UI wheel, or running forge init --starter before origin/gh validation fails or downloads companions prematurely
   Gain 4, Work 2, Harm 3
   Disposition: keep ordinary checks can skip companion rendering, read-only doctor can use the cache, and migrate already selects no client skills. The plan assigns the caller changes and early init validation.

4. Blocking: `CHECKS` omits `src/forge/prcheck.py`, `forge.toml`, `src/forge/release_notes.py`, and any PyPI upload workflow required by Done-when 4
   Raise: Plan gap
   `.github/workflows/forge.yml` is generated by `forge sync` from `src/forge/prcheck.py:45-590` (line 46: `# Generated by forge sync for Forge <version>; forge sync rewrites it.`) and runs `forge.toml:6-7` (`test` and `fast_test`). `CHECKS` Scope (`plans/FORGE-COMPANIONS-1.md:64`) lists `.github/workflows/forge.yml` while omitting `src/forge/prcheck.py`, `forge.toml`, and `pyproject.toml`. Direct edits to `forge.yml` will be overwritten by `forge sync` and fail synced-file checks, and without changing `forge.toml` or pytest config, `forge test --full` in `forge.yml` still runs companion tests under `tests/`.
   Done-when detail 4 (`plans/FORGE-COMPANIONS-1.md:56`) requires: "Upload the tested artifacts from that run, with the three companion wheels published before the matching core wheel. Verify the public wheel versions and fresh install after publication." No PyPI upload workflow exists in `.github/workflows/` (`forge.yml`, `forge-next.yml`, and `starter-smoke.yml` only), `docs/guide.md:884-952` has no PyPI upload step, and `CHECKS` lists only `docs/guide.md` ("Document the order for uploads") with no workflow or script to upload artifacts from that CI run.
   In addition, `src/forge/release_notes.py:65-70` inspects only `["src/forge", "pyproject.toml", "scripts/install-mac.sh", "scripts/install-windows.ps1", *wheel.get("force-include", {})]`, so changes under `companions/` bypass the release-notes check unless `src/forge/release_notes.py` is updated.
   Case: normal use - CHECKS cannot separate core and companion CI tests without forge sync reverting forge.yml or forge test --full still running companion tests, and cannot upload tested artifacts from the release run without an owning workflow or script
   Gain 5, Work 2, Harm 4
   Disposition: keep the generated workflow, full-test selection and release-notes guard have owning files. The existing release procedure can publish the tested artifact, so a separate upload workflow is deferred.

5. Blocking: Shared loader, wheel-feed, and release-status contracts are unpinned, and `STARTERS`/`DELIVERY` omit test harnesses their changes break
   Raise: Plan gap
   `STARTERS` and `DELIVERY` share `src/forge/companion.py`, `symphony_forge.companions` entry points, the private versioned user cache, and local wheel-feed testing (`plans/FORGE-COMPANIONS-1.md:48,62-63`), yet `STARTERS` pins none of the entry-point names or callable/module API, the cache base directory/env-var rule (compare `XDG_DATA_HOME`/`LOCALAPPDATA` in `src/forge/claude_sdk.py:19`), or how wheel tests pass a local wheel feed to `uv` while `src/forge/repo.py:30` sets `UV_FROZEN=1`.
   `STARTERS` excludes `starter-python` from the core wheel in `pyproject.toml`, which breaks `tests/test_python_starter.py:229-288` (`case="wheel"`, listed in `STARTERS` Tests at `plans/FORGE-COMPANIONS-1.md:62` but omitted from Scope), because lines 230-264 build the single root wheel, assert `forge/templates/starter-python/*` are inside it, and install it with `pip install --no-deps --no-index`.
   `DELIVERY` extends `tests/test_upgrade_to_installed_release.py` to run `forge upgrade` against a built release and its exact UI wheel (`plans/FORGE-COMPANIONS-1.md:52,63`), but `tests/test_upgrade_to_installed_release.py:25` uses the fake `uv` stub in `tests/test_upgrade_command.py:78-108` (omitted from `DELIVERY` Scope), which exits with `stub uv: unsupported SDK requirement` for any `uv pip install` other than `claude-agent-sdk` and `openai-codex`.
   `CHECKS` shares the companion release-check GitHub commit status context name and the commit-level marker for companion packaging across `.github/workflows/starter-smoke.yml`, `src/forge/fullrun.py`, `src/forge/githooks.py`, and `src/forge/release.py` (`plans/FORGE-COMPANIONS-1.md:56,64`), yet pins neither.
   Case: normal use - STARTERS breaks a test listed in its own Tests column, DELIVERY hits an incompatible uv stub outside Scope, and builders must invent shared loader and status contracts across tasks
   Gain 4, Work 2, Harm 3
   Disposition: keep the existing command coverage. The plan pins the loader, wheel feed and exact-commit status contracts and assigns both affected test harnesses.

6. Advisory: Trap: 1,200-line module ceiling: item 3 (`src/forge/close.py` is at 1,191 lines)
   Raise: Plan gap
   `tests/test_rules.py:64-67` (`test_5_forge_stays_small`) fails if any file under `src/forge/` exceeds 1,200 lines.
   `src/forge/close.py` is already 1,191 lines (`src/forge/close.py:1-1191`), leaving 9 lines of headroom while `DELIVERY` puts `src/forge/close.py` in Scope for restricting companion rendering in close and conflict repair (`plans/FORGE-COMPANIONS-1.md:52,63`). Place managed-path filtering helpers in `src/forge/sync.py` (840 lines) so `src/forge/close.py` stays under the limit.
   Gain 3, Work 1, Harm 1

7. Advisory: Split: DELIVERY → UI and AWS
   Raise: Plan gap
   `DELIVERY` (`plans/FORGE-COMPANIONS-1.md:63`) bundles two independent companions across 15 files (plus omitted `src/forge/design.py`, `src/forge/doctor.py`, and `tests/test_upgrade_command.py`): UI skill delivery/sync/close/upgrade across both starter stacks, and AWS runner packaging/loading/policy-path/three-command tests.
   Aside from adding exclusions to `pyproject.toml`, the UI and AWS work share no runtime code and together risk exceeding the plan's ~400 changed product-line target (`plans/FORGE-COMPANIONS-1.md:71`). Splitting `DELIVERY` into `UI` and `AWS` keeps each task smaller and reviewable independently.
   Gain 3, Work 2, Harm 1

## Round 2

8. Disputed keep 1: Story branch is still at v1.2.56 for Round 2, and the revision pins four additional nonexistent files and symbols
   Raise: Plan gap
   Disposition 1 and `plans/FORGE-COMPANIONS-1.md:32,86` require bringing the story branch up to `v1.2.58` before the next cold read, yet this checkout is still at `v1.2.56` (`src/forge/__init__.py:4`, `src/forge/design_skills.py:1-16`).
   Because the branch was not refreshed, four new code dependencies introduced by the Round 2 diff do not exist in this checkout and cannot be verified against code: `src/forge/sdk_env.py` (`sdk_env.data_root()` at `plans/FORGE-COMPANIONS-1.md:54`), `src/forge/aws_install.py` (`plans/FORGE-COMPANIONS-1.md:52,73`), `src/forge/templates/settings-reference.md` (`plans/FORGE-COMPANIONS-1.md:52,73`), and `github_app.mjs` (`plans/FORGE-COMPANIONS-1.md:52`).
   Refresh the story branch onto the default branch containing `v1.2.58` before running the next cold read so the pinned interfaces and Scope files can be verified against the real target code.
   Case: normal use - approving the plan while the story checkout remains on v1.2.56 leaves newly pinned v1.2.58 files and symbols unchecked against the actual codebase
   Gain 5, Work 1, Harm 4
   Disposition: keep - must prove all: add a test that proves it

9. Disputed keep 3: `forge migrate` selects client UI skills during `_apply()` and mutates files before `sync.write()`
   Raise: Functional
   Disposition 3 and `plans/FORGE-COMPANIONS-1.md:60` state that "`forge migrate`, including dry-run, stays core-only because its existing config selects no client UI skills."
   Only the planning step at `src/forge/migrate.py:192` passes `{"version": f"v{__version__}", "test": ""}` without `repo = "client"`. During a real migration, `_apply()` generates `forge.toml` from `init._scaffold(path, "yes")["forge.toml"]` (`src/forge/migrate.py:634,641`), which writes `repo = "client"` (`src/forge/init.py:202,249`), and then calls `cfg = repo.config(path); touched += sync.write(path, cfg)` (`src/forge/migrate.py:652-653`) — after deleting and moving vendored files (`src/forge/migrate.py:614-633`) and writing `forge.toml`, `AGENTS.md`, and `CLAUDE.md` (`src/forge/migrate.py:641-651`).
   Because `src/forge/migrate.py` is omitted from `DELIVERY` Scope (`plans/FORGE-COMPANIONS-1.md:73`) and has no UI companion preload before `_apply()`, an unavailable UI companion fails halfway through migration after mutating the worktree, contradicting Done-when detail 2 (`plans/FORGE-COMPANIONS-1.md:54`) and Risk 1 (`plans/FORGE-COMPANIONS-1.md:25`). Correct line 60 and add `src/forge/migrate.py` to `DELIVERY` Scope so real `forge migrate` preloads the UI companion before `_apply()` writes files while `--dry-run` stays core-only.
   Case: normal use - running forge migrate in a clean core install when the UI companion cannot be installed fails mid-apply after deleting and writing files in the migration worktree
   Gain 4, Work 1, Harm 4
   Disposition: keep - must prove all: add a test that proves it

10. Blocking: Excluding `forge_companion` in `forge.toml`'s `test` command breaks the local test picker and PR Proof-list runs for companion tests
    Raise: Functional
    Done-when detail 4 (`plans/FORGE-COMPANIONS-1.md:62`) tells `CHECKS` to "Use the Forge repo's `forge.toml` full-test command to exclude tests marked `forge_companion`" while requiring "Keep the local test picker able to select every test."
    In `src/forge/fasttest.py:382`, `forge test --pytest {base}` (`fast_test` in `forge.toml:7`) reads `forge.toml`'s `test` command (`tomllib.loads(Path("forge.toml").read_text("utf-8"))["test"]`) and passes it through `narrow_command()` (`src/forge/fasttest.py:118-151,1014`), which preserves all pytest flags from `forge.toml["test"]` and never strips `-m`.
    Adding `-m 'not forge_companion'` to `forge.toml["test"]` causes `forge test`, `forge test --change`, and `forge close` to deselect every `forge_companion` test even when the test file changed or is named in a commit's `Proof list:` (blocking `forge close` on any PR whose proof names a companion test). `src/forge/fasttest.py` is also absent from `CHECKS` Scope (`plans/FORGE-COMPANIONS-1.md:74`). Apply the marker exclusion only to full-suite runs or strip it in `src/forge/fasttest.py` for targeted `--pytest` selection and add `src/forge/fasttest.py` to `CHECKS` Scope.
    Case: normal use - any developer or PR editing a companion test runs forge test or forge close and has pytest deselect the changed and Proof-list tests
    Gain 5, Work 2, Harm 4
   Disposition: keep - must prove all: add a test that proves it

11. Advisory: `CHECKS` dropped `scripts/smoke_select.py` from Scope even though `.github/workflows/starter-smoke.yml` calls it for job selection and pytest arguments
    Raise: Plan gap
    The Round 2 diff removed `scripts/smoke_select.py` from `CHECKS` Scope (`plans/FORGE-COMPANIONS-1.md:74`), yet `.github/workflows/starter-smoke.yml:47-51` invokes `scripts/smoke_select.py` and `scripts/smoke_select.py:8-17,59-63` hardcodes the starter-smoke test lists and only watches `src/forge/templates/` and `src/forge/feature*.py` (not `companions/` or `src/forge/companion.py`). Keep `scripts/smoke_select.py` in `CHECKS` Scope if moved starter tests or companion paths route through it.
    Gain 3, Work 1, Harm 2
