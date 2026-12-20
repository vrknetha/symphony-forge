---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-06T17:41:55.409490+00:00
seconds: 481.842
read_hash: fcfc65def40c7011ba5319fab9e6da63f8a164d8
round: 1
passed: yes
doc_seen: fcfc65def40c7011ba5319fab9e6da63f8a164d8
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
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

1. Advisory: Notes misidentifies the pair parser in `src/forge/prcheck.py`
   Raise: Plan gap
   In `plans/FORGE-AUDIT-CLEANUP-1.md:52`, the `argparse` row explains the skip by citing `sys.argv` in the generated status script and saying the entry point already takes an `argparse.Namespace`, which misses the actual hand-rolled pair parser at `src/forge/prcheck.py:595-597` (`given = dict(zip(args.args[::2], args.args[1::2]))`). `Skip` is still the right disposition because `src/forge/cli.py:134-139` and `src/forge/prcheck.py:747-752` pass hook options in `args.args` so `pr_check` emits `REFUSALS["usage"]` instead of `argparse`'s default usage error, and preserving that refusal with `argparse` adds more code than those three lines. Updating that Notes row keeps `HELPERS`'s recorded skip evidence aligned with the code without changing Scope.
   Gain 2, Work 1, Harm 1
