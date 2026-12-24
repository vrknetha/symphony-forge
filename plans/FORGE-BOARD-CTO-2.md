# CTO executive insights for productivity, AI unit economics, rework tax, and per-developer efficiency

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

<What the people who use this will notice, in plain English. No IDs, codes or jargon. End each
item with its source in plain words, such as (Source: the client's note on late orders, 12 Oct),
or with the sourced item that needs it, such as (Needed by: the Customers screen). A source is a
client note, a brief answer, a decision, a screen marked Build now at sign-off, a fixed rule of
the app, or the owner's own request with its date. Name each screen, field, endpoint, tool and
setting that the plan adds in one of these items.>

<!-- For user-facing parts: run impeccable init if PRODUCT.md is absent. Design the screens
in a Claude Design artifact made with the client's design system (link in
docs/design/design-system.md); on a Codex-only host without artifact tools, use HTML artboards.
Save each screen and its images in docs/design/<KEY>/. Copy .forge/design/support.js beside
the HTML screens and run it for a 1440 by 900 PNG per screen. Commit the folder. Use its git tree
id (git rev-parse HEAD:docs/design/<KEY>) in the last line below. For small changes to existing
screens that add no screen and change no flow, use Design: none (<why>) instead.
Remove this comment and omit
the Design line for a backend-only story. Cold read follows the design; one plan approval binds
these exact files. A folder edit needs its new tree id. Before the first approval it needs a new read;
after it, a design part's redraw that changes only that id keeps the approval; any other edit needs a new one.
The rule starts with the next plan read and approval. Plans approved without a Design line
before this rule keep their existing approval. -->
Design: docs/design/<KEY>/ (<tree id>)

## Why

CTO executive insights for productivity, AI unit economics, rework tax, and per-developer efficiency



## Done when

<!-- One bold plain sentence per result, which the owner approves: no code names, file paths or
test names. Its evidence, edge cases and proving tests go under the same number in Done-when
details. -->

1. **Something anyone can observe once this is done.**

## Risks

<!-- Each one-way step: deleting data, a destructive migration, a new vendor. -->

Risks: none

## For the builders

<!-- Everything from here down is for the agents. The owner doesn't see it when approving, and
tightening it needs no new approval. -->

### Done-when details

<!-- Under each Done-when item's number: its evidence, edge cases and the tests that prove it.
For runtime items, name: (a) the primary end-to-end journey plus 1–2 realistic mid-flow
transition or failure cases with concrete observable assertions (both persisted and visible state
after reload or re-query whenever a change touches visible and persisted data; refusal reason and
unchanged state on failure), and (b) real entry points with third-party edge-only fakes and no
internal-module monkeypatching.
Whenever packaging, build, entry-point, or app-shell files change and selective CI omits it
(including packaging/build-only changes), name a built-artifact or production-build smoke command,
run it, and record it in a separate `Smoke check:` paragraph before `Proof list:` in the commit
body and in the handoff, keeping the named runtime test in `Proof list:`; never add a `check:`
line inside `Proof list:` for a runtime item, neither replacing nor alongside its named runtime
test.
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
