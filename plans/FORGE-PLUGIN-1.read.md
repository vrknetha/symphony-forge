---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-01T23:30:17.878375+00:00
seconds: 27.111
read_hash: e846e31d016154c627c50ea91a2e91f091aeaebc
round: 2
passed: yes
doc_seen: e846e31d016154c627c50ea91a2e91f091aeaebc
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 4ce5640ad43a7ae0e23ac8090030d784053e67b2
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice:
loop_reason:
read_bar: narrow
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the edit only removes or narrows plan text;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

If a repair would add a table, column, flow, sign-in or question, defer it or ask the owner.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: Done-when detail 2 says "Remove `forge` at user scope", preserving the invalid `--scope user` flag on `claude plugin marketplace remove` from `src/forge/sync.py:827`.
   Raise: Functional
   Case: normal use - every existing Forge machine running `forge sync` or `forge upgrade` after the rename executes the old-marketplace removal command.
   `src/forge/sync.py:827` currently runs `run("marketplace", "remove", "forge", "--scope", "user")` (previously tested only against the permissive stub `tests/claude_plugin_stub.py:16-25` in `tests/test_package_installs_from_pypi.py:60`). Claude Code's `claude plugin marketplace remove <name>` takes no `--scope` option — matching `docs/guide.md:957` (`claude plugin marketplace remove openai-codex`), `src/forge/sync.py:829-830` (`marketplace add` / `update` without `--scope`), the plan's own linked CLI reference (`code.claude.com/docs/en/plugins/cli-reference#plugin-marketplace-remove`), and the plan's own Notes observing that marketplace removal affects local-scope installs too. Leaving "Remove `forge` at user scope" in Done-when detail 2 directs the builder to keep `--scope user`, which real Claude Code rejects, failing the planned real-Claude `real-local-install` rename test and leaving every upgrading user with a persistent warning and the old `forge` marketplace still registered. Specify `claude plugin marketplace remove forge` (without `--scope user`) in Done-when detail 2 and drop `"--scope", "user"` from `src/forge/sync.py:827`.
   Gain 4, Work 1, Harm 4

   Disposition: cut - Done-when detail 2 now removes the marketplace with `claude plugin marketplace remove forge` and no `--scope` flag.

## Round 2

No findings.
