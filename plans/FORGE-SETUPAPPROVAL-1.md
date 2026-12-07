# Set up Forge and approve plans from any supported agent

3 parts · Risks: approving the wrong plan or applying the wrong setup defaults · New moving parts: none

## What changes for you

- Use `forge story approve` in your own terminal to approve the current plan from Antigravity, Claude Code or Codex. (Source: the owner's story request, 6 Dec.)
- Choose Antigravity directly with `tools = "antigravity"` in Forge’s settings or with `forge init --tools antigravity` during setup. (Source: the owner's story request, 6 Dec.)
- Run `forge init` in an existing repo to review defaults drawn from its files and supply only the answers Forge cannot infer. (Source: the owner's story request, 6 Dec.)

Design: docs/design/FORGE-SETUPAPPROVAL-1/ (0ee06a620740d2a00548e32f913c4ef7990f7bde)

## Why

Forge sends Antigravity users to Claude Code or Codex for approval, accepts Antigravity only through the shared tools setting, and requires up to six answers before it can adopt an existing repo.

## Done when

1. **In a live Antigravity session, an owner approves the current plan once from their terminal without switching apps, while agent-issued and stale approvals leave the plan pending.**
2. **A new or newly adopted repo can select Antigravity directly, and an upgraded repo can opt in with its current tool choice preserved by default.**
3. **Running forge init on an existing repo with no setup flags shows the suggested defaults and asks for missing decisions before making changes.**

## Risks

- Approval can start work. Check that it came from the owner's terminal and applies to the plan they reviewed before recording it.
- A wrong setup default can skip checks or give the wrong person control over approval or merge. Show the evidence for suggestions and ask where the evidence leaves a decision open. Keep the existing adoption branch and review process so the owner can review the resulting settings before merge.

## For the builders

### Done-when details

1. Offer one `forge story approve` action for the exact plan revision that `forge next` identifies. Resolve it in the repo that owns the plan and use the existing digest for What changes for you and Done when. Reuse Forge's pending-plan, cold-read, design and client sign-off checks and its approval record. Keep the existing Claude Code and Codex approval paths. New, newly adopted and upgraded repos get the terminal action and its guidance. Check for an independent interactive terminal at the command boundary and deny the action in the supported agent shell tools as well as Forge's automated runs. Verify the host boundary through the actual agent tools. If Forge cannot distinguish an agent-issued attempt from the owner's action in a supported host, report it as a blocker. In a live Antigravity session, show the agent-issued attempt and stale command leaving the plan pending, then have the owner run the current command from their own terminal and verify one recorded approval. Verify a repeat records nothing and a builder-only edit keeps the existing approval. Save the live result as `Live run:` evidence alongside automated command tests.
2. Accept `tools = "antigravity"` in `forge.toml` and add `forge init --tools antigravity` for both new and newly adopted repos. Use the existing Antigravity routing, version and sign-in checks when that tool is selected, and preserve explicit worker and reviewer settings. Keep the existing default selection when the option is omitted. An upgrade adds the choice without rewriting `tools`, `workers` or `reviews`. A repo can opt in through its usual settings change after upgrade. Prove new and adopted setup through `forge init`, and use `forge doctor` to show that Antigravity alone is enough when chosen for all roles. Exercise worker and review routing for that config through Forge commands. Run the existing upgrade check for the path to the installed release.
3. On an existing repo that Forge has yet to adopt, `forge init` with no adoption answers gathers suggestions before the existing adoption step. Read the repo's declared test command and interface paths when the files give clear evidence. Use read-only GitHub settings to establish whether Actions is enabled and which checks are required. A verified empty list of required checks is a known value. Keep the checks Forge already adds when Actions is enabled. Leave ambiguous values and unstated approval or merge choices for the owner. Follow the owner's terminal flow before creating an adoption branch, worktree, commit, hook or Forge file. Keep explicit setup flags working for automation. A noninteractive run with missing answers exits with the flags needed to proceed. Test the empty-flag path through a terminal with both known and unknown values, verify no changes while it waits or after cancel or end of input, then finish adoption and verify that the accepted settings reach the adoption commit and that the app is untouched. New repos keep their existing setup flow. Upgraded repos keep their existing setup.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| APPROVE | Approve a plan from the owner's terminal | Offers the approval action, checks who issued it and which plan it applies to, and uses the existing approval record. | 1 | `src/forge/approval.py`, `src/forge/cli.py`, `src/forge/deny.py`, `src/forge/nextstep.py`, `src/forge/templates/skill.md`, `src/forge/templates/adapters/AGENTS.md`, `AGENTS.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `docs/commands.md`, `docs/guide.md`, `docs/specs/plan-approval.md`, `tests/test_terminal_approval.py`, `tests/test_antigravity_approval.py` | `tests/test_terminal_approval.py`, `tests/test_antigravity_approval.py` | | yes | |
| TOOLS | Select Antigravity at setup | Makes Antigravity a direct tools choice from setup through health checks and routing. | 2 | `src/forge/init.py`, `src/forge/repo.py`, `src/forge/doctor.py`, `src/forge/sync.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `docs/guide.md`, `tests/test_antigravity_setup.py`, `tests/test_antigravity_build.py`, `tests/test_antigravity_review.py`, `tests/test_live_adopt.py` | `tests/test_antigravity_setup.py`, `tests/test_antigravity_build.py`, `tests/test_antigravity_review.py`, `tests/test_live_adopt.py` | APPROVE | yes | |
| ADOPT | Review defaults before adopting an existing repo | Guides the owner through missing setup decisions before passing the agreed values to the existing adoption step. | 3 | `src/forge/init.py`, `src/forge/templates/skill.md`, `src/forge/templates/adopt-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/adopt-reference.md`, `.codex/skills/forge/adopt-reference.md`, `tests/test_adopt_defaults.py` | `tests/test_adopt_defaults.py` | TOOLS | yes | |

New moving parts: none

## Notes

- Terminal approval builds on the existing approval record. Besides the tests in its row, run `tests/test_approval.py`, `tests/test_codex_typed_approval.py`, `tests/test_onechat_approval.py` and `tests/test_shortplan_docs.py` to check the existing paths.
- For tool selection, also run `tests/test_init_uses_signed_in_tools.py` and `tests/test_upgrade_to_installed_release.py` as regression checks. For guided setup, rerun `tests/test_live_adopt.py` to verify the explicit-flag path.
- Each part targets about 400 changed lines by extending the current command paths. Keep approval routing and tool settings edits within the file size limit. The guide edits in each part cover what that part ships. Terminal approval gives an Antigravity-only repo a way to approve plans. The tool-selection part sets the `forge init` option and config write before guided adoption uses them.

### Question for the owner

Can you add the two terminal flows to the plan, showing what you should see and do when moving from the displayed plan to approval in your terminal, and when reviewing setup defaults, answering the remaining questions, or cancelling before setup changes the repo?

Owner answer (7 Dec 2026): use the two terminal flows in docs/design/FORGE-SETUPAPPROVAL-1/.

