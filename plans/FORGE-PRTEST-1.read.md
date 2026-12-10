---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-06T18:08:32.944992+00:00
seconds: 42.186
read_hash: b34fe4bfd213307dd3f53021936fb2144dd0655e
round: 2
passed: yes
doc_seen: b34fe4bfd213307dd3f53021936fb2144dd0655e
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 5f3959ebda9ed911c76538eb62dc0eb62839e20d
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

1. Blocking: Reusing `small_change`'s `(^|[.-])(lock|config)([.-]|$)` pattern misclassifies ordinary app source and test files as shared inputs.
   Raise: Plan gap
   Done-when 1 requires ordinary pull requests to keep running selected tests, and Done-when details 1 scopes settings to "shared test and build settings at the root or in a package", but then tells `SHARED-INPUTS` to reuse the settings patterns in `small_change`. In `src/forge/templates/review-tests.py:104-105`, `re.search(r"(^|[.-])(lock|config)([.-]|$)", path.name)` matches at any folder depth and hits ordinary source files such as `apps/api/app/core/config.py` (shipped in `src/forge/templates/starter-python/apps/api/app/core/config.py`), `src/config.ts`, `src/lock.py`, `.codex/config.toml`, and JS/TS tests such as `config.test.ts` whenever edited alongside source. Because the test only checks one generic source-only control, this false positive passes tests while turning ordinary pull requests into full-suite runs; pin the pattern to actual build/runner config and lockfile names (e.g. `*.config.*`, `*.lock`, `*-lock.*`) or exclude source/test paths.
   Case: normal use - an ordinary pull request editing `apps/api/app/core/config.py` (from Forge's Python starter), `src/config.ts`, or `config.test.ts` alongside source
   Gain 4, Work 1, Harm 2
   Disposition: cut The shared-settings rule now covers explicit setting names and known runner configs, so ordinary source and test names cannot widen the run merely because they contain config or lock.

2. Blocking: Reusing `node_workers.cjs`'s CLI `--reporter` and `--outputFile` injection contradicts "Keep the client's reporters" on config-file reporters, including Forge's own starter apps.
   Raise: Plan gap
   Done-when details 2 instructs `MAIN-REPAIR` to reuse `src/forge/node_workers.cjs` for every pull request test run and main replay while keeping the client's reporters. Currently `src/forge/node_workers.cjs:55-74` inspects only CLI `--reporter` flags, removes `--outputFile`, and injects `--reporter=default --reporter=junit --outputFile=...` for Vitest and `PLAYWRIGHT_JUNIT_OUTPUT_FILE` plus `--reporter=list,junit` for Playwright. Forge's own starter defines reporters and output paths in config files (`src/forge/templates/starter/apps/web/vitest.config.ts:21-22`, `src/forge/templates/starter/apps/api/vitest.config.ts:12-13`, `src/forge/templates/starter/apps/web/playwright.config.ts:15`) and also passes `--outputFile.json=...` in `src/forge/templates/starter/scripts/test.mjs:60`; in both Vitest and Playwright, CLI `--reporter` replaces config-file reporters rather than appending, and `--outputFile` / `PLAYWRIGHT_JUNIT_OUTPUT_FILE` redirects client report output and collides with `FORGE_NOTE_PROOF_RESULTS=1` when both run on the same pull request. Pin how the preload adds structured failure capture without dropping config-file reporters or colliding with plan-note proof (or explicitly narrow the reporter-preservation rule).
   Case: normal use - any pull request in a client app whose `vitest.config.*` or `playwright.config.*` defines `reporters` or `outputFile`, including Forge's TypeScript starter
   Gain 4, Work 2, Harm 3
   Disposition: keep The client’s reporters and output paths are part of its test setup. The plan now uses an additional private reporter and shares its results with plan-note proof so both features can run together.

3. Blocking: The main-replay shard rule ("covering all required shards") is unpinned and breaks fail-fast multi-suite client scripts across grouped CI jobs.
   Raise: Plan gap
   In `src/forge/mainred.py:114`, replay currently calls `review.test_run` once with default `FORGE_GROUP=1` and `FORGE_GROUPS=1` (`src/forge/repo.py:654-660`). Done-when details 2 asks `MAIN-REPAIR` to run `test` from the default-branch worktree "covering all required shards" without pinning how shards are chosen: running `1/1` skips shards `2..N` on fixed-shard commands (`{group}/N`) and, on fail-fast multi-suite scripts (`src/forge/templates/starter/scripts/test.mjs:41, 113-118, 140-144`, `src/forge/templates/starter/package.json:17`, `tests/test_thinreview_record.py:560`), aborts on the first failing suite (e.g. Vitest) before a later suite (e.g. Playwright or a second Vitest project) runs—so a grouped PR where group 1 fails Vitest and group 2 fails Playwright will fail to reproduce group 2's failure on main even when both fail there. Conversely, replaying all `groups` shards serially on every red PR multiplies full install/Docker setup by `groups`; pin whether replay runs the failing `test group k of N` shard(s) when `test` uses `{group}/{groups}` and all `1..N` shards for fixed shards or differing layouts.
   Case: normal use - a grouped client pull request where group 1 fails Vitest and group 2 fails Playwright (or a second Vitest project) in a fail-fast test script, or a repo with fixed `{group}/N` shards
   Gain 4, Work 2, Harm 2
   Disposition: keep Replay each failed group separately when the full layouts match, and replay the full layout for fixed shards or differing layouts so an early failure in one invocation cannot suppress another group.

4. Advisory: `src/forge/review.py` has only 41 lines of headroom under the 1,200-line module ceiling while `src/forge/fasttest.py` belongs to `SHARED-INPUTS`.
   Raise: Plan gap
   `src/forge/review.py` is 1,159 lines against the 1,200-line limit in `tests/test_rules.py:62-67`, and `src/forge/fasttest.py:774-792` (which currently creates the temporary report folder for `node_workers.cjs`) is owned by `SHARED-INPUTS` with no `After` link. Note in `MAIN-REPAIR` to keep the new JS report capture, parsing, and formatting helpers in `src/forge/mainred.py` (147 lines) with only a minimal hook in `review.test_run` so `review.py` stays under 1,200 lines and `fasttest.py` stays untouched by `MAIN-REPAIR`.
   Gain 2, Work 1, Harm 1

5. Advisory: `SHARED-INPUTS` updates `skill.md` but leaves `slow-ci-reference.md` and `brief.md` stating that `test_select = "small"` and docs-only pull requests stay narrow.
   Raise: Not done
   `src/forge/templates/skill.md:403, 2006` directs readers to `src/forge/templates/slow-ci-reference.md` (synced to `.claude/skills/forge/slow-ci-reference.md` and `.codex/skills/forge/slow-ci-reference.md` via `src/forge/story.py:99-102`), where lines `99-100` and `156-162`—along with `src/forge/templates/brief.md:398-406`—describe `test_select = "small"` and docs-only pull request selection without mentioning that shared templates, settings, or ignore files now trigger the full `test` command and full groups. Include those two templates (and synced copies) in `SHARED-INPUTS` to keep the shipped guides consistent.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
