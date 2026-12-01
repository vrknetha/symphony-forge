# Select Forge tests by the functions they run

2 parts · Risks: incomplete records can miss tests · New moving parts: one test map per release

## What changes for you

- Forge pull requests run fewer tests when the release test map shows which tests exercise the changed function. The check runs more tests when the map cannot safely narrow the selection. (Source: the owner's request, 27 Nov 2026)

Design: none (the existing pull request check runs a different set of tests)

## Why

Forge tests call the command in separate processes, so the file-level picker cannot tell which functions each test exercises and can run too many tests or miss relevant ones.
The nightly full run catches missed failures later.

## Done when

1. **One full test run at each release records which Forge functions each test executes, including in child processes.**
2. **A pull request that changes one mapped function runs the tests recorded for that function and any changed or required tests, while skipping unrelated tests in the same file.**
3. **When coverage cannot safely narrow the selection, the pull request runs a broader set of tests.**
4. **New and existing client repositories keep their current test selection behavior.**

## Risks

An incomplete or out-of-date map could miss a test that should run. The check runs the full suite when it cannot establish that the map applies, and keeps tests whose Forge calls could not be fully recorded. Recording adds work to the release test run. Compare its duration with an ordinary full run before relying on it for the release window.

There are no one-way steps.

## For the builders

### Done-when details

1. Record during the existing Linux full test run for an unreleased version on Forge's default branch. Reuse that run as the release test proof when it passed on the exact cut commit. Collect function calls from the current Forge source in each pytest worker and its Forge child processes, and retain each full pytest test ID across setup, call and teardown. Capture trace output per process and combine the complete set of shards from the same successful run. Keep tests that skipped or had opaque or incomplete child traces in the selection for every pull request. Mark functions reached from collection or shared setup without reliable per-test attribution as unsafe to narrow. Publish a single `forge-function-map.json.gz` with the release. Pin its schema with the cut commit, Python version, test inventory, function identities and their test IDs, and the records for uncertain coverage. Keep trace files out of git. Append each session's records to its shard file, so a timeout retry adds to the shard instead of replacing it. Remove the recorder from `PYTEST_PLUGINS` after the workers start, as the existing results plugin does, and upload shards only from a passed run. Put the reader and the two names the PR job and the CLI share (the map's file path and the release tag it was downloaded from) in `src/forge/function_map.py`, so SELECT only imports them. The map does not store the tag, because the tag does not exist when the run records. Prove the contract through `forge test --full` with multiple workers and child CLI calls that reach different functions. Read the resulting artifact through that reader and show that a missing shard or a shard from another commit prevents publication.
2. Use the map in Forge's Linux `forge test --change` job. Load it from a published release of the base repository, resolve the tag of that release to a commit, check that it equals the map's cut commit, and confirm it is an ancestor of the PR base. Compare the code with the tested checkout. Measure every diff below from the cut commit to the checked-out head, not from the PR base, so merges since the release count. For one mapped function body change, select its recorded test IDs, changed tests and their existing test readers, tests that directly read the changed source file, required tests, named proof tests, and tests marked by the recorder for every run. Use the existing pytest collection and shard assignment before filtering by ID. Include coverage for earlier mapped body changes and changed test files since the release because they can add calls the release did not see. Prove through the CLI that both functions in one source file can have distinct test selections, an unrelated test in the same test file is skipped, changed and required tests run, and an intervening mapped body change retains the tests that can reach new code.
3. Run the full configured suite when the map is missing, unreadable, incomplete, or fails provenance or collection checks. Also run it when a relevant function has uncertain shared coverage or no recorded tests, or when the diff includes an unaccounted change such as a new or removed definition, a changed signature or decorator, or a change to shared fixtures, settings or dependencies. A changed non-Python file is not unaccounted: ignore the paths in `review.BOOKKEEPING` (`.factory/`, `plans/`), and select the tests that read any other changed file through the existing file-level picker (`related()` in `src/forge/fasttest.py`). Check the inventory against the full collection before splitting. A test ID that is new, removed or renamed is allowed only inside a test file changed since the cut, where its tests run. Any other mismatch widens. Print the reason for widening. Use the map only in a run with more than one group (`FORGE_GROUPS` above 1). A one-group run, which includes the old-code replay of a fix in `src/forge/proof.py`, keeps the existing file-level selection, so the map never forces the full suite into one group. Keep the same shard assignment if a single job cannot use the map. Prove through the CLI that fallback runs tests a narrow selection would miss, that a one-group run ignores a supplied map, and that a changed `.factory/` file alone does not widen. In a grouped run where only one job lacks the map, show that its full shard runs and the combined run includes all required and mapped tests.
4. New repositories created by `forge init` or adopted from an app keep the current generated workflow and file-based selection. Existing client repositories keep the same behavior when they upgrade and sync, with no migration or map to publish. Use the existing Forge-source check to confine both workflow steps and map use. Prove through a new client repository's generated workflow and `forge test --change` that a map supplied to the command leaves the normal selection intact. Reuse the existing client upgrade selection check.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RECORD | Record the release test map | Record calls through the existing full run, combine and publish the release artifact, and supply it to Forge's Linux PR job. Pin the format and reader for SELECT. | 1 | `src/forge/__init__.py`, `src/forge/function_map.py`, `src/forge/fullrun.py`, `src/forge/prcheck.py`, `.github/workflows/forge.yml`, `tests/conftest.py`, `tests/test_function_map_release.py`, `docs/guide.md`, `src/forge/templates/skill.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/SKILL.md` | `tests/test_function_map_release.py::test_1_full_run_records_a_release_map` | | no | |
| SELECT | Run the tests for the changed function | Select by test ID in Forge's existing PR check, widen when the map cannot be used, and preserve client selection. | 2, 3, 4 | `src/forge/fasttest.py`, `src/forge/function_selection.py`, `tests/test_function_selection.py` | `tests/test_function_selection.py::test_2_pull_request_runs_tests_for_the_changed_function`, `::test_3_pull_request_widens_when_the_map_is_unsafe`, `::test_4_client_keeps_file_selection` | RECORD | yes | |

New moving parts: one test map per release (1, 2)

## Notes

- The release procedure in `docs/guide.md` and the test placement decision in `docs/decisions/0107-test-place.md` already use a successful Linux full run on the exact cut commit. Add the map to that run and tell Forge maintainers how to download its shards, verify the cut and attach the map when they publish. The release needs a complete matching map. Pull requests can run the full suite until the first map is published.
- Use Python's call profiler in recording mode and the existing test harness to pass the test ID into Forge subprocesses. Key a function by source path, qualified name and definition line in the release. Check that a traced copy matches the release source before using its calls. Keep coverage for earlier-release fixtures out of the map for current Forge code. If a launcher can run current Forge code with a clean environment or across a host boundary, carry the trace through it or mark its owning tests as mandatory.
- Keep the current PR command and required-test handling. Use the existing `forge-source` workflow branch to fetch the artifact with read access. A failed fetch leaves the test job able to run the full suite. Leave worker-local selection and client commands on their existing paths.
- Budget about 400 changed lines per part. Use the existing full-run jobs, pytest sharding, CLI tests and release publication step. For RECORD, rerun `tests/test_nightly_group_results.py` and `tests/test_release_version.py::test_2_release_checkout_generated_files_match_sync`. For SELECT, rerun `tests/test_selected_tests_choose_groups.py` and `tests/test_pytest_picker_uses_two_selection_rules.py`, which includes the client upgrade case. Run the two cheap rule checks for one test per rule and Forge's file size limit in each builder round. Record the test counts for the mapped-change and fallback cases and the time spent recording in the first Linux release-candidate run.
