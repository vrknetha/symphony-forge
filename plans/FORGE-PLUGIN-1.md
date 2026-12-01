# Give Forge’s Claude Code plugin a unique name

1 part · Risks: removes the old Forge plugin from each person's Claude Code · New moving parts: none

## What changes for you

- Forge's Claude Code plugin, the one that shows the Forge pane, gets the name symphony-forge. Its marketplace (the list Claude Code installs it from) gets the same name. Before, both were called forge, the same name as another publisher's plugin. On one client machine that other plugin's tools stopped working after a plugin reload. (Source: the owner's request, 1 Dec 2026)
- The first `forge sync` on a machine with the new Forge moves it to the new name. It removes the old Forge plugin and the old forge marketplace, then adds the new ones. It does this only when the old marketplace is Forge's own (from vrknetha/symphony-forge or knacklabs/symphony-forge). A forge plugin or marketplace from another publisher stays as it is. The next sync changes nothing more. `forge upgrade` runs sync, so it moves the machine too.
- `/forge` keeps working. It opens the same pane, because the command's name does not come from the plugin's name. After the move, type `/reload-plugins` or restart Claude Code once, as after any plugin update.
- The pane setting "When the Forge pane opens" goes back to "typed" (the default) after the move. Claude Code keeps that setting under the plugin's name, so the new name starts with the default. If you chose "always", set it again in `/config`. Forge does not edit Claude Code's own settings file.
- What each repo gets: the plugin belongs to the machine, not to a repo, so no repo file changes. A new client repo gets the new plugin from `forge init`. An existing client repo's machine moves to it at the first `forge sync` or `forge upgrade` with the new Forge. A machine that still runs an older Forge keeps its installed plugin and shows one warning on each sync until it upgrades Forge.

Design: none (the pane and the /forge command do not change)

## Why

Claude Code names a plugin's skills and tools after the plugin. Two plugins called forge share one name space, and on a client machine the other publisher's tools dropped out after `/reload-plugins` on v1.2.55. The old name also makes cleanup unsafe: "forge" alone does not say which publisher a plugin comes from, so the move checks where the old marketplace points.

## Done when

1. **Both plugin files publish the name symphony-forge, and `forge init` and `forge sync` install or update symphony-forge@symphony-forge, after which `/forge` opens the pane.**
2. **On a machine whose forge marketplace points at vrknetha/symphony-forge or knacklabs/symphony-forge, `forge sync` removes forge@forge and the forge marketplace, then installs symphony-forge@symphony-forge, and a second sync makes no move again.**
3. **A forge marketplace or forge@forge plugin from any other publisher is never removed, and symphony-forge@symphony-forge is installed next to it.**

## Risks

Risks: removes the old Forge plugin and marketplace from each person's Claude Code. Only Forge's own marketplace (from one of the two Forge sources) and its plugin are removed, and the new plugin is installed in the same sync. The pane setting goes back to "typed".

Accepted limits:
- Claude Code reads the marketplace file from the main branch, so the rename reaches people as soon as this part merges, but its plugin source still points at the v1.2.55 tag until the release bump moves it. Merge this part right before the next release cut. In between, a machine running an older Forge gets one warning on each sync and keeps its installed plugin.
- A forge@forge plugin with no forge marketplace left (removed by hand) is left alone, because Forge cannot tell its publisher.

## For the builders

### Done-when details

1. Rename in `.claude-plugin/marketplace.json` (top-level `"name"` and `plugins[0].name`) and `src/forge/mod/.claude-plugin/plugin.json` (`"name"`). Keep `userConfig.pane`, the version and the `source` block. In `src/forge/sync.py` `install_mod` (line 805), every `forge@forge` becomes `symphony-forge@symphony-forge`, the marketplace looked up and updated is the one named `symphony-forge`, and `marketplace add vrknetha/symphony-forge` runs when no marketplace named `symphony-forge` is listed. The pane's command name (`$.command.register({ name: 'forge' })` and `PANE = 'forge'` in `src/forge/mod/hooks/register.ts`) does not depend on the plugin name: do not change `register.ts`. `forge init` and adoption already call `sync.install_mod` (`src/forge/init.py` lines 427 and 496), so they need no change. Update `src/forge/templates/run-reference.md` "Installing the mod" (lines 300 to 310) to name the new marketplace and plugin and describe the move in two sentences, and regenerate its copies `.claude/skills/forge/run-reference.md` and `.codex/skills/forge/run-reference.md` with `forge sync`. This is the shipped guide change the review rules ask for; `skill.md`'s pane section names no plugin and stays.
   Tests (extend, do not add): `tests/test_mod_sync.py::test_5_sync_turns_on_the_mod` (STORY FORGE-MOD-1) already proves install and update at user scope and that the marketplace file tracks the release. Change its expected calls and its `marketplace-version` case to the new names. Its `real-local-install` case (`tests/test_mod_install.py::real_claude_sync_installs_from_local_release_tag`, real Claude, run by the `plugin` job in `.github/workflows/forge-next.yml`) registers a local marketplace from the shipped manifest, runs `forge sync`, then reloads and opens `/forge`: change its `forge@forge` lookups (lines 102 and 109) to `symphony-forge@symphony-forge`. That case is the proof that `/forge` opens the pane from the renamed plugin. `tests/test_board_running_review.py::test_2_init_delivers_the_board_plugin` asserts the init install: change its id. `tests/test_release_version.py` finds the marketplace entry by `plugin["name"] == "forge"`: change it to `symphony-forge`.
   Stubs that answer `claude plugin ... list --json` must list the new names so sync stays at its steady state: `tests/claude_plugin_stub.py`, `tests/conftest.py` (around line 647), `tests/stubs/claude` (line 22) and the inline stub in `tests/test_story.py` (line 72).
