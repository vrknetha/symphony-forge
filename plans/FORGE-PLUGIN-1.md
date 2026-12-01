# Give Forge’s Claude Code plugin a unique name

1 part · Risks: removes Forge's old Claude Code install and resets its pane setting · New moving parts: none

## What changes for you

- Forge's Claude Code plugin, the one that shows the Forge pane, gets the name symphony-forge. Its marketplace (the list Claude Code installs it from) gets the same name. Before, both were called forge, the same name as another publisher's plugin. On one client machine that other plugin's tools stopped working after a plugin reload. (Source: the owner's request, 1 Dec 2026)
- The first `forge sync` with the new Forge installs the plugin under its new name before removing Forge's old user install. It cleans up the old marketplace only when it belongs to Forge (from `vrknetha/symphony-forge` or `knacklabs/symphony-forge`) and nothing else uses it. Another publisher's `forge` plugin and marketplace stay as they are. Later syncs update the new plugin. `forge upgrade` runs the same sync.
- The `forge` skill and `/forge` command keep their names. `/forge` opens the same pane. After the move, type `/reload-plugins` or restart Claude Code once, as after any plugin update.
- The pane setting "When the Forge pane opens" goes back to "typed" (the default) after the move. Claude Code keeps that setting under the plugin's name, so the new name starts with the default. If you chose "always", set it again in `/config`. Forge does not edit Claude Code's own settings file.
- A new client repo gets the new user-scoped plugin at setup. An existing client repo gets it on its first sync or upgrade with the new Forge. Claude Code keeps the plugin in the user's install on that machine.

Design: none (the rename uses the existing setup, sync, upgrade and pane flows)

## Why

Claude Code uses plugin names to identify their skills and tools. On a client machine the other publisher's tools stopped working after `/reload-plugins` on v1.2.55. Both publishers used the name `forge`, so cleanup needs the old marketplace's source to tell them apart.

## Done when

1. **Both manifests publish `symphony-forge`. Setup, sync and the run reference use `symphony-forge@symphony-forge` for installation and updates. `/forge` still opens the pane.**
2. **Sync and upgrade install the replacement before removing the old user-scoped `forge@forge` and its marketplace. Cleanup requires a marketplace pointing to `vrknetha/symphony-forge` or `knacklabs/symphony-forge` and preserves any other installations. A second sync updates the replacement without repeating the move.**
3. **Tests cover a fresh install, an update, a move from each Forge source and preservation of another publisher's `forge` installation and marketplace alongside the new plugin.**

## Risks

Removing the old marketplace can also remove other installs that use it. Forge leaves the marketplace registered when another install still uses it. The replacement starts with the default pane setting, "typed".

- Claude Code reads the marketplace file from the main branch. Between the rename and the release cut, the catalog can carry the new name while it still points at the v1.2.55 tag. Merge this part just before the release cut. If installing the replacement fails, sync gives its existing retry warning and leaves the old install in place.
- If someone has already removed the old marketplace, its source is unknown and Forge leaves any remaining `forge@forge` install alone.

## For the builders

### Done-when details

1. Rename the marketplace and its entry in `.claude-plugin/marketplace.json` and the plugin in `src/forge/mod/.claude-plugin/plugin.json`. Keep the release version, source and `userConfig.pane`. In `src/forge/sync.py`, `install_mod` adds the new marketplace when absent, refreshes it by name, and installs or updates `symphony-forge@symphony-forge` at user scope. Init and adoption already call `install_mod`. Sync runs it from the installed Forge before forwarding repo file generation to the repo's pinned Forge. Upgrade already runs the new release's sync. The pane ID and command name in `src/forge/mod/hooks/register.ts` stay `forge`.

   Update the commands and migration guidance under “Installing the mod” in `src/forge/templates/run-reference.md`. Name the plugin in the pane section of `src/forge/templates/skill.md` and point to that installation guidance. Refresh the two guides in both checked-in host folders.

   Update `test_5_sync_turns_on_the_mod` for fresh install, update, failure handling, pinned-repo sync and manifest names. Also update the init and release assertions and the existing Claude stubs that represent a current install. The `real-local-install` case still proves that an isolated Claude Code session can reload the installed plugin and open `/forge` from a local release tag. Update the plugin identity in the native pane fixtures and in `tests/test_pane_session.py` log checks, including the checks that would otherwise skip the tests. Keep the slash command assertions for `/forge` and use the pinned Claude Code plugin job for these checks.

