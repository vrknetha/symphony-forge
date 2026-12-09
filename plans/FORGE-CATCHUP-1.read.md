---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-09T15:40:21.348444+00:00
seconds: 35.689
read_hash: 4b2247c2002fef774ee4bffc0c3439c3329acbe9
round: 4
passed: yes
doc_seen: 4b2247c2002fef774ee4bffc0c3439c3329acbe9
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 45ccc9560cf98f60b944c9601259368b00e3b3db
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

1. Blocking: Reading the default branch config in `worker.py` without a no-fetch ref and missing-config fallback breaks adoption fixes and remote Linux nudges
   Raise: Functional
   `plans/FORGE-CATCHUP-1.md` Done-when details 4 instructs `worker.py` (`src/forge/worker.py:747, 926-932`) to read `test_place` through the existing default-branch config reader (`repo.default_config` in `src/forge/repo.py:616-625`). Calling `repo.default_config(top)` without `at=f"origin/{default}"` runs `git fetch -q origin <default>`, which fails when `worker.commit_nudge(top)` runs on remote Linux build boxes (`src/forge/box_rounds.py:369`) where `refs/remotes/origin/<default>` comes from a bundle with no fetchable `origin` (`src/forge/box_ssh_rounds.py:231`), and adds an unexpected network fetch during `forge handback` (`src/forge/native.py:520`). In addition, `repo.default_config` refuses with `REFUSALS["no_config"]` (`src/forge/repo.py:622-624`) when `origin/<default>` has no `forge.toml`, breaking `forge work` on `adopt` and `migrate` branches before Forge lands on the default branch (`src/forge/close.py:212`, `src/forge/init.py:488`). Pin passing `at=f"origin/{default}"` and falling back to `repo.config(top)` when `origin/<default>:forge.toml` is missing (as `src/forge/routing.py:13-18` does).
   Case: normal use - running `forge work` on an adoption fix before `forge.toml` lands on the default branch, or nudging an uncommitted remote Linux worker round
   Gain 4, Work 1, Harm 3
   Disposition: cut - Done-when 4 now reads `test_place` through one worker helper that uses `repo.default_config(top, at="origin/<default>")` (no fetch, so `forge handback` and remote rounds make no network call) and falls back to `repo.config(top)` when the ref or its `forge.toml` is missing, as `routing.py` does; a new case covers an adoption branch whose default has no `forge.toml` (plan: Done-when details 4; TEST-RULE tests).

2. Blocking: Unproven: item 4: `prepare()` merges the default branch before brief generation and disables resumed briefs on conflicts, leaving the planned `forge work` test hollow or unable to exercise resumed rounds
   Raise: Test
   `plans/FORGE-CATCHUP-1.md` Done-when details 4 asks to extend `tests/test_worker_nudge_names_related_tests.py::test_1_the_commit_nudge_and_continued_round_use_the_test_lane` through `forge work` with a local work branch and CI default branch covering the initial brief, resumed brief, and commit nudge. In `src/forge/worker.py:167`, `prepare()` merges `origin/{default}` into the worktree before `_brief()` (`src/forge/worker.py:364`) and `commit_nudge()` (`src/forge/worker.py:425`) run: if the work branch simply predates `main` without a merge conflict, `prepare()` updates `top/forge.toml` to `ci` first and the test passes even with `worker.py` unchanged. Conversely, if a merge conflict keeps `top/forge.toml` on `local`, `prepare()` sets `merge_first` (`src/forge/worker.py:173`), which forces `continued=bool(thread) and not merge_first` (`src/forge/worker.py:365`) to `False`, so the resumed-brief path (`src/forge/worker.py:838-870`) never runs. Pin how the test prevents `prepare()` from silently updating `forge.toml` and covers both the conflict-aborted initial/nudge prompts and the `continued=True` resumed brief through `forge work`.
   Case: normal use - an older work branch whose `forge.toml` predates `test_place = "ci"` on the default branch
   Gain 4, Work 1, Harm 2
   Disposition: cut - the plan now pins the test: the work branch and `origin/main` change the same `test_place` line, so `prepare()`'s merge conflicts and aborts and the branch file stays on local; the initial brief and nudge must still say CI. The resumed brief only runs after a clean merge, so existing cases keep proving it (plan: Done-when details 4).

