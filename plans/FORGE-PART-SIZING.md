# Size story parts by outcome and hand-edited files

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Planners give each part one demonstrable outcome, and cold readers flag parts that bundle separate outcomes.

## Why

Forge’s guidance uses Done-when item counts and about 400 changed lines as size signals. One client part bundled card timing, ownership, revision, typed approval and replay into a single item and took four rounds and 42 commits.

## Done when

1. **The planner and cold reader use one demonstrable outcome, 1–3 short Done-when lines and about 4–8 hand-edited production files as planning triggers. Generated migrations, snapshots and Forge records are excluded from the file count.**
2. **When a part calls for more than about 250 new hand-written test lines, the planner asks which cases can share setup or already prove the same behavior.**
3. **A cold read flags a one-line part that bundles separate outcomes, and Forge treats the sizing triggers as guidance without enforcing numeric caps.**
4. **The updated templates reach new clients at setup or adoption and existing clients on upgrade in a release after v1.2.59.**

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
