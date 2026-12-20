# Set up Forge and approve plans from any supported agent

3 parts · Risks: approving the wrong plan or applying the wrong setup defaults · New moving parts: one local record of the plan shown for terminal approval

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

- Approval can start work. Require confirmation in the owner's terminal and check that the approved text matches what Forge just showed. If the plan changes, the owner must review and confirm the current text.
- A wrong setup default can skip checks or give the wrong person control over approval or merge. Label each suggestion with its source and ask about missing answers. Confirm the settings before creating the adoption branch so the owner can review the result before merge.

## For the builders

### Done-when details

1. Follow `t-approve-1.png` and `t-approve-2.png`. Have the coordinator show the plan and offer `forge story approve <KEY>` from `forge next`. Resolve the key in the current repo and its story worktrees. In the terminal, show the title, last changed time, cold-read count, What changes for you, Done when and the number of parts that will start. Use the existing fingerprint of What changes for you and Done when to compare the plan offered by `forge next` with the one shown in the terminal. Only `next_step()` records the fingerprint when an explicit `forge next` emits the terminal approval action. The shared report used by the runner, board and hooks leaves the handoff record alone. If the current fingerprint differs from the saved one, show the current text with the changed-plan notice and ask for confirmation once the current plan passes the approval checks. A direct invocation with no saved handoff shows the current eligible plan and the same confirmation prompt without a changed-plan notice. Recheck that the displayed plan still waits and has the same fingerprint immediately before recording a yes. A change during the prompt invalidates that yes. For a key with no eligible plan, show the waiting titles from that repo. Reuse the cold-read, design and client sign-off checks and the approval record that starts background work. Keep the native Claude Code and Codex paths. New, newly adopted and upgraded repos get the terminal action and guidance.

   Require an independent interactive terminal and reject supported agent shell calls and Forge workers and runners before any approval write. Check the boundary in the actual supported agent shells. Report a blocker if a host's agent-issued calls cannot be distinguished from the owner's. In a live Antigravity session, show an agent-issued attempt and a stale confirmation leaving the plan pending. Then approve the current plan once from the owner's terminal. Verify that a repeat records nothing and that a builder-only edit keeps the approval. Capture this as `Live run:` evidence alongside the command tests.
2. Accept `tools = "antigravity"` in `forge.toml` and `forge init --tools antigravity` for both new and newly adopted repos. Match current single-tool worker precedence, so Antigravity builds even if an upgraded repo still has `workers = "claude"`. Keep per-item tool choices and the existing precedence for explicit `reviews`. Credit `tools = "antigravity"` in the worker explanation when that setting makes the choice. Allow this mode to use the existing separate Antigravity process from a standalone terminal, including for `forge work` and `forge read`. Use the existing version and sign-in checks.

   Apply the existing Git isolation and filtered-file checks whenever the effective reader is Antigravity, including before recording a read disposition or a round-limit result. Use the selected review engine for filtered-copy design context. Keep the existing sign-off fallback for a repo that separately selects an Antigravity reviewer and has another default tool. When sign-off selects Antigravity in an Antigravity-only repo, use the existing isolated sign-off snapshot. Verify build, cold read, review and doctor with Antigravity alone and no `reviews` key. Verify that setup still selects tools the same way when the flag is omitted. An upgrade leaves `tools`, `workers` and `reviews` as they were and accepts Antigravity when the repo opts in. Run the existing installed-release upgrade check.
