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

   Use the pull request's base-to-head changes for selection and run against the combined checkout. Use the merge queue's base and candidate on queue runs. In Forge's direct merge path, use the same path rules to refresh checks when incoming changes touch a group already selected by the pull request. Prove source-only and test-only selection with a delete-scope disagreement against Postgres, including a pair of changes that pass separately and fail together.
2. Use the existing workflow's selection job to skip the database job before it claims a test runner when there are no matches. The existing required `tests` check includes the database job's result. An empty selection may pass. An invalid list, failed selection, failed setup, or an unsuccessful or missing result for a selected job must block. Run the existing full command on main so every database group still runs, including groups that an unrelated pull request skipped. Keep unrelated direct merges eligible to reuse their existing checks.
3. Ship the check using the workflow that setup, adoption and upgrade already generate. A CI client with a separate database suite declares its test list before setup or adds it and runs `forge sync` on the same upgrade branch. The job uses the client's existing test runner and test commands. Upgrade preserves the client's other files, settings, ordinary tests and required checks.

   The shipped TypeScript and Python starters already run their database-backed API tests on affected API changes through their normal check. Keep those paths and skip the extra job where there is no declared separate suite. Prove setup with a client list and the upgrade of an existing repo that keeps its other checks and gains the database gate on the same upgrade branch.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| DB-CHECK | Gate merges on related database tests | A client can see a relevant database failure in the required pull request checks before it lands on main. | 1, 2, 3 | `src/forge/pr_database.py`, `src/forge/prcheck.py`, `src/forge/merge.py`, `src/forge/templates/brief.md`, `src/forge/templates/slow-ci-reference.md`, `.codex/skills/forge/slow-ci-reference.md`, `.claude/skills/forge/slow-ci-reference.md`, `tests/test_pr_database_tests.py`, `tests/test_merge_skips_ci_without_overlap.py` | `tests/test_pr_database_tests.py::test_1_related_database_failures_block_the_required_check`, `tests/test_pr_database_tests.py::test_2_unrelated_changes_skip_database_work_and_main_runs_it_all`, `tests/test_pr_database_tests.py::test_3_setup_and_upgrade_install_the_database_check`, extend `tests/test_merge_skips_ci_without_overlap.py::test_1_merge_reuses_checks_only_for_clean_independent_catch_ups` | `FORGE-TESTCPU-1/BASELINE` | yes | |

New moving parts: one conditional CI job using a temporary test database (1, 2) and one client-owned test list (1, 3).

## Notes

Input from client teams (10 Dec 2026): two red full runs in one night were clashes that only database tests could see, and each held every merge for 40 minutes to 2 hours. Shared runners already ran out of memory twice (exit 137 during a type check), so keep pull request database tests limited to the touched modules, and say what runner size the extra job needs.

◪ Ravi chose client-specific database checks, and Sakshi asked to limit them to the changed modules. In the affected client, `devtools/scripts/test.sh` explicitly skips database tests on pull requests. Its `devtools/scripts/test-db.sh` already starts and cleans up Postgres. For the upgrade example, map the delete-all source, repository code and tests to the conversations group and pass a workspace and test path to the client's launcher. Verify the launcher runs just that group, since its current full command calls `test:db` across workspaces. Keep the client's full command for main.

The database job belongs in the existing pull request and merge queue workflow with read-only permissions. Reuse the test runner label and put the job behind existing selection. Use the existing aggregate `tests` check even in a one-group client with a database test list. Keep workflow output for Forge itself unchanged. `FORGE-TESTCPU-1/BASELINE` owns the concurrent changes to `src/forge/prcheck.py` and `.github/workflows/forge.yml`. This part starts after it merges. The other listed in-progress scopes share no paths with this part.

### DB-CHECK done when

1. A changed database test or its source can turn the required pull request check red before merge.
2. An unrelated pull request claims no database runner, and the full run on main still runs every group.
3. Setup and upgrade deliver the check alongside the client's existing checks.

Estimated size is five hand-edited production files, roughly 250–350 changed lines outside tests and documentation, and under 250 new test lines. Reuse the generated-workflow harness from `tests/test_pr_shared_inputs.py`, the existing live Postgres fixture pattern, and the installed-release upgrade harness. Use the same two-group client fixture for the changed-path, skip and full-run checks. Keep the runner measurement in the build's proof and the setup instructions in the synced CI guide.
