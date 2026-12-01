# Keep approved work moving to merge with every chat closed

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Forge’s background runner handles routine stops and keeps approved work moving to merge without reminders.
- Owners get one list of decisions that need them, with a desktop notice and delivery to whichever supported chat is open.

## Why

The runner already starts approved work and reports stops, but routine recovery can still wait for a coordinator, and an idle chat can miss run events. The owner had to handle seven such stops by hand.

## Done when

1. **Astra uses the runner logs and issue 140 to map each stop to an automatic recovery, a wait the runner can recheck, or a decision reserved for the owner.**
2. **With every chat closed, Forge starts the main repair and resumes held work after it merges, sends failed CI back to the builder, reruns cancelled checks, and retries malformed reviews with an eligible fallback reviewer when needed.**
3. **Forge waits for an unpublished release pin or machine capacity and resumes when available. After a full disk, work resumes once space is available without losing progress or repeating completed work.**
4. **After about 30 minutes of inactivity, Forge rechecks outstanding work, applies routine choices authorized in the repo’s Forge settings, and collects remaining owner decisions.**
5. **An idle Claude Code, Codex or Antigravity chat receives run events and machine-load notices. Only approvals, choices reserved for the owner, and merges that require a person enter the shared decision list and trigger an owner notice.**
6. **New client repos get this at setup and existing client repos get it on upgrade, with recorded owner stops and merge authority preserved.**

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
