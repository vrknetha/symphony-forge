# Run client change tests once in CI

2 parts · Risks: screen reviews wait for screenshots from CI · New moving parts: none

## What changes for you

- New, adopted, and upgraded client repos that test in CI tell builders to leave the required change tests to pull request CI. (Source: the owner’s story draft, 8 December 2026.)
- Forge points out conflicting client-owned instructions and tells maintainers what to change. (Source: the owner’s story draft, 8 December 2026.)
- Reviewers get screenshots from the required pull request CI run for the commit under review. (Source: the owner’s story draft, 8 December 2026.)

Design: none (Forge updates its instructions and gathers evidence within the existing review steps, with no new screen or manual step on the normal path)

## Why

Forge skips its own laptop test run in CI-test repos, but client instructions can still require the same tests before each hand-back. Forge’s browser guidance also asks builders to run tests locally to produce review screenshots.

## Done when

1. **Init, adoption, and upgrade deliver the CI-only rule to client repos that test in CI.**
2. **Forge reports the file and line of a conflicting instruction outside its managed block and tells the maintainer how to revise it.**
3. **A screen change gets review screenshots from its required CI run without a laptop run, and the same CI tests must pass before merge.**
4. **This ships after v1.2.59.**

## Risks

Screen reviews wait for the required CI run to produce screenshots. If the run passes but the screenshots are missing or have expired, Forge tells the maintainer how to get a fresh copy. Screenshots use test data and stay in the pull request repository’s CI storage.

## For the builders

### Done-when details

1. Use the existing test-place rule to render a CI-only instruction inside the managed `AGENTS.md` block. It tells builders to leave required change tests to the pull request and keeps focused debugging and existing lint and type-check rules. Use the same writer for new init, live adoption and the new release’s sync during `forge upgrade`. Keep client text outside the managed block and keep local-test guidance for clients that chose local tests. Preserve the sample-prototype walkthrough. Extend the existing command tests to observe the instruction after new init, adoption and an installed-release upgrade, with a local-mode control and coverage for older clients whose test place is inferred from their checks.

2. In that same write path, report clear requirements to run the same required change tests locally before a commit, push or builder hand-back. Use the configured test command and usual test commands (such as `forge test`, `npm test` and `pytest`) where the instruction makes them mandatory locally. Scan client-owned text in root `AGENTS.md`, `.claude/CLAUDE.md` and tracked nested `AGENTS.md` and `CLAUDE.md` in the repo. Report the effective file and line after the existing root `CLAUDE.md` migration. Skip Forge-managed blocks, comments, examples and optional debugging. Each warning names the line and tells the maintainer to leave the required run to pull request CI. Preserve client text and let init, adoption and sync complete. Exercise the warning through real adoption with migrated text and check that optional text and the managed block cause no warning.

