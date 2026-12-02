# Upgrade Forge

On the default branch, `forge doctor --fix` commits its dated Forge-files fix with a proof list
of its Done-when and the files refreshed by the pinned release's sync. Run `forge close <name>`
as doctor suggests; close starts tests alongside the first review and reports both results. New repos get this
at setup, and existing repos get it when they move to this release.

An upgrade is one fix. Its pull request carries the new version and every file Forge keeps in the
repo, rewritten by that version. One command does all of it.
The new release's sync installs missing required Codex and Claude Agent SDKs before the next turn.
It keeps configured models. Repos on `gpt-6.1-sol` or Forge's default Codex models get the
`gpt-6.2-sol` notice. Use this Forge release or newer for that model: older SDKs reject it.
Close checks the fix that `forge upgrade` made mechanically instead of asking a model when it changes only
the value of forge.toml's `version` line and files exactly as that version's sync writes them (content and
mode). Any other change, or an earlier review of that fix that still blocks, gets the normal model review.
Use `forge upgrade <release>` directly, not `forge fix start`: upgrade creates its own fix.
After an upgrade, forge upgrade and then forge next (once on each computer) list what changed in each
release and the open known Forge issues. Tell the owner the changes that affect them in plain
words, follow each line's instruction, and read [Known Forge issues](SKILL.md#known-forge-issues)
when that section appears in the coordinator guide.
New repos start on the installed Forge release at init or adoption. For existing repos, this
release's `forge next` lists any required pre-install steps before the upgrade command on the
`Next:` line when PyPI has a newer release than the repo pins.
If upgrade refuses outside the default branch, move to the main checkout.
Drop the current fix only if Forge started it and the owner agrees. Then switch to the default
branch and run `forge upgrade <release>`. The refusal gives these steps in plain words.
If the upgrade's fix name belongs to a dropped or restored fix with no other work, upgrade
restores its folder or continues in it. If that fix has other work, the refusal names the
command to restore or close it. For uncommitted work, it gives the stash command to save
those edits before the upgrade. It preserves active fixes that were never dropped and names
their work command. Keep that work and complete the named step first.

Before starting another upgrade, it removes an earlier upgrade's leftover worktree and local
branch when its pull request has merged and the checkout has no unpushed or uncommitted work.
An open upgrade or local work still refuses and stays in place. Ignored configuration and data
also stay in place; only recognized cache directories may be discarded.

1. Ask which release to move to, recommending the newest.
2. Follow the upgrade's `Next:` line for any steps required before installation.
   Forge names active rounds and waits for them to finish. The background
   runner holds ready rounds until installation finishes. Press Ctrl+C to cancel the wait
   and let the runner resume. If the target release is already on PATH, upgrade skips the install.
   Upgrade ends standalone close, merge or merge train commands that only wait for CI.
   It prints the command to resume them. CI continues on GitHub.
3. Run `forge upgrade <release>` in the main checkout, on the default branch. It installs the
   release, has that release refresh Forge's files in the fix, commits them and closes the fix.
   Its commit includes the upgrade's proof list; close reports tests and review results together.
   It changes only the version in `forge.toml`.
   After the install, it also updates Claude Code (`claude update`) and the Codex CLI, with the
   installer that owns the binary on PATH, found from its real path: npm (updated with
   `--prefix` for that copy, also the Windows `codex.cmd` shim), Homebrew, or OpenAI's standalone
   installer (`codex update`). It prints `Installed <tool> <version>.` for each. A tool that is not
   installed is skipped. If an update fails, it prints the command for the person to run, with
   `sudo env PATH="$PATH"` in front when the failure was a permission error (an administrator
   terminal on Windows), and the upgrade goes on.
4. When it refuses, follow its `Next:` line. Running it again picks up where it stopped.
5. Close's last line says who merges: the human, or `forge merge <fix>` when the repo allows it.

Close runs the time-story backfill as part of the upgrade, with nothing extra to type. It
rebuilds open items and at most the 20 most recently merged items that need it within
the last six weeks from git and GitHub, marks them
"rebuilt from history", and leaves spans without evidence unknown. If GitHub cannot be reached,
the next close on this machine retries the backfill. The agent then opens the board and reports
what is still missing.

The same bound applies to start-time repairs and missing histories on a fresh checkout.
Unaffected items use no places in the batch. Merged items keep shared check evidence
without old check-run requests. Retries keep the same batch and never take another 20.
Older items keep their text or show unmeasured time. New and existing repos get this
behavior on upgrade.

A repo pinned to a release unavailable from PyPI can install a newer release and then upgrade.
Use a published release that includes the switch to PyPI. Run
`uv tool install --force symphony-forge==X.Y.Z`, then `forge upgrade vX.Y.Z`.
If the default branch's workflow still installs from the
retired GitHub repository, Forge opens the upgrade pull request and the owner follows the
[upgrade recovery steps](https://github.com/vrknetha/symphony-forge/blob/main/docs/guide.md#recovering-upgrades-from-the-retired-github-repository).
Until the upgrade merges, the default branch keeps working with the new release installed.
After it merges, older branches keep their pinned release and its rules. When Forge says the
default branch already pins the installed release, merge `origin/<default>` into your branch to
use that release and its rules.
If close stops because the branch pins an older release than the default branch, run
`forge work <item>` to merge the default branch. Then run `forge close <item>` again.
