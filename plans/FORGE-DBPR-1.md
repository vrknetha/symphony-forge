# Run related database tests before merging client pull requests

1 part · Risks: test runner capacity · New moving parts: a conditional CI job and a client-owned test list

## What changes for you

- Client pull requests run changed database tests and database tests that cover changed code, using a temporary test database in CI. (Source: client teams' report on failed full runs, 10 Dec 2026)

Design: none (this adds an automated check to the existing pull request checks)

## Why

Pull request checks can pass on a change to which records a delete operation removes or to the test that checks it. The full run on main can then find that the merged code and test disagree. Two such failures in one night blocked further merges for 40 minutes to two hours each.

## Done when

1. **A pull request that changes a database test or the code it covers runs that test against a working database and fails if the delete scope and test disagree.**
2. **Unrelated changes skip the database tests, and the full run on main still runs the complete suite.**
3. **New client repos get this check at setup, and existing client repos get it on upgrade while keeping their other checks.**

## Risks

A selected run competes for runner memory during setup and testing. Run test groups in sequence, with one temporary Postgres instance at a time and at most two test workers on a Linux runner with Docker. Budget 4 vCPUs and 16 GiB of RAM per concurrent job as a starting point. Measure peak memory for the job and database together before documenting the minimum for the affected client. The tests use disposable data.

## For the builders

### Done-when details

1. Use `.forge/database-tests.toml` as the client-owned list. Each entry names a test group, the paths of its tests and source, any shared inputs it depends on, and the command that prepares its temporary database and runs that group. Match changed paths, including the old and new paths for moves, and run each selected group once. A shared schema, migration or fixture selects the groups that list it.

   Select from the pull request's base-to-head diff using the merge base and run against the combined checkout. For `merge_group`, check out `merge_group.head_sha` and compare `merge_group.base_sha` directly with that candidate. Require a valid base SHA that is an ancestor of the candidate. In Forge's direct merge path, use the same path rules to refresh checks when incoming changes touch a group already selected by the pull request. Prove source-only and test-only selection with a delete-scope disagreement against Postgres, including a pair of changes that pass separately and fail together.
2. For clients with a database test list, keep `docs-check` and the aggregate `tests-passed` job even with one ordinary test group. Run `docs-check` on pull requests and merge queue candidates. Keep ordinary test selection and reuse in their current event paths. Add a separate database selection step in `docs-check`. Sync `src/forge/pr_database.py` as `.forge/pr-database.py` and run it directly with Python 3.11 and the standard library, outside the ordinary selector's fallback. The same module supplies the path rules for direct merges. The generated workflow can exercise this step before the Forge release is published.

   On both events the aggregate check requires `docs-check` to succeed and an explicit database selection result. A missing or invalid expected list or a failed diff fails selection. With a valid empty selection, skip the database job before it claims a runner. With a nonempty selection, require the database job to succeed. Failed setup and failed, skipped, cancelled or missing results for selected work all block the required `tests` check. Keep unrelated direct merges eligible to reuse their existing checks. Run the existing full command on main so every database group still runs.
3. Ship the check using the workflow that setup, adoption and upgrade already generate. When a CI client supplies the list before fresh `forge init`, include it in the first commit with the generated check, before pushing and protecting the branch. Adoption uses the list already committed on the default branch. Existing clients can also add a list and run `forge sync` on the same upgrade branch. Include the list from the base commit among `sync.synced()` snapshot inputs so pure upgrades with a list already on the default branch still recognize the generated workflow and selector. Upgrade preserves the client's other files, settings, ordinary tests and required checks.

   The shipped TypeScript and Python starters already run their database-backed API tests on affected API changes through their normal check. Keep those paths and skip the extra job where there is no declared separate suite. Prove fresh setup from the first pushed commit. Extend the installed-release upgrade test with a list on the default branch. Check that the upgrade branch gains the database gate alongside the existing checks and the pure upgrade skips model review.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| DB-CHECK | Gate merges on related database tests | A client can see a relevant database failure in the required pull request checks before it lands on main. | 1, 2, 3 | `src/forge/pr_database.py`, `src/forge/prcheck.py`, `src/forge/merge.py`, `src/forge/init.py`, `src/forge/sync.py`, `src/forge/templates/brief.md`, `src/forge/templates/slow-ci-reference.md`, `tests/test_pr_database_tests.py`, `tests/test_upgrade_to_installed_release.py`, `tests/test_merge_skips_ci_without_overlap.py` | `tests/test_pr_database_tests.py::test_1_related_database_failures_block_the_required_check`, `tests/test_pr_database_tests.py::test_2_unrelated_changes_skip_database_work_and_main_runs_it_all`, `tests/test_pr_database_tests.py::test_3_setup_pushes_the_list_with_its_database_check`, extend `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` and `tests/test_merge_skips_ci_without_overlap.py::test_1_merge_reuses_checks_only_for_clean_independent_catch_ups` | `FORGE-TESTCPU-1/BASELINE` | yes | |

New moving parts: one conditional CI job using a temporary test database (1, 2) and one client-owned test list (1, 3).

## Notes

Input from client teams (10 Dec 2026): two red full runs in one night were clashes that only database tests could see, and each held every merge for 40 minutes to 2 hours. Shared runners already ran out of memory twice (exit 137 during a type check), so keep pull request database tests limited to the touched modules, and say what runner size the extra job needs.

◪ Ravi chose client-specific database checks, and Sakshi asked to limit them to the changed modules. In the affected client, `devtools/scripts/test.sh` explicitly skips database tests on pull requests. Its `devtools/scripts/test-db.sh` already starts and cleans up Postgres. For the upgrade example, map the delete-all source, repository code and tests to the conversations group and pass a workspace and test path to the client's launcher. Verify the launcher runs just that group, since its current full command calls `test:db` across workspaces. Keep the client's full command for main.

The database job belongs in the existing pull request and merge queue workflow with read-only permissions. Use the configured test runner with a separate placeholder so ordinary docs-test routing cannot send the database job to another runner. Reuse the full suite's Python, uv, Node, pnpm and cache setup where configured, and run the client's declared database commands. Keep workflow output for Forge itself unchanged. `FORGE-TESTCPU-1/BASELINE` owns the concurrent changes to `src/forge/prcheck.py` and `.github/workflows/forge.yml`. This part starts after it merges.

### DB-CHECK done when

1. A failing related database test blocks a pull request or merge queue candidate.
2. An unrelated pull request claims no database runner, and the full run on main still runs every group.
3. Setup and upgrade deliver the check alongside the client's existing checks.

Estimated size is seven distinct hand-edited production files, including the two shipped guide sources. The synced script, workflow and guide copies are generated. Budget about 200–240 new hand-written test lines across the new and extended tests. Reuse the generated-workflow harness from `tests/test_pr_shared_inputs.py` and the existing live Postgres fixture pattern. Share one two-group client fixture across changed-path, skip and full-run cases. Exercise the generated selector and aggregate check for both events, with table-driven cases for invalid inputs and missing results. Extend the existing upgrade and direct-merge tests for the new cases. Keep the runner measurement in the build's proof and the setup instructions in the synced CI guide.

### Choices made while answering notes

- Include the client list in the first setup commit with its generated check so the first protected branch has both files.
- Use the committed base list when comparing sync output so a pure upgrade keeps its current review treatment. Extend the existing installed-release test to prove this on the real upgrade path.
- Run database selection in the existing check on both events and validate the queue base against its candidate so the required check uses the right changes on each path.
- Ship one standard-library selector for CI and reuse its path rules for direct merges. This lets the generated check run before a release is published and keeps database selection failures outside the ordinary selector's fallback.
- Allow a skipped database job only after a successful, explicit empty selection. A missing or invalid expected list, failed selection, or selected job without success blocks the merge because the check has no passing database result for the required work.
- Pin the database job to the configured test runner and reuse the full suite's toolchain setup so docs-only routing cannot move it off the Docker runner or lose the client's pinned tools.
- Keep one part and share proof across the two CI events and existing setup, upgrade and merge harnesses. Each case covers a distinct result without repeating repository or database setup.
