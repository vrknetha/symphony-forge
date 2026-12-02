# Let owners name a backup reviewer

1 part · Risks: none · New moving parts: none

## What changes for you

- Owners can set `review_backup` once in `forge.toml`. Close can use that backup even when the owner has chosen the primary reviewer for the repo or for an individual item. (Source: the owner's request on 2 Dec 2026)

Design: none (the existing close command gains an optional setting and a clearer stop message)

## Why

Forge can already try another reviewer after unreadable replies, but it disables that fallback when a reviewer is explicitly selected, leaving a person to restart close with a different reviewer.

## Done when

1. **After two unreadable replies, close tries the configured backup once if it is signed in and allowed to review that item.**
2. **If the configured backup is unavailable or ineligible, close tells the owner why it stopped.**
3. **New and existing client repos can opt in by naming a backup, and repos without one keep their current review behavior.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Reuse the retry path in `review.py` and `review_retry.py` for task and fix reviews.
   - For an opted-in repo, wait for two replies with the existing `invalid body` failure signal from the primary family. Primary rate-limit and capacity waits keep their existing behavior and do not spend either attempt. A valid review with findings and a different failure do not trigger the named backup. This works with the default primary, `reviews` from either settings file, and `--reviewer` or the saved item choice.
   - Launch the named family once on the same review snapshot with its usual model and effort. The one-launch limit also applies if the backup is Codex and reports model capacity, so bypass Forge's inner capacity retry for the named backup in `autoreview.py`. Apply the normal review rules to its findings. If it fails, name the backup and its failure, preserve the available output, and stop. A later review starts with the original primary.
   - `test_1_close_uses_the_named_backup_once` checks the launch order and ready result with a repo primary and a per-item primary. It closes the per-item case again after a change, without `--reviewer`, to check the saved choice. Use a Codex backup reporting capacity to prove the failed outcome and single launch. A valid finding and a mixed pair of failures prove that neither triggers the named backup.
2. Check the named family only when close needs it.
   - It must differ from the primary and pass `roles.review_family`'s checks for installation and whether it built any round of the item. Use the existing fallback rule for `tools`: it must be `both` or match the backup family. An Antigravity backup therefore requires `tools = "both"`. Use the existing family sign-in probes. Check the same executable that the review will launch, including `CODEX_BIN` for Codex. A missing install, a signed-out account, or an unknown sign-in status makes it unavailable.
   - If close cannot use the backup, name the family and the actual reason, and give a next step to fix the setting, installation, or sign-in before rerunning close. No other family is tried. `test_2_close_explains_why_the_backup_cannot_review` checks these reasons and that only the two primary attempts ran, including when the backup built an earlier round or when `tools = "claude"` excludes an otherwise eligible Antigravity backup.
3. Add `review_backup` as an optional top-level string in `forge.toml` with the same three family names as `reviews` (`codex`, `claude`, and `antigravity`).
   - Use the existing settings validation for invalid values. For close, use the existing landed review settings lookup so a backup added or removed on the default branch reaches an open item whose branch has not changed the setting. A branch's own permitted change to the setting takes priority. Resolve the backup independently of any `reviews` override from `forge.local.toml`.
   - New repos and adopted apps can opt in after setup. Existing repos can opt in after upgrade. Init, upgrade and sync write no backup value or review-record conversion, and the synced Forge guide tells both groups how to add or remove the setting.
   - `test_3_close_uses_the_repository_backup_setting` checks a backup added and removed on the default branch after an item was opened, with a clone override choosing the primary. It verifies invalid values are refused. With the key absent, an explicit primary still prevents automatic fallback and an implicit primary still uses the current eligible-family search and retry rules. The existing `test_2_unreadable_review_can_use_an_independent_family` and `test_3_review_fallback_requires_the_helpers_invalid_body_reason` in `tests/test_land_recovers_routine_stops.py` keep the no-setting rule covered.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| BACKUP | Use the named backup reviewer | Read the opt-in setting, try the eligible backup once and explain a stop | 1, 2, 3 | `src/forge/repo.py`, `src/forge/routing.py`, `src/forge/close.py`, `src/forge/review.py`, `src/forge/review_retry.py`, `src/forge/autoreview.py`, `src/forge/init.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_close_backup_reviewer.py` | `tests/test_close_backup_reviewer.py::test_1_close_uses_the_named_backup_once`, `tests/test_close_backup_reviewer.py::test_2_close_explains_why_the_backup_cannot_review`, `tests/test_close_backup_reviewer.py::test_3_close_uses_the_repository_backup_setting` | | yes | |

New moving parts: none

## Notes

- The owner sets one backup for the repo. The existing per-item and clone choices still select the primary. The backup applies to close, including when land calls it. Plan reads, client sign-off and skipped or reused reviews stay on their existing paths.
- Use the `test_close.py` fixture and stub reviewer to prove the behavior through `forge close` on fresh test repos. The existing land tests prove implicit fallback and explicit selection with no backup. The item-reviewer tests prove that close saves the primary choice. Add only the configured-backup cases those tests lack, with no test-only code in Forge.
- Put eligibility and stop reasons in `review_retry.py`. Keep `repo.py` and `review.py` under the 1,200-line limit. Run the two cheap repo checks in `AGENTS.md` before the build round ends.

### Choices made while answering notes

- Require `tools = "both"` for an Antigravity backup. Close chooses when to switch to the backup, so that switch follows the tool limits Forge already applies to automatic retries.
