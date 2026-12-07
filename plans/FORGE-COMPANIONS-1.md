# Install optional Forge features on demand

3 parts · Risks: first download and release coordination · New moving parts: three companion packages, a shared loader, and a release check

## What changes for you

- Teams get a smaller core install and keep using the same commands for app starters, feature generation, UI skills, and AWS provisioning.
- Existing TypeScript and Python starter repos upgrade without manual setup.

Design: none (the same commands and setup steps still apply, and there are no new screens)

## Why

Every Forge install carries these capabilities, and Git history records repeated starter check failures on the default branch. A broad count that includes all bundled skills came to about 65% of tracked package bytes. The named components account for about 59% of the compressed file contents in the v1.2.58 release wheel.

## Done when

1. **First, measure the named components in the released wheel and record which recent starter failures affected core checks or release checks.**
2. **A clean core install runs the story and fix workflows without companions. The existing optional commands install compatible companions through uv on first use and load them through Python entry points.**
3. **New and adopted repos keep their current setup behavior, and existing TypeScript and Python starter repos upgrade and sync while preserving their app files and settings.**
4. **Companion checks run separately from core checks, and release checks still verify that core and companions work together.**

## Risks

- The first use of each companion needs access to the package index or a warm local cache. If Forge cannot load a compatible companion, it reports the problem before writing app or setup files or making AWS changes.
- The three matching companion packages must be available on PyPI before the new core version is published. Keep the existing version available if any companion or release check fails. Existing client upgrades continue to use their normal fix and pull request.

## For the builders

### Done-when details

