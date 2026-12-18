# Read Slack text and Markdown file attachments in forge-slack

<n> parts · Risks: ... · New moving parts: ...

## What changes for you

- New Slack apps created from the shipped manifest include the files:read permission so forge-slack can read attached files, while older apps without that permission continue working and show a clear tip to add the scope.
- When someone posts a text or Markdown file in Slack, forge-slack downloads supported UTF-8 attachments within size limits, saves them safely for the coordinator to read without leaking bot tokens on cross-host redirects, and includes attachment metadata in the delivered receipt.
- People can post captionless file attachments in tracked Slack threads and have them routed to the coordinator instead of being dropped.

## Why

Coordinators cannot read text or Markdown files attached to Slack messages, and captionless file_share posts in tracked threads are ignored because empty message text is currently dropped.

## Done when

1. **The shipped Slack app manifest includes files:read, and older apps missing files:read degrade cleanly with a scope tip instead of failing message delivery.**
2. **Delivered Slack receipts include attachment metadata and saved local file paths for supported UTF-8 text and Markdown files (.md, .txt, json, yaml, csv, log, and code) within bounded size limits.**
3. **Downloading Slack attachments never sends the bot token to cross-host redirect targets.**
4. **Captionless file_share posts in tracked threads are delivered to the tracked coordinator session.**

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
