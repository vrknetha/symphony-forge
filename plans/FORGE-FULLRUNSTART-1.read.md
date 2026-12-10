---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-10T09:04:36.348093+00:00
seconds: 53.712
read_hash: 7020bf84e6fe087ab48e9fa369935ca0b0941142
round: 2
passed: yes
doc_seen: 7020bf84e6fe087ab48e9fa369935ca0b0941142
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 0c39376f54b54409f02941f4443661b2f7918058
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

1. Blocking: Switching a CI-test repo to local tests deletes the fallback workflow and trips close's check-removal gate, and `src/forge/checks.py` is missing from Scope.
   Raise: Functional
   `src/forge/checks.py:130-138` (`required()`) only exempts `prcheck.WORKFLOW_PATH` and `prcheck.REVIEW_WORKFLOW_PATH` and only compares them against `prcheck.ships(...)`. Because Done-when detail 3 has `forge sync` delete `.github/workflows/forge-nightly-fallback.yml` when a repo switches from `test_place = "ci"` to `"local"` (or removes `"tests"` from `checks`), the deleted file lands in `others` and `checks.required()` refuses `forge close` (`src/forge/close.py:224`) and `forge merge` (`src/forge/merge.py:318`) with `REFUSALS["mixed_removal"]`. Existing `tests/test_check_removal_isolated.py:58-65, 133-140` (`case == "test-place"`) runs that exact path and will fail unless `src/forge/checks.py` is added to Scope, includes the fallback workflow path with `fullrun.ships()` (treating deleted `None` and `""` as matching), and `tests/test_check_removal_isolated.py` is run in `FALLBACK`'s Tests.
   Case: normal use - switching a CI-test repo to `test_place = "local"` and removing `tests` from `checks` deletes `.github/workflows/forge-nightly-fallback.yml` during `forge sync`, causing `forge close` to refuse the settings fix.
   Gain 4, Work 1, Harm 3
   Disposition: keep - must prove FALLBACK: The existing CI-to-local settings case closes and merges after sync removes the fallback because the committed deletion matches the new settings.

2. Blocking: Shipping the fallback workflow breaks two exact sync-output contract tests that are omitted from `FALLBACK`'s Tests and missed by `test_select = "small"`.
   Raise: Plan gap
   `tests/test_setup.py:44-68, 160, 396-397` (`LISTED`) and `tests/test_split_ships.py:54-58, 83` (`GENERATED["plain"]`) assert exact equality on the set of files `forge sync` and `forge init --actions yes` write for a repo with `checks = ["tests", "forge-pr-check"]`. Because `forge.toml:11` sets `test_select = "small"` and `src/forge/fasttest.py:455-470` only adds workflow-reader tests when `forge.yml`, `forge-review.yml`, or `src/forge/prcheck.py` changes (and `src/forge/fullrun.py` has no `ships()` in the release function map), PR CI will not run either test; the PR can pass and immediately fail `main`'s nightly full run. Include updating `LISTED` and `GENERATED["plain"]` and running `tests/test_setup.py` and `tests/test_split_ships.py` in `FALLBACK`.
   Case: normal use - adding `.github/workflows/forge-nightly-fallback.yml` to `fullrun.ships()` fails `test_28_sync`, `test_29_init_and_doctor[fresh]`, and `test_3_sync_keeps_previous_output_and_gathers_new_owner` on `main`.
   Gain 4, Work 1, Harm 3
   Disposition: keep - must prove FALLBACK: Update both expected file inventories and run both test files because init and sync now ship the fallback workflow.

3. Blocking: Unproven: item 3: returning an empty-string deletion entry unconditionally from `fullrun.ships()` crashes `forge init --actions no`.
   Raise: Plan gap
   `src/forge/init.py:422-425` passes every key returned by `sync.files(top, cfg)` directly to `repo.commit_state(...)` -> `git add --` (`src/forge/repo.py:1141`). If `fullrun.ships()` follows `src/forge/sync.py:610` (`""` means delete) and returns `{".github/workflows/forge-nightly-fallback.yml": ""}` whenever a repo is ineligible—rather than only when the file already exists on disk, as `src/forge/githooks.py:178` does for `CLAUDE.md`—then `test_3` (which initializes an eligible repo and later switches it away) still passes while `forge init --actions no` fails with `git add` rejecting a missing pathspec. Pin the existence check in Done-when detail 3 and cover a new `--actions no` repo in `test_3`.
   Case: normal use - running `forge init --actions no` on a new local-test repository crashes during its initial commit if `fullrun.ships()` emits a deletion entry for a fallback workflow that does not exist.
   Gain 4, Work 1, Harm 3
   Disposition: keep - must prove FALLBACK: The existing fresh `--actions no` case completes its first commit with the fallback absent because shipping requests deletion only for a file that exists.

4. Advisory: Done-when detail 1 specifies "one GitHub-hosted job" instead of using `forge.toml`'s `runner` setting.
   Raise: Functional
   `src/forge/templates/settings-reference.md:244-252` states that `test_runner` applies to test jobs and all other generated jobs use `runner` (default `"ubuntu-24.04"`), which `src/forge/prcheck.py:418, 670, 887` follows for `launch-full-suite`. Hardcoding a GitHub-hosted runner label in `src/forge/templates/nightly-fallback.yml` leaves repos configured with `runner = "self-hosted"` (where GitHub-hosted runners may be disabled) queued indefinitely, and hardcoding `ubuntu-latest` fails `tests/test_rules.py:129-131` (`test_31_speed`). Render `runs-on` from `cfg.get("runner", repo.DEFAULTS["runner"])` so default repos get `"ubuntu-24.04"` and custom-runner repos keep working.
   Gain 3, Work 1, Harm 2

## Round 2

No findings.
