# Simplify agent calls and speed up documentation reviews

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Builders and reviewers keep their current start, resume, and read-only workflows, and setup requires an agent SDK only when the selected operation needs it.
- Documentation-only and release-notes-only edits that qualify pass a mechanical check without a model call.

## Why

Forge repeats tool selection and readiness checks across setup, builds, reads, and reviews. A direct count found 127 conditions across 23 Python files that name an agent tool, so Neon's broader count of more than 220 checks still needs reconciliation. Forge's run log confirms that one release-notes-only review used 898,649 input tokens, including 807,438 cached tokens, and 9,309 output tokens.

## Done when

1. **First, record a reproducible count of tool-selection checks and the review token baseline before changing either path.**
2. **Prove the mechanical check on the recorded release-notes-only case first, then cover eligible documentation edits. Mixed code changes, generated files, and previously blocked reviews retain their required review and checks.**
3. **Agent tools share one small contract for start, resume, read-only turns, and health checks, with explicit capabilities. Existing tool choices, session behavior, and access rules pass the same command-level checks.**
4. **New repos get the changes at setup and existing repos get them on upgrade. A supported command-line route works without its private SDK installed.**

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
