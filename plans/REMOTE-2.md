# Run all three build tools on your own Linux machine

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- With SSH builds enabled, Forge uses your Linux machine as extra build capacity for Claude Code, Codex and Antigravity.
- Sign in once per tool on the Linux machine with your own subscription, without API keys. (Source: your decision of 2 Dec 2026)
- The laptop only coordinates. Build rounds, plan writing, cold reads and reviews can all run on your machine. (Source: your decision of 2 Dec 2026)
- One design for every extra machine: `boxes = "ssh"` sends work to your machine through the same round code that `boxes = "aws"` uses for AWS boxes (story FORGE-PROVIDER-3), so the two never drift apart. This story builds that shared round code first, with your ssh machine as its first provider, and does not wait for the AWS stories; story FORGE-PROVIDER-3 later adds AWS boxes as a second provider of the same code. Moving AWS reviews and planning onto boxes is a later change to that shared code. (Source: your decisions of 2 Dec 2026)

## Why

Forge can set up a developer’s Linux machine, but REMOTE-1’s unfinished ROUND part only covers Codex. Claude Code and Antigravity builds still rely on the laptop even when the Linux machine has room.

## Done when

1. **Reuse the existing SSH setup and replace REMOTE-1’s unfinished ROUND part with support for all three tools.**
2. **On a real Linux machine, each tool completes a normal Forge build round using the developer’s subscription. The worker’s tests run there, logs appear on the laptop, and commits return to the laptop’s branch.**
3. **Forge shows which machine is running the build, uses no laptop build slot for it, and can stop it through the usual command.**
4. **If the Linux machine cannot take a round, Forge explains why and runs it on the laptop. After a dropped connection, Forge brings back any remote commits before the item’s next round.**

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
