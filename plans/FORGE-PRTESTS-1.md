# Run only related tests on pull requests

2 parts · Risks: selected tests can miss indirect failures until the nightly run · New moving parts: one maintainer script

## What changes for you

- Pull request checks run tests related to the changed paths plus the always-run list, including when the default branch moves and checks rerun. (Source: the owner’s request, 8 December 2026.)
- The full suite runs nightly on the default branch and at the release cut, which can reuse a passing nightly result for the exact cut commit. (Source: the owner’s request, 8 December 2026.)

Design: none (this changes which tests the existing checks run and which evidence the existing release cut uses)

## Why

Forge runs the full suite when it cannot use the release test map. On 8 December, every Forge pull request ran all six groups and took about 31 minutes against a 10-minute budget. Three default-branch moves added 92 minutes for one item.

## Done when

1. **With a missing or stale map, a new file, or a change the map cannot classify, a pull request runs the changed-path selection and always-run tests instead of the full suite. Its check log says why the map could not be used.**
2. **After the default branch moves, the rerun applies the same rule to the updated pull request.**
3. **The release cut publishes the test map and can reuse a passing nightly full-suite result for the exact cut commit.**
4. **New client repositories receive the workflow and selection rules at setup, and existing clients receive them on upgrade.**

## Risks

Risks: changed-path selection can miss a test that reaches the change indirectly. The always-run list covers known cases, and the nightly full run covers the rest. Incomplete trace files can delay a release until a passing run supplies them.

## For the builders

### Done-when details

1. Keep function-level selection when the release map applies. When the map is missing, unreadable, from the wrong release, cannot classify a change, or disagrees with pytest's collection, log the reason and reuse the existing related-path picker. Use the pull request's checked base for this fallback, including for new files. Honor `test_select` in Forge itself and in clients. With `small`, pick changed tests and workflow readers. With `related`, also include the existing import, file-relative and `conftest.py` matches. In both modes add both always-run sources and named proof tests. Give pytest-split the full collection before filtering each group's tests, so a fallback group keeps the same shard boundaries as a mapped group. Treat a group with no selected tests as a successful empty group and preserve failures from selected tests. Keep the separate shared-input rule from `FORGE-PRTEST-1/SHARED-INPUTS`, which deliberately runs the affected suites when its own path rules match.

   Replace the grouped unsafe-map test's full-suite expectations with test receipts and a reason in the check output. Exercise a missing map, a stale map including a collection mismatch, a new file and an unclassified change. In related mode assert each case runs related, always-run and proof tests and skips an unrelated test. Repeat the missing-map case in the same Forge source fixture with `test_select = "small"`. Verify changed tests, workflow readers, both always-run sources and proof tests run while an import-only match and the unrelated test stay out. Keep the existing valid-map test as the control. For mixed map availability, also check stable shard assignment and that always-run tests run once across the groups.

2. Set `BASE_SHA` from the pull request event on the generated `forge test --change` step. Only use it for pull requests. Accept a 40-character lowercase hexadecimal commit that is an ancestor of the checked-out HEAD. If unset or empty, keep the existing comparison against the merge base of HEAD and the remote default branch. If malformed, unknown or outside HEAD's history, log why and use that same comparison. Keep the existing fetch instruction if the fallback needs a missing remote branch. With a valid event base, use the remote merge base only if it descends from the event base. Otherwise keep the event base, including when the remote ref is unavailable. Keep the merge queue's explicit base and its validation. A check for a newly updated pull request must recompute selection on the new checkout. Keep recorded-result reuse for a qualifying unchanged tree, with the existing base and proof checks. In the workflow test, advance the default branch and check a new pull request merge checkout with no usable map. Verify the rerun executes the selected and always-run tests against the new tree, surfaces a selected test's failure and leaves the unrelated test out. Reuse that history in the rerun test for unset, empty, malformed, unknown, non-ancestor and older merged bases. Check the fallback warning for invalid values and verify an intervening default-branch edit never selects its test. Also check a valid base works without the remote ref.

