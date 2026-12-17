# Support forge-slack natively on Windows

2 parts · Risks: none · New moving parts: none

## What changes for you

- Every `forge-slack` command (`setup`, `listen`, `listen --background`, `status`, `stop`, `wait`, `bind`, `channel`, `send`, and claim posts from `forge task start` / `forge fix start`) now works natively on Windows without requiring WSL, while keeping macOS and Linux behavior unchanged. (Source: owner request after Windows teammate feedback, 17 Dec 2026)
- Token files, state files, locks, and local listener IPC stay private to the current Windows user (owner-only Windows ACLs, symlink/reparse-point refusal, exclusive Windows file locks, and a token-authenticated `127.0.0.1` loopback inbox), and Windows CI verifies the full `forge-slack` lifecycle on `windows-latest`. (Source: owner request, 17 Dec 2026)
- New client repositories receive the updated cross-platform Slack guides at setup or adoption, and existing client repositories receive Windows support and updated guides on normal upgrade without breaking existing Unix `slack.toml` setups. (Source: Forge upgrade rule)

## Why

In v1.2.65, `forge-slack` refuses every command except `manifest` on Windows with `"forge-slack requires a Unix system."`, and `slack_post.py` skips Slack sends/claims on non-POSIX hosts. Under the hood, `slack.py`, `slack_inbox.py`, `slack_setup.py`, and `slack_transport.py` rely directly on Unix-only `fcntl.flock`, `socket.AF_UNIX`, `os.getuid()`, `O_NOFOLLOW`, `O_NONBLOCK`, `0o600`/`0o700` mode checks, `start_new_session`, and POSIX `SIGTERM`/`ps` process inspection — forcing Windows developers to set up WSL Ubuntu just to move off the Claude Slack connector.

## Done when

1. **All `forge-slack` commands (`setup`, `listen`, `listen --background`, `status`, `stop`, `wait`, `bind`, `channel`, `send`) and Git claim posts work natively on Windows using owner-only Windows file/directory ACLs, symlink/reparse-point refusal, Windows exclusive file locks, a per-listener secret-authenticated `127.0.0.1` loopback inbox, detached Windows background launch, and clean authenticated shutdown, while preserving existing Unix (`AF_UNIX`, `fcntl`, `0o600`/`0o700`) behavior and keeping every module at or under 1,200 lines.**
2. **Pull-request CI verifies native `forge-slack` end-to-end on `windows-latest` (alongside `ubuntu-24.04` and `macos-latest`) with zero skips, proving setup, background listen, status, wait, send, bind, stop, lock exclusivity, unauthorized loopback token rejection, unsafe-ACL/symlink refusal, and Git claim posting, and proves both new/adopted and upgraded repositories receive the cross-platform Slack behavior and synced guides.**

## Risks

Risks: none

## For the builders

### Done-when details

