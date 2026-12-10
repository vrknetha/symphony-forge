---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-10T08:47:40.357860+00:00
seconds: 43.872
read_hash: 87f7c37de38361c467e141df23c7c0ea08b244c8
round: 2
passed: yes
doc_seen: 87f7c37de38361c467e141df23c7c0ea08b244c8
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: ff9a84948a1a1126522ea281ad7c934e66341570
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

1. Blocking: `sync.synced()` omits `.forge/database-tests.toml` from its snapshot inputs, and `src/forge/sync.py` is missing from Scope.
   Raise: Plan gap
   Case: normal use - every subsequent `forge upgrade` or synced fix in a client repo that has `.forge/database-tests.toml` on its default branch
   `plans/FORGE-DBPR-1.md` requires `prcheck.ships()` (`src/forge/prcheck.py:567, 789`) to emit the database job and keep the aggregate `tests` gate (even in a one-group client) when `.forge/database-tests.toml` is present, while leaving repos without it unchanged. However, `sync.synced()` (`src/forge/sync.py:512-514, 552-574`) materializes only a hardcoded `inputs` set from `base` into its snapshot before calling `files(snapshot, cfg, ...)`, and `.forge/database-tests.toml` is not in `inputs`. Without adding `.forge/database-tests.toml` to `inputs` (and adding `src/forge/sync.py` to `DB-CHECK`'s Scope), `sync.synced()` renders `.github/workflows/forge.yml` without the database job, causing `review_skip.upgrade_only()` (`src/forge/review_skip.py:119`) to force model review on pure Forge upgrades (cf. `tests/test_upgrade_to_installed_release.py:106`) and causing `prcheck.promote_problem()` (`src/forge/prcheck.py:1017`), `src/forge/githooks.py:352`, `src/forge/proof.py:231`, `src/forge/records.py:354`, and `fullrun.green()` (`src/forge/fullrun.py:95`) to misclassify synced workflow changes as hand-edited product files. Add `src/forge/sync.py` to Scope, include `.forge/database-tests.toml` in `sync.synced()`'s `inputs`, and verify pure-upgrade recognition in `test_3_setup_and_upgrade_install_the_database_check`.
   Gain 4, Work 1, Harm 2
   Disposition: keep Render from the committed list in the base snapshot so a pure upgrade still recognizes the generated files and skips model review.

2. Blocking: Fresh `forge init` leaves a pre-existing `.forge/database-tests.toml` uncommitted while pushing and protecting a workflow that expects it.
   Raise: Plan gap
   Case: normal use - a CI client creates `.forge/database-tests.toml` in a new repo before running `forge init --actions yes`, as Done-when detail 3 directs
   Done-when detail 3 says a CI client "declares its test list before setup or adds it and runs `forge sync` on the same upgrade branch." In a new repo with no commits, `init()` (`src/forge/init.py:423-433`) runs `sync.write(top, cfg)` (which sees `.forge/database-tests.toml` on disk and writes `.github/workflows/forge.yml` with the database check), then commits only `*scaffold` and `*sync.files(top, cfg)` (`src/forge/init.py:425`, `src/forge/repo.py:1141-1144`), leaving `.forge/database-tests.toml` untracked before pushing `main` (`src/forge/init.py:426`) and enabling branch protection (`src/forge/init.py:433`). Only live-app adoption (`_adopt()` at `src/forge/init.py:457`) already has `.forge/database-tests.toml` committed on `main`. Either add `src/forge/init.py` to `DB-CHECK`'s Scope so fresh `init()` includes `.forge/database-tests.toml` in the first commit when present, or pin Done-when detail 3 so pre-existing lists apply to adoption while new repos add `.forge/database-tests.toml` and run `forge sync` on a branch after `forge init`.
   Gain 4, Work 1, Harm 3
   Disposition: keep Include the client list in the existing first setup commit so the pushed workflow has its input before branch protection is applied.

3. Blocking: `docs-check` and `tests-passed` skip `merge_group`, and the plan leaves how the workflow invokes `pr_database.py` (fail-closed and testable without PyPI) unpinned.
   Raise: Plan gap
   Case: normal use - every `merge_group` run and every invalid-list or failed-selection check in a client workflow with `.forge/database-tests.toml`
   In `src/forge/prcheck.py`, `docs-check` runs only on `if: github.event_name == 'pull_request'` (`src/forge/prcheck.py:63`), checks out without `ref: ${{ github.event.merge_group.head_sha || github.sha }}` (`src/forge/prcheck.py:73-75`), and passes only `BASE_SHA: ${{ github.event.pull_request.base.sha }}` (`src/forge/prcheck.py:84`). Meanwhile `tests-passed` hardcodes `DOCS_CHECK: ${{ github.event_name == 'merge_group' && 'success' || needs.docs-check.result }}` (`src/forge/prcheck.py:138`), which treats a failed `docs-check` on `merge_group` as `success`. In addition, `docs-check` invokes `uv run --no-project --with symphony-forge==<version> python .forge/review-tests.py || python -I -S .forge/review-tests.py` (`src/forge/prcheck.py:867-869`), and `src/forge/templates/review-tests.py:342-346` catches `(subprocess.CalledProcessError, ValueError, KeyError, TypeError, OSError, SyntaxError)` and exits 0; neither `src/forge/templates/review-tests.py` nor `src/forge/cli.py`/`src/forge/fasttest.py` is in `DB-CHECK`'s Scope. Pin how `docs-check` runs on `merge_group` (with `merge_group.base_sha` ancestry validation matching `src/forge/fasttest.py:371-374` and `tests-passed` checking `needs.docs-check.result` on both events), pin how the workflow runs `pr_database.py` fail-closed without requiring PyPI for an unreleased version in CI tests (e.g., syncing a self-contained script like `.forge/review-tests.py` in `tests/test_pr_shared_inputs.py:87`, or adding `src/forge/templates/review-tests.py` to Scope), pin that a missing `.forge/database-tests.toml` blocks when the workflow expects it, and cover the `merge_group` selection and `tests-passed` gate in `test_1`/`test_2`.
   Gain 4, Work 2, Harm 3
   Disposition: keep Use the existing selection and required check on both events with a synced selector that runs before publication and blocks on missing inputs or failed selection.

4. Advisory: `prcheck.py`'s separate-runner replacement rewrites every `<test-runner>` occurrence, and the database job's toolchain setup steps are not named.
   Raise: Plan gap
   In `src/forge/prcheck.py:805-810`, when `test_runner != regular_runner`, `template.replace("    runs-on: <test-runner>\n", ...)` has no `count=1` and rewrites every matching job to use `regular_runner` when `docs-tests == 'true'`. If the database job shares the `<test-runner>` placeholder, a repo with a non-Docker or Windows `runner` and a Linux Docker `test_runner` would misroute a database job triggered alongside `docs-tests == 'true'`; use a dedicated placeholder or scoped replacement for the database job's `runs-on`. Also confirm whether the database job includes `<full-npm-cache>` and `<full-node>` (`src/forge/prcheck.py:684, 698, 726`) so Node/pnpm clients' database commands have their pinned Node and pnpm toolchain.
   Gain 2, Work 1, Harm 2

## Round 2

No findings.
