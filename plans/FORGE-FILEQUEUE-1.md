# Forge orders queued work that changes the same files

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- In the first release, Forge runs overlapping items one at a time and tells you which item and file are holding up the next one.
- Later in the same story, Forge can combine two small unbuilt items into one pull request or start a part on top of one built parent.

## Why

Forge checks some overlaps when parts start and warns about shared files after branches have changes, but it leaves the owner to decide which item should merge first.

## Done when

1. **At plan approval, fix start, and just before a builder starts, Forge compares declared scopes and uses actual changed paths as soon as they exist.**
2. **In the first release, overlapping items run one at a time, the waiting item shows “waiting for <item> on <file>”, and Forge starts it automatically when the earlier item merges.**
3. **Later in the same story, Forge combines two unbuilt items only if together they change at most five code files and leave the interface unchanged, with a reversible “delivered by” record linking the queued item to the pull request.**
4. **A queued part can start on one built parent, its pull request shows only its own changes, and it merges after the parent.**
5. **Age and overlap never cause Forge to drop an item.**
6. **New and adopted repos get queue ordering at setup, and existing repos get it on upgrade with their queued work intact.**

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
