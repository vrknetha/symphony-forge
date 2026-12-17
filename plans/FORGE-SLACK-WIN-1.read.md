---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-17T09:44:57.682714+00:00
seconds: 104.445
read_hash: 64a5e17e6436afc6c39adef3a7434c9d63b114ca
round: 2
passed: yes
doc_seen: 64a5e17e6436afc6c39adef3a7434c9d63b114ca
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: 4dff19a5315dacc4db4b83874a89fe6f704e8f85
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a2835c-6b13-7981-b060-2b0b6ed54c7b
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-17T09:43:13.107476+00:00
run_ended_at: 2026-12-17T09:44:57.440641+00:00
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

1. Blocking: Trap: Windows Python launcher and listener process IDs differ: item 3
   Raise: Functional
   Case: normal use - starting the background listener from an installed Windows virtual environment.
   `src/forge/slack.py:457-479` requires the live listener's process ID to equal the process ID returned by `Popen`. `src/forge/slack_inbox.py:250` reports the interpreter's own ID. `tests/test_lanes_agents.py:131-143` already documents and reproduces the Windows launcher returning a different ID. The launch flags in `plans/FORGE-SLACK-WIN-1.md:64` do not resolve this. A connected listener can time out while its launcher is terminated. Pin how startup identifies the actual listener and prove it through a redirecting launcher.
   Gain 5, Work 3, Harm 3
   Disposition: keep - amended LIFECYCLE to identify the connected listener via verified PID ownership (`inspect_listener_pid(live["pid"]) is True`, matching `pid_file` and started at/after launch) even when a Windows launcher shim returns a different `Popen.pid`, without terminating the launcher prematurely, and added a redirecting-launcher proof test.

2. Blocking: PLATFORM cannot deliver its Windows setup proof before LIFECYCLE.
   Raise: Plan gap
   Case: normal use - completing the first Windows setup and validating the candidate configuration.
   `src/forge/slack_setup.py:353` calls `slack.config(tmp_root)`, which still uses Unix-only open flags at `src/forge/slack.py:105`. The CLI also refuses Windows at `src/forge/slack.py:863-865`. The plan requires successful setup in PLATFORM at `plans/FORGE-SLACK-WIN-1.md:57`, but assigns both changes to LIFECYCLE at line 67. Move the configuration reader and setup entry path into the first task that must prove setup.
   Gain 5, Work 2, Harm 3
   Disposition: keep - moved `slack.config` (`open_private_read` + `config_dir`) and allowing `forge-slack setup` on Windows into `STORAGE` (first task) so setup validation and CLI proof run cleanly before `INBOX` and `LIFECYCLE`.

3. Blocking: Trap: Python 3.11 has no `os.path.isjunction`: item 1
   Raise: Functional
   Case: normal use - checking a Windows configuration directory on the version used by the proposed Windows job.
   `plans/FORGE-SLACK-WIN-1.md:39` specifies `os.path.isjunction(path)`, while line 56 selects Python 3.11. The installed Python 3.11 Windows path module has no such function. `src/forge/worktree_recovery.py:167-183` already handles this version difference using file attributes. Require the compatible reparse-point check and a real Windows junction refusal test. The listed permission tests at line 57 do not exercise junctions or symlinks.
   Gain 5, Work 2, Harm 3
   Disposition: keep - removed `os.path.isjunction` in favor of the Python 3.11-compatible `st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT` / `os.lstat` check matching `src/forge/worktree_recovery.py:167-183`, and added real Windows junction and symlink refusal tests in `STORAGE`.

4. Blocking: The Windows listener can execute a checkout-provided Codex command.
   Raise: Security
   Case: normal use - starting the listener in a project checkout and receiving a message for a bound Codex session.
   `src/forge/slack_inbox.py:199-213` resolves `codex` with `shutil.which` and executes the result. Python 3.11 searches the current directory first on Windows, a behavior already documented at `tests/test_rules.py:129-131`. A checkout-provided command can therefore run under the listener's account and access its private Slack files. `plans/FORGE-SLACK-WIN-1.md:54` changes encoding without addressing command selection. Resolve the installed command independently of the checkout and test with a competing local command.
   Adds work: exclude checkout-local executables from Windows Codex discovery; F 1 x H 3 = 3; 2 x C = 2
   Gain 5, Work 2, Harm 4
   Disposition: keep - amended `INBOX` to resolve `codex` on Windows from `PATH` entries outside `cwd`/checkout (stripping empty, `.`, and checkout entries and running `shutil.which` with an explicit filtered `path=`) and test with a competing checkout-local `codex.cmd`.

