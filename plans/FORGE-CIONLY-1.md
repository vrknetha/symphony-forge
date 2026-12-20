# Run client change tests once in CI

3 parts · Risks: some screen reviews wait for the required CI test check · New moving parts: none

## What changes for you

- New, adopted, and upgraded client repos that test in CI tell builders to leave the required change tests to pull request CI. (Source: the owner’s story draft, 8 December 2026.)
- Forge points out conflicting client-owned instructions and tells maintainers what to change. (Source: the owner’s story draft, 8 December 2026.)
- Reviewers get screenshots when Forge’s required pull request CI test run produces them for the commit under review. (Source: the owner’s story draft, 8 December 2026.)

Design: none (Forge updates its instructions and gathers evidence within the existing review steps, with no new screen or manual step on the normal path)

## Why

Forge skips its own laptop test run in CI-test repos, but client instructions can still require the same tests before each hand-back. Forge’s browser guidance also asks builders to run tests locally to produce review screenshots.

## Done when

1. **Init, adoption, and upgrade deliver the CI-only rule to client repos that test in CI.**
2. **Forge reports the file and line of a conflicting instruction outside its managed block and tells the maintainer how to revise it.**
3. **When Forge’s required pull request CI test run produces screenshots for a screen change, the reviewer gets them without a laptop run. The required CI tests must pass before merge whether or not the run produces screenshots.**
4. **This ships after v1.2.59.**

## Risks

Screen reviews that use Forge’s required CI test job wait for that job to finish. If the test run has no matching screenshots, review goes ahead without them. Screenshots use test data and stay in the pull request repository’s CI storage.

## For the builders

### Done-when details

1. Use the existing test-place rule to render a CI-only instruction inside the managed `AGENTS.md` block. It tells builders to leave required change tests to the pull request and keeps focused debugging and existing lint and type-check rules. Use the same writer for new init, live adoption and the new release’s sync during `forge upgrade`. Keep client text outside the managed block and keep local-test guidance for clients that chose local tests. Preserve the sample-prototype walkthrough. Extend the existing command tests to observe the instruction after new init, adoption and an installed-release upgrade, with a local-mode control and coverage for older clients whose test place is inferred from their checks.

2. In that same write path, report clear requirements to run the same required change tests locally before a commit, push or builder hand-back. Use the configured test command and usual test commands (such as `forge test`, `npm test` and `pytest`) where the instruction makes them mandatory locally. Scan client-owned text in root `AGENTS.md`, `.claude/CLAUDE.md` and tracked nested `AGENTS.md` and `CLAUDE.md` in the repo. Report the effective file and line after the existing root `CLAUDE.md` migration. Skip Forge-managed blocks, comments, examples and optional debugging. Each warning names the line and tells the maintainer to leave the required run to pull request CI. Preserve client text and let init, adoption and sync complete. Exercise the warning through real adoption with migrated text and check that optional text and the managed block cause no warning.

