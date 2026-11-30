# Release from a separate production branch

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Repos can opt in to use `develop` for daily work and `main` for production by setting `release_branch = "main"` in the default branch’s `forge.toml`.
- The owner can run `forge release <tag>` or explicitly ask the coordinator to run it. An urgent release can ship one fix already merged into `develop` while other changes wait.

## Why

Forge currently requires version tags to point to the latest tested commit on the default branch and uses that branch’s history to tell what shipped. A team that keeps merging into `develop` has no Forge release path that advances `main` only when the owner is ready.

## Done when

1. **The release command requires a passing full suite on the exact `develop` commit, fast-forwards `main` to it, and pushes `main` and the version tag together. On rejection, neither moves. Push hooks use the same release checks.**
2. **`forge release <tag> --hotfix <fix>` copies only the selected fix onto a candidate based on `main`, requires review and a passing full suite on that exact candidate, then publishes it. A checked pull request brings `main` back into `develop` with a merge commit.**
3. **The runner, `land`, `close`, `merge`, pull request checks, nightly tests, and the hold for failing default-branch checks all follow `develop`.**
4. **Idea tracking shows work as merged when it reaches `develop` and shipped when it appears in a version tag on `main`. A copied hotfix appears once, in the release that shipped it.**
5. **New and existing repos that omit the setting keep single-branch behavior.**
6. **The Forge guide shows how to pause merges, create `develop`, switch GitHub’s default, retarget open pull requests, and point production automation at `main`. It records that without branch protection, anyone with write access can push directly to `main`.**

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
