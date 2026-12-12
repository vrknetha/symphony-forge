# Give Forge agents leaner instructions

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Builders, planners, reviewers and coordinators get shorter, consistent instructions that ask them to challenge assumptions, investigate failures and try alternatives within scope.
- Resumed sessions receive design updates when the approved design changes.

## Why

Forge gives agents conflicting directions on testing, when to ask, which cold-read findings block, reply length and sign-off topics. It also prescribes where repairs must go before the cause is known, resends unchanged designs and tests prose wording as if it were required behavior.

## Done when

1. **First, record how the current instructions perform on representative past tasks using the original requests and acceptance checks.**
2. **The revised instructions resolve the five conflicts and require builders to trace the cause, repair every affected path and verify the result.**
3. **Resumed prompts omit unchanged design documents, and fresh or recovered sessions receive the design context they need.**
4. **Tests verify the obligations delivered to each role and preserve exact text that Forge parses, along with architecture conventions, security boundaries, owner decisions and gates.**
5. **Side-by-side results show lower model input without regressions in acceptance checks, detection of serious defects or required safeguards before the defaults change.**
6. **Forge uses the revised guidance in its own repo and delivers it to clients at setup, adoption and upgrade while preserving their local rules and settings.**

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