3. Blocking: Quick-check runner detection, trial workspace, and generated-artifact cleanup are unpinned and break on the shipped starter apps
   Raise: Plan gap
   `plans/FORGE-CATCHUP-1.md` Done-when details 2 runs the client's root `typecheck` (or `build`) script on the combined tree "using the configured package runner and installed dependencies" while keeping the trial local and the original pull request commit intact. `forge.toml` has no package-runner key (`src/forge/repo.py:496-505`), and both shipped starters set `test = "node scripts/test.mjs ..."` (`src/forge/init.py:240-243`) without naming `pnpm` or `npm`; existing helpers disagree (`src/forge/prcheck.py:568-585` only checks `pnpm` markers, while `src/forge/quicktest.py:114-195` parses `cfg["test"]`). The trial location and cleanup are also unpinned: a detached temporary worktree has no gitignored `node_modules` (and `src/forge/task.py:322` does not install or link dependencies into item worktrees, which in CI-mode repos under item 4 often lack `node_modules`), whereas merging and running `typecheck` in the item's worktree mutates tracked and untracked files on the shipped starters (`src/forge/templates/starter-python/package.json:10` runs `api-types` inside `typecheck`, rewriting `openapi.json` and `api-types.ts`; `src/forge/templates/starter/package.json:12` runs `prisma generate && tsc -b ...`). Leftover mutations break `git reset --keep`, trigger `REFUSALS["dirty_retest"]` (`src/forge/merge.py:221-227`) on another default-branch move, block worktree removal (`src/forge/merge.py:459-465`), or leak onto the pull request branch when a failed quick check falls back to refresh-and-retest. Pin package-runner resolution (including missing runner binary or missing dependencies falling back instead of refusing via `repo.run` at `src/forge/repo.py:230-231`), where the combined trial runs, and how the worktree is restored after both passing and failing trials.
   Case: normal use - clean catch-up direct merge in a shipped TypeScript or Python starter repo
   Gain 4, Work 2, Harm 3
   Disposition: cut - the quick guard no longer runs `typecheck` or `build`, so there is no package runner, trial folder, dependency or generated-file question. It reads git data and files only, on the unchanged worktree, and nothing is checked out or pushed on the shortcut. Risks now say the guard runs no build (plan: Done-when details 2; Risks; Notes).

4. Blocking: Unproven: item 2: incoming test-config, workflow, and dependency-input exclusions are unpinned and untested, risking stale check lists from the pull request head
   Raise: Plan gap
   `plans/FORGE-CATCHUP-1.md` Done-when details 2 restricts check reuse to incoming default-branch changes that "leave test configuration, workflows and dependency inputs intact", but the codebase has three different path lists (`src/forge/templates/review-tests.py:98-103`, `src/forge/owner_choices.py:69-70`, `src/forge/sync.py:514`) and none is shared in `CATCH-UP`'s Scope (`merge.py`, `checks.py`, `quicktest.py`). Critically, `src/forge/merge.py:211` reads `config` (including `checks` and `test_place`) from the pull request `head`, not `origin/{default}`, and only reloads `repo.config(worktree)` at line 232 after merging `origin/{default}`: if `origin/{default}` edits `forge.toml` (for example adding a required CI check) and `forge.toml` is not excluded, the shortcut keeps `head` and validates only the old check list. Neither Done-when details 2 nor `CATCH-UP`'s `Tests` cell tests an incoming `forge.toml`, workflow, or dependency change, so omitting that guard would pass every planned test. Pin the exact incoming-path exclusion rule (explicitly including `forge.toml`, `.github/workflows/`, `.forge/`, manifests/lockfiles, and test/build configs) and add a command-level test case in `tests/test_merge_skips_ci_without_overlap.py`.
   Case: normal use - the default branch adds a required check in `forge.toml` or updates a workflow or lockfile while a disjoint pull request is ready to merge
   Gain 4, Work 2, Harm 3
   Disposition: cut - the plan lists the exact shared-input paths (copied from `small_change`, including `forge.toml`, workflows, `.forge/`, manifests, lockfiles and test or build configs), says an incoming `forge.toml` always takes the usual path because `merge.py` reads config from the pull request head, and adds a test case for each blocker in `tests/test_merge_skips_ci_without_overlap.py` (plan: Done-when details 2).

