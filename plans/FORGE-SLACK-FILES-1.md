# Read Slack text and Markdown file attachments in forge-slack

2 parts · Risks: none one-way · New moving parts: none

## What changes for you

- New Slack apps created from the shipped manifest include the `files:read` permission so `forge-slack` can download attached text and Markdown files, while older Slack apps without `files:read` keep delivering messages and show a clear tip to add the scope and reinstall.
- When someone posts a supported UTF-8 text, Markdown, structured data, log, or code file in Slack, `forge-slack` downloads attachments within bounded size limits, saves them safely in private local storage for the coordinator to read without leaking bot tokens on cross-host redirects, and includes attachment metadata and saved local file paths in the delivered receipt.
- People can post captionless file attachments in tracked Slack threads and have them routed to the tracked coordinator session instead of being dropped.
- New repositories receive the updated Slack manifest, attachment handling, and coordinator reference guide at setup and adoption; existing repositories receive them on upgrade and `forge sync` while keeping existing Slack apps without `files:read` working cleanly.

Design: none (terminal CLI, Slack app manifest, and local listener attachment handling only; adds no web screen or app UI flow)

## Why

Coordinators cannot read text or Markdown files attached to Slack messages, and captionless `file_share` posts in tracked threads are ignored because empty message text is currently dropped.

## Done when

1. **The shipped Slack app manifest includes files:read, and older apps missing files:read degrade cleanly with a scope tip instead of failing message delivery.**
2. **Delivered Slack receipts include attachment metadata and saved local file paths for supported UTF-8 text and Markdown files (.md, .txt, json, yaml, csv, log, and code) within bounded size limits.**
3. **Downloading Slack attachments never sends the bot token to cross-host redirect targets.**
4. **Captionless file_share posts in tracked threads are delivered to the tracked coordinator session.**

## Risks

Risks: none one-way. Existing Slack apps without `files:read` continue delivering messages with a scope tip instead of failing, ordinary messages without files keep their exact existing receipt shape, and downloaded attachments are stored only in owner-only local storage with bounded file sizes and retention.

## For the builders

### Done-when details

