---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-12T15:32:19.588362+00:00
seconds: 46.781
read_hash: 12e386da6c51c15d36df135c291f5e0dd95b1f28
round: 2
passed: yes
doc_seen: 12e386da6c51c15d36df135c291f5e0dd95b1f28
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: a816d81878e13eadf1c9987abc3225865d6d2057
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

1. Blocking: Unusable-map fallback does not say whether it honors or overrides `forge.toml`'s `test_select = "small"`
Disposition: keep Honor the configured picker in Forge and clients. The existing small setting limits broad runs on central edits. Test both modes with the same unusable map.
   Raise: Plan gap
   Case: normal use - Every Forge pull request with a missing, stale, or unclassified release map runs under Forge's own `forge.toml:11` (`test_select = "small"`).
   `plans/FORGE-PRTESTS-1.md:18, 31` requires an unusable release map to reuse the related-path picker and keep "changed test files, tests that the path picker relates to the diff, both existing sources of always-run entries, and tests named as proof", while `plans/FORGE-PRTESTS-1.md:39` treats `small` selection only as a client setting.
   In Forge's own checkout, `forge.toml:11` sets `test_select = "small"`, and `src/forge/fasttest.py:1089-1094` calls `related(base, small=small)`. When `small=True`, `src/forge/fasttest.py:487-490` returns early with only changed test files and workflow readers, skipping module-import, file-relative, and `conftest.py` matches.
   A builder must choose between two opposite behaviors on Forge's own pull requests: reusing `picked` from `src/forge/fasttest.py:1093` drops path-related tests whenever `test_select = "small"` is active (which `tests/test_function_selection.py:57-61` would miss because `_source_repo` omits `test_select = "small"`), whereas forcing `related(base, small=False)` overrides `forge.toml:11` and can select nearly every Forge test on central `src/forge/` edits (`plans/FORGE-PRSMOKE-1.md:19`) or return `everything` on `shared_changed` (`src/forge/fasttest.py:543-544`), defeating `Why` (`plans/FORGE-PRTESTS-1.md:14`).
   Pin whether `forge-source` fallback respects `forge.toml`'s `test_select` (`small` vs `related`) or forces `small=False`, and cover `test_select = "small"` with an unusable map in `tests/test_function_selection.py::test_3_pull_request_selects_related_tests_when_the_map_is_unusable`.
   Gain 4, Work 1, Harm 3

2. Blocking: Pull request event base handling leaves unset, invalid, and stale-base cases unpinned and untested
Disposition: keep Use the existing default-branch comparison for older workflows and invalid inputs. Prefer a newer default-branch commit already in the checkout so its changes stay out of the pull request tests. Cover each case in the rerun test.
   Raise: Plan gap
   Case: normal use - `forge test --change` runs on `GITHUB_EVENT_NAME == "pull_request"` with an unset PR base variable (unsynced client workflows and existing tests), a mismatched checkout, or an event base older than a default-branch commit the branch already merged.
   `plans/FORGE-PRTESTS-1.md:35` directs `SELECT` to pass the pull request event's base from the generated workflow to `forge test --change` and "compare it with the checkout for that run", while keeping `merge_group`'s explicit base and validation (`src/forge/fasttest.py:385-393`).
   Three normal cases are left unpinned: existing callers (`tests/test_testplace_workflow.py:335-352`, `tests/test_land_client_main_red.py:166`) and client repos that upgrade Forge before re-syncing `.github/workflows/forge.yml` run `forge test --change` under `GITHUB_EVENT_NAME="pull_request"` without a new PR base variable (while `tests/test_pr_shared_inputs.py:83-113` sets `BASE_SHA`), so refusing an empty PR base like `merge_group` breaks them; unlike `merge_group` (`src/forge/fasttest.py:388-391`, tested at `tests/test_testplace_workflow.py:169-175`), no refusal message, fallback rule, or test is named when a provided PR base is malformed or not an ancestor of `HEAD`; and as `src/forge/prcheck.py:1054-1060` (`_review_base`) documents, GitHub's `pull_request` event base can lag behind a default-branch commit the branch already merged, in which case diffing from the older event base pulls intervening default-branch changes into selection.
   Pin the PR-base variable handling for unset, malformed/non-ancestor (including its refusal message or fallback), and older-than-merged-default-branch bases, and cover those paths in `tests/test_pr_test_rerun.py::test_2_pull_request_rerun_selects_again_after_main_moves`.
   Gain 4, Work 2, Harm 3

3. Advisory: `SELECT`'s `Tests` cell omits `tests/test_upgrade_to_installed_release.py`, and neither existing test there verifies upgrading an older workflow to the new PR base
   Raise: Test
   `plans/FORGE-PRTESTS-1.md:39` asks `SELECT` to "Use the installed-release upgrade test and check the synced workflow matches a fresh setup for the same CI settings", yet `tests/test_upgrade_to_installed_release.py` is absent from `SELECT`'s `Scope` and `Tests` cells (`plans/FORGE-PRTESTS-1.md:46`).
   In `tests/test_upgrade_to_installed_release.py:88-118, 177-179`, `test_2_earlier_starter_repos_upgrade_and_sync_with_the_installed_ui_wheel` initializes from the current release's `_fresh_client` (so `.github/workflows/forge.yml` already has the new workflow before the upgrade), while `test_1_upgrade_to_installed_release_continues_during_runs` (`tests/test_upgrade_to_installed_release.py:290-296`) upgrades from `v1.0.0` but only checks `"pull_request_target:" not in tests_workflow` and `"  merge_group:" in tests_workflow`.
   Add `tests/test_upgrade_to_installed_release.py` to `SELECT`'s `Tests` cell (or extend `test_1` to assert the synced workflow matches fresh setup / includes the new PR base setting).
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