2. New logic in `install_mod`, before the existing add/update/install steps, replacing the `moved` branch:
   - `old` is the marketplace row with `name == "forge"` and `repo` in `{"vrknetha/symphony-forge", "knacklabs/symphony-forge"}`. Real `claude plugin marketplace list --json` (v2.1.333) gives `repo` at the top level of each github row; a directory marketplace has `path` and no `repo`.
   - When `old` is found: if `forge@forge` is listed at `scope == "user"`, run `plugin uninstall forge@forge --scope user`; then run `plugin marketplace remove forge --scope user`.
   - Then, as today: add `vrknetha/symphony-forge` when no `symphony-forge` marketplace is listed, `marketplace update symphony-forge`, and `update` when `symphony-forge@symphony-forge` is listed at user scope, else `install`.
   - A failure at any step keeps today's single warning line and success exit. A rerun picks up where it stopped: an uninstalled plugin with its old marketplace still there skips the uninstall and removes the marketplace.
   The existing knacklabs move (`tests/test_package_installs_from_pypi.py::test_4_sync_replaces_the_disabled_claude_marketplace`) becomes one case of this rule: delete that test and cover both sources here. Extend `tests/claude_plugin_stub.py` so its state holds a list of marketplace rows and a list of installed ids, and so `uninstall` and `marketplace remove` change that state (the second sync must see the result of the first).
   Test, new file `tests/test_plugin_rename.py` with `STORY = "FORGE-PLUGIN-1"`: `test_2_sync_moves_forge_s_own_plugin_to_the_new_name`, parametrized over the two sources. Start with marketplace `forge` from the source and `forge@forge` at user scope. `forge sync` exits 0 and the write calls are exactly uninstall `forge@forge`, remove `forge`, add `vrknetha/symphony-forge`, update `symphony-forge`, install `symphony-forge@symphony-forge`. A second `forge sync` writes only `marketplace update symphony-forge` and `update symphony-forge@symphony-forge`.
3. Test `test_3_another_publisher_s_forge_is_left_alone` in the same file: marketplace `forge` from another repo (for example `someone/forge-tools`) with `forge@forge` installed, plus a second row `forge@claude-community`. `forge sync` exits 0, no call removes or uninstalls anything, and the calls add, update and install `symphony-forge@symphony-forge`.
   Test 1 lives in `tests/test_mod_sync.py::test_5` as said above, so the new file has tests 2 and 3 only.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| RENAME | Rename the plugin and move machines to it | The symphony-forge plugin and marketplace, sync's safe move from Forge's old forge install, and the updated run reference | 1, 2, 3 | `.claude-plugin/marketplace.json`, `src/forge/mod/.claude-plugin/plugin.json`, `src/forge/sync.py`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/run-reference.md`, `tests/test_plugin_rename.py`, `tests/test_mod_sync.py`, `tests/test_mod_install.py`, `tests/test_package_installs_from_pypi.py`, `tests/test_board_running_review.py`, `tests/test_release_version.py`, `tests/test_story.py`, `tests/claude_plugin_stub.py`, `tests/conftest.py`, `tests/stubs/claude` | `tests/test_plugin_rename.py::test_2_sync_moves_forge_s_own_plugin_to_the_new_name`, `tests/test_plugin_rename.py::test_3_another_publisher_s_forge_is_left_alone`, `tests/test_mod_sync.py::test_5_sync_turns_on_the_mod`, `tests/test_mod_install.py`, `tests/test_release_version.py`, `tests/test_board_running_review.py`, `tests/test_rules.py::test_4_one_test_per_rule`, `tests/test_rules.py::test_5_forge_stays_small` | | no | |

New moving parts: none

## Notes

- Target: the next release after v1.2.55. Merge RENAME just before that release's version bump, which moves the marketplace `ref` to the new tag whose `plugin.json` carries the new name.
- The release notes for that release say: the plugin is now symphony-forge; the first sync moves the machine; type `/reload-plugins` once; a pane setting of "always" must be set again in `/config`.
- Decided in this plan: the pane setting resets to "typed" and Forge does not copy it, because copying means editing Claude Code's own settings file. The earlier move from knacklabs lived with the same reset.
- No upgrade test: no repo file or Forge record changes; the move is machine state that `forge sync` makes and the tests above cover.
- Searched with no other hit: README.md, docs/, src/forge/templates (only run-reference.md names the plugin), the pane code (no plugin id, no cache path, no `forge:` names), doctor (only the Claude version check).