1. **`SCOPE-THREADS`** (`src/forge/templates/slack-app-manifest.json`, `src/forge/slack_files.py`, `src/forge/slack_transport.py`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/run-reference.md`, `tests/test_slack_files.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py`, `After: ATTACHMENTS`):
   - **Shipped manifest:** Add `"files:read"` to `oauth_config.scopes.bot` in `src/forge/templates/slack-app-manifest.json`.
   - **Clean degradation for older apps missing `files:read`:**
     - Define one clear tip constant in `src/forge/slack_files.py`: `"Tip: Slack app is missing scope (files:read); add files:read in Slack app settings and reinstall to download Slack file attachments."`
     - Detect missing `files:read` across all real Slack failure shapes without ever failing message delivery:
       1. HTTP `401` or `403` on the Slack download URL.
       2. JSON error response with `error == "missing_scope"` (from download response or optional `web_client.files_info(file=file_id)` fallback used only when a file entry has an `id` and lacks both `url_private_download` and `url_private`).
       3. `X-OAuth-Scopes` response header (when present and non-empty) that omits `files:read`.
       4. Slack sign-in / login HTML response: `Content-Type: text/html` returned for a non-HTML attachment, or a redirect to a Slack sign-in URL (`/signin` or `*.slack.com/?redir=...`) returning `text/html`. Never save HTML login pages as downloaded attachments.
       5. A `subtype == "file_share"` message whose `files` list is missing or empty (record `"attachment_tip"` on the receipt and log the tip once).
     - On missing `files:read`, record `status: "missing_scope"`, `reason: "missing_scope"`, and `"tip"` on the attachment metadata entry (with no `path`), log the tip once per listener run (matching `scope_tip_logged` in `slack_transport.py`), never include tokens or signed query strings in logs/errors, and still deliver the message receipt normally (including `eyes` reaction).
   - **Guides and new/upgraded client rollout:**
     - Update `src/forge/templates/run-reference.md` (mention `files:read` in the manifest summary, setup scope list, and upgrading-an-existing-Slack-app instructions; document private attachment downloads, cross-host token protection, receipt `attachments` fields, and captionless `file_share` thread-follow). Run `forge sync` to refresh `.claude/skills/forge/run-reference.md` and `.codex/skills/forge/run-reference.md`. Keep `src/forge/templates/skill.md` untouched (under its 61,500-byte limit).
   - **Proved in:**
     - `tests/test_slack_files.py`: `forge-slack manifest` includes `"files:read"`; listener with missing-`files:read` responses (HTTP 403, JSON `missing_scope`, Slack HTML sign-in page, `files.info` `missing_scope`, and empty-`files` `file_share`) still delivers receipts with `missing_scope` metadata + tip and logs the scope tip once without leaking tokens.
     - `tests/test_guide_loads_by_topic.py`: newly initialized repos receive `files:read` and attachment guidance in `run-reference.md`.
     - `tests/test_upgrade_to_installed_release.py`: upgraded repos get `files:read` in `forge-slack manifest` and `run-reference.md`.

2. **`ATTACHMENTS`** (`src/forge/slack_files.py`, `src/forge/slack_transport.py`, `tests/test_slack_files.py`):
   - **Dedicated pure-stdlib attachment module (`src/forge/slack_files.py`):**
     - Keep `src/forge/slack_transport.py` comfortably under the 1,200-line ceiling by placing all attachment filtering, download, sanitization, and retention logic in `src/forge/slack_files.py`.
     - **Supported file classification:** Allow UTF-8 text and Markdown files by extension (`.md`, `.markdown`, `.mdx`, `.txt`, `.rst`, `.adoc`, `.org`, `.json`, `.jsonl`, `.ndjson`, `.yaml`, `.yml`, `.toml`, `.ini`, `.cfg`, `.conf`, `.env`, `.xml`, `.csv`, `.tsv`, `.properties`, `.log`, `.diff`, `.patch`, and common code extensions such as `.py`, `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.tsx`, `.go`, `.rs`, `.java`, `.kt`, `.swift`, `.c`, `.h`, `.cc`, `.cpp`, `.hpp`, `.cs`, `.rb`, `.php`, `.sh`, `.bash`, `.zsh`, `.ps1`, `.sql`, `.html`, `.htm`, `.css`, `.scss`, `.less`, `.graphql`, `.proto`, `.tf`, `.hcl`, `.vue`, `.svelte`, `.dart`, `.scala`, `.ex`, `.exs`, `.lua`, `.r`, `.pl`, `.hs`, `.ml`, `.clj`, `.zig`, `.nix`, `.cmake`, `.gradle`, `.mk`, `.dockerfile`, `.makefile`, plus extensionless `Makefile`, `Dockerfile`, `README`, `CHANGELOG`, `LICENSE`), Slack `filetype` allowlist (for extensionless snippets), or text/structured MIME types (`text/*`, `application/json`, `application/x-ndjson`, `application/yaml`, `application/x-yaml`, `application/toml`, `application/xml`, `application/javascript`, `application/typescript`, `application/x-sh`, `application/sql`, `application/graphql`) while explicitly rejecting binary extensions (images, PDFs, archives, audio/video, fonts, executables, Office binaries) and Slack `tombstone` / `external` / `hidden_by_limit` entries without downloadable URLs.
     - **Bounded limits:** `MAX_FILE_BYTES = 1_048_576` (1 MiB per file), `MAX_FILES_PER_MESSAGE = 10`, `MAX_TOTAL_BYTES_PER_MESSAGE = 4 * 1_048_576` (4 MiB per message), `DOWNLOAD_TIMEOUT = 10` seconds per request, `MAX_REDIRECTS = 5`. Check declared Slack `size` and HTTP `Content-Length` up front AND enforce the cap during chunked streaming reads (reading at most `MAX_FILE_BYTES + 1` bytes with `Accept-Encoding: identity`) so omitted or lying `Content-Length` headers cannot exhaust memory or disk.
     - **UTF-8 validation:** Reject downloaded bytes containing NUL (`\x00`) or failing strict `.decode("utf-8")`; never save non-UTF-8 or binary content to disk (`status: "skipped"`, `reason: "not_utf8"`).
     - **Safe private local storage:** Save validated files under `<config_dir>/slack/attachments/` using `slack_platform.ensure_private_dir` (`0700` on POSIX, owner-only NTFS ACLs on Windows, refusing symlinks/junctions) and `slack_platform.write_private_text` (`0600` / owner-only atomic writes). Sanitize every filename to a flat basename inside `attachments/` prefixed with sanitized file ID and unique random hex (`<file_id>-<hex8>-<safe_name>`, capped stem length), preventing path traversal (`../`, absolute paths, backslashes), Windows reserved names, and collisions. Best-effort prune regular files older than 7 days or exceeding 200 files / 50 MiB total (evicting oldest by `mtime`, ignoring errors).
     - **Receipt contract & listener wiring (`src/forge/slack_transport.py`):**
       - Call `slack_files.process_message_files(...)` AFTER authorization, routing, and dedup (`seen`/`seen_ts`) and OUTSIDE `lock`, so ignored, unauthorized, or duplicate events never trigger downloads or block lock holders.
       - Never let attachment errors prevent message delivery. Leave receipts without `files` completely unchanged.
       - When `files` is non-empty, add `"attachments"` to `receipt` with metadata (`id`, `name`, optional `title`, `mimetype`, `filetype`, `size`, `status`) plus `"path"` for `"downloaded"` entries or `"reason"` for `"skipped"` / `"error"` entries. Receipts propagate unchanged through `forge-slack wait`, `forge-slack channel` (`params.meta.attachments`), Codex JSON receipt files, and pending queues without modifying `slack_inbox.py` or `slack_platform.py`.
   - **Proved in `tests/test_slack_files.py`:** End-to-end offline listener + `forge-slack wait` (and `channel` / Codex receipt check) verifying supported `.md`, `.txt`, `.json`, `.yaml`, `.csv`, `.log`, and code (`.py`) UTF-8 attachments save to `0600` files in `attachments/` with receipt metadata + `path`; unsupported binary types (`.png`, `.pdf`), invalid UTF-8 / NUL-byte payloads, oversized files (declared and streaming), per-message count/byte caps, and traversal filenames (`../../evil.md`) degrade/sanitize safely; unauthorized and duplicate messages trigger zero downloads.

3. **`ATTACHMENTS`** (`src/forge/slack_files.py`, `tests/test_slack_files.py`):
   - **Manual redirect loop with strict token isolation:**
     - Use a `urllib.request.HTTPRedirectHandler` subclass that disables automatic redirect following (`redirect_request` returns `None`) and handle `301`, `302`, `303`, `307`, `308` hops explicitly up to `MAX_REDIRECTS`.
     - **Initial URL guard:** Before ever sending `Authorization: Bearer <bot_token>`, validate that the initial URL uses `https`, has no embedded userinfo (`user:pass@`), and targets `slack.com` or `*.slack.com`. Refuse non-Slack or non-HTTPS initial URLs (`status: "skipped"`, `reason: "unsafe_url"`) with zero outbound requests.
     - **Cross-host & bounce-back protection:** Construct a fresh `urllib.request.Request` on every hop. Compare `(scheme, hostname.lower(), port or 443)` against the initial origin. Attach `Authorization` ONLY when `not crossed_host` and the hop matches the exact initial origin. On any cross-host (or port-changing) redirect, set `crossed_host = True` and omit `Authorization` completely — and never re-attach `Authorization` even if a later hop redirects back to the initial Slack host. Refuse `https` -> `http` or non-HTTPS redirect targets (`unsafe_url`) and stop after `MAX_REDIRECTS` (`redirect_limit`). Always close HTTP responses and errors in `finally`.
   - **Proved in `tests/test_slack_files.py`:** Offline local HTTP server routed through `sitecustomize.py` (no production test seams) asserting: (a) initial `https://files.slack.com/...` request carries `Authorization: Bearer <bot_token>`, (b) cross-host redirect to `https://cdn.example.test/...` receives NO `Authorization` header and still downloads the UTF-8 file, (c) redirect bounce-back `files.slack.com -> cdn.example.test -> files.slack.com` sends NO `Authorization` on either hop 2 or hop 3, (d) non-Slack initial URLs and `https -> http` downgrades are refused without leaking the token, and (e) redirect loops terminate at `MAX_REDIRECTS` while still delivering the receipt.

4. **`SCOPE-THREADS`** (`src/forge/slack_transport.py`, `tests/test_slack_files.py`, `After: ATTACHMENTS`):
   - **Captionless `file_share` routing in tracked threads:**
     - In `src/forge/slack_transport.py` (`_route_message`), detect `is_file_share = message.get("subtype") == "file_share"` and `has_files = isinstance(message.get("files"), list) and any(isinstance(item, dict) for item in message["files"])`.
     - When `is_file_share or has_files`, normalize missing `text` (`None`) to `""` and permit empty `text` (`""`) past the non-empty-text guard while still requiring non-empty string `timestamp`, `event_id`, and `thread`. Keep dropping empty-text messages that are neither `file_share` nor file-bearing.
     - For trusted human captionless `file_share` replies inside a tracked thread (`is_thread_reply` and `local.tracked_thread_session(channel, thread)` authorized for the sender), route to `[tracked]` with `via = "thread_follow"`, `kind = "ask"`, `text = ""`, and processed `attachments`.
     - For listed-bot captionless `file_share` replies inside a tracked thread, allow the unaddressed thread-follow check when `is_thread_reply and (is_file_share or has_files)` while keeping own-bot / same-session echo exclusion intact.
     - Keep top-level captionless `file_share` posts, untracked/ambiguous-thread captionless `file_share` posts, and unauthorized-sender posts ignored (zero deliveries and zero downloads).
   - **Proved in `tests/test_slack_files.py`:** End-to-end listener + `forge-slack wait` proving that after a thread is tracked, a trusted human's captionless `file_share` reply (`text: ""` and omitted `text`) wakes the tracked session with `via == "thread_follow"`, `kind == "ask"`, `text == ""`, and downloaded `attachments` (while top-level captionless `file_share`, untracked-thread captionless `file_share`, and unauthorized-user `file_share` in a tracked thread wake nobody and trigger zero downloads).

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| ATTACHMENTS | Safe Slack UTF-8 attachment downloader and cross-host redirect isolation | Add `src/forge/slack_files.py` and wire `src/forge/slack_transport.py` so supported UTF-8 text/Markdown/data/log/code attachments within size and count limits download into private storage without sending bot tokens on cross-host redirects and appear in delivered Slack receipts. | 2, 3 | `src/forge/slack_files.py`, `src/forge/slack_transport.py`, `tests/test_slack_files.py` | `tests/test_slack_files.py` | none | yes | |
| SCOPE-THREADS | Manifest `files:read` scope, clean degradation, captionless thread routing, and guides | Add `files:read` to `slack-app-manifest.json`, degrade missing `files:read` with a one-line scope tip without failing delivery, route captionless `file_share` posts in tracked threads to the tracked session, and update `run-reference.md` plus new/upgrade client checks. | 1, 4 | `src/forge/templates/slack-app-manifest.json`, `src/forge/slack_files.py`, `src/forge/slack_transport.py`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/run-reference.md`, `tests/test_slack_files.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_slack_files.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | ATTACHMENTS | yes | |

New moving parts: none

## Notes

- **Zero Scope overlap with active unmerged stories:** `FORGE-SLACK-WIN-1/INBOX` currently owns `src/forge/slack_platform.py`, `src/forge/slack_inbox.py`, `.github/workflows/slack-windows.yml`, `tests/test_slack_windows.py`, and `tests/test_ci_skips_unneeded_pull_request_jobs.py`. Both tasks avoid all of those paths by reusing existing `slack_platform` private-directory/file helpers directly and preserving `slack_inbox.py` verbatim receipt pass-through.
- **1,200-line module ceiling:** `src/forge/slack_transport.py` is currently 1,101 lines. Keep attachment logic in `src/forge/slack_files.py` so every module stays comfortably below 1,200 lines. Run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small` every round.
- **Guide byte budget:** `src/forge/templates/skill.md` is 61,480 bytes (limit `< 61,500` in `tests/test_slack_ux2.py`). Keep `skill.md` untouched and place attachment and `files:read` guidance in `src/forge/templates/run-reference.md` (synced to `.claude/skills/forge/run-reference.md` and `.codex/skills/forge/run-reference.md` via `forge sync`).
- **Test rules and offline proof:** Set `STORY = "FORGE-SLACK-FILES-1"` in `tests/test_slack_files.py`, use `test_<n>_<rule>` function names with unique numbers, avoid `Test*` classes, and do not add top-level `import forge` statements. Share one compact listener + local HTTP redirect server fixture across tests in `tests/test_slack_files.py` (using `sitecustomize.py` to route HTTPS hosts to the local test server with zero production test seams). Gate `forge-slack listen` subprocess tests on `os.name == "posix"` until `FORGE-SLACK-WIN-1/LIFECYCLE` merges, while running `forge-slack manifest` assertions cross-platform.
