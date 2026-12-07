# Retire the old Forge migration command

2 parts · Risks: upgrades remove both old guide copies · New moving parts: none

## What changes for you

- New and newly adopted client repos get no migration command or guide. (Source: the owner's request, 7 Dec 2026.)
- Upgrades remove the command and both installed copies of its guide while preserving old Forge and gstack files. (Source: the owner's request, 7 Dec 2026.)

Design: none (this retires a command and its guide)

## Why

Forge still offers and documents a way to move older repos after the owner ended support for that move. People and agents can still follow those instructions and start an unsupported conversion.

## Done when

1. **Forge help omits migrate, and invoking it reports an unknown command.**
2. **New and newly adopted client repos have no migration guide, and upgrading an existing client removes it from both skill folders.**
3. **Active guides stop directing people to run migrate, and past decision documents remain intact.**
4. **Migration-only code, tests and fixtures are removed, and shared adoption coverage and the installed-release smoke test still pass.**

## Risks

The upgrade pull request deletes the two Forge-managed migration guides, including edits committed to those copies. Reverting the pull request restores them.

## For the builders

### Done-when details

1. Run the current CLI through `forge --help` and `forge migrate`. Check that help omits `migrate` and the call exits with the parser's normal unknown-command error (`invalid choice`, exit 2). Refresh the tracked command index from the remaining command declarations.
2. Use the existing `forge sync` deletion mechanism for exactly `.claude/skills/forge/migrate-skill.md` and `.codex/skills/forge/migrate-skill.md`. Test a fresh init and a live adoption. Both paths should leave both files absent. In the existing installed-release smoke test, commit both old guide copies and representative old Forge and gstack files to the client before upgrade. Verify the upgrade commit deletes the guide copies and preserves the old files and their contents. Keep the smoke test's checks for older records and work in progress.
3. Remove the migration directions from the README, the repo guide and the source Forge skill. Regenerate both installed skill copies and settings references. The settings reference and builder brief describe the initial settings exception for adoption. Check the active guides, including the generated command index, for leftover `forge migrate` instructions and links to the retired guide. Verify that `docs/decisions/` and historical specs are untouched.
4. Delete the old command, the first-merge handling specific to it, the migration-only tests and their copied-client fixture. Keep live adoption's branch, settings, check selection, human merge and branch protection coverage. Give its review setup to the adoption test before removing the migration test it imports. Preserve the shared tests for command registration, default-branch protection, CI runner selection and Git environment isolation. Run the installed-release smoke test to finish the story.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| COMMAND | Retire the command | Remove the CLI entry and old conversion implementation, update the command index, and remove migration-only cases while keeping adoption working. | 1, 4 | `src/forge/cli.py`, `src/forge/migrate.py`, `src/forge/close.py`, `src/forge/task.py`, `src/forge/land.py`, `src/forge/nextstep.py`, `docs/commands.md`, `tests/test_split_commands.py`, `tests/test_contracts.py`, `tests/test_live_adopt.py`, `tests/test_land.py`, `tests/test_onechat_registry.py`, `tests/test_ci_runner_selection.py`, `tests/test_close_preserves_default_settings.py`, `tests/test_temporary_git_repositories_ignore_inherited_environment.py`, `tests/test_fix_plan_without_branch_protection.py`, `tests/test_fix_forge_s_branch_protection_keeps_required.py`, `tests/test_migrate.py`, `tests/test_trim_migrate.py`, `tests/test_fix_forge_migrate_active_plan.py`, `tests/test_fix_forge_migrate_moves_a_client_s_old_verif.py`, `tests/test_fix_forge_migrate_sets_aside_client_owned_fi.py`, `tests/test_migration_keeps_stage_records_in_their_story.py`, `tests/fixtures/copied-client/**` | Run `tests/test_split_commands_rest.py` for CLI help and refusal. Run the other retained tests in Scope for live adoption and merge, registration, settings, branch protection, runner choice and Git isolation. | | Yes | |
| GUIDES | Remove the migration guides | Stop shipping both old guides and remove them on upgrade. Refresh active guidance and prove the upgrade preserves client files. | 2, 3, 4 | `src/forge/story.py`, `src/forge/templates/migrate-skill.md`, `.claude/skills/forge/migrate-skill.md`, `.codex/skills/forge/migrate-skill.md`, `README.md`, `docs/guide.md`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `src/forge/templates/settings-reference.md`, `.claude/skills/forge/settings-reference.md`, `.codex/skills/forge/settings-reference.md`, `src/forge/templates/brief.md`, `tests/test_client_setup_and_migration.py`, `tests/test_setup.py`, `tests/test_split_ships.py`, `tests/test_upgrade_to_installed_release.py`, `tests/test_trim_guide.py`, `tests/test_fix_after_forge_migrate_old_forge_leftovers.py` | Run `tests/test_client_setup_and_migration.py`, `tests/test_setup.py`, `tests/test_split_ships.py` and `tests/test_upgrade_to_installed_release.py`. Check active guide text and the diff against the historical documents. | COMMAND, FORGE-SOURCES-1/GUIDE, FORGE-TESTSETUP-1/TOOLS | Yes | |

New moving parts: none

## Notes

- Both parts must merge before the release ships this retirement. `COMMAND` owns the command index and can start first. Its diff exceeds the usual 400 lines because the retired command module is 673 lines and its test and fixture deletions belong with it.
- `GUIDES` waits for the source-guide work before editing the builder brief, guide inventory test and installed-release smoke test. It waits for test setup before editing the README. The companion and shared pull request input parts touch separate sections of the coordinator skills. Apply the retirement to the migration section and regenerate the tracked copies from the combined source. Keep the unrelated test setup changes in the shared test files.
- Keep historical branch and record readers, older pinned-release fixtures and database migration checks. The upgrade uses the existing sync and upgrade pull request to remove the two exact guide paths.
