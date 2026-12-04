# Make client screens calm and focused on the task

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- People see the fields they need for the task and can open a record’s full details alongside the list.
- People start with editable form defaults, fill fewer fields and can see when a save is pending.
- Builders get shared components for common interactions and reviewers check one screenshot per changed screen using the existing browser test page loads.

## Why

Forge requires dashboards and full-featured tables even for simple tasks, its starter components conflict with its design checks, and its rendered checks catch layout defects but do not judge whether the next action is obvious.

## Done when

1. **The baseline, brief and review require dashboards, full table controls and tabbed details only when the job needs them, treat shell search as a review item, remove the named decorative and novelty guidance, and require only Emil’s review and animation decision tables.**
2. **The shared record list built on Table and Sheet shows 4–7 outcome columns and opens all record fields in a side pane while keeping the list visible. Forms offer editable defaults for today, the current user, the last-used value or the only option as applicable, with optional fields under More details.**
3. **A pending button keeps its label, shows a spinner and disables repeat submission. Numeric cells right-align tabular figures, shared formatters keep numbers and units together, and the loading state waits about 200 ms and stays visible for at least 400 ms once shown.**
4. **Starter cards, headings, empty states and type sizes follow the same rules review uses. Phone width is consistent, and one motion rule resolves the conflicting 300 ms and 400–500 ms guidance.**
5. **Review records one screenshot critique per changed screen, using the render-check page loads, and checks that the screen makes the next action obvious.**
6. **New starter repos get the shared components and guidance at init, and existing client repos get the applicable updates on upgrade while preserving client edits. Neither path adds screens or routes.**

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
