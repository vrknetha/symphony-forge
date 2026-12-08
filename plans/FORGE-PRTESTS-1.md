# Run only related tests on pull requests

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Pull request checks run tests related to the changed paths plus the always-run list, including when the default branch moves and checks rerun.
- The full suite runs nightly on the default branch and at the release cut, which can reuse a passing nightly result for the exact cut commit.

## Why

Forge runs the full suite when it cannot use the release test map. On 8 December, every Forge pull request ran all six groups and took about 31 minutes against a 10-minute budget. Three default-branch moves added 92 minutes for one item.

## Done when

1. **With a missing or stale map, a new file, or a change the map cannot classify, a pull request runs the changed-path selection and always-run tests instead of the full suite. Its check log says why the map could not be used.**
2. **After the default branch moves, the rerun applies the same rule to the updated pull request.**
3. **The release cut publishes the test map and can reuse a passing nightly full-suite result for the exact cut commit.**
4. **New client repositories receive the workflow and selection rules at setup, and existing clients receive them on upgrade.**

## Risks

<!-- Each one-way step: deleting data, a destructive migration, a new vendor. -->

Risks: none

## For the builders

<!-- Everything from here down is for the agents. The owner doesn't see it when approving, and
tightening it needs no new approval. -->

### Done-when details

<!-- Under each Done-when item's number: its evidence, edge cases and the tests that prove it.
Workers and reviewers get the entries of the items they cover. An item with nothing to add has
no entry. -->

1. <Evidence, edge cases and the tests that prove item 1.>

## Tasks

<!-- One row per task. Covers: the Done-when numbers it delivers, at most three. Scope: the paths
it may change. Before writing each Scope, search the code for the files the task needs. The plan
check refuses two tasks whose Scope paths have the same prefix up to the first wildcard, unless
one waits for the other through After, directly or through another task; it names both tasks.
Paths with a segment named `tests`, `test`, `__tests__` or `spec` do not cause Scope overlaps
and can be shared without an After link. Explicit After links still apply.
When tasks need the same production file, put it in the first task's Scope with the shared names and stubs;
tasks that need them wait for that task through After and then own only their files. Keep a file
that a script can make at build time out of the repo and out of every Scope; when the repo keeps such
a file on purpose, give its change to one part that the others wait for. Tests: the
tests it adds or changes. After: the tasks it waits for. When two tasks share a function, field,
file format or command, the first task pins it: it commits the shared names and stubs plus one
test that crosses both sides, and the tasks that use it list it under After. Split tasks so each
owns its files; shared lines (command table, guide list, registry) go to one task or a small last
wiring task; After only when a task needs another task's code. The
Developer column is optional: the lead fills or changes a GitHub username here, below For the
builders, without another approval. Leave it blank for an unassigned part. Forge next uses
the caller's GitHub login; another developer may start it with a warning. Existing tables
without Developer still work. The moving-parts line stays last: "none", or each new dependency, service, datastore,
queue, background job or abstraction layer, with the Done-when item that needs it. -->

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|

New moving parts: none

## Notes
