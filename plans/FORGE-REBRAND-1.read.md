---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-23T01:19:37.975075+00:00
seconds: 172.126
read_hash: 1cb1d3bf57d4582ccde715e94150adcc02f27c6e
round: 4
passed: yes
doc_seen: 1cb1d3bf57d4582ccde715e94150adcc02f27c6e
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 892b556109527b26c377b0e2fa44ecefae23129e
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-23T01:16:45.741083+00:00
run_ended_at: 2026-12-23T01:19:26.228280+00:00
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

## Round 2

12. Disputed keep 1: The first upgrade leaves the old tool installed indefinitely at the target version.
    Raise: Functional
    Case: normal use - A user upgrades from v1.2.67 to the first renamed release.
    `src/forge/workflows/upgrade.py:302–322,345–346` keeps the old upgrade command running and invokes only `sync` and `close` from the new release. The new cleanup in `plans/FORGE-REBRAND-1.md:50` therefore never runs during that upgrade. A retry skips installation or refuses the already-pinned release (`upgrade.py:170–173,285–286`). Define when the transition installation becomes a `symphonyforge` tool and assert the final tool registration and both working commands after that journey.
    Gain 5, Work 4, Harm 4
   Disposition: cut (PyPI package names stay symphony-forge* per owner decision on 23 Dec)

13. Disputed keep 2: The daily release can publish a partially renamed product.
    Raise: Plan gap
    Case: normal use - The packaging task merges before the daily release cut while the upgrade, plugin and documentation tasks are still open.
    `docs/guide.md:955–974` cuts the newest passing main commit daily. `plans/FORGE-REBRAND-1.md:40–41,79–82` changes the published packages in the first task and assumes v1.2.68 will contain the entire transition. Nothing reserves that version or prevents a partial cut. Pin the release sequence so all required parts and the repository transfer are ready before publishing the first renamed release. Keep the package boundary aligned with the actual cut.
    Gain 5, Work 2, Harm 5
   Disposition: cut (PyPI package names stay symphony-forge* per owner decision on 23 Dec; DOCS merges before PLUGIN and PLUGIN merges immediately before cutting v1.2.68)

14. Disputed keep 1: The proposed unchanged v1.2.67 upgrade proof has no newer target or unchanged caller.
    Raise: Test
    Case: normal use - The upgrade task runs its required compatibility proof before the release bump.
    `src/forge/__init__.py:6` still reports 1.2.67. `tests/installed_release.py:30–48` builds that same version, which `src/forge/workflows/upgrade.py:170–173` rejects as an upgrade from v1.2.67. The existing historical launcher copies the current source and changes its version (`tests/test_upgrade_command.py:39–55`). That would also exercise the new package selection instead of the unchanged old caller. Specify an authentic pre-rename caller and trusted workflow with a separately versioned newer set of local wheels for the proof at `plans/FORGE-REBRAND-1.md:53`.
    Gain 5, Work 4, Harm 4
   Disposition: cut (PyPI package names stay symphony-forge* per owner decision on 23 Dec)

15. Disputed keep 6: The revised task assignments still leave required checks failing between merges.
    Raise: Plan gap
    Case: normal use - Each task runs its checks before the next task can start.
    `tests/test_setup.py:128–130,187` reads the old distribution's dependencies, but only DOCS can change it after PKG. `tests/test_package_installs_from_pypi.py:45–49,67–84,111–119` checks runtime and guide commands, but only PKG owns it. `tests/test_upgrade_to_installed_release.py:328–332,728–746` checks the companion requirement and plugin identity, but only UPGRADE owns it, and PLUGIN can merge independently. Assign each assertion to the task changing its behaviour. The Tests cells can share these files.
    Gain 4, Work 2, Harm 3
   Disposition: keep (DOCS owns test_package_installs_from_pypi.py recovery URL; PLUGIN owns test_upgrade_to_installed_release.py plugin assertions; PyPI distribution names stay symphony-forge*)

