---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-02T17:51:32.321942+00:00
seconds: 24.006
read_hash: c02918d782a3d2cbccd6c5a4fdbcc563ec0a07af
round: 2
passed: yes
doc_seen: c02918d782a3d2cbccd6c5a4fdbcc563ec0a07af
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: ad42df1be1acc1f4cceb1292b1e5e8a95e6fdade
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

1. Blocking: Clarify whether `review_backup = "antigravity"` is exempt from `tools` in single-tool repos (`tools = "claude"` or `"codex"`).
   Disposition: cut Antigravity can serve as the backup only with `tools = "both"`, following the existing automatic retry rule. The planned stop test covers the single-tool case.
   Raise: Plan gap
   `plans/FORGE-REVIEWBACKUP-1.md:34,36` accepts `review_backup = "antigravity"` and requires the named backup to "be allowed by `tools`", while reusing `src/forge/review_retry.py`. In the codebase, `tools` accepts only `("both", "claude", "codex")` (`src/forge/repo.py:578-581`), and `forge init` writes `tools = "claude"` or `tools = "codex"` when only one of those two is signed in even if Antigravity is installed (`src/forge/init.py:186-197`). Existing explicit selectors allow `"antigravity"` regardless of `tools` (`src/forge/task.py:262`, `src/forge/repo.py:813`, `src/forge/roles.py:109`), whereas `src/forge/review_retry.py:22` checks `cfg["tools"] not in ("both", family)` and rejects `"antigravity"` unless `tools = "both"`. Pin which rule applies to `review_backup = "antigravity"` in Done-when details 2 and cover it in `test_2_close_explains_why_the_backup_cannot_review`.
   Case: normal use - a repo initialized with `tools = "claude"` or `"codex"` where Antigravity is installed sets `review_backup = "antigravity"`
   Gain 4, Work 1, Harm 2

2. Advisory: `src/forge/templates/brief.md` still states that an explicit `reviews` setting always prevents reviewer fallback.
   Raise: Not done
   `src/forge/templates/brief.md:196-197` says "If Autoreview reports an unreadable finding body on its second attempt, Forge can try one other signed-in reviewer family that did not build the change. An explicit `reviews` setting always applies." `plans/FORGE-REVIEWBACKUP-1.md:45` updates `src/forge/templates/skill.md` and its synced copies but omits `src/forge/templates/brief.md`, leaving that sentence contradicting `review_backup`.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
