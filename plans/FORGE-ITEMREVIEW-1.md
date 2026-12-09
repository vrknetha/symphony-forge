# Choose a reviewer for each item

1 part · Risks: none · New moving parts: none

## What changes for you

- Run `forge close <item> --reviewer <family>` to choose an eligible reviewer for one task or fix without changing the settings shared by other items. Forge remembers the choice when the item needs another review.

Design: none (the option fits the existing close step)

## Why

Forge shares one review family across work folders, so a choice that works for one item can block another built by a different family.

## Done when

1. **One command test fails before the change and then proves that two items built by different families can close with their chosen reviewers under the same repository settings.**

## Risks

Risks: none

## For the builders

### Done-when details

1. Add `--reviewer <family>` to `forge close <item>` for Claude (`claude`), Codex (`codex`) and Antigravity (`antigravity`). Apply a choice from the command first, then the item's saved choice, then the existing repository and clone settings and defaults. Reuse the same family selection for the early check and the review that runs. The existing eligibility checks still apply to explicit choices, including installation and whether that family built any round of the item. A refusal for a builder family tells the owner how to retry with another family for that item. Reject the option with `--show`, `--no-review` or `--resolve`, which have their own purposes.

   Save a valid new choice in the existing item record on its branch. Check eligibility before close merges or saves state. After close reconciles the branch and reloads the record, apply the same precedence and check the choice against the current record before saving it. A refused choice leaves any saved choice in place. Plain close, including one started by the background runner or a retry before merge, uses the saved choice when a new model review is needed. Changing the choice follows the existing rules for reusing review evidence and counting rounds.

   Start with one command regression in `tests/test_item_reviewer_choice.py`, labelled `STORY = "FORGE-ITEMREVIEW-1"`. In a fresh repo with `tools = "both"` and one clone-wide `reviews = "claude"` setting, use the existing close fixture to prepare a Claude-built task and a Codex-built fix. Close the task with `--reviewer codex` and the fix with `--reviewer claude`. Both must report Ready, and the calls recorded by the Autoreview stub must name the requested family for each item. Refuse Claude as the reviewer for the Claude-built task without making a review call. Commit a new product change to that task and close it without the flag. Inspect the next review call for Codex and compare both shared settings files with their original contents. Run this test before the production change and record the failure at the new close option, then rerun it after the change.

   Update close help and the coordinator guide with the option, its eligibility rules and how long the choice lasts. Update the worker brief's recovery instruction and regenerate the checked-in command page and guides with `uv run --frozen forge sync`.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| REVIEWER | Choose a reviewer at close | An eligible reviewer choice saved for one task or fix, proved through the close command under shared settings | 1 | `src/forge/cli.py`, `src/forge/close.py`, `src/forge/roles.py`, `src/forge/templates/skill.md`, `src/forge/templates/brief.md`, `docs/commands.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `tests/test_item_reviewer_choice.py`, `tests/test_personal_review_choice.py`, `tests/test_thinreview_family.py`, `tests/test_split_commands.py` | `tests/test_item_reviewer_choice.py::test_1_two_items_close_with_their_own_reviewers` (new, fails before the change and passes afterward), `tests/test_personal_review_choice.py`, `tests/test_thinreview_family.py` (refusal guidance), `tests/test_split_commands.py` (close help) | | yes | |

New moving parts: none

## Notes

- `src/forge/routing.py` already loads the shared review settings. `src/forge/close.py` checks the family before merging and separately routes the settings after refreshing the branch. Apply the item choice at both points and let `src/forge/review.py` use its current model settings and Autoreview runner. Plan reads and client sign-off keep their current routing.
- New repos have the option from their first close. Existing repos get it when they upgrade to the release that includes this story. Records without a saved choice keep today's selection rules. The optional field needs no migration.
- One part is enough for the close option, the command regression and the guide. Keep `src/forge/close.py` within the 1,200-line limit. Run the two cheap repository checks named in `AGENTS.md` before the builder round ends.