3. For Forge's package release, replace the manual run lookup, download and map assembly with one checked command in the existing cut instructions. Read the successful `forge-full-suite` status on the exact cut commit, check that its linked Linux workflow run passed on that commit, and use that run's trace files with the existing map combiner. The passing run can be nightly or a manually started full run on the default branch. Refuse to produce the release asset from a failed, different-commit or incomplete run. Prepare the asset before tagging and attach it to the GitHub release using the existing publication command. Keep the existing full-run, notes and tag checks. Exercise the documented preparation and publication commands with GitHub calls stubbed at the command boundary. Verify the exact passing nightly run supplies the uploaded map without starting a second run, and that wrong or incomplete evidence prevents publication. Confirm the asset is downloadable at the next normal release cut.

4. Ship the generated workflow through setup, including adoption, and through the existing upgrade and sync path. A GitHub CI client gets event-based changed-path selection and its always-run tests without needing a Forge release map. Keep client settings for custom commands, small selection and local checks. Update the canonical Forge guide where it describes CI test selection. Extend the existing fresh-client workflow test to run the generated check and verify related and always-run receipts, an unrelated test excluded, and the existing lint step. Extend the existing upgrade from v1.0.0 to check the synced test step receives the same pull request base as a fresh setup with matching CI settings.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RELEASE | Publish the release test map | The cut uses a passing full run for the exact commit and publishes its map. | 3 | `scripts/prepare_release_map.py`, `docs/guide.md`, `tests/test_release_cut_map.py` | `tests/test_release_cut_map.py::test_3_release_cut_publishes_the_exact_map` | | Yes | |
| SELECT | Run related tests on pull requests | The required check uses related tests when it cannot use the map, applies the same rule on reruns, and ships through setup and upgrade. | 1, 2, 4 | `src/forge/fasttest.py`, `src/forge/function_selection.py`, `src/forge/prcheck.py`, `.github/workflows/forge.yml`, `src/forge/templates/skill.md`, `tests/test_function_selection.py`, `tests/test_pr_test_rerun.py`, `tests/test_testplace_workflow.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_function_selection.py::test_3_pull_request_selects_related_tests_when_the_map_is_unusable`, `tests/test_pr_test_rerun.py::test_2_pull_request_rerun_selects_again_after_main_moves`, `tests/test_testplace_workflow.py::test_1_ci_workflow_installs_the_pin_and_runs_change_tests`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` | `FORGE-PRTEST-1/SHARED-INPUTS`, `FORGE-SOURCES-1/GUIDE` | Yes | |

New moving parts: `scripts/prepare_release_map.py` prepares the release asset from an existing passing full run for Done when 3.

## Notes

RELEASE needs about two hand-edited production files (script and guide). SELECT needs about four (three Python modules and the guide template). The tracked workflow is generated. Aim for under 250 new test lines per part by sharing the release stub, grouped selection fixture and rerun history and extending the existing setup and upgrade checks.

### Choices made while answering notes

- Keep Forge's small selection when the map fails. Forcing broader import matches on central files could bring back near-full runs. Keep the separate shared-input rule because it covers changes that affect whole suites.
- Use the existing default-branch comparison when older workflows omit the base so upgrades work before sync. Warn and use that comparison for invalid values so a bad event cannot silently choose the wrong diff.
- Advance a valid base only to a newer default-branch commit already in the checkout. This excludes changes already merged without counting later remote changes or requiring a remote ref for a valid event.
- Check the test step in the upgrade from v1.0.0 because a fixture created with today's workflow cannot prove sync adds the base.

### Delivery and checks

- RELEASE can start independently. SELECT builds on the shared-input decision and the single source guide. SHARED-INPUTS owns the shared-path classifier and its generated copy. GUIDE owns the guide layout and generated entries, and VIEW owns the terminal instructions. SELECT edits only the CI test-selection guidance and regenerates the tracked workflow from its generator after its prerequisites merge. The state move and test setup cleanup own their existing files.
- The release map is for Forge's own CI. Client release-branch checks, local test selection and lint and type checks keep their existing behavior. New and upgraded clients on GitHub CI receive the same generated pull request rules for the same settings.
- Run both Forge rule checks in each builder round: `tests/test_rules.py::test_4_one_test_per_rule` and `tests/test_rules.py::test_5_forge_stays_small`. Also run the existing release-map and nightly result tests for RELEASE, and the existing shared-input, small-selection, merge-queue and installed-release upgrade tests for SELECT.