16. Disputed keep 6: Additional installed-package, hook, plugin and Slack tests still require the old names.
    Raise: Plan gap
    Case: normal use - The release runs its full core and companion suites.
    `tests/test_fix_app_baseline.py:41` and `tests/test_trim_skills.py:87` select the old core wheel. `tests/test_doctor_fix.py:26–27,103–104`, `tests/test_pr_check_install.py:13–25`, `tests/test_testplace_fullrun.py:239–240` and `tests/test_checkout_forge_for_land_and_hooks.py:37,126–132` require the old package for newer or current pins. `tests/test_board_running_review.py:83–86` requires the old plugin and `tests/test_slack_flattened_envelopes_and_default_fyi.py:358–368` requires the old footer. None appears in the revised Tests cells at `plans/FORGE-REBRAND-1.md:79–82`. Assign these checks to their respective tasks.
    Gain 4, Work 2, Harm 3
   Disposition: keep (DOCS owns test_slack_flattened_envelopes_and_default_fyi.py; PLUGIN owns test_board_running_review.py and tests/conftest.py; PyPI package names stay symphony-forge*)

17. Advisory: Unproven: item 2: the generated host-hook launcher selects the renamed package.
    Raise: Test
    `src/forge/workflows/sync_output.py:83–93,117–122` separately hardcodes the old package for Claude Code and Codex hooks. Changing the Git hook in `resources.py:95,123–127` leaves that launcher untouched. Only PLUGIN owns `sync_output.py`, and its instructions cover marketplace changes alone (`plans/FORGE-REBRAND-1.md:51,57,80–81`). Assign the launcher change explicitly and preserve the generated-command check at `tests/test_package_installs_from_pypi.py:27–32` across the release boundary.
    Gain 3, Work 2, Harm 3

18. Advisory: The companion distribution rename leaves the Python entry-point contract unspecified.
    Raise: Plan gap
    `src/forge/workflows/companion.py:22–30` derives the expected Python module name from the distribution name. Renaming the distribution makes it expect `symphonyforge_ui.design_payload`, while `companions/ui/pyproject.toml:11–12,20–22` still packages `symphony_forge_ui.design_payload`. Starters and AWS use the same convention. Pin the existing internal module names separately from the new distribution names in PKG so all three companions load without unnecessary module and asset-path changes.
    Gain 4, Work 2, Harm 3

19. Advisory: Unproven: item 2: remote rounds run from the renamed tool environment.
    Raise: Test
    `tests/ssh_host.py:226–235` creates only the legacy environment, and `tests/test_ssh_box_cleanup_and_disk_guard.py:475` reads that same directory. The existing remote tests can pass even if the new lookup at `plans/FORGE-REBRAND-1.md:52` is missing. Exercise a remote round with only `symphonyforge` installed and retain the legacy fallback case. The remote readiness check at `src/forge/workflows/box_ssh_rounds.py:448–456` must accept the requested version.
    Gain 3, Work 3, Harm 3

20. Advisory: Cut or defer: rewriting release versions in the three existing companion manifests.
    Raise: Plan gap
    `companions/starters/pyproject.toml:7,14–15`, `companions/ui/pyproject.toml:7,14–15` and `companions/aws/pyproject.toml:7,14–15` already derive their versions from the core version file. The additional refresh rules at `plans/FORGE-REBRAND-1.md:40` have no version field to replace in those manifests. Keep the dynamic versions and refresh only the transition package's exact dependency.
    Gain 2, Work 1, Harm 2

## Round 3

21. Disputed keep 14: The required historical release tag is missing from the builder’s checkout.
    Raise: Test
    Case: normal use - A remote builder runs the compatibility proof.
    `plans/FORGE-REBRAND-1.md:62` requires `git archive v1.2.67`. That command failed here with `fatal: not a valid object name: v1.2.67`. `src/forge/workflows/box_ssh_rounds.py:640–649` sends the working branch and default branch without release tags. Pin the historical release commit available in the transferred history or provide a verified historical fixture.
    Gain 5, Work 2, Harm 4
   Disposition: cut (PyPI package names stay symphony-forge* per owner decision on 23 Dec)

22. Disputed keep 14: The archived review workflow bypasses the transition package.
    Raise: Test
    Case: normal use - The compatibility proof runs the archived default-branch workflow against an upgrade pull request.
    The v1.2.67 release commit’s `.github/workflows/forge-review.yml:89` runs `uv tool install .`. `src/forge/workflows/prcheck_ships.py:916–923` generates a different installation command for clients. The proof at `plans/FORGE-REBRAND-1.md:62` could therefore pass with a broken client upgrade. Generate a client’s review workflow using the unchanged historical release and run its required steps against the local wheels.
    Gain 5, Work 3, Harm 4
   Disposition: cut (PyPI package names stay symphony-forge* per owner decision on 23 Dec)