5. Blocking: The loopback listener accepts unbounded input before authentication.
   Raise: Security
   Case: normal use - another local account connects to the Windows listener without its secret.
   `src/forge/slack_inbox.py:609-620` starts a thread for every connection. Lines 775-781 read an unlimited line and parse its JSON before the token check proposed at `plans/FORGE-SLACK-WIN-1.md:52`. Unlike the existing private Unix socket, the loopback port is reachable by other local accounts. An unauthorized caller can consume unbounded memory before rejection. Bound the initial request and prove an oversized unauthenticated request is rejected while the listener remains responsive.
   Adds work: limit the initial request before parsing; F 1 x H 3 = 3; 2 x C = 2
   Gain 5, Work 2, Harm 4
   Disposition: keep - amended `INBOX` to enforce a strict 64 KiB cap (and read timeout) while reading the initial request line before `json.loads` and token verification, with a test proving an oversized unauthenticated request is rejected cleanly while the listener stays responsive.

6. Blocking: Not done: equivalent Windows checkout paths can lose queued messages and bindings.
   Raise: Data loss
   Case: normal use - rerunning setup or reloading configuration with different casing or slashes for the same checkout.
   `plans/FORGE-SLACK-WIN-1.md:54` names persisted bindings and channel/wait checks. `src/forge/slack_inbox.py:303-337` also compares raw checkout strings during live reload and deletes registrations, bindings and queues on a mismatch. Lines 568-584 discard and rewrite saved pending messages on the same comparison. `src/forge/slack_setup.py:656` writes the current spelling as a project key. Require one checkout identity across setup updates, reload and pending-message restoration, with a test that preserves messages across an equivalent path change.
   Gain 5, Work 3, Harm 4
   Disposition: keep - amended `STORAGE` and `INBOX` to use `same_checkout` / canonical checkout identity across `slack_setup.py:656` updates, `slack_inbox.py:303-337` live reloads, and `slack_inbox.py:568-584` pending-message restoration, with a test proving queued messages and bindings survive an equivalent path casing/slash change.