1. Use the published [symphony-forge v1.2.58 wheel](https://pypi.org/project/symphony-forge/1.2.58/#files) as the baseline before editing code. The downloaded archive is 2,974,272 bytes and its SHA-256 is `cc968c615ec3bce64fddb737b1e8670df999d3f37fd84c1109b9760c8a7a6478`. Reproduce the table with `unzip -lv` by assigning each member once and summing its Length and Size columns. Sum every member for the totals. Archive headers and the central directory account for the difference from the download size.

   | Component | Wheel member paths | Uncompressed bytes | Compressed bytes |
   |---|---|---:|---:|
   | TypeScript starter | `forge/templates/starter/` | 1,035,835 | 310,033 |
   | Python starter | `forge/templates/starter-python/` | 990,364 | 283,757 |
   | Feature generation | `forge/feature.py`, `forge/feature_*.py` except `feature_remove.py`, and `forge/templates/feature/` | 216,170 | 50,377 |
   | UI skills | `forge/design_skills.py` and the skill directories selected by `design_skills.required` at the release tag, including the web, Expo and Swift variants | 2,630,299 | 1,025,417 |
   | AWS provisioning | `forge/aws.py` and `forge/templates/aws/` | 65,905 | 16,941 |
   | Named components | | 4,938,573 (58.8%) | 1,686,525 (59.4%) |
   | Whole wheel, members only | | 8,392,079 | 2,841,476 |

   Use the fixing commits to classify failures. The TypeScript and Python shared-state check failed in the Linux full suite for v1.2.55, where a green result was required for release. Later, generated TypeScript feature lint failed in scheduled Starter smoke, and v1.2.57 shipped with that issue. A React money check failed in that same separate workflow, and the fix records that it blocked the v1.2.58 cut. The scheduled Python permissions run that hit a Docker Hub rate limit stopped before running the app check. [Linux full-suite run](https://github.com/vrknetha/symphony-forge/actions/runs/46633189443), [feature lint fix](https://github.com/vrknetha/symphony-forge/commit/e0748619e), [React money fix](https://github.com/vrknetha/symphony-forge/commit/a21b6728d), [Docker rate-limit fix](https://github.com/vrknetha/symphony-forge/commit/6616b3971).

2. Keep the CLI routes, help, argument and pin checks, and `forge task feature-check` in core. Use three wheels named `symphony-forge-starters`, `symphony-forge-ui`, and `symphony-forge-aws`. Use one version source for all four wheels and package optional files from their tracked sources with Hatch. Keep the companion import namespaces separate from `forge`, with paths relative to each package for its assets. Put both starter trees and the feature generator in one wheel because feature generation uses both trees. Keep shared Forge skills, rules, UI skill selection and the UI-check command in core. Preserve licenses and notices. Inspect the built archives to confirm the payloads are absent from core and present only in their owning wheels.

   Use the Forge process's version and a fixed package name for each companion. Resolve the companion only from the matching installed distribution's `symphony_forge.companions` entry point. Install with uv into a private, versioned user-cache target outside the repo and the active Forge environment. Use a temporary install target and make it reusable once the exact distribution and entry point have been checked. Reuse the same copy on later calls. Keep the existing editable checkout path working by using the same tracked payload directly in source runs. Require the entry-point path in wheel tests. Give a retryable refusal when installation or loading fails, with no repo or cloud changes. Old pins keep using their own release and can coexist with a newer cached companion.

   From a built wheel and an empty cache outside the source checkout, run help and version, then take a story task and a small fix through close in a configured client repo with the companion index unavailable. Use the existing external-service stubs. Exercise the normal hooks and changed-file checks and confirm they make no companion lookup for ordinary changes. Then use real uv and a local wheel feed to prove the first call, later offline reuse, and a missing or incompatible package. Check that `forge init --starter react`, `forge init --starter python`, and `forge task feature` use the same starter wheel. Exercise configured `forge lanes --runners setup|status|off` with the AWS command stub and its packaged templates. Check that existing setup-policy guidance still points to the delivered policy. Cover default off, retired settings and SSH without the AWS wheel. Verify UI loading through actual client setup and sync.

3. Preserve the existing setup and upgrade boundaries. New repos get the same scaffold, workflow settings, host guides, and skill files their release currently selects. Plain init and live adoption still deliver the UI skills automatically, with the existing collision checks and no changes to adopted app files. Preload any required companion after inputs are validated and before setup or sync writes files. Extend the existing earlier-release upgrade coverage to run `forge upgrade` on both starter stacks pinned to a pre-split release, using the built target release and its exact UI wheel. Follow the upgrade with an explicit sync. Compare app files, locks, test commands, workflows and repo settings to their original contents, allowing the version pin and the generated files that the existing sync owns to change. Verify both Claude Code and Codex skill copies and the applicable stack variants. Restrict companion rendering in hook and close checks to changed paths that Forge manages, preserving generated-file comparisons, the upgrade review skip, and conflict repair when those paths are involved.

4. Preserve existing test coverage while separating the checks. Use the core workflow to run the core suite without companion installs and retain the existing core full-suite status. Use Starter smoke for the existing starter and feature coverage and add separate companion checks for UI and AWS. Keep each moved check in one CI group and keep it discoverable by the local test picker. Use the configured repo fixture for core lifecycle rules. Tests whose subject is setup or optional delivery belong with companion coverage. Keep coverage for the shared-state, TypeScript lint and money cases from item 1. A companion test failure must leave the core result independent and block the Forge release.

   Run the full companion checks and an installed-wheel integration check on the release commit, with no change-based selection for release runs. Build the four wheels together. Exercise a clean core-only install and then the starter, feature, UI and AWS entry points against the built artifacts. Give the release check its own exact-commit result. Require both green results before a Forge version tag or package upload, and test that failed, skipped, missing or older companion proof cannot qualify. Read the companion packaging from the release commit when applying the extra gate to Forge's own release. Client releases keep their current gate. Upload the tested artifacts from that run, with the three companion wheels published before the matching core wheel. Verify the public wheel versions and fresh install after publication. Use local wheels and the AWS command stub for repeatable release checks.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| STARTERS | Load starters and feature generation on demand | Verify the wheel baseline first. Land the shared entry point and install contract with the first working wheel. Keep CLI metadata in core and package the existing generator and templates without changing what they emit. Prove core and first use through the installed commands. | 1, 2, 3 | `pyproject.toml`, `companions/starters/pyproject.toml`, `src/forge/companion.py`, `src/forge/init.py`, `src/forge/feature.py`, `src/forge/feature_build.py`, `src/forge/feature_api.py`, `src/forge/feature_python*.py`, `src/forge/feature_schema.py`, `src/forge/feature_tests.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_companion_starters.py` | `tests/test_companion_starters.py` (new: installed core offline, first starter command, refused install and cached repeat, both starter commands and feature generation); `tests/test_react_starter.py::test_1_a_new_app_starts_with_react_compiler_on`; `tests/test_python_starter.py::test_1_a_python_backend_app_starts_from_the_fastapi_starter`; `tests/test_feature_command.py::test_1_feature_contracts_parse_and_plan_lines_build_in_one_step` | — | yes | |
| DELIVERY | Keep UI delivery and AWS commands working | Use the shared loader to deliver UI skills through setup and sync and to load the AWS provider only for configured runner commands. Preserve the existing stack and host selection, generated-file checks and AWS behavior. Verify upgrades from both existing starter stacks. | 2, 3 | `pyproject.toml`, `companions/ui/pyproject.toml`, `companions/aws/pyproject.toml`, `src/forge/design_skills.py`, `src/forge/design_payload.py`, `src/forge/init.py`, `src/forge/sync.py`, `src/forge/close.py`, `src/forge/box.py`, `src/forge/aws.py`, `tests/test_design_skills.py`, `tests/test_live_adopt.py`, `tests/test_upgrade_to_installed_release.py`, `tests/test_aws_setup.py`, `tests/test_aws_switch.py` | `tests/test_design_skills.py` (add installed-wheel setup and sync coverage); `tests/test_live_adopt.py::test_4_a_repo_with_history_adopts_forge`; `tests/test_upgrade_to_installed_release.py` (extend the existing upgrade coverage for both stacks); `tests/test_shipped_scripts_lint.py::test_1_shipped_skill_scripts_allow_whole_tree_lint`; `tests/test_aws_setup.py` (extend to the installed wheel and all three configured commands); `tests/test_aws_switch.py::test_1_aws_runners_are_off_by_default` | STARTERS | yes | |
| CHECKS | Split core and companion checks and prove releases | Assign tests once, keep live starter smoke coverage, and require an exact-commit proof from the built wheels before publishing. Document the order for uploads and fresh-install verification. | 4 | `.github/workflows/forge.yml`, `.github/workflows/starter-smoke.yml`, `scripts/smoke_select.py`, `src/forge/fullrun.py`, `src/forge/githooks.py`, `src/forge/release.py`, `docs/guide.md`, `tests/conftest.py`, `tests/test_companion_release.py`, `tests/test_release_branch.py` | `tests/test_companion_release.py` (new: both CI selections, built-wheel integration, and exact-commit refusal on both tag paths); `tests/test_release_branch.py::test_3_push_hook_and_agent_merge_cannot_skip_the_release_checks`; the default-branch Linux core and companion workflows for the same commit | DELIVERY | no | |

New moving parts: a starter and feature wheel, a UI wheel, an AWS wheel, and one shared uv and entry-point loader for item 2. A separate companion release result for item 4.

## Notes

- STARTERS owns the shared install and entry-point contract, with a real wheel test as its first caller. DELIVERY uses that contract and the init preflight, then adds the UI and AWS exclusions to `pyproject.toml` in the same part. Keep the asset trees in their tracked locations and build wheels into a temporary output directory.
- Keep each part to about 400 changed product lines. Reuse payloads and existing lifecycle checks, and keep the shared CI and release wiring in CHECKS. Do not cut a companion-bearing release between parts.
- The baseline records the owner’s earlier broad estimate of about 65% of tracked package bytes and the reported 68% separately from the measured wheel result.
