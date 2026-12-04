# Test pull requests together before they merge

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- New client repos get merge protection guidance at setup, and existing client repos get it on upgrade to the next release.
- Owners get the exact GitHub settings steps to require a merge queue or, where the queue is unavailable, to require branches to be up to date before merging.
- Forge refuses to merge a pull request whose passing checks were run against an older default branch and tells the owner how to get fresh checks.

## Why

Two pull requests can pass separately and still break the default branch together. Forge can reuse passing checks when the changed files do not overlap, but a browser test in one file can still depend on a button renamed in another.

## Done when

1. **Setup, upgrade and the shared guide give the same GitHub settings steps, and Forge’s required checks run on GitHub merge queue entries.**
2. **When one pull request renames a button and another adds a browser test for its old name, the second merge is blocked if the combined checks fail.**
3. **Forge rejects stale passing checks even when the changed files do not overlap, and allows an otherwise ready pull request once its checks pass against the current default branch.**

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