23. Blocking: The plugin task excludes the code that removes previous installations.
    Raise: Plan gap
    Case: normal use - A user with `symphony-forge@symphony-forge` runs `forge sync`.
    `plans/FORGE-REBRAND-1.md:69` restricts changes to lines 820–881. `src/forge/workflows/sync_output.py:884–890` performs the uninstall and marketplace removal, hardcoded to `forge@forge` and `forge`. Extend the permitted range through the cleanup block so both previous names can migrate while preserving installations in other scopes.
    Gain 5, Work 1, Harm 4
   Disposition: keep (PLUGIN covers sync_output.py:820–894 and proves migrating both forge and symphony-forge while preserving other-scope installs)

24. Disputed keep 15: The release preparation test still rejects the renamed host-hook launcher.
    Raise: Plan gap
    Case: normal use - UPGRADE runs the release preparation check before PLUGIN starts.
    `tests/test_release_version.py:45,65–80` simulates release `91.82.73` and requires `symphony-forge==91.82.73` in `.forge/hooks.sh`. The launcher change at `plans/FORGE-REBRAND-1.md:52` must produce `symphonyforge` for that version. UPGRADE’s Tests cell at line 92 omits this file. Assign the line 80 assertion to UPGRADE.
    Gain 4, Work 1, Harm 3
   Disposition: cut (PyPI package names stay symphony-forge* per owner decision on 23 Dec)

25. Advisory: The proposed package-selection assertions conflict with Forge’s test rules.
    Raise: Gate
    `plans/FORGE-REBRAND-1.md:62,65,84` directs tests to use `package_for_release` and `settings.PACKAGE_RENAMED_AT`. `tests/test_rules.py:28–35,45–53` rejects direct imports from Forge settings. Comparing results with the same production helper would also hide a wrong boundary. Use independent expected package names for recorded versions and exercise the commands that select them.
    Gain 3, Work 2, Harm 3

## Round 4

26. Blocking: Unproven: item 3: upgrading after an older installer registers the renamed marketplace.
    Raise: Functional
    Case: normal use - A user runs `forge init` with v1.2.67 after the marketplace rename, then upgrades.
    `src/forge/workflows/init.py:450` calls the old installer, which adds `vrknetha/symphony-forge` before requesting the old marketplace name (`src/forge/workflows/sync_output.py:860–865`). The redirected repository can therefore register `symphonyforge` under the old source. The ownership check at lines 824–829 accepts that source, and an existing marketplace skips registration. The migration rules at `plans/FORGE-REBRAND-1.md:51,55` do not specify how to move this registration to the new repository. Prove that the subsequent sync leaves the marketplace registered under `knacklabs/symphonyforge` and `/forge` working.
    Gain 4, Work 3, Harm 4
   Disposition: keep - must prove all: add a test that proves it

27. Blocking: The old marketplace lookup continues after publication on pinned branches.
    Raise: Plan gap
    Case: normal use - A developer upgrades Forge and runs `forge sync` on a branch still pinned to v1.2.67.
    `src/forge/cli.py:225–228,239–244` installs the plugin before checking the repository pin. `src/forge/workflows/pins.py:216–224` then runs the pinned release, whose own sync requests `symphony-forge` again (`src/forge/workflows/sync_output.py:860–865`). The retry warning at line 893 can therefore recur after every successful migration. `plans/FORGE-REBRAND-1.md:28,71` limits this risk to the publication window. Define the supported outcome for older pinned branches and verify it through the pinned command handoff.
    Gain 4, Work 3, Harm 4
   Disposition: keep - must prove all: add a test that proves it

28. Advisory: Split: DOCS → package metadata and recovery links, public branding and coordinator guidance.
    Raise: Plan gap
    `plans/FORGE-REBRAND-1.md:38–47,63` combines 18 hand-edited production files. The four built wheels and upgrade recovery link can be verified independently through `tests/test_companion_release.py:20–47` and `tests/test_package_installs_from_pypi.py:67–84`. Keep the installers, guides, Slack fallback and synced prompts together for the public branding outcome.
    Gain 3, Work 2, Harm 2

29. Advisory: The plan assigns an unnecessary change to the prompt budget test.
    Raise: Plan gap
    `plans/FORGE-REBRAND-1.md:44,47` says the test enforces 61,500 bytes and directs DOCS to update it. `tests/test_prompt_template_byte_limits.py:7–14` enforces 63,000 bytes and contains no brand or repository name. Keep the existing test unchanged and run it against the refreshed template.
    Gain 2, Work 1, Harm 1
