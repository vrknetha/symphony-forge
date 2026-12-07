# Maintain the Forge guide and release version in one place each

2 parts · Risks: none · New moving parts: one release preparation script

## What changes for you

- Maintainers edit one guide and get the same guidance in Claude Code and Codex.
- Maintainers set the release version once and get matching installers, manifests, and test expectations.

Design: none (the existing guide commands and installer steps stay the same)

## Why

The guide template and its two generated host copies are the three most-changed paths in the history of this checkout. The current version appears in 20 tracked files outside work records, including seven test files, the source declaration, and the release notes. The last release review found four tests still using the previous version.

## Done when

1. **Claude Code and Codex can open the Forge guide in a fresh Forge checkout before sync, and new and upgraded client repos receive the same guidance and known issues for their release as before.**
2. **Changing the release version in one place produces matching installer and manifest pins, and tests read the source version without importing Forge while historical pins keep their values.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Keep the guide body in `src/forge/templates/skill.md`. In Forge's own checkout (`repo = "forge-source"`), have the existing guide renderer write a short regular Markdown file to each current host skill path. Keep the skill name and description discoverable. Direct each host to read the canonical guide via `../../../src/forge/templates/skill.md` relative to its skill folder and to open the companion files from that host's folder. Append the existing release-specific Known Forge issues section to each entry. Ordinary edits to the guide body then reach both hosts without changing the two entry files. Keep the files in the existing sync inventory so stale entries and release notes still get checked and refreshed. Update the source first-sync check and the guide and brief's conflict instructions to fit the short entries.

   Put the current guide files in a scratch Git origin and clone it with symlink support disabled. The automated test checks that both project entries lead to the same guide body and their companion files before sync. Invoke the project Forge skill in that fresh clone through Claude Code and Codex. Verify that each reads a line from the canonical body, resolves a companion reference and sees the release appendix. Make a small body-only edit in that clone and confirm both hosts see it before sync. Record the two actual host checks separately from the automated test. Use the existing close and merge cases to show that body-only edits no longer require a refresh, stale entries still get repaired, and genuine source conflicts still stop close.

   New client repos, including adoptions, get the same full standalone guide through init. Existing client repos get that same format through the normal upgrade and sync path. For both hosts, preserve the guide body, companion paths, and known issues for the running release, including removal of fixed issues. In the delivery and package tests, build expected client content from the canonical body and the release appendix. Run the affected guide, package, close and merge test files in Scope, including `tests/test_release_notes.py::test_4_the_guide_lists_open_issues_and_drops_fixed_ones` and `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs`.

2. Read the literal `__version__` in `src/forge/__init__.py` as text. Document `uv run --frozen --python 3.11 python scripts/refresh-release-pins.py` followed by `uv run --frozen forge sync` in the existing release instructions. The script updates only the current pin in each standalone installer, the Forge marketplace entry and tag reference, the plugin manifest, Forge's own config and lock entry, the README's latest notes link, and the public install example. Check that each field has one match before writing the files. Use the existing sync command to refresh the tracked hook and CI workflow from the repo pin. Preserve the standalone installer files so they can still be downloaded and run on their own. Packaging already reads the source version. The release still needs its own notes file and goes through the existing cut and tag checks.

   Reuse the source version reader from `tests/test_mod_sync.py` in a shared test helper for current-version expectations. Use stable sample versions for fixtures that only need an arbitrary version. Preserve historical release notes, old test fixtures, minimum versions and client repo pins. Extend the release test to set the source version in a scratch checkout, add that version's notes, run the documented preparation commands and check the resulting pins in both installer files, along with the manifests, tag reference, lock entry, docs, hook and workflow. Check `forge --version`, check that rerunning preparation leaves the outputs identical, and verify historical pins and unrelated lock entries are intact. Run the affected test files in Scope. Run `tests/test_sales_install.py::test_2_one_install_script_per_laptop_checks_and_installs` on the test host to verify the version passed to the install command for the branch that runs there.

   New and existing client repos receive the same release pins through init and upgrade as today. The release preparation script runs only in Forge's source checkout.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| GUIDE | Maintain one Forge guide | Both hosts open one guide body in Forge's checkout, and client delivery keeps the full guide and release appendix. | 1 | `src/forge/release_notes.py`, `src/forge/sync.py`, `src/forge/templates/skill.md`, `src/forge/templates/brief.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/guide_text.py`, `tests/test_source_guide_entry.py`, `tests/test_tools_guide.py`, `tests/test_generated_skill_round_rule.py`, `tests/test_split_ships.py`, `tests/test_trim_skills.py`, `tests/test_release_tracking.py`, `tests/test_host_setup.py`, `tests/test_release_notes.py`, `tests/test_upgrade_to_installed_release.py`, `tests/test_running_commands_follow_changed_forge_pin.py`, `tests/test_upgrade_close_preserves_local_git_hooks.py`, `tests/test_workers_leave_settings_to_coordinator.py`, `tests/test_close_refreshes_merged_guides.py`, `tests/test_close_sync_conflicts.py`, `tests/test_close_stops_stale_guides.py`, `tests/test_source_stale_guides_next_step.py` | `tests/test_source_guide_entry.py::test_1_fresh_clone_opens_one_forge_guide_before_sync` | | Yes | |
| VERSION | Generate the current release pins | One source version drives checked-in release pins and current test expectations. | 2 | `scripts/refresh-release-pins.py`, `scripts/install-mac.sh`, `scripts/install-windows.ps1`, `.claude-plugin/marketplace.json`, `src/forge/mod/.claude-plugin/plugin.json`, `src/forge/mod/hooks/pane.test.ts`, `forge.toml`, `uv.lock`, `.forge/hooks.sh`, `.github/workflows/forge.yml`, `README.md`, `docs/guide.md`, `tests/conftest.py`, `tests/test_release_version.py`, `tests/test_mod_sync.py`, `tests/test_sales_install.py`, `tests/test_split_page.py`, `tests/test_switch.py`, `tests/test_fix_clients_pin_forge_v1_0_2_but_main_has_28.py`, `tests/test_fix_clients_pin_forge_v1_1_0_but_main_has_th.py` | `tests/test_release_version.py::test_1_release_preparation_generates_matching_pins` | | No | |

New moving parts: `scripts/refresh-release-pins.py` prepares the checked-in current release pins for Done when 2.

## Notes

- Forge keeps the two short guide entries in Git so project skill discovery works before anyone runs sync. The existing renderer still supplies the release appendix and the client guide.
- The checked-in installer and plugin pins serve downloads and tag checkouts. Generate them during release preparation. Exercise the version bump in a scratch checkout and keep the story branch on its current release.
- GUIDE also removes the current-release literal in the split-shipping fixture while updating that test's guide expectations. Both parts run `tests/test_rules.py::test_4_one_test_per_rule` and `tests/test_rules.py::test_5_forge_stays_small` before the builder round ends.

### Choices made while answering notes

- Use `uv run --frozen --python 3.11 python` in the release instructions and exercise that command in the release test. This uses the project's supported Python on macOS and Windows.
- Run the installer behavior test on the test host only. The pull request checks run on Linux, and the test runs one installer branch per host. The release preparation test checks the generated version in both installer files on any host.
