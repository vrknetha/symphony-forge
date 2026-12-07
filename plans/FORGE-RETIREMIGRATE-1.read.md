---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T15:46:26.838853+00:00
seconds: 36.746
read_hash: 2df70355ce6c64ef901f80fce0795dbf80f48968
round: 2
passed: yes
doc_seen: 2df70355ce6c64ef901f80fce0795dbf80f48968
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: b977cfb4dd48b85d0afc33be84c74c1478c5f424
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

1. Blocking: `GUIDES` cannot delete both old migration guides through `forge sync` within its Scope without breaking either fresh `forge init` or `forge upgrade`'s sync-only check.
   Raise: Plan gap
   Case: normal use - fresh `forge init` and every client `forge upgrade` that removes the two old migration guides
   `GUIDES`'s Scope includes `src/forge/story.py` (`ships()` at `src/forge/story.py:88-106`), but omits both `src/forge/sync.py` and `src/forge/init.py`. If `story.ships()` emits `""` unconditionally for `.claude/skills/forge/migrate-skill.md` and `.codex/skills/forge/migrate-skill.md`, fresh `forge init` fails at `src/forge/init.py:423` because `repo.commit_state` (`src/forge/repo.py:1112`) runs `git add --` on every key of `sync.files(top, cfg)` and neither file exists. If `story.ships()` emits `""` only when the file exists (matching `CLAUDE.md` in `src/forge/githooks.py:178`), `sync.synced()` (`src/forge/sync.py:512-588`) only materializes paths listed in `inputs` (`src/forge/sync.py:512-515`) into its snapshot before calling `files(snapshot, cfg)` (`src/forge/sync.py:573`), so `sync.synced()` excludes both deletions, `review_skip.upgrade_only()` (`src/forge/review_skip.py:118-119`) returns `False`, and `tests/test_upgrade_to_installed_release.py:88` (`assert upgrade.env.review_calls() == reviews_before`) fails. Add `src/forge/sync.py` to `GUIDES`'s Scope (after `FORGE-SOURCES-1/GUIDE`, which `GUIDES` already waits on) and pin the conditional `story.ships()` deletion plus adding both guide paths to `sync.synced()`'s `inputs`.
   Gain 5, Work 1, Harm 4 (floor: migration)
   Disposition: keep - must prove GUIDES: Fresh init and live adoption leave both guides absent, and the installed-release smoke test shows sync deletes both old guides without triggering model review.

2. Blocking: Deleting `tests/test_migrate.py` breaks `tests/test_rules.py::test_4_one_test_per_rule`, while `tests/test_rules.py` is outside `COMMAND`'s Scope and historical specs must stay untouched.
   Raise: Plan gap
   Case: normal use - `COMMAND` deletes `tests/test_migrate.py` and runs the required `tests/test_rules.py` check
   `tests/test_migrate.py:502` defines `test_30_migrate` with no `STORY` constant, which is the only test covering criterion `30. **Migrate.**` in `docs/specs/lean-forge-v1.md:777`. `tests/test_rules.py:56-61` (`test_4_one_test_per_rule`, required every round and in CI) asserts every numbered acceptance criterion in `docs/specs/lean-forge-v1.md` has a matching `FORGE-NEXT-1` test, so deleting `tests/test_migrate.py` fails with `criteria with no test: [30]`. Because Done-when detail #3 keeps `docs/specs/lean-forge-v1.md` untouched, add `tests/test_rules.py` to `COMMAND`'s Scope and state that `test_4_one_test_per_rule` excludes retired criterion 30.
   Gain 4, Work 1, Harm 2
   Disposition: keep - must prove COMMAND: The coverage rule passes after removing the migration test by excluding only retired criterion 30 while preserving the historical spec.

3. Blocking: Done-when detail #1 requires exit code 2 for `forge migrate`, which contradicts Forge's CLI parser error exit code of 1.
   Raise: Plan gap
   Case: normal use - invoking `forge migrate` after removing its route from `src/forge/cli.py`
   Done-when detail #1 specifies checking that `forge migrate` exits with the parser's normal unknown-command error (`invalid choice`, exit 2). In `src/forge/cli.py:102-104`, `_Parser.error()` overrides `argparse.ArgumentParser.error()` to call `repo.refuse(REFUSALS["usage"], ...)`, which defaults to `code = 1` (`src/forge/repo.py:71, 77-84`) and causes `main()` (`src/forge/cli.py:269-271`) to return exit code `1`, not `2`. Update Done-when detail #1 to expect exit code `1` with `invalid choice` so `COMMAND` neither fails its own check nor alters `_Parser.error()` across the CLI.
   Gain 4, Work 1, Harm 2
   Disposition: cut removed the incorrect exit 2 requirement and kept the parser's normal unknown-command error in the check.

## Round 2

No findings.
