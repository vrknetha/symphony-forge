# Enforce module database boundaries at close

4 parts · Risks: wrong ownership can block a valid query · New moving parts: none

## What changes for you

- Forge points developers to the file, line, and table when their module directly accesses another module’s table. Close stops until they fix the access or add a waiver with a reason. (Source: the owner’s request, 11 Dec 2026)

Design: none (this adds a check to the existing close command without changing a screen or user flow)

## Why

Import checks catch forbidden imports, but direct table access still depends on review, and both starters use fixed lists for their cross-schema foreign-key checks.

## Done when

1. **Start with the existing changed-file checks in forge close and prove that a raw SQL join to another module’s table blocks close and names the offending line.**
2. **Close checks reads and writes through database models and raw SQL in both supported stacks, using the table’s declaring module folder or schema to determine ownership.**
3. **A waiver applies only to the line that carries it and must include a reason. Violations in untouched files do not block close.**
4. **Both starter foreign-key tests discover every non-core schema from the database and reject foreign keys between distinct non-core schemas.**
5. **New clients get the check at init, existing clients get it on upgrade, and close-reference.md and the database skill explain the rule and waiver.**

## Risks

- A wrong owner match could block ordinary work, especially where several modules store tables in the same schema. Check the declared owner and require an unambiguous match before blocking. Prove that local queries and shared retry keys pass.

## For the builders

### Done-when details

1. Add the gate beside `app_baseline.check` in `src/forge/close.py`. Reuse close’s resolved commit and changed-file list and read committed source and declarations. Run before close starts model review or waits for CI, including when model review is waived or reused. Prove with `forge close` on a new client that a multiline raw SQL join stops before review, names the exact line and schema-qualified table, and tells the developer to use the owning module’s service or add a reasoned waiver. Use this case to pin the shared checker entry point and diagnostic.
2. Build ownership from committed declarations. In TypeScript, use module server folders and matching Prisma schema files, with `@@map` for table names and `@@schema` for Postgres schemas. In Python, use `apps/api/app/<module>/` and SQLAlchemy declarations, including `__tablename__` and the schema in `__table_args__`. Prefer a known declaring module, falling back to a schema that identifies one module when the declaration lives in a shared location. This keeps auth and organisations distinct inside `core`. Map `mcp.IdempotencyKey` to its existing core retry helper in TypeScript, matching the Python model’s declaring folder. Share ownership between model and raw references. Recognize current server paths and earlier layouts where the declarations and folders identify a module.

   Check Prisma client and transaction reads and writes through model delegates, including statically resolved relation queries and nested writes. Check SQLAlchemy’s imported models, including aliases, in reads and writes through its session and statement APIs. Require an actual query or write so that imports, types, and public service calls can pass. Recognize literal SQL in both stacks’ raw-query APIs and SQL files under identified server modules. Resolve reads in `FROM` and `JOIN` and writes such as `INSERT`, `UPDATE`, and `DELETE`, including tables used as input to a write. Handle quoted names and case folding, and resolve unqualified names only when ownership is unambiguous. Pass over SQL comments, strings used as data, and query-local aliases. Parameterized values leave a static table name checkable. Queries with runtime table names or unresolved search paths stay with review. Use one table-driven close test for model reads and writes in both stacks and a raw write in each. Include correct local access, the shared retry helper, and ordinary source text as passing controls. Item 1 owns the raw join proof.
3. Inspect the full committed contents of files added or edited relative to the close baseline. Use the rest of the committed tree to resolve declarations. Skip deleted files, tests, generated paths, and migration directories. Accept `forge-db-ignore: <reason>` in a trailing comment on the line of the reported table reference. Use the source language’s comment syntax or a SQL comment inside a multiline query. Require a nonblank reason. The close waiver test starts with a violation already on the default branch in a separate file. Prove that a blank reason fails, a valid reason on one line leaves the next offense visible, and fixing or waiving the remaining line makes close pass.
4. In both existing starter database tests, use `pg_constraint` and join both ends to `pg_class` and `pg_namespace`. Flag a foreign key when its schema names differ and both are non-core application schemas. Include `public` and newly created schemas, and skip PostgreSQL system namespaces. Preserve the migrated starter’s table placement and schema drift checks. In a transaction in the test database, use two schema names absent from the starter. Reuse the same catalog query and assert zero after adding a same-schema link and a link to `core`, then one after adding a link between the two schemas. Assert in a `DO` block that raises an exception on a mismatch before `ROLLBACK`, so each starter’s `psql` helper reports failures through `ON_ERROR_STOP`. Run the existing starter proof in `tests/test_module_schemas.py` with `FORGE_STARTER_LIVE=1`.

   In `src/forge/feature_build.py`, keep `forge task feature` updating the Python table inventory for both query formats. Recognize the dynamic schema filters and leave that query intact. For clients with the two legacy `IN (...)` filters, keep adding the feature schema to both lists. Keep the existing refusal before any file writes when neither complete format is present. Extend the existing feature command tests to show that a fresh Python app gains the new inventory entry with its dynamic query intact, a client with the legacy filters gains the new schema in both lists, and an incomplete check still refuses without writing files. Share the existing Python client setup for the legacy case.