2. Replace the old special case in `install_mod`. Verify ownership from the `forge` marketplace row. Accept `source: github` with the exact `repo` for either Forge repository, or `source: git` with the exact HTTPS GitHub URL for either repository, with or without `.git`. Missing and unrecognized sources get no cleanup.

   Add `vrknetha/symphony-forge` when the new marketplace is absent. If the old `forge` marketplace already uses that GitHub shorthand, add the same repo as `https://github.com/vrknetha/symphony-forge.git` so Claude Code can register the new marketplace while the old one still exists. Refresh `symphony-forge` and install or update the new user-scoped plugin before any legacy cleanup. Confirm the replacement user install in the plugin list before deleting anything. Use Claude Code's CLI for all writes.

   For a verified old marketplace, uninstall only the user-scoped `forge@forge` if present. Remove the `forge` marketplace with `claude plugin marketplace remove forge` (that command takes no `--scope` flag; drop the flag that `sync.py:827` passes today) only if the installed list shows no other install from that marketplace, including `forge@forge` at a different scope. If another install still uses the marketplace, leave its registration in place. Keep the existing one-line warning and success exit when the Claude CLI fails. On retry, use Claude Code's current state so a completed install or uninstall need not be repeated.

   Move the existing retired-publisher test from `tests/test_package_installs_from_pypi.py` to `tests/test_plugin_rename.py`. In `test_2_sync_moves_forge_s_own_plugin_to_the_new_name`, prove through `forge sync` that both Forge sources move, including a legacy HTTPS registration. Check that installation precedes cleanup, a second sync only updates the replacement, a failed replacement leaves the old install in place, and another scope's install keeps the marketplace registered. Let the shared stub track marketplace rows and installed IDs with their scopes so a second sync sees the first one's results. Extend `real-local-install` with the same-source rename using local Git and the pinned real Claude CLI. In the existing installed-release upgrade test's `new` case, verify that `forge upgrade` reaches legacy cleanup through the new release's sync. The earlier-adopted case keeps its existing coverage.

3. In `test_3_another_publisher_s_forge_is_left_alone`, start with a marketplace `forge` from another repo, its user-scoped `forge@forge` and another qualified install such as `forge@claude-community`. Run `forge sync` and verify the replacement is installed next to them without a legacy uninstall or marketplace removal. Also cover a legacy ID whose source can no longer be established. The fresh install and update cases from item 1 complete this set.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RENAME | Rename the plugin and move machines to it | Publishes the new plugin, moves Forge's verified user installs and updates the run reference | 1, 2, 3 | `.claude-plugin/marketplace.json`, `src/forge/mod/.claude-plugin/plugin.json`, `src/forge/sync.py`, `src/forge/templates/skill.md`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/SKILL.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/SKILL.md`, `.codex/skills/forge/run-reference.md`, `src/forge/mod/hooks/pane.test.ts`, `tests/fixtures/pane-real-data.test.ts`, `tests/test_pane_session.py`, `tests/test_plugin_rename.py`, `tests/test_mod_sync.py`, `tests/test_mod_install.py`, `tests/test_package_installs_from_pypi.py`, `tests/test_board_running_review.py`, `tests/test_upgrade_to_installed_release.py`, `tests/test_release_version.py`, `tests/test_story.py`, `tests/claude_plugin_stub.py`, `tests/conftest.py`, `tests/stubs/claude`, `.test_durations` | `tests/test_plugin_rename.py::test_2_sync_moves_forge_s_own_plugin_to_the_new_name`, `tests/test_plugin_rename.py::test_3_another_publisher_s_forge_is_left_alone`, `tests/test_mod_sync.py::test_5_sync_turns_on_the_mod` (including `real-local-install` and `native-plugin-checks`), `tests/test_board_running_review.py::test_2_init_delivers_the_board_plugin`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs[new]`, `tests/test_release_version.py`, `tests/test_pane_session.py`, `tests/test_pane_decision_and_test_output.py`, `tests/test_guide_reference.py`, `tests/test_rules.py::test_4_one_test_per_rule`, `tests/test_rules.py::test_5_forge_stays_small` | | yes | |

New moving parts: none

## Notes

- Target the next release after v1.2.55. Merge RENAME just before the separate release bump, which moves the marketplace `ref` to the new tag whose `plugin.json` carries the new name. The release notes should explain the first sync, `/reload-plugins` and how to set “always” again in `/config`.
- Keep Claude Code in charge of plugin settings. The replacement starts with “typed,” the same default that applied in the earlier move from knacklabs.
- Isolated Claude Code 2.1.322 with local Git confirmed that adding the same shorthand twice returns success while keeping the old marketplace name. The HTTPS Git registration allowed the new and old names to coexist. The reverse also worked when the old entry used the Git URL. The same probe confirmed that removing the last marketplace registration also uninstalls its local-scope plugin, even when listed from another working directory. [Claude Code marketplace commands](https://code.claude.com/docs/en/plugins/cli-reference#plugin-marketplace-remove)
- Claude Code 2.1.333 returned the repository at the top level of the GitHub marketplace row. A directory marketplace has a path and no repository. The probes used temporary homes and local repositories. The release and live client checks belong to the builder.
- The repo has one installed-release upgrade test. Reuse it for the upgrade handoff. Keep the source, collision and retry cases at the sync boundary. Update `.test_durations` for the changed test IDs with the existing timing workflow.
- The README, `docs/` and doctor have no active plugin ID to rename. The run reference is the shipped command reference. The runtime pane code uses `forge` for the slash command and pane ID.