3. Use `t-init-1.png` for the order of the prompts. Review suggestions, fill missing answers, then confirm or cancel. The prompts apply only to `forge init` with no setup flags in an interactive terminal on an existing, unadopted repo. Check for a clean, current checkout, an existing adoption branch and an existing `forge.toml` before prompting or looking up GitHub settings. Run the existing file-conflict checks before creating the review branch.

   Show suggestions with sources and let the owner keep or edit them. Use declared test scripts and their package managers, clear checked-in interface paths, and the existing tool and builder defaults based on signed-in tools. Read GitHub Actions permissions and the required checks on the default branch without writing to GitHub. Treat a verified empty check list as known and keep the checks Forge adds when Actions is enabled. A failed or incomplete lookup leaves its answer open. Ask only when an adoption input is missing or ambiguous. The required inputs are whether Actions runs, the required checks when it does, the test command, interface paths, and who approves and merges. A confirmed absence of interface paths is an answer. Use the existing optional `--never-touch` flag and its default. The displayed default branch comes from Git, and both it and the human merge mode are fixed during adoption. Who merges pull requests is still recorded in the house rules.

   Before any branch, worktree, commit, hook or Forge file is created, show what adoption will do and wait for the final confirmation. Explain that adoption makes one local unpushed commit on `fix/adopt-forge` and gives `forge close adopt-forge` as the next step for pull request review. Cancel, interruption or end of input before confirmation leaves the repo unchanged. Pass the accepted values to the existing adoption path. Verify from the resulting commit that the settings and house rules match the owner's answers and that the app is untouched. Complete explicit flags still run without prompts. Partial flags, including `--tools antigravity` alone, and noninteractive runs with missing answers list the required flags. New repos keep the new-repo setup flow. Upgraded repos keep their setup.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| APPROVE | Approve a plan from the owner's terminal | Offers the approval action, checks who issued it and which plan it applies to, and uses the existing approval record. | 1 | `src/forge/approval.py`, `src/forge/cli.py`, `src/forge/deny.py`, `src/forge/nextstep.py`, `src/forge/templates/skill.md`, `src/forge/templates/adapters/AGENTS.md`, `AGENTS.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `docs/commands.md`, `docs/guide.md`, `docs/specs/plan-approval.md`, `tests/test_terminal_approval.py`, `tests/test_antigravity_approval.py` | `tests/test_terminal_approval.py` proves that only fresh terminal confirmation records approval, board and runner reports after an edited plan passes its read preserve the changed-plan notice, and direct approval with no handoff shows the current text. Live Antigravity walkthrough proves the owner and agent paths. | | yes | |
| TOOLS | Select Antigravity at setup | Makes Antigravity a direct tools choice from setup through health checks and routing. | 2 | `src/forge/init.py`, `src/forge/repo.py`, `src/forge/doctor.py`, `src/forge/story.py`, `src/forge/review.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `docs/commands.md`, `docs/guide.md`, `tests/test_antigravity_setup.py`, `tests/test_antigravity_build.py`, `tests/test_antigravity_review.py`, `tests/test_live_adopt.py` | `tests/test_antigravity_setup.py` proves the direct setup choice reaches doctor with Antigravity alone. `tests/test_antigravity_build.py` proves standalone work and the `tools` setting taking precedence over `workers = "claude"`. Extend `tests/test_antigravity_review.py` to prove Git isolation, refusal to record a filtered plan, filtered design context and sign-off routing when `tools = "antigravity"` supplies the family. | APPROVE | yes | |
| ADOPT | Review defaults before adopting an existing repo | Guides the owner through missing setup decisions before passing the agreed values to the existing adoption step. | 3 | `src/forge/init.py`, `src/forge/templates/skill.md`, `src/forge/templates/adopt-reference.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `.claude/skills/forge/adopt-reference.md`, `.codex/skills/forge/adopt-reference.md`, `docs/commands.md`, `tests/test_adopt_defaults.py` | `tests/test_adopt_defaults.py` drives cancellation and confirmed adoption, checks the local-commit handoff, and proves that dirty or already-adopted repos stop before GitHub lookup and that `--tools antigravity` alone lists the missing flags. | TOOLS | yes | |

New moving parts: one uncommitted plan fingerprint per story in Forge's local Git state. Only the explicit `forge next` output path records it when offering terminal approval. The fingerprint is only for the changed-plan notice. Approval still requires current eligibility and a fresh terminal confirmation.

## Notes

- For APPROVE, update the handoff expectations in `tests/test_antigravity_approval.py`. Run `tests/test_approval.py`, `tests/test_codex_typed_approval.py`, `tests/test_onechat_approval.py` and `tests/test_shortplan_docs.py` for the existing approval paths.
- For TOOLS, use `tests/test_live_adopt.py` for explicit Antigravity adoption and `tests/test_antigravity_build.py` and `tests/test_antigravity_review.py` for routing. Run `tests/test_init_uses_signed_in_tools.py` and `tests/test_upgrade_to_installed_release.py` for existing defaults and upgrades. For ADOPT, rerun `tests/test_live_adopt.py` for complete and incomplete explicit-flag calls.
- Start with APPROVE so an Antigravity-only repo can approve plans. TOOLS owns the new `forge init` option and its config write. ADOPT waits for TOOLS and passes its confirmed settings through that same setup path. Each part targets about 400 changed lines outside tests and docs. Keep `nextstep.py`, `repo.py`, `story.py` and `review.py` within the file size limit.
- Checked the original Scope against the started build, pull request checks, source guide and test setup parts. TOOLS also owns the reader and reviewer changes needed to apply the existing safeguards to the direct Antigravity choice. Each part updates its own instructions in the shared guide and refreshes the generated copies.

### Choices made while answering notes

- Apply the existing protections according to the selected reader or reviewer. Direct Antigravity selection needs the same protected Git and design inputs as an explicit Antigravity reviewer. Use the isolated sign-off snapshot when Antigravity handles sign-off and keep the existing fallback when a repo has another default tool.
- Let `tools = "antigravity"` take precedence over a saved `workers = "claude"` and name `tools` as the source of that choice. This follows the existing single-tool rule and makes upgrade opt-in work with a common saved setting. Keep explicit reviewer and per-item choices. Standalone commands use the existing separate-process route because Antigravity already runs that way in a chat.
- Use the setup mock for the order of the prompts. Keep the existing adoption inputs and omit the mock's question about screens because adoption has no setting for it. Keep `--never-touch` optional with its existing default. Show the Git branch and human merge mode as fixed values, since adoption uses that branch and always starts with human merge. Show the local commit and `forge close adopt-forge` handoff because that is what adoption does.
- Limit prompts to a bare interactive `forge init`. Partial setup flags still list missing flags, so supplying `--tools antigravity` alone doesn't move a flag-driven run into the prompt flow. Check adoption eligibility before prompts or network lookups so owners don't answer questions for a checkout Forge will refuse.
- Save the handoff fingerprint only when an explicit `forge next` offers terminal approval. A background report could otherwise replace what the owner saw. With no handoff, show the current plan and require the usual confirmation, since there is no earlier display to compare.

### Owner's answer

Can you add the two terminal flows to the plan, showing what you should see and do when moving from the displayed plan to approval in your terminal, and when reviewing setup defaults, answering the remaining questions, or cancelling before setup changes the repo?

Owner answer (7 Dec 2026): use the two terminal flows in docs/design/FORGE-SETUPAPPROVAL-1/.

