---
reader: codex (gpt-6.1-sol)
read_at: 2026-10-25T18:00:37.222037+00:00
seconds: 376.333
read_hash: 3e599de15f0438b8b551cbdf0523d6a88ee96bfe
round: 1
passed: no
doc_seen: 3e599de15f0438b8b551cbdf0523d6a88ee96bfe
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a17432-fea3-7943-b03d-3706c6bc4784
session:
loop_choice:
loop_reason:
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the doc was edited to remove it;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: Trap: Prisma generated-column drift: item 2 cannot pass the prescribed empty-diff check.
   Raise: Plan gap. [The plan:150](/plans/FORGE-SEARCH-1.md:150) pins `document Unsupported("tsvector")?` without `@default(dbgenerated())`, while the migration supplies a generated expression. The [pinned engine’s comparison](https://github.com/prisma/prisma-engines/blob/d1b3f377ca835d73fd50954a5e22128b9ebdd6b8/schema-engine/connectors/sql-schema-connector/src/sql_schema_differ/column.rs#L98-L99) treats that combination as a default change; its generated-column workaround requires the missing marker. This implies a nonempty migration diff.
   Case: normal use - running the required drift check after starter setup.
   Gain 4, Work 1, Harm 4

2. Blocking: The architecture test forbids files that this story requires.
   Raise: Plan gap. [The plan:290](/plans/FORGE-SEARCH-1.md:290) bans every occurrence of `SearchEntry` or `search_entry` outside the search module. The required Prisma schema and migration are outside it, and the rebuild test explicitly executes `DELETE FROM "SearchEntry"` outside it at line 299. A conforming implementation necessarily fails this check.
   Case: normal use - running `test_3` against the completed starter.
   Gain 4, Work 1, Harm 4 (floor: migration)

3. Blocking: Unproven: item 6: an older starter missing search is never tested at the refusal boundary.
   Raise: Test. [The plan:353](/plans/FORGE-SEARCH-1.md:353) requires the feature command to refuse this app before generating uncompilable event calls. Item 5 tests an adopted starter containing the current files; item 6 checks that sync preserves an existing app but never invokes the feature command. Omitting the new starter check passes both.
   Case: normal use - upgrading an earlier starter and then generating a feature.
   Gain 3, Work 2, Harm 3

4. Blocking: Unproven: item 5: generated features’ additional text fields are never searched through the API.
   Raise: Test. [The plan:315](/plans/FORGE-SEARCH-1.md:315) checks rendered `code` and `notes` expressions, but its live case searches only the title, following lines 285–289. Item 2 inserts body matches directly through SQL. An event upsert that stores only the title as the body passes these checks while code and notes searches fail.
   Case: normal use - finding an invoice by its code or a word in its notes.
   Gain 3, Work 2, Harm 3

5. Blocking: Unproven: item 2: the per-module limit is tested with only one permitted module.
   Raise: Test. [The plan:264](/plans/FORGE-SEARCH-1.md:264) supplies matching projects plus forbidden rows. A global five-row limit passes every stated assertion while withholding another permitted module’s results.
   Case: normal use - an All search matches both projects and generated invoices.
   Gain 3, Work 2, Harm 3

6. Blocking: Unproven: item 4: rebuilding every module is demonstrated only for projects.
   Raise: Test. [The plan:298](/plans/FORGE-SEARCH-1.md:298) creates and verifies only a project. The generated-feature checks require registration calls but never rebuild their records. A rebuild that processes only the projects source passes while leaving other modules absent.
   Case: normal use - rebuilding an app containing projects and generated features after an import.
   Gain 3, Work 2, Harm 3
