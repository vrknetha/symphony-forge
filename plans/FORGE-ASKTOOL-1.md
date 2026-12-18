# Ask owner decisions with the host question tool

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Coordinators ask every owner decision, including review or read round-limit stops and worker questions with options, using the host's interactive question tool (ask_question in Antigravity, AskUserQuestion in Claude Code, and request_user_input in Codex) instead of plain text.
- Stop messages, synced AGENTS.md instructions, and skill templates tell coordinators the exact host question tool to use for each decision.
- Forge verifies a recorded host question-tool exchange before accepting a resolve choice, while keeping explicit terminal and forge-slack fallbacks so owners can still answer directly.
- New client repos receive the updated hooks, templates, and verification on init or adoption, and existing client repos receive them on upgrade.

## Why

Coordinators currently ask owner decisions in plain text and Forge accepts resolve choices without verifying that the owner actually answered through the host's interactive question tool or an explicit direct fallback.

## Done when

1. **Stop messages for review/read round limits and worker questions with options emit exact host question-tool instructions, and synced AGENTS.md and skill templates match.**
2. **Resolving a stop verifies the host question-tool exchange deterministically and refuses unverified resolve choices, while explicit terminal and forge-slack fallbacks continue to work.**
3. **Updated hooks, templates, and behavior ship to new client repos on init or adoption and to existing client repos on upgrade, covered by behavior and upgrade tests.**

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
