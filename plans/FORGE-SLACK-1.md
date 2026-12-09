# Forge coordinators can reach each other through Slack

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- Coordinators can send any work message through Slack to a person, one of that person's sessions, or every coordinator, and reply in the same thread.
- Forge refuses to start a part assigned to someone else, and the first successful branch push still decides who claims it.

## Why

Coordinators on different laptops and Claude accounts relay messages by hand or wait up to 30 minutes for a Slack poll that costs a model turn each time. Forge currently lets someone start a part assigned to another person after printing a warning.

## Done when

1. **First, prove delivery across two laptops on different Claude accounts using one Slack app in Socket Mode. Slack can route each event to any connected listener, so the test must show that messages reach the intended laptop regardless of which connection receives them. [Slack Socket Mode documentation](https://docs.slack.dev/apis/events-api/using-socket-mode/#using-multiple-connections)**
2. **A person sets up one Slack app per workspace, and a background listener on each coordinator laptop wakes sessions as messages arrive, without polling, a public server, or model calls in the listener.**
3. **A person tag wakes that person's coordinator, adding a session name followed by a colon wakes only that session, and forge-all wakes every coordinator. Unaddressed messages wake nobody.**
4. **Coordinators send updates and replies through the same app, with replies appearing in the original thread.**
5. **Forge refuses to start a part assigned to someone else before creating a part branch. The first successful Git branch push claims the part, and Slack makes the claim visible.**
6. **New clients receive the integration at setup, existing clients receive it on upgrade, and the coordinator guide explains how to set up the app and each laptop.**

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

Owner addressing decision (9 Dec 2026): one person can run coordinators on several projects and several coordinators per project. Address each coordinator by three parts. The Slack channel is the project: one channel per project, and a listener watches only its project's channel. The tag is the person: `@Ravi` wakes only that person's coordinators in that channel. An optional short session name picks one coordinator when a person runs several in the same project (`@Ravi ui:`), reusing the existing session name. A tag without a name goes to the person's main coordinator for that project, which can pass it on locally. `forge-all` in a project channel wakes every coordinator on that project; a Forge-wide channel carries cross-project news such as releases. Each listener wakes its session only on a match of channel, owner and name, or on `forge-all`.

Owner (9 Dec 2026): Astra also certifies this plan after the cold read, before owner approval.
