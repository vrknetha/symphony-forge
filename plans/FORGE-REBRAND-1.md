# Rebrand Symphony Forge to SymphonyForge under knacklabs/symphonyforge

3 parts · Risks: GitHub repository transfer (completed) and Claude Code plugin migration · New moving parts: none

## What changes for you

- New and existing installs use **SymphonyForge** as the brand name in prose, headings, Slack fallback card footers, package descriptions, and documentation, and `symphonyforge` in URLs and Claude Code plugin/marketplace names, while keeping the `forge` and `forge-slack` commands and the PyPI package names (`symphony-forge`, `symphony-forge-starters`, `symphony-forge-ui`, `symphony-forge-aws`) unchanged so existing installs and upgrades keep working without PyPI name-collision delays (Source: owner's requests, 22–23 Dec).
- All repository links, bug-filing commands, package metadata URLs, upgrade recovery guides, and Claude Code pane plugin sources point to `knacklabs/symphonyforge` on GitHub (Source: owner's request, 22 Dec).
- Syncing migrates the Claude Code pane plugin and marketplace cleanly to `symphonyforge@symphonyforge` under `knacklabs/symphonyforge` without overwriting third-party marketplaces (Source: owner's request, 22 Dec).
- The logo, wordmark, hero banners, and overview diagrams switch to the **Forge Monolith** emblem (chamfered dark-steel badge with stepped amber, white, and blue bars) paired with single-word **SymphonyForge** typography in light and dark variants (Source: owner's logo approval, 22 Dec).

Design: none (brand logo SVGs and documentation refresh; no app screen or user flow added; owner approved Concept C Forge Monolith logo on 22 Dec)

## Why

Align SymphonyForge's public brand, logo, Claude Code plugin, documentation, and GitHub home under `knacklabs/symphonyforge` while keeping PyPI distribution names (`symphony-forge*`) intact so existing clients never break or stall on PyPI's hyphen-stripping name-similarity rules.

## Done when

1. **The brand logo, wordmark, hero banners, and overview diagrams use the approved Forge Monolith emblem and SymphonyForge typography in light and dark variants.**
2. **Syncing migrates the Claude Code pane plugin and marketplace cleanly to SymphonyForge under `knacklabs/symphonyforge`, and the renamed plugin answers `/forge` in a real session.**
3. **The README, guides, installer scripts, package metadata URLs, upgrade recovery link, Slack fallback signature, and synced coordinator prompts reflect SymphonyForge and `knacklabs/symphonyforge` while keeping `symphony-forge` PyPI installs and upgrades working.**

## Risks

- Moving the GitHub repository from `vrknetha/symphony-forge` to `knacklabs/symphonyforge` is a one-way owner action in GitHub Settings (completed on 22 Dec; old `vrknetha/symphony-forge` links redirect automatically, and PyPI `symphony-forge*` packages continue publishing unchanged).
- Hold the next release cut (`v1.2.68`) until all three parts (`LOGO`, `PLUGIN`, and `DOCS`) merge so users receive the complete rebrand in one release.

## For the builders

### Done-when details

1. **Forge Monolith logo & brand SVGs (`LOGO` — already merged in PR #761):**
   - Replaced `docs/assets/logo/mark-dark.svg`, `mark-light.svg`, `wordmark-dark.svg`, `wordmark-light.svg`, `hero-dark.svg`, `hero-light.svg`, `factory-floor-dark.svg`, `factory-floor-light.svg`, `family-pairing-dark.svg`, and `family-pairing-light.svg` with the approved Concept C Forge Monolith emblem and `SymphonyForge` typography, proved by `tests/test_branding_assets.py`.

2. **Claude Code plugin & marketplace migration (`PLUGIN`):**
   - Update `.claude-plugin/marketplace.json`, `src/forge/mod/.claude-plugin/plugin.json`, `src/forge/mod/hooks/pane.test.ts`, and the marketplace section of `scripts/refresh-release-pins.py` to name the marketplace and plugin `symphonyforge` with repository URL `https://github.com/knacklabs/symphonyforge.git`.
   - Update `src/forge/workflows/sync_output.py` (marketplace/plugin migration lines 820–881 ONLY): `_MOD = "symphonyforge@symphonyforge"`, `_FORGE_REPOS = ("knacklabs/symphonyforge", "vrknetha/symphony-forge", "knacklabs/symphony-forge")`. On `forge sync`, install/update `symphonyforge@symphonyforge` from `knacklabs/symphonyforge`; cleanly uninstall Forge's own earlier `symphony-forge@symphony-forge` and/or `forge@forge` user plugin/marketplace ONLY after the newly installed plugin's `.claude-plugin/plugin.json` confirms `"name": "symphonyforge"`; refuse to overwrite a third-party `symphonyforge` marketplace with a clear warning.
   - **Proving tests & edge cases:** Update `tests/claude_plugin_stub.py` to register marketplaces under their actual requested name (not hardcoded `symphony-forge`), update `tests/test_pane_session.py` so real Claude Code `/forge` session checks locate and verify the renamed `symphonyforge` plugin (not skipping when `symphony-forge` is absent), update `tests/test_upgrade_to_installed_release.py` (lines 728–746 `symphonyforge@symphonyforge` plugin and marketplace assertions), update `tests/test_board_running_review.py` (line 86 `symphonyforge@symphonyforge`), and extend `tests/test_plugin_rename.py`, `tests/test_mod_sync.py`, `tests/test_mod_install.py`, and `tests/test_release_version.py` (marketplace section lines 76–79) to cover migrating both `forge` and `symphony-forge` marketplaces to `symphonyforge`, preserving old installs when the new tag manifest still has the old name, and refusing third-party `symphonyforge` marketplaces.
   - **Smoke check (plugin manifest change):** Run `uv run --frozen --python 3.11 pytest -q tests/test_mod_sync.py tests/test_plugin_rename.py tests/test_release_version.py` and verify `.claude-plugin/marketplace.json` and `src/forge/mod/.claude-plugin/plugin.json` parse cleanly with `"name": "symphonyforge"`.

3. **Docs, package metadata URLs, upgrade recovery link, installers, Slack fallback, and synced templates (`DOCS`):**
   - Update `pyproject.toml` description (`SymphonyForge: ...`) and `[project.urls]` (`https://github.com/knacklabs/symphonyforge`, `/blob/main/docs/guide.md`, `/issues`), and update `companions/starters/pyproject.toml`, `companions/ui/pyproject.toml`, and `companions/aws/pyproject.toml` descriptions to `SymphonyForge` — **keep all four `[project] name` values as `symphony-forge`, `symphony-forge-starters`, `symphony-forge-ui`, and `symphony-forge-aws` unchanged** (and do NOT touch `uv.lock`).
   - Update `src/forge/workflows/upgrade.py` `RECOVERY` URL (line 47) to `https://github.com/knacklabs/symphonyforge/blob/main/docs/guide.md#recovering-upgrades-from-the-retired-github-repository` (keep PyPI package lookups and install commands on `symphony-forge`).
   - Update `scripts/install-mac.sh` and `scripts/install-windows.ps1` prose/comments/URLs to `SymphonyForge` and `knacklabs/symphonyforge` while keeping `symphony-forge==$FORGE_VERSION` / `symphony-forge==$ForgeVersion` as the PyPI package name.
   - Update `README.md`, `docs/guide.md`, `docs/start.md`, `docs/start-a-prototype.md`, `docs/slack-pilot.md`, `scripts/refresh_readme_results.py`, and `scripts/bench_forge_next.py` to use `SymphonyForge` and `knacklabs/symphonyforge` (keeping PyPI install commands on `symphony-forge==<version>`).
   - Update `src/forge/state/slack_format.py` default fallback card brand name from `Symphony Forge` to `SymphonyForge`.
   - Update `src/forge/templates/skill.md` (keep edits concise to stay under the 61,500-byte limit checked by `tests/test_prompt_template_byte_limits.py`), `src/forge/templates/run-reference.md`, and `src/forge/templates/settings-reference.md` for `SymphonyForge`, `symphonyforge` (plugin/repo), and `knacklabs/symphonyforge` (keeping PyPI commands on `symphony-forge`), then run `forge sync` in this repo so `.claude/skills/forge/` and `.codex/skills/forge/` match.
   - **Proving tests:** Update `tests/test_sales_install.py`, `tests/test_prompt_template_byte_limits.py`, `tests/test_package_installs_from_pypi.py` (recovery guide URL/command), `tests/test_slack_card_app_name.py`, `tests/test_slack_ux.py`, `tests/test_slack_flattened_envelopes_and_default_fyi.py` (footer signature), `tests/test_client_setup_and_migration.py`, `tests/test_release_bench_steps.py`, `tests/test_release_version.py`, and extend `tests/test_branding_assets.py` to assert zero stale `vrknetha/symphony-forge` or `Symphony Forge` references in active templates, installers, package URLs, and README.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| LOGO | Ship Forge Monolith logo and diagram SVGs | Concept C Forge Monolith `mark-*.svg` and `wordmark-*.svg` plus refreshed `hero-*.svg`, `factory-floor-*.svg`, and `family-pairing-*.svg` | 1 | docs/assets/** | tests/test_branding_assets.py | | no | |
| PLUGIN | Migrate Claude Code pane plugin and marketplace to symphonyforge | `.claude-plugin/marketplace.json`, `src/forge/mod/**`, `sync_output.py` migration from `forge` and `symphony-forge` to `symphonyforge@symphonyforge` under `knacklabs/symphonyforge`, and marketplace entry in `refresh-release-pins.py` | 2 | .claude-plugin/marketplace.json, src/forge/mod/**, src/forge/workflows/sync_output.py, scripts/refresh-release-pins.py | tests/claude_plugin_stub.py, tests/test_pane_session.py, tests/test_plugin_rename.py, tests/test_mod_sync.py, tests/test_mod_install.py, tests/test_upgrade_to_installed_release.py, tests/test_board_running_review.py, tests/test_release_version.py | | no | |
| DOCS | Rebrand README, guides, package URLs, installers, Slack fallback, and templates | `pyproject.toml` and `companions/*/pyproject.toml` descriptions/URLs (keeping `symphony-forge*` PyPI names), `upgrade.py` recovery link, `scripts/install-*.sh/.ps1`, `README.md`, `docs/*.md`, `scripts/refresh_readme_results.py`, `scripts/bench_forge_next.py`, `slack_format.py` fallback, templates (`skill.md`, `run-reference.md`, `settings-reference.md`), and `forge sync` output | 3 | pyproject.toml, companions/starters/pyproject.toml, companions/ui/pyproject.toml, companions/aws/pyproject.toml, src/forge/workflows/upgrade.py, README.md, docs/guide.md, docs/start.md, docs/start-a-prototype.md, docs/slack-pilot.md, scripts/install-mac.sh, scripts/install-windows.ps1, scripts/refresh_readme_results.py, scripts/bench_forge_next.py, src/forge/state/slack_format.py, src/forge/templates/skill.md, src/forge/templates/run-reference.md, src/forge/templates/settings-reference.md, .claude/skills/forge/**, .codex/skills/forge/** | tests/test_sales_install.py, tests/test_prompt_template_byte_limits.py, tests/test_package_installs_from_pypi.py, tests/test_slack_card_app_name.py, tests/test_slack_ux.py, tests/test_slack_flattened_envelopes_and_default_fyi.py, tests/test_client_setup_and_migration.py, tests/test_release_bench_steps.py, tests/test_release_version.py, tests/test_branding_assets.py | PLUGIN, LOGO | no | |

New moving parts: none.

## Notes

- **PyPI package names stay `symphony-forge*`:** PyPI's `ultranormalize_name` strips hyphens globally and rejects `symphonyforge*` as too similar to existing `symphony-forge*` even for the same owner. Keeping PyPI distribution names as `symphony-forge`, `symphony-forge-starters`, `symphony-forge-ui`, and `symphony-forge-aws` avoids PyPI Support delays and keeps every existing install, pinned branch, host hook, and `forge upgrade` working without a transition shim.
- **Release sequence gate:** Hold the release cut (`v1.2.68`) until `LOGO`, `PLUGIN`, and `DOCS` are all merged.
- Historical release notes (`src/forge/release-notes/v*.md`), historical decision/spec records (`docs/decisions/`, `docs/specs/`), and historical test fixtures (`tests/fixtures/`) intentionally keep the names that were true when they were written.