3. **Upload.** When the existing Forge-managed client pull request test command passes, upload any `.forge/screens/*.png` files it produced with `checkScreen`. Use a separate `forge-screens-<pr>-<head>-<base>-<attempt>-<group>` artifact for each group that produced images. Take the PR number, head and base from the `pull_request` event and the attempt from the workflow run. A group without images or one that reuses prior test proof uploads nothing. The builder brief and testing guide keep render checks in the browser tests the repo already runs and leave the required tests to CI. Keep the existing `fast_test`, full-suite, local-test and sample-prototype rules. Use only test data in images. Prove the upload contract with a hosted pull request on a fresh client fixture whose configured required command already runs the screen check. [GitHub’s pull request event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#how-the-merge-branch-affects-your-workflow), [GitHub’s artifact upload action](https://github.com/actions/upload-artifact)

   **Review.** For a CI-test client with a new model review of a screen change, use the existing screen-path rules, including detected adopted app roots. Take the early publish and wait path only when the Forge-managed pull request workflow has the upload step and the effective required checks include `tests`. Push the reconciled review commit and open a draft or reuse its pull request. In the existing check waiter, limit the early wait and its recovery to the `tests` result and its group jobs from the same Forge-managed pull request workflow run. Match the aggregate check to the workflow run by its check suite, and use that run’s group jobs even when another workflow reports a similarly named check. Exclude `forge-pr-check` and all other checks and statuses from this wait, including retry decisions. Use the existing red-check refusal for a failed `tests` check so `forge land` handles the failure through its usual recovery. Keep the final all-checks wait and review gate, including `forge-pr-check`, and reuse an already-started test run on retry. Clients without the managed upload path keep their existing review and publish order.

   Read screenshots only from the successful run and attempt behind that `tests` result in the PR repository. Match the artifact name to the selected PR’s number, `headRefOid` and `baseRefOid` from GitHub, using the same PR lookup for head and base. The head must be the commit under review, and the upload’s base must match GitHub’s PR base. A local merge base, a fetched default branch tip or a screenshot from a parent commit cannot supply evidence. Read only PNG files into the temporary review checkout and give the same files to local and remote reviewers. When matching screenshots are unavailable, including an expired upload, a passing run that produces none or a run against an older base, continue the review without images. In CI mode, skip laptop screenshot pickup. Keep the existing test proof reuse for review-only follow-up commits. [GitHub CLI pull request fields](https://cli.github.com/manual/gh_pr_view), [run artifact API](https://docs.github.com/en/rest/actions/artifacts#list-workflow-run-artifacts)

   Prove the path through `forge close` on a fresh client with grouped tests. Check the draft, the pushed head and the exact screenshot bytes the reviewer receives when the PR base differs from both local base candidates. Give the fixture an earlier attempt, a laptop screenshot and a similarly named job from another workflow. Exercise a repair round with red `forge-pr-check` alongside green `tests`, and check that the review runs while the final gate still requires green checks. Show that a red `tests` result reaches `forge land`’s existing repair path. Run the passing case without a screenshot upload, as with the default starter command, and show that review can still reach Ready. Reuse the existing tests for proof reuse and for the final gate.

4. Hold approval until `origin` has the `v1.2.59` tag. Each part must include pre-merge proof that the published tag exists and that its cut commit excludes the part. The release coordinator verifies that the first release containing the story follows v1.2.59 and records that order in the normal release proof.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RULES | Keep required change tests in CI | Ships the managed client rule and points maintainers to conflicting lines in their own instructions | 1, 2, 4 | `src/forge/githooks.py`, `src/forge/sync.py`, `src/forge/templates/adapters/AGENTS.md`, `tests/test_init_ships_playwright_rules.py`, `tests/test_adoption_runs_tests_in_ci.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_init_ships_playwright_rules.py::test_1_init_ships_playwright_rules`, `tests/test_adoption_runs_tests_in_ci.py::test_1_adoption_with_actions_enables_tests`, `tests/test_adoption_runs_tests_in_ci.py::test_3_adoption_warns_about_required_local_tests`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`, release-order check | FORGE-SOURCES-1/GUIDE | yes | |
| SCREENS-UPLOAD | Save screenshots from the required CI test run | Uploads existing render screenshots and documents the artifact names and when images are available | 3, 4 | `src/forge/prcheck.py`, `src/forge/templates/brief.md`, `src/forge/templates/conventions/testing.md`, `src/forge/templates/close-reference.md` | Hosted screen proof, release-order check | FORGE-PRTEST-1/SHARED-INPUTS, FORGE-SOURCES-1/GUIDE | yes | |
| SCREENS-REVIEW | Bring CI screenshots into review | Supplies matching screenshots to reviewers and keeps the required merge checks | 3, 4 | `src/forge/checks.py`, `src/forge/close.py`, `src/forge/review.py`, `src/forge/review_screens.py`, `src/forge/ui_checks.py`, `tests/test_ci_review_screens.py` | `tests/test_ci_review_screens.py::test_1_close_reviews_screens_from_required_ci`, `tests/test_ci_review_screens.py::test_2_land_uses_existing_recovery_for_failed_screen_ci`, `tests/test_review_record_reuses_parent_tests.py::test_2_tests_workflow_reuses_only_a_review_record_on_a_tested_parent`, `tests/test_close_overlaps_review_and_ci.py::test_1_close_publishes_after_review_and_ready_needs_both`, release-order check | SCREENS-UPLOAD, FORGE-PRTEST-1/MAIN-REPAIR | yes | |

New moving parts: none

## Notes

- `RULES` waits for `GUIDE` to finish with the sync writer and installed-release test. `SCREENS-UPLOAD` waits for `GUIDE` to finish with the builder brief and for `SHARED-INPUTS` to finish with the workflow renderer. The upload step is for client workflows, so the tracked Forge-source workflow and selector keep their existing owner. The builder brief and close guide document the screenshot behavior that `SCREENS-REVIEW` enables. Leave the shared skill and its generated copies with their current owners.
- Keep screenshot download and validation in the review path’s small helper. `close.py` is already at the 1,200-line ceiling, so make room by moving the review preparation the change replaces. Reuse the existing GitHub connection, check readers, wait limits and review copy path. Keep upload and download evidence in the existing test run and temporary review folder.
- Keep local and sample clients, app code, default test selection, and nightly and merge-queue checks on their existing paths. The warning is a prompt to edit the named instruction, with prose outside supported agent files and dynamically generated instructions outside its scope.

### Out of scope

- Adding browser steps to the default starter pull request commands, upgrading existing starter test scripts to run browsers in pull request CI, and collecting screenshots from custom CI checks.

### Choices made while answering notes

- Use the existing Forge-managed `tests` job because the deferred cases would expand the test flow. Proceed when that job passes without matching screenshots so default starters and adopted clients can still close screen changes in CI without a laptop run or a rerun for images.
- Use one artifact per group and attempt so parallel jobs can upload independently and close can pick the successful attempt. Match screenshots to GitHub’s PR head and base because local refs can lag or lead CI’s base. Keep test proof reuse for review-only commits and skip parent and laptop screenshots because neither proves what the selected CI run rendered for the reviewed head.
- Limit the early wait to the managed `tests` workflow and use the existing red-check refusal. The review must run before `forge-pr-check` can pass, and `forge land` already sends red tests through recovery. The final gate still requires review and all checks.
- Hold approval for the published v1.2.59 tag and require release-order proof on every part, including `RULES`, because the runner can merge each ready part on its own.
- Split upload and review so each fits the task size limit. Upload pins and proves the artifact format first. Review waits for upload and for `MAIN-REPAIR` to finish changing the shared review module.
