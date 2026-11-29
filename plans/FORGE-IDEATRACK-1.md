# Track every idea until it ships or the owner drops it

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Owners and agents see one list of ideas from intake through release, including ideas awaiting an answer or held for later.
- Fresh sessions and release cuts show what is still open, and the runner asks the owner about stalled work without blocking delivery.

## Why

Discovery can ask a question without saving the idea, held stories can disappear from the idea list, and the roadmap keeps pending entries after delivery while partly delivered stories can fall out of the runner’s queue.

## Done when

1. **Every intake path captures the idea, including discovery, and keeps it visible as open until it ships or the owner explicitly drops it. Held ideas stay visible.**
2. **Forge shows an idea as merged when its delivery reaches the default branch and as shipped when a release tag contains the full delivery. Partly delivered ideas stay open.**
3. **On upgrade, Forge corrects roadmap states from Git, restores missing held stories to the idea list, and shows unfinished approved work. New repos use the same list from their first idea.**
4. **A daily runner check sends one combined notice when approved or started work has gone three days without progress, with start, hold, or drop choices. The tracking check adds no delivery gate.**
5. **Each new Forge session shows the open ideas and marks stale work. Every release cut lists each open idea and its state.**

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
