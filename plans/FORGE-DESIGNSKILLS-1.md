# Give client UI builders the design skills they need

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Claude Code and Codex builders get pinned design skills in client repos, with extra guidance for projects that use Expo or Swift.
- The worker brief tells builders when to use each skill, and Forge doctor reports missing skills where the worker looks for them.
- When the direction for a client screen is not settled, the builder shows two or three genuinely different named versions of it (for example "Quiet" or "Editorial", never "Option A") behind a switcher, each finished to the design bar with real-looking content, plus a table of when each one is the right choice and what it costs, without picking a favourite. A further round builds new versions around the one the person liked. (Source: your choice of 4 Dec 2026, taken from Emil Kowalski's prototype skill)

## Why

Forge ships only two design skills, leaving client UI builders without bundled guidance for motion, gestures, layout shifts, mobile behavior, and testing screens with difficult data.

## Done when

1. **The release after v1.2.57 installs the agreed skills in both Claude Code and Codex skill folders for new and adopted client repos at setup and for existing client repos on upgrade.**
2. **Frontend repos receive pinned copies of animate, choreograph, gestures, remove-animations, animation-performance, fix-layout-shift, mobile-native, break-ui, review-animations, improve-animations, find-animation-opportunities, and pick-ui-library. Repos with Expo or Swift code also receive animate-expo and write-swift.**
3. **Bundled copies include their upstream licenses and exact source versions. Impeccable is pinned to 4.13.1, and emil-design-eng is pinned to the latest upstream version available when the bundle is prepared.**
4. **The worker brief names when to use each skill, and Forge doctor reports a missing required skill from the relevant Claude Code or Codex search paths.**
5. **Forge's design step tells the builder, when a screen's direction is not settled, to show two or three named versions that each differ on a stated axis, meet the design rules, use real-looking content and work fully, after checking each one renders with no console errors; to give a table of when each is right and what it costs, with no favourite; and to build a further round around the chosen direction on request. Forge does not ship Emil's prototype skill itself.**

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