7. Blocking: Trap: the proposed Windows upgrade fixture produces invalid configuration and checks Unix permissions: item 4
   Raise: Test
   Case: normal use - upgrading an installed client under a Windows user profile.
   `plans/FORGE-SLACK-WIN-1.md:75` calls for removing the POSIX guards and switching the config root. `tests/test_upgrade_to_installed_release.py:253-270` interpolates a native path into a double-quoted TOML key without escaping backslashes. I reproduced the parse failure with a `C:\Users\runneradmin\repo` path. Lines 349-363 also assert Unix mode `0600`. Use the escaped key pattern already at line 395 and create and verify private Windows permissions while preserving the POSIX assertions.
   Gain 4, Work 2, Harm 3
   Disposition: keep - amended `DOCS-UPGRADE` to escape Windows path keys in `tests/test_upgrade_to_installed_release.py:253-270` (matching line 395's escaped key pattern) and create/verify owner-only Windows NTFS permissions on Windows while preserving POSIX `0600` assertions.

8. Blocking: Unproven: item 4: the installed Windows upgrade test never runs on Windows.
   Raise: Test
   Case: normal use - releasing a Windows package whose installed command or upgraded configuration differs from the source checkout.
   `tests/conftest.py:126` assigns the installed Slack upgrade journey to `forge_ui`. `.github/workflows/starter-smoke.yml:88-106` runs that group only on Ubuntu. The existing Windows matrix at `.github/workflows/forge-next.yml:49-103` does not select the upgrade journey, and `plans/FORGE-SLACK-WIN-1.md:56` selects only `test_slack_windows.py`. The Windows upgrade assertions can remain broken with every proposed check green. Assign the existing installed upgrade journey to a Windows run and include the workflow change in the responsible task's scope.
   Gain 4, Work 2, Harm 3
   Disposition: keep - amended `DOCS-UPGRADE` (adding `.github/workflows/slack-windows.yml` and `.github/workflows/forge-next.yml` to Scope) to run the installed Slack upgrade test on `windows-latest` in both `slack-windows.yml` (on PRs/tags/nightly) and `forge-next.yml` `installed-forge` on Windows.

9. Blocking: The proposed workflow filter runs unrelated jobs on Slack pull requests.
   Raise: Plan gap
   Case: normal use - opening a pull request that changes only a Slack module or only the plugin.
   `plans/FORGE-SLACK-WIN-1.md:56,85` promises a Slack-only Windows job but adds paths to the entire workflow. `.github/workflows/forge-next.yml:7-12,29-31,105-111` also starts the plugin job and three dispatch jobs without job-specific filters. The proposed job would likewise run on plugin and dispatch changes. Pin separate job selection and test both directions in `tests/test_ci_skips_unneeded_pull_request_jobs.py:23-58`.
   Gain 4, Work 2, Harm 2
   Disposition: keep - moved the Windows Slack PR job into its own dedicated `.github/workflows/slack-windows.yml` workflow filtered strictly to Slack paths so Slack PRs never run plugin/dispatch jobs and plugin/dispatch PRs never run `slack-windows`, verified in both directions in `tests/test_ci_skips_unneeded_pull_request_jobs.py`.

10. Blocking: Split: PLATFORM → private Windows setup and authenticated Windows inbox
    Raise: Plan gap
    Case: normal use - building and independently verifying setup before listener integration.
    `plans/FORGE-SLACK-WIN-1.md:33-57,81` combines two independently demonstrable outcomes, including native permission inspection, secure file operations, locking, checkout matching, a new transport, authentication and Windows checks. The existing setup and inbox implementations already span `src/forge/slack_setup.py:321-355` and `src/forge/slack_inbox.py:31-179,1075-1198`. Split at the private storage interface, give the first task ownership of its shared functions and make the inbox task depend on it.
    Gain 4, Work 2, Harm 2
    Disposition: keep - split `PLATFORM` into `STORAGE` (private storage, ACLs, locks, checkout identity, and Windows `setup`) and `INBOX` (authenticated bounded loopback inbox, safe Codex discovery, reload/pending checkout preservation, and `slack-windows.yml` CI).

11. Blocking: Split: LIFECYCLE → listener lifecycle and message delivery
    Raise: Plan gap
    Case: normal use - verifying listener startup and shutdown independently of sending messages and announcing Git claims.
    `plans/FORGE-SLACK-WIN-1.md:59-70,82` combines Windows process identification, launch and shutdown with session delivery, thread tracking and Git claim notices. `src/forge/slack.py:447-624` and `src/forge/slack_post.py:326-358,711-739` expose separate outcomes. The task also reopens PLATFORM's shared production module. Give process handling one owner and put message delivery and claims in a dependent task using the established interfaces.
    Gain 4, Work 2, Harm 2
    Disposition: keep - split `LIFECYCLE` into `LIFECYCLE` (process launch/launcher-PID handling/inspection reusing `process_control.py`, graceful stop, and `slack_transport.py`) and `DELIVERY` (`slack_post.py` Windows sends, thread tracking, and Git claim notices using the established interfaces).

12. Advisory: Unproven: item 1: guided interactive setup on Windows
    Raise: Test
    `plans/FORGE-SLACK-WIN-1.md:70` exercises only non-interactive token collection. `src/forge/slack_setup.py:75-96,444-452` takes a separate hidden-input and prompt path for guided setup. Its existing coverage at `tests/test_slack_ux2.py:110-112,241-250` is POSIX-only. The proposed tests could pass while Windows interactive setup fails or cannot safely collect tokens. Include one offline guided setup case that verifies hidden token handling and the saved configuration.
    Gain 3, Work 3, Harm 3

13. Advisory: Cut or defer: duplicate Windows process-liveness implementation
    Raise: Plan gap
    `plans/FORGE-SLACK-WIN-1.md:63` specifies a new Windows process creation-time and liveness implementation. `src/forge/adapters/process_control.py:22-59,81-90` already provides those checks, including process ID reuse and uncertain identity. Reuse that implementation for liveness and keep only the Slack-specific ownership and command verification that the existing helper lacks.
    Gain 2, Work 2, Harm 2

## Round 2

14. Disputed keep 4: Filtering `PATH` still selects the checkout-local Codex executable.
    Raise: Security
    Case: normal use - receiving a bound Slack message while the listener runs from a checkout containing `codex.cmd`.
    `plans/FORGE-SLACK-WIN-1.md:56` prescribes passing a filtered `path=` to `shutil.which`. Python 3.11's `shutil.py:1522-1528` inserts the current directory even with an explicit search path. I reproduced this with simulated Windows paths and a filtered search containing only the installed directory. The lookup returned `.\codex.CMD`. At `src/forge/slack_inbox.py:199-213`, search absolute executable candidates in the permitted directories directly.
    Gain 5, Work 2, Harm 4
   Disposition: keep - must prove all: add a test that proves it

15. Disputed keep 5: The request-size limit leaves unauthenticated thread creation unbounded.
    Raise: Security
    Case: normal use - another local account opens multiple connections without authenticating.
    `plans/FORGE-SLACK-WIN-1.md:54` limits each request to 64 KiB. `src/forge/slack_inbox.py:609-626` creates a thread for every accepted connection before reading any request. If thread creation fails, the serving loop exits and closes active subscriptions. The proposed oversized-message test cannot detect this. Bound concurrent unauthenticated connections and verify existing sessions remain available when that limit is reached.
    Adds work: bound concurrent authentication attempts; F 1 x H 3 = 3; 2 x C = 2
    Gain 5, Work 2, Harm 4
   Disposition: keep - must prove all: add a test that proves it

16. Disputed keep 6: A new Codex binding can still reject an equivalent Windows checkout.
    Raise: Functional
    Case: normal use - binding from a linked worktree after setup preserved a differently spelled checkout key.
    `plans/FORGE-SLACK-WIN-1.md:57` covers saved bindings, reload and wait/channel registrations. `src/forge/slack.py:942-944` sends the current checkout spelling to bind. `src/forge/slack_inbox.py:704` independently compares that spelling using exact string equality inside `_handle_bind`, after the shared registration check at line 826. Apply `same_checkout` to both checks and prove initial binding with different casing or slashes. The planned restart proof can pass without exercising this path.
    Gain 3, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

17. Disputed keep 7: The second upgrade configuration still points Windows at the legacy file.
    Raise: Test
    Case: normal use - checking repository Slack defaults and refusing repository secrets after upgrade.
    `plans/FORGE-SLACK-WIN-1.md:85` removes the earlier instruction to select `APPDATA` on Windows. `tests/conftest.py:629-630` sets `APPDATA` to the legacy configuration root. `tests/test_upgrade_to_installed_release.py:383-403` creates a separate configuration but overrides only `XDG_CONFIG_HOME`. Windows therefore reads the legacy project instead of the upgraded project. Set the platform-specific environment variable for this second configuration and give it private Windows permissions before running both status checks.
    Gain 4, Work 2, Harm 3
   Disposition: keep - must prove all: add a test that proves it

18. Advisory: The planned process-liveness function does not exist.
    Raise: Plan gap
    `plans/FORGE-SLACK-WIN-1.md:67,72` specifies `process_control.alive`. `src/forge/adapters/process_control.py:22,81-90` exposes `identity(pid)` and `_alive(recorded)`. The latter accepts the complete identity record and returns `None` when liveness is uncertain. Pin the existing function and preserve that uncertainty during shutdown polling so an unreadable process is not reported as stopped.
    Gain 3, Work 1, Harm 3

19. Advisory: Cut or defer: the second Windows upgrade run in `forge-next.yml`.
    Raise: Plan gap
    `plans/FORGE-SLACK-WIN-1.md:86` already assigns the installed Slack upgrade test to the dedicated workflow on pull requests, release tags and nightly runs. The additional `forge-next.yml` step selects `test_1_upgrade_to_installed_release_continues_during_runs` at `tests/test_upgrade_to_installed_release.py:449`, while the installed Slack command and configuration checks belong to `test_2` at lines 132 and 330-430. Keep the dedicated workflow responsible for the Slack upgrade proof and remove the additional step and scope entry.
    Gain 2, Work 1, Harm 2
