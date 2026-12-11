# Show what each Forge tool can access

2 parts · Risks: none · New moving parts: none

## What changes for you

- People setting up Forge or switching tools can see which tool handles each kind of work and what files and networks it can reach. The Host access block appears in the terminal during `forge init` and `forge doctor`. (Source: the owner's story request, 11 Dec 2026.)

Design: none (terminal text only, in the existing forge init and forge doctor output)

## Why

Forge checks whether selected tools are ready. People have to infer access from labels such as read-only, which describe different limits depending on how Forge starts the tool. That makes it hard to tell whether a tool can read files outside the checkout or reach the network.

## Done when

1. **Forge doctor shows a plain-English Host access block for builds, reviews, cold reads and asks, and explains when the tool choice depends on the session or item.**
2. **The block derives file and network reach from the profiles and launch flags Forge actually uses, including Antigravity’s read-only access beyond the checkout and the limits on its web tools.**
3. **New clients see the block at init, and existing clients see it the next time they run Forge doctor after upgrading.**
4. **The Forge skill and settings reference tell agents to report the block at setup and when a tool changes, and the report leaves permissions unchanged.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Print one `Host access` block in `forge doctor` with a row each for Builds, Reviews, Cold reads and Asks.
   Each row names the tool or conditional choices, how Forge runs it, where it can read and write, and the reach of shell, built-in web and connected tools.
   Reuse existing routing with the current session, checkout settings and current item when available. Use `routing.routed` with an explicit last-fetched default ref for the report. Turns keep their usual fetch.
   Explain split work, native and background routes, reviewer eligibility and backup, the need for a coordinator to start a cold read, saved readers, and ask model overrides where they affect the choice. Describe file and network reach on the machine that runs the tool, including remote placement when configured.
   For Asks, name the family selected by the configured ask model or by the session default. Explain `--model` as a per-call override. Name Antigravity in this row only when the configured ask model selects it.
   Prove the four rows and their routing with single-tool and mixed settings, a session-dependent choice, and an item override. Cover the session default and an Antigravity ask selected by a configured model in those cases. With a readiness warning, show the configured route and preserve the existing verdict. Keep the existing doctor and init checks focused on their readiness, installation and version-pin messages.
2. Derive access from the options the launchers already select. Share the settings the scoped adapters use with the report. Use the pinned review helper and launcher checks as evidence for the other routes.
   Native turns follow session and project permissions, including the full-access settings Forge ships for native Codex where applied. Distinguish Codex app server build and read sandboxes from Autoreview's pinned review profile. Distinguish Claude's SDK build permission bypass, SDK read mode with shell and file-writing tools disabled, and Autoreview's restricted checkout file tools and web search.
   For Antigravity builds, use the full profile and its command guard. For Antigravity reviews, cold reads and asks, explain that Forge starts in a disposable checkout copy, readable files outside the copy can still be reached, and direct write tools, built-in web tools and tool servers are blocked. Allowed shell commands can write files outside the copy and reach the network within the host's permissions and the command guard's limits.
   Check outside reads, outside shell writes, shell network access and blocked tools in doctor output. Run the existing Antigravity read-access cases for launch behavior.
3. Use one formatter to print the block once after successful fresh setup or adoption with `forge init`, using the settings just installed. A repo with existing settings gets it from the upgraded `forge doctor` before any guide sync. The report adds no fetch, sign-in probe, tool launch, settings write or repair. Extend the existing fresh-init and adoption tests for the output. Exercise doctor directly on an already configured client and compare its permission settings before and after.
4. Under Laptop setup and after cloning in the shipped skill and in the setup and tool selection instructions in the settings reference, tell agents to relay the actual block from init or doctor at setup, and to run doctor and relay it after a tool change takes effect. New and adopted clients get the instructions at init. Existing clients get them through their normal upgrade sync. Run `forge sync` in a test repo and check both instructions in the relevant sections of `SKILL.md` and `settings-reference.md` under both `.claude/skills/forge/` and `.codex/skills/forge/`. The REPORT part owns the permission settings check.

### Part checks

- **REPORT** (about 7 hand-edited production files, under 400 changed production lines and about 175 new hand-written test lines)
  - Doctor lists all four roles and explains the current and conditional choices.
  - The report explains file and network reach, including Antigravity's shell writes outside the copy and blocked web tools.
  - Init and the upgraded doctor show the same report with the settings in effect.
- **GUIDE** (2 hand-edited production files, 4 generated copies refreshed by sync and about 30 new hand-written test lines)
  - The synced guides for both hosts tell agents to relay Host access at setup and after a tool change.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| REPORT | Show host access in Forge | The same Host access block in doctor and init | 1, 2, 3 | `src/forge/doctor.py`, `src/forge/init.py`, `src/forge/host_access.py`, `src/forge/routing.py`, `src/forge/agent_tools.py`, `src/forge/antigravity.py`, `src/forge/review_process.py`, `tests/test_host_access.py`, `tests/test_init_uses_signed_in_tools.py`, `tests/test_live_adopt.py`, `tests/test_upgrade_doctor.py`, `tests/test_antigravity_setup.py`, `tests/test_contracts.py` | Add `test_1_doctor_reports_host_routes` and `test_2_doctor_explains_antigravity_read_reach`, including outside shell writes. Extend `test_1_init_uses_signed_in_tools`, `test_4_a_repo_with_history_adopts_forge` and `test_2_doctor_reports_codex_sign_in_without_changing_existing_settings`. Keep `test_5_doctor_says_which_forge_version_it_compares_with` focused on its existing output. Adapt `test_5_doctor_reports_antigravity`, `test_6_new_repo_says_antigravity_is_installed_and_other_repos_are_unchanged` and the Autoreview case of `test_6_third_party_contracts` to check their original messages separately from the Host access block. Run `tests/test_antigravity_read_access.py`. | — | yes | |
| GUIDE | Explain when to share host access | The shipped setup and tool-change instructions | 4 | `src/forge/templates/skill.md`, `src/forge/templates/settings-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/settings-reference.md`, `.codex/skills/forge/settings-reference.md`, `tests/test_host_access.py` | Add `test_4_synced_guides_explain_when_to_relay_host_access` using the existing sync test repo setup. Check the setup and tool-change instructions in each of the four synced files. Run `test_9_synced_guides_explain_tools_and_the_session_handoff` for the existing guide behavior. | REPORT, FORGE-ASKCONTEXT-1/GUIDE, FORGE-PARTWITHDRAW-1/WITHDRAW | yes | |

New moving parts: none

## Notes

- REPORT can start first. GUIDE waits for the report, the settings-reference edits in FORGE-ASKCONTEXT-1/GUIDE, and the skill edits in FORGE-PARTWITHDRAW-1/WITHDRAW. Refresh the tracked copies from the merged templates. The launch paths scoped to other started parts are evidence for this report.
- Shared setup for the command checks comes from `tests/test_init_uses_signed_in_tools.py`, `tests/test_tools_reviews.py` and `tests/test_antigravity_read_access.py`. Keep launcher behavior covered by those existing cases. The report describes the access Forge can determine from the run it starts. Existing doctor checks and repairs still run as usual.
- Each builder round runs `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small`.

### Choices made while answering notes

- Check the relay instructions in the four files that `forge sync` delivers. The existing guide test proves other instructions. Reuse its repo setup and give the new instructions their own story test.
- Describe outside shell writes alongside outside reads and network reach. The read profile blocks direct write tools, and allowed shell commands still have the host user's file access. Check the report with one command test and reuse the existing launch tests.
- Name Antigravity for asks when the configured ask model selects it. Explain per-call overrides in general because the report describes the choice Forge would make with the current settings.
- Keep the existing readiness, installation and version-pin assertions focused on their original output. The report can name a tool even when its checks have no problem to report.