1. **Part `PLATFORM` — Cross-platform private storage, locking, local inbox IPC, listener lifecycle, and guides:**
   - **New shared helper module `src/forge/slack_platform.py` (~260 lines, stdlib only):**
     - **Private file/directory permissions and symlink guard:**
       - On POSIX (`os.name == "posix"`), keep exact existing behavior: `O_NOFOLLOW | O_NONBLOCK`, `os.getuid()`, `stat.S_IFMT` + `stat.S_IMODE` (`0o600`/`0o700`).
       - On Windows (`os.name == "nt"`):
         - Resolve the current user's Windows SID once via `whoami /user /fo csv /nh` (cached in-process; fallback to Win32 `advapi32` / `OpenProcessToken` + `GetTokenInformation` if `whoami` is unavailable).
         - Reject symlinks and reparse points (`os.lstat` checking `stat.FILE_ATTRIBUTE_REPARSE_POINT` and `Path.is_symlink()`) on config, state, lock, PID, log, cursor, delivered, and inbox endpoint files/directories.
         - Implement `ensure_private_dir(path)` and `harden_private_file(path)` using `icacls <path> /inheritance:r /grant:r *<SID>:(OI)(CI)F` for directories and `icacls <path> /inheritance:r /grant:r *<SID>:F` for files so only the current user SID has access.
         - Implement `verify_private(path, kind)` on Windows by checking that `path` is not a symlink/reparse point, has the expected file/dir type, is owned by the current user SID, and its `icacls` DACL grants access only to the current user SID (no `Everyone`, `Users`, `Authenticated Users`, or other user accounts); on failure raise `ValueError` naming the path and the exact `icacls` command to fix it.
         - Provide cross-platform `open_private_read(path)`, `open_private_append(path)`, and `write_private_text(path, prefix, content)` (on Windows: create temp file inside the hardened directory, harden with `icacls`, write UTF-8, `os.replace(temp, path)` with retry on transient sharing violation).
     - **Cross-platform file locks (`lock_file`, `unlock_file`, `is_lock_held`, `exclusive`):**
       - On POSIX: keep `fcntl.flock` unchanged.
       - On Windows: use Win32 `kernel32.LockFileEx` / `UnlockFileEx` via `ctypes` (`LOCKFILE_EXCLUSIVE_LOCK` for blocking, `LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY` for non-blocking) on byte 0 of the lock file so both blocking (`slack_setup.py`) and non-blocking (`slack_inbox.py`) exclusive locks work reliably without 10-second `msvcrt` quirks.
     - **Cross-platform local inbox IPC (`open_inbox`, `connect_inbox`, `authenticate_payload`):**
       - On POSIX: keep `socket.AF_UNIX` unchanged (`token = None`).
       - On Windows: under `exclusive(path.with_suffix(".lock"))`, bind `socket.socket(socket.AF_INET, socket.SOCK_STREAM)` on `("127.0.0.1", 0)`, generate a 32-byte hex secret (`secrets.token_hex(32)`), write `{"port": port, "token": token, "pid": os.getpid()}` atomically to the private endpoint file `path` via `write_private_text`, and clean up `path` on exit.
       - Attach the expected secret to the inbox server; in `LocalInbox.serve` (`slack_inbox.py`), when a secret is set, require `"auth"` in every incoming JSON request matching via `hmac.compare_digest` before executing any command (`status`, `register`, `stop`, etc.), closing unauthenticated connections immediately with no response.
       - In `connect_inbox(path)`: on Windows, verify `path` is private and not a symlink, read `{"port", "token"}`, validate `1 <= port <= 65535` and non-empty string `token`, connect to `("127.0.0.1", port)`, and return `(connection, token)` so every client helper (`query_status`, `wait_session`, `bind_session`, `channel_session`, `request_stop`) attaches `"auth": token`.
     - **Cross-platform background launch, PID checks, and clean shutdown:**
       - Add an authenticated `{"cmd": "stop"}` (or `{"action": "stop"}`) IPC request in `LocalInbox.serve` that signals the listener's `stop` Event cleanly and returns `{"ok": true}` so `forge-slack stop` shuts down the listener cleanly on Windows (and works alongside `SIGTERM` on POSIX).
       - In `slack.py` (`_start_background_listener`): on Windows, launch detached with `creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS` and open the log file via `slack_platform.open_private_append(log_path)`.
       - In `slack.py` (`_is_listener_cmdline`, `_inspect_listener_pid`, `_stop_listener`): accept `forge-slack.exe` and backslash paths in `_is_listener_cmdline`; on Windows, verify the live authenticated inbox reports `live["pid"] == pid`, send the authenticated IPC stop request and wait for the lock to clear (removing the PID file cleanly), and only fall back to `os.kill` / `TerminateProcess` if the listener stops responding after confirming PID match.
       - Normalize project paths in `slack.py` (`os.path.normcase(str(Path(raw).resolve()))` on Windows) so `C:\...` vs `c:/...` checkout lookups match `slack.toml` cleanly.
   - **Remove Unix-only gates and migrate callers:**
     - Remove `if os.name != "posix": print("forge-slack requires a Unix system.")` from `src/forge/slack.py:863`.
     - Remove `if os.name != "posix":` guards from `src/forge/slack_post.py:335, 713` so `forge-slack send` and `forge task start` / `forge fix start` claim posts work on Windows.
     - Replace direct `fcntl`, `O_NOFOLLOW`, `O_NONBLOCK`, `os.getuid()`, `chmod(0o600)`, and `AF_UNIX` calls in `src/forge/slack.py`, `src/forge/slack_inbox.py` (must stay <= 1,200 lines; extracting helpers to `slack_platform.py` shrinks `slack_inbox.py` below 1,100 lines), `src/forge/slack_setup.py`, and `src/forge/slack_transport.py` with calls into `src/forge/slack_platform.py`.
   - **Coordinator guides and synced copies:**
     - Update `src/forge/templates/run-reference.md` and `src/forge/templates/skill.md` (keeping `skill.md` strictly below 61,500 bytes) so Slack setup instructions note that `forge-slack` works on macOS, Linux, and Windows (using `0600` permissions on Unix and owner-only user ACLs on Windows), and run `forge sync` to refresh `.claude/skills/forge/` and `.codex/skills/forge/`.
   - **Tests in `PLATFORM`:**
     - Add `tests/test_slack_windows.py` (marked `@pytest.mark.platform`) exercising the loopback-IPC + token-auth + exclusive-lock + authenticated-stop + `slack_setup` + `forge-slack send` / claim-post paths (testing loopback transport on POSIX via an internal mode or platform shim AND natively on Windows), plus rejecting wrong/missing loopback auth tokens, symlinks, and world/other-user ACLs.
     - Verify existing POSIX Slack test suites (`tests/test_slack_delivery.py`, `tests/test_slack_post.py`, `tests/test_slack_wake.py`, `tests/test_slack_ux.py`, `tests/test_slack_repo_roster.py`, `tests/test_slack_zero_miss.py`) still pass cleanly on Unix, and `tests/test_rules.py::test_4_one_test_per_rule`, `tests/test_rules.py::test_5_forge_stays_small`, `tests/test_short_guide.py` pass.

