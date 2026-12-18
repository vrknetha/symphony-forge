# Faster client repo merges, CI runs, and build boxes

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Ready pull requests and merge batches that unblock the most waiting child tasks merge first, while still respecting explicit owner order and breaking ties by age.
- Generated multi-group CI workflows collapse to a single lightweight result job when earlier test results are proven reusable, preserving required check names and carrying failures through as failures.
- Remote SSH build boxes receive incremental Git bundles when the remote clone shares a verified common default-branch ancestor, falling back to a full bundle otherwise.
- New client repos receive the updated CI workflow on setup, and existing client repos receive it on upgrade.

## Why

Client-repo delivery is slowed down by merges that do not prioritize unblocking waiting work, CI matrices that spin up full runner groups even when earlier test results can be reused, and SSH build boxes that upload full Git bundles on every round.

## Done when

1. **Ready pull requests and batch candidates are ordered by explicit owner order, then by how many eligible waiting children they unblock, then by age.**
2. **Multi-group CI workflows run a single lightweight result job when test results are reusable, keeping required check names intact and failing whenever reused results failed.**
3. **SSH build box rounds send incremental Git bundles when the remote default-branch commit is a verified common ancestor and fall back cleanly to a full bundle when it is not.**
4. **New and upgraded client repos get the updated CI workflow template and pass verification.**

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