5. Blocking: `CATCH-UP` waits on three unrelated stories solely for coordinator guide paths that Forge already exempts from Scope overlaps
   Raise: Plan gap
   `plans/FORGE-CATCHUP-1.md` sets `After: FORGE-PRTEST-1/SHARED-INPUTS, FORGE-RUNVIEW-1/VIEW, FORGE-SOURCES-1/GUIDE` on `CATCH-UP` because they touch the shared guide paths. None of those tasks (`origin/story/FORGE-PRTEST-1:plans/FORGE-PRTEST-1.md`, `origin/story/FORGE-RUNVIEW-1:plans/FORGE-RUNVIEW-1.md`, `origin/story/FORGE-SOURCES-1:plans/FORGE-SOURCES-1.md`) touches `src/forge/merge.py`, `src/forge/checks.py`, `src/forge/quicktest.py`, or `slow-ci-reference.md`; they share only `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, and `.codex/skills/forge/SKILL.md`. Those exact paths are already in `COORDINATOR_GUIDES` (`src/forge/task.py:18-21`), which `_overlap` exempts (`src/forge/task.py:731-732`), and `sync.refresh_merged_guides` (`src/forge/sync.py:675`) refreshes synced copies on merge. Drop those `After` links from `CATCH-UP` (or split the guide edit into a small trailing task if it intentionally waits for `FORGE-SOURCES-1/GUIDE`'s new source-entry layout so the catch-up merge runtime work can start immediately).
   Case: normal use - scheduling `FORGE-CATCHUP-1/CATCH-UP` while unrelated stories remain open
   Gain 4, Work 1, Harm 1
   Disposition: cut - `CATCH-UP` no longer waits for the three stories. The guide paths they share are in `COORDINATOR_GUIDES`, which `_overlap` exempts; none of them lists `merge.py`, `checks.py`, `quicktest.py` or `slow-ci-reference.md`. The After column is empty and Notes say so (plan: Tasks; Notes).

6. Advisory: `CATCH-UP` leaves `settings-reference.md` contradicting the new catch-up merge rule
   Raise: Not done
   `src/forge/templates/settings-reference.md:93-108` states that when the default branch moves after close and `test_place` is `ci` with an app-test check, `forge merge` always publishes the combined change and waits for CI checks on that head. `CATCH-UP`'s Scope updates `skill.md` and `slow-ci-reference.md` (and their `.claude`/`.codex` synced copies) but omits `src/forge/templates/settings-reference.md` and `.claude/skills/forge/settings-reference.md` / `.codex/skills/forge/settings-reference.md`, leaving shipped guide docs contradicting each other.
   Gain 2, Work 1, Harm 1

## Round 2

## Round 3

7. Blocking: `runner.py`'s ready-first hold deadlocks red-nightly recovery and starves active work when a ready item is in `polling` or outside `current_items`
   Raise: Functional
   `plans/FORGE-CATCHUP-1.md` Done-when details 6 tells `src/forge/runner.py` (in the `current_items` loop, lines 813-856) to call `land.ready_items(top, item)` and ignore only ready items that are stopped, parked, in a retry wait, or quiet. Two normal states are missed: first, when the nightly full suite fails or a main-red repair fix is open, `runner.py` puts the waiting ready story task into `polling` with `deadline = inf` (`src/forge/runner.py:585-587, 608-610`); because `polling` is not ignored, that held ready task stays in `land.ready_items` and permanently blocks the non-ready repair fix that would turn the nightly run green. Second, `land.ready_items` (`src/forge/land.py:627-650`) scans all `_item_worktrees(top)` regardless of `runner.py`'s recency `cutoff` (`src/forge/runner.py:804-806`), so an older ready worktree outside `current_items` is never spawned by `runner.py`, yet holds every non-ready item in `current_items` and causes `runner.py:871-876` to exit 0 with active work untouched. Pin restricting ready blockers in `runner.py` to `current_items` and also ignoring items in `polling`.
   Case: normal use - the background runner holds a ready task on a failed nightly run while trying to build and merge the repair fix, or runs with an older ready worktree outside the recency cutoff
   Gain 5, Work 1, Harm 4
   Disposition: cut - the runner hold keeps only ready items that are in `current_items` and ignores those in `polling` (failed nightly or open main-red repair), stopped, parked, retrying or quiet; a test case covers a ready item in `polling` or outside `current_items` (plan: Done-when details 6; READY-FIRST tests).

8. Blocking: `land._queue` deadlocks in an infinite loop holding `land-all.lock` when a ready stacked fix is queued with its unready base
   Raise: Functional
   `plans/FORGE-CATCHUP-1.md` Done-when details 6 places the ready-first hold in `land._queue` beside `older and not ready and hold` (`src/forge/land.py:772-778`). Unlike `land.ready_items` (`src/forge/land.py:646`), which excludes stacked items whose base has not merged yet, `land._queue` sets `is_ready` at `src/forge/land.py:715` without checking `stacked_on`. When a stacked fix has `ready=True` and its base is in `changes` with `ready=False`, the new hold stops the base from starting while `if hold and parent in queued: if parent not in finished: continue` (`src/forge/land.py:764-766`) stops the stacked fix from starting. Neither item ever starts and `while len(finished) < len(changes):` (`src/forge/land.py:744`) spins forever while holding `land-all.lock` (`src/forge/land.py:608`), blocking both `forge land --all` and `runner.py:849`. Pin excluding ready items whose `stacked_on` base is not yet merged/finished from holding non-ready items in `land._queue`.
   Case: normal use - running `forge land --all` or a named batch containing an unready base item and a ready stacked fix on top of it
   Gain 4, Work 1, Harm 4
   Disposition: cut - in `land._queue` a ready item whose `stacked_on` base has not merged never holds other items; a test case runs a ready stacked fix with an unready base to the end (plan: Done-when details 6; READY-FIRST tests).

9. Advisory: Requiring `repo.pytest_split` silently skips the pytest test and import guard on pytest repos that do not install `pytest-split`
   Raise: Plan gap
   `plans/FORGE-CATCHUP-1.md` Done-when details 2 (line 42) gates the pytest `fasttest.related` / `fasttest.mentions` check on `quicktest.test_parts` and `repo.pytest_split`, and skips that check for all other repos. In `src/forge/repo.py:574-580`, `repo.pytest_split` returns `False` unless `"pytest-split"` is listed in `pyproject.toml` or `requirements*.txt`. Standard Python repos initialized by Forge (`test = "uv run pytest"`, `src/forge/init.py:72`) do not list `pytest-split`, so they will silently skip the pytest test/import guard and take the shortcut even when incoming commits modify a selected test or an imported module. Checking `quicktest.test_parts` for one `"python"` step (and `not cfg.get("fast_test")` or the pytest picker, without `repo.pytest_split`) covers all single-step pytest repos.
   Gain 3, Work 1, Harm 3
   Disposition: cut - the pytest check now needs one `python` step from `quicktest.test_parts` (with `fast_test` unset or the pytest picker) and no longer `repo.pytest_split`; a test case uses `uv run pytest` without `pytest-split` (plan: Done-when details 2; CATCH-UP tests).

## Round 4

No findings.