2. **Part `WINDOWS-CI` — Three-system `forge-slack` CI matrix + new/adopted/upgraded client proof:**
   - **`.github/workflows/forge-next.yml` and `tests/test_ci_skips_unneeded_pull_request_jobs.py`:**
     - Add `src/forge/slack*.py` and `tests/test_slack_windows.py` to `on.pull_request.paths` in `.github/workflows/forge-next.yml` (alongside the existing `dispatch` paths) and add a three-system `slack` job (`ubuntu-24.04`, `macos-latest`, `windows-latest`, `timeout-minutes: 7`) running `tests/test_slack_windows.py` with `--junitxml=slack-results.xml` and asserting all expected test cases passed with zero skips (matching the `dispatch` job pattern).
     - Update `tests/test_ci_skips_unneeded_pull_request_jobs.py` to cover the new `slack` PR path filters while keeping `installed-forge` off PRs and skipping unrelated paths.
   - **Un-skip portable Slack tests where appropriate & verify end-to-end on Windows:**
     - Ensure `tests/test_slack_windows.py` runs real `forge-slack` subprocess commands (`setup`, `listen --background`, `status`, `wait`, `bind`, `send`, `stop`) and `forge task start` claim posting on Windows with zero skips, verifying owner-only Windows ACL enforcement (tampered `Everyone` ACL refused with `icacls` guidance), symlink refusal, lock exclusivity, and unauthorized loopback connection rejection.
   - **New, adopted, and upgraded client proof (Done-when 2):**
     - Verify in `tests/test_slack_windows.py` that a freshly initialized (`forge init`) and adopted repo get the updated cross-platform Slack guides.
     - Extend `tests/test_upgrade_to_installed_release.py` to prove an existing repository upgraded to the installed release keeps reading its existing `slack.toml` cleanly and receives the updated cross-platform Slack guide text via `forge sync`.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| PLATFORM | Cross-platform Slack storage, locks, IPC, and lifecycle | Add `src/forge/slack_platform.py`, remove Unix-only gates, support Windows ACLs, `LockFileEx`, token-authenticated `127.0.0.1` loopback inbox, detached launch, authenticated stop, and updated guides while keeping Unix unchanged. | 1 | `src/forge/slack_platform.py`, `src/forge/slack.py`, `src/forge/slack_inbox.py`, `src/forge/slack_post.py`, `src/forge/slack_setup.py`, `src/forge/slack_transport.py`, `src/forge/templates/run-reference.md`, `src/forge/templates/skill.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/run-reference.md`, `tests/test_slack_windows.py` | `tests/test_slack_windows.py`, `tests/test_slack_delivery.py`, `tests/test_slack_post.py`, `tests/test_slack_wake.py`, `tests/test_slack_ux.py`, `tests/test_slack_repo_roster.py`, `tests/test_slack_zero_miss.py`, `tests/test_short_guide.py` | none | no | |
| WINDOWS-CI | Verify forge-slack on Windows CI and across upgrades | Run `tests/test_slack_windows.py` across Ubuntu, macOS, and Windows in `forge-next.yml` with JUnit zero-skip enforcement, update PR workflow filter tests, and extend installed-release upgrade tests. | 2 | `.github/workflows/forge-next.yml`, `tests/test_slack_windows.py`, `tests/test_ci_skips_unneeded_pull_request_jobs.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_slack_windows.py`, `tests/test_ci_skips_unneeded_pull_request_jobs.py`, `tests/test_upgrade_to_installed_release.py` | PLATFORM | no | |

New moving parts: none

## Notes

- Line and byte budgets: `src/forge/slack_inbox.py` currently sits at 1,198 lines (2 lines below the 1,200-line ceiling); moving private-file, locking, and inbox socket/loopback helpers into `src/forge/slack_platform.py` keeps every module comfortably under 1,200 lines. Keep `src/forge/templates/skill.md` strictly under 61,500 bytes.
- Security invariant: Windows loopback IPC MUST bind strictly to `127.0.0.1` (never `0.0.0.0`), store the ephemeral port and 32-byte random secret in a file locked down via `icacls` to the current user SID only, and verify the token with `hmac.compare_digest` on every connection before dispatching any command.
- Ordering with other `v1.2.66` Slack work: wait for `slack-bot-delivery-and-default-kind` (PR #647) to merge before starting `PLATFORM` so there is zero merge conflict on `slack_transport.py`, `slack_post.py`, and `slack.py`.
