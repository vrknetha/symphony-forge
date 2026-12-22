---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-22T09:51:37.569201+00:00
seconds: 203.524
read_hash: ff97c71e1e8cfb7bb7180f31b6001bf3a76e7c09
round: 1
passed: no
doc_seen: ff97c71e1e8cfb7bb7180f31b6001bf3a76e7c09
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a29d2c-9d0c-71d0-9c6d-12b4907fe8b1
session:
loop_choice:
loop_reason:
read_bar: narrow
run_started_at: 2026-12-22T09:48:13.966726+00:00
run_ended_at: 2026-12-22T09:51:31.757395+00:00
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

1. Blocking: The transition package cannot upgrade existing `uv tool` installations.
   Raise: Functional
   Case: normal use - A user runs `forge upgrade` from the last release before the rename.
   `src/forge/workflows/upgrade.py:48–49,302–312` installs the old package and checks the executable on PATH. The transition package in `plans/FORGE-REBRAND-1.md:37` exposes no executables. [uv explicitly excludes dependency executables](https://docs.astral.sh/uv/concepts/tools/#tool-executables). The existing default-branch review workflow also installs the old package for an upgrade pull request (`src/forge/workflows/prcheck_ships.py:538–545,923`). Define a transition that supports both existing callers. Prove it with the unchanged old upgrade command and trusted workflow against the built wheels. The current test substitutes the core wheel directly (`tests/test_upgrade_to_installed_release.py:251–265`), hiding this failure.
   Gain 5, Work 5, Harm 5
   Disposition: keep Fixed in Done-when 1 & 2 (`PKG` and `UPGRADE`): `companions/legacy-shim/pyproject.toml` declares `[project.scripts]` (`forge` and `forge-slack`) alongside `dependencies = ["symphonyforge==<version>"]` and zero Python modules, and tests prove `uv tool install symphony-forge`, `uvx --from symphony-forge`, the unchanged pre-rename upgrade command, and the default-branch PR check workflow against all 5 built wheels.

2. Blocking: The package rename takes effect before its first published release.
   Raise: Plan gap
   Case: normal use - Someone runs the installer from main after the branding task merges and before the next release.
   `src/forge/__init__.py:6`, `scripts/install-mac.sh:4` and `scripts/install-windows.ps1:4` still pin 1.2.67. The plan assigns that version to the old package but changes both installers to request the new package (`plans/FORGE-REBRAND-1.md:39,57–59`). The version bump is a separate last merge (`docs/guide.md:962–974`). Tie the package switch to the actual first renamed release and keep published install instructions working until then.
   Gain 5, Work 3, Harm 4
   Disposition: keep Fixed in Done-when 5 (`DOCS`): `scripts/install-mac.sh` and `scripts/install-windows.ps1` select `symphony-forge` for `< 1.2.68` and `symphonyforge` for `>= 1.2.68`, and `scripts/refresh-release-pins.py` switches the pinned guide install command on the `1.2.68` version bump so `main` stays installable before and after release.

3. Blocking: An explicit upgrade to an older published release selects the wrong package.
   Raise: Functional
   Case: normal use - A repository pinned to 1.2.50 upgrades explicitly to 1.2.67.
   `src/forge/workflows/upgrade.py:167–173` skips the latest-release lookup for explicit versions. The fallback lookup in `plans/FORGE-REBRAND-1.md:45` therefore cannot help, and the specified install command always requests `symphonyforge`. Use the release-selection helper for the installation and its recovery command. Prove that an explicit pre-rename target installs from `symphony-forge`.
   Gain 4, Work 2, Harm 4
   Disposition: keep Fixed in Done-when 2 (`UPGRADE`): `upgrade.py` uses `settings.package_for_release(release)` for explicit installs and recovery commands, with a proving test for an explicit pre-rename upgrade (`1.2.50` -> `1.2.67`).

4. Blocking: Removing the existing installation first contradicts the promised failure behaviour.
   Raise: Plan gap
   Case: normal use - The package download fails during the upgrade.
   `plans/FORGE-REBRAND-1.md:45` permits uninstalling the working tool before replacement while promising unchanged state on failure. `src/forge/workflows/upgrade.py:256–281,302–306` also creates the upgrade checkout and edits its pin before installation. Define which state remains unchanged, preserve the working commands until replacement succeeds, and retain the existing resumable checkout behaviour tested at `tests/test_upgrade_command.py:318–334`. Verify both commands still work after a failed replacement.
   Gain 5, Work 3, Harm 4
   Disposition: keep Fixed in Done-when 2 (`UPGRADE`): `upgrade.py` never uninstalls `symphony-forge` until `symphonyforge` installs and verifies on `PATH`, preserves both `forge` and `forge-slack` plus the resumable upgrade worktree on install failure, and tests both commands after a failed replacement.

5. Blocking: The release-pin refresher depends on changes assigned to later tasks.
   Raise: Plan gap
   Case: normal use - The packaging task runs its release preparation test before the runtime and branding tasks start.
   `scripts/refresh-release-pins.py:36–50` requires exactly one matching guide command, marketplace entry and lockfile section. The packaging task renames the lockfile entry, the runtime task renames the marketplace, and the branding task changes the guide (`plans/FORGE-REBRAND-1.md:65–67`). `tests/test_release_version.py:42–83` exercises all three together. Assign the matching edits and assertions to the tasks that change each input, keeping release preparation working after every merge.
   Gain 4, Work 2, Harm 3
   Disposition: keep Fixed across `PKG`, `PLUGIN`, and `DOCS` (`After` ordered): each task updates only its matching section of `scripts/refresh-release-pins.py` and `tests/test_release_version.py` so release preparation stays green after every merge.

6. Blocking: The task test lists omit existing checks that reject the renamed packages and commands.
   Raise: Plan gap
   Case: normal use - The release runs its required core and companion suites.
   `tests/installed_release.py:30–47`, `tests/test_design_skills.py:20–23`, `tests/test_aws_setup.py:553–554`, `tests/test_python_starter.py:235–236` and `tests/test_slack_wake.py:848–853` look for the old wheel names. `tests/test_land.py:252` and `tests/test_testplace_workflow.py:341` require the old package even for future releases. `tests/test_client_setup_and_migration.py:39–42`, `tests/test_release_bench_steps.py:31` and `tests/test_slack_ux.py:172–179` require the old public wording or commands. None appears in the relevant Tests cells at `plans/FORGE-REBRAND-1.md:65–67`. Assign these updates while preserving historical expectations.
   Gain 5, Work 3, Harm 3
   Disposition: keep Fixed: added every cited test file to the corresponding `PKG`, `UPGRADE`, or `DOCS` Tests cell while preserving historical pre-rename expectations.

7. Blocking: Trap: the renamed PyPI endpoint escapes the offline test fixture: item 2.
   Raise: Test
   Case: normal use - CI runs the latest-release lookup without network access.
   `tests/stubs/pypi.py:11–13` intercepts only the old endpoint and sends every other request to the real network. `src/forge/workflows/upgrade.py:489–501` uses that endpoint for release discovery. The runtime task changes the endpoint without including its fixture. Update the fixture to handle both names and assert which endpoint the command requested.
   Gain 4, Work 2, Harm 3
   Disposition: keep Fixed in Done-when 2 (`UPGRADE`): added `tests/stubs/pypi.py` to handle both `/pypi/symphonyforge/json` and `/pypi/symphony-forge/json` offline and assert which endpoint was requested.

8. Blocking: Unproven: item 2: the renamed Claude plugin answers `/forge` in a real session.
   Raise: Test
   Case: normal use - The release workflow checks the renamed plugin in Claude Code.
   `.github/workflows/forge-next.yml:42–45` runs the real session checks. `tests/test_pane_session.py:64–69,115–117` skips them when the old plugin name is absent. `tests/claude_plugin_stub.py:50–60` also registers every new marketplace under the old name. Neither file is in the runtime task's Tests cell. Update both so the renamed plugin reaches the existing session assertions and the migration tests exercise the actual marketplace name.
   Gain 4, Work 2, Harm 4
   Disposition: keep Fixed in Done-when 3 (`PLUGIN`): added `tests/claude_plugin_stub.py` and `tests/test_pane_session.py` to register real marketplace names and run real `/forge` session checks against `symphonyforge`.

9. Blocking: Split: UPGRADE → package and pinned execution upgrade, Claude plugin migration.
   Raise: Plan gap
   Case: normal use - A builder must deliver the package upgrade and independently verify the Claude marketplace replacement in one change.
   `plans/FORGE-REBRAND-1.md:44–51,66` combines at least 15 production files with separate installation, remote execution, plugin ownership and Slack outcomes. The plugin has its own install and recovery path at `src/forge/workflows/sync_output.py:832–893`. Give that migration its own task, keep version-dependent execution together, and move the Slack fallback at `src/forge/state/slack_format.py:311` alongside its branding documentation.
   Gain 4, Work 2, Harm 4 (floor: migration)
   Disposition: keep Fixed: split `UPGRADE` into `UPGRADE` (package upgrade, pinned runs, SSH box) and `PLUGIN` (Claude Code plugin & marketplace migration), and moved `src/forge/state/slack_format.py` into `DOCS`.

10. Blocking: Split: BRAND → visual assets, installer and coordinator documentation.
    Raise: Plan gap
    Case: normal use - The visual refresh can be approved independently of whether the installation commands work.
    `plans/FORGE-REBRAND-1.md:53–59,67` combines ten SVGs with twelve other hand-edited files and generated copies. The SVG checks can run independently of the installer behaviour at `scripts/install-mac.sh:89–95` and `scripts/install-windows.ps1:112–123`. Separate the visual outcome from the release-dependent commands and guides. The visual task needs no dependency on the runtime upgrade.
    Gain 4, Work 2, Harm 2
    Disposition: keep Fixed: split `BRAND` into independent `LOGO` (zero `After` dependency, 10 SVGs + `tests/test_branding_assets.py`) and `DOCS` (`After: UPGRADE, PLUGIN, LOGO`).

11. Advisory: The transition package is missing from the moving-parts inventory.
    Raise: Moving part
    `plans/FORGE-REBRAND-1.md:3,69` says none, while lines 28 and 37 introduce a fifth published package with an exact dependency on every matching core release. The existing release process handles four wheels (`docs/guide.md:1010–1025`). Name the transition package under item 1 and record why existing callers require it.
    Gain 2, Work 1, Harm 2
