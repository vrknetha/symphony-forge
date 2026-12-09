---
reader: codex (its own default model)
read_at: 2026-12-04T17:01:58.021894+00:00
seconds: 70.963
read_hash: 2a8cba089a612cf3aad865c51d683b1e168c3653
round: 2
passed: yes
doc_seen: 2a8cba089a612cf3aad865c51d683b1e168c3653
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 4df25ad71987dce41abc35084b0b929cf9e92f83
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a241fb-675e-7ea1-b598-e3c629aa137c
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

1. Blocking: The agent-tool filter excludes ordinary actions that need instructions inside that block.
   Raise: Plan gap. [Detail 4](plans/FORGE-GUIDECUT-2.md:65) puts retry-key instructions behind agent-tool keywords. Those instructions apply to every new create, send, pay or notify action ([brief.md](src/forge/templates/brief.md:624)). A backend task titled “Send invoices” need not contain any listed keyword, yet needs these instructions. The planned tests cover an MCP tool but would pass with this ordinary action missing its required text. The selection rule needs to cover the block’s non-agent actions too.
   Case: normal use - adding an invoice-sending endpoint.
   Gain 4, Work 2, Harm 3
   Disposition: cut (the retry-key rule stays always on, outside the agent-tools block; see Notes)

2. Blocking: The brief-removal task classifies worker merge-repair instructions as coordinator-only.
   Raise: Plan gap. [BRIEFOPEN](plans/FORGE-GUIDECUT-2.md:76) explicitly removes instructions for resolving source-guide conflicts and regenerating its copies. Workers perform that repair: [worker.py](src/forge/worker.py:159) hands an unresolved merge to the worker, and [brief.md](src/forge/templates/brief.md:119) explains how to repair the guide copies. Moving that rule into coordinator references contradicts the plan’s instruction to keep every builder rule: workers are told not to read that guide ([worker.py](src/forge/worker.py:61)). Keep this repair instruction available to workers.
   Case: normal use - a Forge worker receives conflicts in the guide template and its generated copies.
   Gain 4, Work 1, Harm 2
   Disposition: cut (the guide-conflict repair rule stays in the brief; removed from BRIEFOPEN's list)

## Round 2

No findings.
