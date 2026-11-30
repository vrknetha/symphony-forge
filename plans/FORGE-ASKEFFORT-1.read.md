---
reader: antigravity (gemini-4-neon)
read_at: 2026-11-30T19:31:50.478696+00:00
seconds: 31.245
read_hash: 49b16e058fcafd67cf79ee9807f609a538508c06
round: 2
passed: yes
doc_seen: 49b16e058fcafd67cf79ee9807f609a538508c06
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 952c6d21ca565ae21af0bba155e01374ac74abd5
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

1. Blocking: Unproven: item 1: `forge ask "<question>" --effort <level>` crashes on Claude when no `--model` and no `[models.ask.claude]` are set
   Raise: Functional
   In `src/forge/story.py:997`, `_sdk_read` extracts the model with `models[models.index("--model") + 1] if models else None` (unlike `src/forge/story.py:993`, which checks `if "--model" in models`).
   Because `forge init` writes no `[models.ask]` entry (`src/forge/init.py:77-152`), a Codex session running `forge ask "<question>" --effort high` without `--model` picks Claude with `model=None` and `effort="high"`, so `src/forge/ask.py:73` passes `flags = ["--effort", "high"]` to `story._sdk_read`, which raises `ValueError: '--model' is not in list`.
   `src/forge/story.py` is missing from `EFFORT`'s Scope, and `test_1_effort_overrides_the_setting_for_one_question` only tests Claude with `[models.ask.claude]` configured and `--model` passed, so the test would pass while this primary command form crashes. Add `src/forge/story.py` to Scope, change `src/forge/story.py:997` to `if "--model" in models`, and cover a bare `--effort` ask on Claude with no `[models.ask.claude]` in `test_1`.
   Case: normal use - running `forge ask "<question>" --effort <level>` from a Codex session in a repo with no `[models.ask.claude]` configured
   Gain 5, Work 1, Harm 3
   Disposition: keep - fixed in the plan: `story.py` is in Scope and its line 997 changes to `if "--model" in models`; test_1 covers a bare `--effort` ask on Claude with no model and no Claude entry

2. Advisory: Done-when details #2 asserts exit code 2 for an invalid `--effort`, but Forge's CLI exits with code 1
   Raise: Plan gap
   In `src/forge/cli.py:75` and `src/forge/cli.py:90-92`, every subcommand uses `_Parser`, whose `error()` overrides `argparse.ArgumentParser.error()` and calls `repo.refuse(REFUSALS["usage"], ...)`. `src/forge/repo.py:79` defaults to `code=1`, and `src/forge/cli.py:195-197` returns `refusal.code`, so `forge ask Q --effort ultra` exits with code 1 (printing the usage refusal and `Next: forge ask --help`), not code 2.
   Update Done-when details #2 to expect exit code 1 and the invalid-choice refusal naming the five levels, so the builder neither hits a failing assertion nor alters `_Parser`.
   Gain 3, Work 1, Harm 1
   Disposition: keep - fixed in the plan: the plan now expects exit code 1 with the five levels named

3. Advisory: Done-when details #4 contradicts itself on whether `ask.py`'s `help` string changes
   Raise: Plan gap
   Done-when details #4 first tells the builder to update the `help`, `args` and `listing` strings in `src/forge/ask.py`, then states four sentences later that `tests/test_split_commands.py` does not change because `help` stays the same.
   `tests/test_split_commands.py:55-56` pins `src/forge/ask.py:12` (`"help": "Ask Codex, Claude or Gemini a question in a read-only turn"`) verbatim in `HELP_GOLDEN[""]`, so changing `help` would break that test. Remove `help` from the update instruction so only `args` and `listing` change.
   Gain 2, Work 1, Harm 1
   Disposition: keep - fixed in the plan: `help` is left unchanged; only `args` and `listing` change

4. Advisory: Unproven: item 4: `test_4_guide_and_listing_show_effort_and_old_settings_still_work` never checks the command listing
   Raise: Test
   Done-when item 4 requires both the shared guide and the command listing to show `--effort`, but `test_4` only checks `.claude/skills/forge/SKILL.md` and `.codex/skills/forge/SKILL.md` in a `forge init` client repo (where `src/forge/sync.py:772-777` never generates `docs/commands.md`) plus an existing `[models.ask]` setting.
   If `ask.py`'s `listing` or `docs/commands.md` is left un-updated, `test_4` still passes. Assert `--effort` appears in the command listing generated by `forge sync` in a `forge-source` repo (or in `docs/commands.md`).
   Gain 3, Work 1, Harm 1
   Disposition: keep - fixed in the plan: test_4 also checks `forge ask --help` and the `forge ask` row in `docs/commands.md`

## Round 2

No findings.
