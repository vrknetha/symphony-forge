# Keep client CI setup through Forge upgrades

1 part · Risks: an upgrade can pause for a manual move · New moving parts: a CI setup file and a YAML parser

## What changes for you

- New and adopted CI repos get a documented, client-owned `.forge/ci-setup.yml` file for steps that run before pull request and full-suite tests. (Source: the owner's CI setup request, 10 Dec 2026.)
- Existing CI repos get the same setup on upgrade. Forge moves hand-added setup steps there before regenerating the workflow, or stops if it cannot move them safely. (Source: the owner's CI setup request, 10 Dec 2026.)

Design: none (the change adds a CI setup file and uses the existing commands and test jobs).

## Why

Upgrade runs sync, which regenerates the CI workflow from Forge settings and silently drops setup steps added directly to the workflow. In the reported upgrade, both test jobs lost the Terraform install step and failed.

Today, teams have to save these steps before upgrading and reapply them to the generated workflow after sync.

## Done when

1. **A new or adopted CI repo can add a setup step in the supported place and see it run before tests in both jobs.**
2. **Upgrading a repo with hand-added Terraform setup moves the steps to the supported place, and both test jobs still run them before tests after a later sync.**
3. **If Forge cannot move a step safely, the upgrade stops before overwriting the workflow and names the job and step that need attention.**

## Risks

An upgrade can pause if Forge cannot verify where a hand-added step belongs. Forge leaves the workflow and any saved setup intact so the maintainer can move the step and retry. A successful move is recorded in the upgrade commit and can be reverted with it.

## For the builders

### Done-when details

1. Render `.forge/ci-setup.yml` through the same path used by init, adoption and sync. The optional file
   accepts ordered GitHub Actions steps under `all`, `tests` and `full-suite`. Run `all` before any
   job-specific steps. An absent file keeps the stock workflow. Insert the steps after Forge's runner
   and tool setup and before the first test command in each enabled, Forge-managed test job. Honor
   the pull request job's existing skip when it reuses test results, including in the merge queue,
   and preserve each step's condition. Keep setup out of the review workflow and externally managed
   full-suite jobs. Use the setup file from the candidate commit or index when Forge checks generated
   files against a pull request or a staged change. Document one shared example and the job-specific
   option. In one test with fresh and adopted CI repos, run a harmless setup step and the test
   command from each emitted job, and have each test command require its own setup marker.

2. Make the target release's `forge sync` inspect the existing generated test workflow before
   writing it during an upgrade. Skip the comparison when there is no old workflow or when the
   workflow already matches the expected generated result. If the current renderer cannot establish
   the old stock output, use the previous pinned release's renderer with the pre-upgrade settings
   and repo inputs, without writing files. Move only added standalone setup steps before the first
   test command in `tests` or `full-suite` whose order and behavior can be preserved at the new
   insertion point. Keep each job's step order, action inputs, environment and conditions. Check both
   jobs before saving anything, then render from the saved setup. Run a real Forge upgrade from a
   prior release workflow with Terraform steps in both jobs. Check the setup file and workflow on
   the upgrade branch, then run sync again and check each step appears once before its test.

3. Refuse before writing the workflow or setup file if Forge cannot verify the old stock workflow,
   would lose a workflow behavior, or cannot reconcile the move with an existing setup file.
   Examples include a modified built-in step, a step that depends on its old position, and an
   unsupported job edit. Identify the job and step by name, ID or position where possible. If the
   comparison cannot start, name the workflow and why. Tell the maintainer how to move the setup
   and retry without printing step commands or values. Run a real upgrade with a movable step in
   one job and a modified built-in step in the other. Verify the refusal names the modified step,
   both files are byte-for-byte unchanged, and the upgrade does not commit or go to review.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| KEEP-SETUP | Keep test setup through sync and upgrade | One client-owned setup file for both test jobs, with a safe move on upgrade | 1, 2, 3 | `src/forge/ci_setup.py`, `src/forge/prcheck.py`, `src/forge/sync.py`, `pyproject.toml`, `uv.lock`, `src/forge/templates/brief.md`, `src/forge/templates/adopt-reference.md`, `.claude/skills/forge/adopt-reference.md`, `.codex/skills/forge/adopt-reference.md`, `tests/test_testplace_workflow.py`, `tests/test_ci_setup_upgrade.py` | `test_ci_setup_runs_before_both_test_jobs`, `test_upgrade_keeps_terraform_setup_after_sync`, `test_upgrade_refuses_unsafe_setup_without_writing` | FORGE-PRTEST-1/SHARED-INPUTS, FORGE-SLACK-1/PROVE | Yes | |

New moving parts: optional `.forge/ci-setup.yml` for items 1 and 2, and PyYAML for reading setup and comparing workflows as data for items 1–3.

## Notes

- The Terraform incident is one example of the broader known issue recorded under “Upgrade drops hand edits in generated files.” This part covers setup in the two generated test jobs. [Forge v1.2.47 release notes](../src/forge/release-notes/v1.2.47.md)
- Keep one task because the new setup and the upgrade use the same reader, render points and validation. Wait for the shared pull request inputs before changing `prcheck.py` and for the Slack work before changing the dependency manifest and lockfile. Put the usage and retry instructions in the adoption reference shipped to both hosts and the builder brief. Use the upgrade and adoption test helpers as they stand.
- Reuse the existing branch and upgrade commit. The prior release comparison can use the isolated release invocation pattern in `close.py`. Keep the check out of the pure workflow renderer so pull request validation does not launch an old release. Parse workflow YAML as data and report ambiguous input before any write. The retry guide explains how to save the edits and restore a stock workflow if the old release is unavailable.
- Keep the change within about 400 lines outside tests and docs. Run the three named workflow tests and the existing upgrade and CI workflow tests for the affected paths.

- 10 Dec 2026: a second client repo hit the same problem. Upgrading reset forge.yml and removed hand-added pull request review steps, so pull requests could not merge on their own until someone noticed and restored them. The fix must cover any hand-added step or job in the generated workflow, not only tool setup steps.