5. Package the gate with Forge. New and newly adopted clients with supported layouts get it with their first close. Existing clients get it from the installed release after `forge upgrade`, which runs that release’s sync and close. Sync publishes both host copies of the close reference and database skill. In the worker brief, revise the existing database-skill pointer in place to cover the close check and waiver. Keep the module-table paragraph tested verbatim and fit the brief within 48,000 bytes. Init copies the updated catalog tests from the selected starter. Upgraded apps keep their existing test sources and database schemas. Check both hosts’ guides on fresh init and extend the one earlier-to-installed upgrade test to check the refreshed guides and exercise the gate with the installed `forge` on the next code change.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RAW | Stop a foreign-table join at close | A raw SQL join to another module’s table stops close at the offending line. A reasoned waiver covers that line. Files outside the change stay out of the check. | 1, 3 | `src/forge/close.py`, `src/forge/db_boundaries.py`, `src/forge/db_sql.py`, `tests/test_close_database_boundaries.py` | `tests/test_close_database_boundaries.py::test_1_close_refuses_a_cross_module_raw_sql_join`, `tests/test_close_database_boundaries.py::test_3_close_uses_line_waivers_in_changed_files` | | no | |
| KEYS | Find foreign keys across newly added schemas | Both starters’ database checks reject foreign keys between distinct non-core schemas, including schemas added by `forge task feature`. | 4 | `src/forge/templates/starter/apps/api/test/database.e2e-spec.ts`, `src/forge/templates/starter-python/apps/api/tests/test_module_schemas.py`, `src/forge/feature_build.py`, `tests/test_feature_command.py` | Run `tests/test_module_schemas.py::test_4_each_module_keeps_its_tables_in_its_own_schema` with `FORGE_STARTER_LIVE=1` for both starters. Extend the Python cases in `tests/test_feature_command.py::test_2_the_new_feature_works_like_projects` and `tests/test_feature_command.py::test_6_unsupported_apps_refuse_without_changing_the_worktree`. | | no | |
| MODELS | Check database reads and writes in both stacks | Close rejects direct foreign-table model queries and raw reads and writes in both starters. | 2 | `src/forge/db_boundaries.py`, `src/forge/db_model_access.py`, `tests/test_close_database_boundaries.py` | `tests/test_close_database_boundaries.py::test_2_close_checks_model_and_raw_data_access_in_both_stacks` | RAW | no | |
| DELIVERY | Ship and explain the check | A new client gets the check and waiver guides at init, and an existing client gets them with its Forge upgrade. | 5 | `src/forge/templates/close-reference.md`, `src/forge/templates/skills/database/SKILL.md`, `src/forge/templates/brief.md`, `.claude/skills/forge/close-reference.md`, `.codex/skills/forge/close-reference.md`, `.claude/skills/database/SKILL.md`, `.codex/skills/database/SKILL.md`, `tests/test_database_boundary_delivery.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_database_boundary_delivery.py::test_5_init_installs_database_boundary_guides`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`. Run the existing checks in `tests/test_prompt_template_byte_limits.py` and `tests/test_module_tables_review.py`. | MODELS, KEYS | no | |

New moving parts: none

## Notes

- The check uses committed source and Forge’s Python runtime. Keep a small static check for the named inputs and share ownership and diagnostics between model access and raw SQL. Reuse the close harness in `tests/test_close.py`, with green CI and a clean review stub. The raw and model cases exercise the real gate.
- Scope checked against the started, unmerged parts listed for this plan. RAW and KEYS can start independently. RAW owns the close hook, raw SQL scan, and waiver rule. MODELS follows RAW and edits the shared checker to add model references and finish ownership resolution for both stacks. DELIVERY owns the guide templates and tracked copies. It uses the existing init and upgrade paths and waits for the check and both starter tests.
- The estimated counts of hand-edited production files are RAW 3, KEYS 1, MODELS 2 and DELIVERY 3. KEYS also changes three existing test files. DELIVERY regenerates four tracked guides with `uv run --frozen forge sync`. Expect each part to stay near or below 400 changed code lines and under 250 new hand-written test lines by reusing the close, starter, feature command and upgrade setups.
- Run Forge’s rule-label and file-size checks in each build round with `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.

### Choices made while answering notes

- Keep Python feature generation working with both schema-check formats. New clients discover schemas automatically, and older clients rely on the feature command to update their fixed lists. Keep the refusal for an incomplete check because adding a feature must preserve the database proof.
- Limit the worker brief edit to the existing database-skill pointer. The close reference and database skill carry the waiver syntax, and the brief can stay within 48,000 bytes while preserving the module-table guidance the existing test checks.
- Check both foreign-key counts inside the test transaction and run the live starter cases. The `psql` helper reports the final rollback result, so a count mismatch must fail before rollback.