3. Reuse `checkScreen` and the existing required pull request test command. The shipped brief and testing guide tell CI-test builders to include the changed screen’s render check in the browser tests that the required pull request run executes. Keep local-test and sample-prototype instructions for those modes. For Forge-managed client CI, the existing test jobs upload `.forge/screens/*.png` after a successful execution of the test command. Use a distinct artifact for each test group and run attempt, identified by pull request number, head and base. A group without images or a run reusing earlier test proof uploads nothing. Document the same upload and naming contract for a client that supplies its own required GitHub Actions browser check. Use only test data in images. [GitHub’s artifact upload action](https://github.com/actions/upload-artifact)

   For a client CI screen change that needs a new model review, reuse the existing screen-path rules and cover adopted app roots that Forge already detects. Push the reconciled review commit and open a draft or reuse the existing pull request before starting the review. Wait for the test check that supplies the images and confirm it is required by the client’s settings. Leave waiting for and retrying `forge-pr-check` to the existing final check because it depends on the review. Read the artifacts from the successful run and attempt for the same repository, pull request, head and base. Use the pull request head from the event to identify the commit under review, since CI tests GitHub’s merge result. For a retry after Forge has pushed only its own records, use the original code commit’s images only when the existing test proof accepts that commit for the same base. Accept only PNG files into the existing temporary review checkout and give those same files to local and remote reviewers. On retry, close reuses an already-started run. If the required run fails, point to that run. If CI passed but the matching images are missing, point to the upload step and tell the maintainer to rerun all jobs in that workflow. In CI mode, suppress laptop screenshot pickup. Keep the current review and publish order for changes that do not require CI screenshots. [GitHub’s pull request event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#how-the-merge-branch-affects-your-workflow) and [run artifact API](https://docs.github.com/en/rest/actions/artifacts#list-workflow-run-artifacts)

   Prove the screen journey through `forge close` on a fresh client. Observe the exact pushed head, the draft, and the screenshot bytes the reviewer receives from the required run. Seed a newer laptop screenshot and an artifact from another revision or attempt to prove neither supplies evidence. Show that failure or missing current images cannot reach Ready, and that the normal gate still requires both tests and review. Keep the existing test proof reuse on review-only follow-up commits, including failure propagation, so saving the review does not start the browser tests again for the same code and base. Demonstrate the generated upload step with a screen fixture in a GitHub pull request before claiming hosted proof.

4. Keep both parts out of the v1.2.59 cut. Before either part lands, confirm the v1.2.59 cut commit is fixed. The release coordinator verifies that the first release containing the story follows v1.2.59 and records that order in the normal release proof.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RULES | Keep required change tests in CI | Ships the managed client rule and points maintainers to conflicting lines in their own instructions | 1, 2 | `src/forge/githooks.py`, `src/forge/sync.py`, `src/forge/templates/adapters/AGENTS.md`, `tests/test_init_ships_playwright_rules.py`, `tests/test_adoption_runs_tests_in_ci.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_init_ships_playwright_rules.py::test_1_init_ships_playwright_rules`, `tests/test_adoption_runs_tests_in_ci.py::test_1_adoption_with_actions_enables_tests`, `tests/test_adoption_runs_tests_in_ci.py::test_3_adoption_warns_about_required_local_tests`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` | FORGE-SOURCES-1/GUIDE | yes | |
| SCREENS | Bring CI screenshots into review | Brings screenshots from the required test run into close and keeps the required merge checks | 3, 4 | `src/forge/prcheck.py`, `src/forge/close.py`, `src/forge/review.py`, `src/forge/review_screens.py`, `src/forge/ui_checks.py`, `src/forge/templates/brief.md`, `src/forge/templates/conventions/testing.md`, `src/forge/templates/close-reference.md`, `tests/test_ci_review_screens.py` | `tests/test_ci_review_screens.py::test_1_close_reviews_screens_from_required_ci`, `tests/test_review_record_reuses_parent_tests.py::test_2_tests_workflow_reuses_only_a_review_record_on_a_tested_parent`, `tests/test_close_overlaps_review_and_ci.py::test_1_close_publishes_after_review_and_ready_needs_both`, hosted screen proof, release-order check | FORGE-PRTEST-1/SHARED-INPUTS, FORGE-SOURCES-1/GUIDE | yes | |

New moving parts: none

## Notes

- `RULES` waits for `GUIDE` to finish with the sync writer and installed-release test. `SCREENS` waits for `GUIDE` to finish with the builder brief and for `SHARED-INPUTS` to finish with the workflow renderer. The two parts have separate paths. The upload step is for client workflows, so the tracked Forge-source workflow and selector keep their existing owner. The change to the builder brief supplies the matching guide for the new close behavior. Leave the shared skill and its generated copies with their current owners.
- Keep screenshot download and validation in the review path’s small helper. `close.py` is already at the 1,200-line ceiling, so make room by moving the review preparation the change replaces. Reuse the existing GitHub connection, check readers, wait limits and review copy path. Keep upload and download evidence in the existing test run and temporary review folder.
- Keep local and sample clients, app code, default test selection, and nightly and merge-queue checks on their existing paths. For an adopted app with browser tests outside Forge’s generated test job, the brief and close guide show how to use the artifact contract with its existing required check. The warning is a prompt to edit the named instruction, with prose outside supported agent files and dynamically generated instructions outside its scope.
