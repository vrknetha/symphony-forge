# Choose CI runners by provider name

2 parts · Risks: old AWS settings need a settings fix before upgrade · New moving parts: none

## What changes for you

- Set `runners` to `"off"` or `"aws"` in `forge.toml` and use `forge lanes --runners setup|status|off`. For AWS setup, put the account and region in `aws_runner_target`, for example `"123456789012/ap-south-1"`. Forge explains how to replace the old setting and flag. (Source: the owner's story request, 1 Dec 2026.)
- Keep using `boxes = "off"` or `boxes = "ssh"`. Forge names the provider and the requested use when the two do not match. (Source: the owner's story request, 1 Dec 2026.)

Design: none (the same setup, status and turn-off steps stay in the terminal)

## Why

The released setting and command are tied to AWS, and Forge has no shared record of which providers support CI runners or boxes.

## Done when

1. **New and upgraded repos default to `runners = "off"`, and `runners = "aws"` selects AWS for setup, status and off.**
2. **Forge refuses `aws_runners` and `--aws`, each with a `Next:` line naming its replacement.**
3. **One dictionary in `box.py` records provider support for `runners` and `boxes`, and a provider requested for an unsupported use reports `Provider "<name>" does not support <use>.`**
4. **`src/forge/templates/skill.md` documents the new setting and command.**

## Risks

Repos that have an `aws_runners` line must remove it in a settings fix using their pinned release before upgrading. The settings fix can still start from the older-pinned checkout after the newer release is installed. The new release refuses that line even when its value is empty. The new commands use the released AWS checks and make no changes to AWS resources.

## For the builders

### Done-when details

1. **Runner selection.** Add the `runners` string setting with an effective default of `"off"`. Keep an omitted setting omitted in generated `forge.toml`. Missing and explicit `"off"` both refuse runner operations with a next step to choose a provider. With `"aws"`, all three operations dispatch to the released AWS handler via `box.py`. Setup keeps the private-origin and Linux checks, and compares the AWS sign-in and resolved region with the account and region in `aws_runner_target`, using the old `12-digit account/region` syntax. Report a missing or invalid target before any provider calls. Keep `--max-machines`, `--budget`, `--email` and `--region` limited to `--runners setup`, and keep `--box` and `--runners` mutually exclusive. AWS setup still reports `Nothing created yet.` after passing its checks, and AWS status and off still report that there is nothing created. `runner` and `test_runner` continue to select the workflow labels.
   Extend `tests/test_aws_switch.py::test_1_aws_runners_are_off_by_default` through `forge init`, `forge sync` and `forge lanes`. Use its existing AWS and GitHub stand-ins. Prove absent and explicit off, the refusal for combining `--box` with `--runners`, the refusal for setup options outside setup, missing or malformed setup target, an AWS setup that reaches the existing checks with the configured account and region, and the current status and off results. Retain the existing refusal and workflow-label cases. Confirm an upgrade without the retired key preserves the absent setting using the existing installed-release upgrade check. The same config reader gives both repo types their default.

2. **Retired names.** The shared `forge.toml` reader refuses any `aws_runners` entry, including an empty entry or one alongside `runners`. It prints a `Next:` line naming `runners` and tells the reader where to put an old account and region when opting into AWS. `forge lanes` refuses `--aws` before provider dispatch. Its `Next:` line gives `forge lanes --runners` with the matching action when supplied, or shows the available actions when no action was given. Keep the retired flag out of normal help. Keep the option in the `lanes` parser only as needed to give the targeted refusal, with no alias to the new command.
   In `repo.check_pin`, reuse `_pin` and the existing version check to resolve a valid older pin before applying the installed release's settings rules. Keep normal validation for the installed release's own pin and for missing or malformed pins. Reuse the existing handoff through `uv`. If the pending-upgrade shortcut would run the installed release from the default checkout, a retired-key refusal there must fall through to the older pin. This lets the settings fix start even if the new release was installed during an upgrade that stopped at sync.
   Add `tests/test_runner_provider.py::test_2_retired_runner_names_give_replacements`. Exercise `forge sync` with the retired setting and `forge lanes` with the retired flag, using both the separate and equals forms for the flag. Check nonzero status, the replacement on the `Next:` line, and that the settings file and provider calls are untouched.
   In the same test, use the existing fake `uv` pattern to prove that `forge fix start` in an older-pinned checkout containing `aws_runners` hands the original command to the pinned release. Check the handoff both before an upgrade starts and with an unfinished upgrade worktree that pins the installed release.

3. **Provider support.** Reuse `box.py`'s `PROVIDERS` dictionary for both uses. Register AWS for `runners` and SSH for `boxes`. Treat `off` as a setting that disables the use. SWITCH adds `box.config_problem(use, name)`. After checking the key and string type, `repo._config_problem` calls it for `runners` and `boxes`, returning any nonempty problem and continuing validation on an empty result. The helper returns an empty string for `off` or a supported provider. It returns the usual choice error without a final period for other names, so `bad_config` can add its usual prefix and period. In SUPPORT, this helper raises `repo.Refused` for known providers selected for the wrong use. Its problem line is exactly `Provider "ssh" does not support runners.` or `Provider "aws" does not support boxes.` Use `Next: in a settings fix, set <use> = "<supported provider>" or <use> = "off".` Resolve configured providers from the same dictionary that supplies their handlers. Keep box turn-off using the provider saved in the clone's box record even if `boxes` has since been set to `"off"`.
   Add `tests/test_runner_provider.py::test_3_provider_refusals_name_the_unsupported_use`. Run `forge lanes --runners setup` and `forge lanes --box setup --host devbox` with the two crossed settings. Check the exact problem sentences, their `Next:` lines, and that neither provider receives a call. Check that an unknown name still gets the usual choice error. Run the existing SSH setup and turn-off cases in `tests/test_host_setup.py` as preservation checks. Exercise the saved SSH turn-off with `boxes = "off"` in the existing turn-off case.

4. **Guide.** Update the coordinator template and sync the checked-in Claude and Codex guide copies and `docs/commands.md`. Explain both runner settings, the separate test job label, the three commands and their current limits, and how to remove the retired setting before upgrading. If the newer release is already installed, tell the reader to start the settings fix from the older-pinned default checkout. Use the existing synced-guide check in `tests/test_aws_switch.py` to verify that a client receives the new commands and settings. Check `forge lanes --help` and the Forge command reference against the new command. List the choices in words in the command table so Markdown renders them in one cell.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| SWITCH | Choose the CI runner provider | The new settings and terminal commands, targeted replacements for the retired names, shared provider registration, and the updated guide | 1, 2, 4 | `src/forge/repo.py`, `src/forge/machine.py`, `src/forge/box.py`, `src/forge/aws.py`, `src/forge/templates/skill.md`, `.claude/skills/forge/SKILL.md`, `.codex/skills/forge/SKILL.md`, `docs/commands.md`, `tests/test_aws_switch.py`, `tests/test_runner_provider.py` | `tests/test_aws_switch.py::test_1_aws_runners_are_off_by_default`, `tests/test_runner_provider.py::test_2_retired_runner_names_give_replacements`, `tests/test_upgrade_to_installed_release.py::test_1_upgrade_to_installed_release_continues_during_runs` | | yes | |
| SUPPORT | Explain unsupported provider use | Clear errors when a known provider is selected for the other use | 3 | `src/forge/box.py`, `tests/test_runner_provider.py`, `tests/test_host_setup.py` | `tests/test_runner_provider.py::test_3_provider_refusals_name_the_unsupported_use`, `tests/test_host_setup.py` | SWITCH | yes | |

New moving parts: none

## Notes

- A new repo gets the default-off behavior and updated guides at init or adoption. An existing repo with no retired key gets the same behavior after upgrade and sync, with its existing `runner`, `test_runner` and `boxes` settings preserved. For a repo with the retired key, remove that line before upgrading and keep its account and region for the new setting if the owner wants AWS later. Forge makes no automatic settings migration.
- Keep the account and region together in `aws_runner_target` so selecting AWS still cannot authorize setup in a different account or region. The released AWS handler checks prerequisites only. AWS provisioning, status reporting for live resources and AWS cleanup belong to the provider work. Existing box records keep their format.
- Keep provider validation in the shared settings read path. Ordinary lane listings and help still work without a repo setting. `repo.py` is already 1,198 lines, so keep provider-specific checks in the provider modules and stay within the 1,200-line limit. Both parts run the two cheap checks required by `AGENTS.md` before handoff.

### Choices made while answering notes

- Resolve a valid older pin before checking the installed release's settings. Let that pin take over when the retired key makes the pending-upgrade shortcut unusable. This keeps the existing settings fix available after a newer release has been installed and keeps the retired-key refusal on the new release.
- Give SWITCH the shared settings check in `box.py` so SUPPORT can add the two exact refusals within its current files. Keep the usual settings error for unknown names. Use a direct refusal for known providers requested for the wrong use so the message has the promised wording and tells the reader how to fix the setting.
