---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-11T15:35:48.099453+00:00
seconds: 50.757
read_hash: 45938c3d17f608493ff41b4209f21acbbab5b93b
round: 2
passed: yes
doc_seen: 45938c3d17f608493ff41b4209f21acbbab5b93b
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: cdeba75ce6e713d00ef32c921bd8722b424b4b39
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

1. Blocking: `KEYS` breaks `forge task feature` on newly initialized Python starter apps
   Raise: Functional
   `src/forge/feature_build.py:226-237` matches `(source|target)_schema.nspname IN (...)` in `apps/api/tests/test_module_schemas.py` and refuses (`if filter_count != 2`) with `"The schema ownership check is missing in apps/api/tests/test_module_schemas.py."` `tests/test_feature_command.py:185-189` asserts those two `IN (...)` lists include the new feature's schema, and `tests/test_feature_command.py:832-833` asserts replacing `target_schema.nspname IN` with `NOT IN` causes that refusal. Removing the fixed `IN (...)` list in `src/forge/templates/starter-python/apps/api/tests/test_module_schemas.py:70-71` breaks `forge task feature` on every new Python app and fails `tests/test_feature_command.py`, yet neither `src/forge/feature_build.py` nor `tests/test_feature_command.py` is in `KEYS`'s Scope or mentioned in the plan. Update `KEYS` to include both files, keeping `_build_python` updating legacy `IN (...)` filters on older apps while accepting the new dynamic schema query without rewriting it.
   Case: normal use - running `forge task feature` in a newly initialized Python starter app refuses because `feature_build.py` still requires the two fixed `nspname IN (...)` filters
   Gain 4, Work 2, Harm 3
   Disposition: keep The catalog change stays with a compatibility update in KEYS so new and existing Python clients can still add modules. Extend the existing command tests to cover both query formats and the refusal for an incomplete check.

2. Blocking: `DELIVERY`'s edit to `src/forge/templates/brief.md` collides with its 48,000-byte limit and a verbatim test assertion
   Raise: Plan gap
   `src/forge/templates/brief.md` is currently 47,957 bytes, leaving only 43 bytes under the 48,000-byte cap enforced by `tests/test_prompt_template_byte_limits.py:8`. Meanwhile, `tests/test_module_tables_review.py:26-30` and `:69` assert verbatim the existing paragraph at `src/forge/templates/brief.md:591-593`. Adding the close check and `forge-db-ignore: <reason>` waiver note to `brief.md` will push it past 48,000 bytes, while rewriting lines 591-593 to save bytes will fail `tests/test_module_tables_review.py:69`. Neither constraint nor test is named in `DELIVERY`. State in `DELIVERY` how the `brief.md` edit stays within 48,000 bytes (for example, tightening existing prose in `brief.md` and updating `tests/test_module_tables_review.py` if lines 591-593 change).
   Case: normal use - `DELIVERY` adds the close check and waiver guidance to `src/forge/templates/brief.md` and fails `tests/test_prompt_template_byte_limits.py` or breaks `tests/test_module_tables_review.py`
   Gain 4, Work 1, Harm 2
   Disposition: cut Limit the brief edit to its existing database-skill pointer so the brief fits within 48,000 bytes and preserves the tested module-table paragraph.

3. Advisory: Trap: `psql -c` drops `SELECT` output before `ROLLBACK` in both starter helpers: item 4
   Raise: Plan gap
   Both starter `psql` helpers (`src/forge/templates/starter/apps/api/test/helpers.ts:73-81` and `src/forge/templates/starter-python/apps/api/tests/test_soft_delete.py:26-52`) run `psql ... -v ON_ERROR_STOP=1 -c <sql>`. Because `psql -c` sends a multi-statement string through `PQexec` and prints only the last statement's result, passing `BEGIN; ...; SELECT count(*) ...; ROLLBACK;` prints only `ROLLBACK` and discards the `SELECT` output. Because `FORGE_STARTER_LIVE` is unset in `.github/workflows/forge.yml` (live starter tests run nightly in `.github/workflows/starter-smoke.yml`), a broken `SELECT ...; ROLLBACK;` assertion would pass PR CI unless run live. Note in item 4 that the transaction check through `psql(sql)` should verify the catalog query count inside a `DO $$ ... $$` block before `ROLLBACK` (raising an exception on mismatch under `ON_ERROR_STOP=1`).
   Gain 3, Work 1, Harm 2

## Round 2

4. Advisory: Revising the database-skill pointer in `src/forge/templates/brief.md` hits a second verbatim test or misses database-topic briefs
   Raise: Plan gap
   `src/forge/templates/brief.md` has two database-skill pointers: lines 601–603 inside `<!-- if database -->` are asserted verbatim by `tests/test_database_review.py:21-25` and `:61`, while line 613 inside `<!-- if database-reference -->` is only rendered when the `database` topic is inactive (`src/forge/worker.py:962-967`), so database, module, and query briefs omit it. In `DELIVERY`, either preserve lines 601–603 and place the concise close-check/waiver pointer elsewhere inside `<!-- if database -->` (within the 48,000-byte cap alongside line 613 if non-database briefs also need it), or include `tests/test_database_review.py` when checking the edit.
   Gain 3, Work 1, Harm 2
