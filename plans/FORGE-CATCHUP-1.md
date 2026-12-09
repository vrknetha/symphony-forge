# Stop repeating client CI on clean catch-up merges

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- When Forge brings a pull request up to date without conflicts or overlapping files, it runs a quick build or type check and uses the last passing pull request test run to merge.
- Builders on older branches follow the default branch’s current rule on running tests locally.

## Why

Forge waits for a fresh CI result after every catch-up merge, even when the default branch touched none of the pull request’s files. Measured client pull requests ran CI up to eight times, and older branches can still tell builders to repeat those tests locally.

## Done when

1. **Start by tracing a single pull request and a batch through Forge’s merge paths to determine where the existing merge train can handle catch-ups.**
2. **A conflict-free catch-up with no overlapping files passes the quick check and merges using the last passing pull request test run. Overlapping files or a failed quick check trigger the usual retest.**
3. **The nightly full suite runs on the default branch.**
4. **The builder brief and round note use the default branch’s test rule even when the work branch predates it.**
5. **The first release carrying this change is after v1.2.59. New clients get it at setup or adoption, and existing clients get it on upgrade.**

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
