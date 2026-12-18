# Read Slack text and Markdown file attachments in forge-slack

2 parts · Risks: none one-way · New moving parts: none

## What changes for you

- New Slack apps created from Forge's shipped manifest include the `files:read` permission so coordinators can read attached files; existing apps without `files:read` keep delivering messages as before and show a clear tip explaining how to add the scope. (Source: the owner's request on 18 Dec 2026)
- When a trusted teammate or listed bot shares a text or Markdown file (such as `.md`, `.txt`, JSON, YAML, CSV, logs, or source code) in a delivered Slack message, Forge downloads supported UTF-8 files up to 256 KiB safely without sending your bot token to other hosts, stores them in a private local folder, and includes the attachment details and local file path in the delivered message receipt. (Source: the owner's request on 18 Dec 2026)
- People can upload a file in an active tracked Slack thread without typing a caption, and Forge routes that upload to the tracked coordinator instead of dropping it. (Source: the owner's request on 18 Dec 2026)
- New repositories receive the updated Slack manifest, attachment reading, and coordinator guide at setup or adoption; existing repositories receive them on upgrade and `forge sync` (plus a one-time listener restart when an older listener is running and adding `files:read` in Slack app settings for existing Slack apps). (Source: the owner's request on 18 Dec 2026)

Design: none (Slack manifest, listener attachment download, JSON receipt fields, and coordinator guide only; adds no screen or UI flow)

## Why

Coordinators cannot read `.md` or `.txt` files shared in Slack because `forge-slack` does not request `files:read`, ignores the `files` field on incoming Slack messages, and drops captionless `file_share` posts in tracked threads. Today people have to copy and paste long files into Slack messages or switch channels by hand, which slows coordination and loses formatting.

## Done when

1. **The shipped Slack app manifest includes the file-reading permission, and older apps without that permission still deliver messages with a clear tip to add it.**
2. **Delivered Slack message receipts include attachment details and private local file paths for supported UTF-8 text and Markdown files within safe size and count limits, while skipping binary or oversized files cleanly.**
3. **Downloading Slack file attachments never sends the bot token to cross-host redirects or non-HTTPS addresses, and unauthorized or dropped messages never trigger downloads.**
4. **Captionless file uploads in tracked Slack threads reach the tracked coordinator session instead of being dropped, and new and upgraded repositories receive the behavior and updated guides.**

## Risks

Risks: none one-way. Existing `slack.toml` and `forge.toml` files work unchanged, receipts for messages without attachments keep their exact current shape, and older Slack apps without `files:read` continue delivering text messages cleanly until the owner adds the scope.

## For the builders

### Done-when details

1. **Manifest scope and graceful `missing_scope` handling (`FILE-FETCH`, `WIRE-RECEIPTS`):**
   - Add `"files:read"` to `oauth_config.scopes.bot` in `src/forge/templates/slack-app-manifest.json`.
   - When downloading an attachment returns HTTP 401/403, a Slack JSON error with `"missing_scope"`, or a `text/html` Slack sign-in page redirect (Slack's behavior when `files:read` is absent on `url_private_download`), record `"status": "missing_scope"` and `"note": "Add files:read under OAuth & Permissions -> Bot Token Scopes and reinstall the Slack app."` on the attachment metadata entry and log one sanitized warning (never logging tokens or file contents). Never fail or drop message delivery.
   - Proved by `tests/test_slack_files.py::test_1_manifest_includes_files_read_and_downloader_protects_tokens_and_bounds` (manifest check + 403/HTML login `missing_scope` case) and `tests/test_slack_files.py::test_2_listener_attaches_files_routes_captionless_thread_uploads_and_degrades_on_missing_scope`.

2. **Attachment metadata, supported UTF-8 text/Markdown downloads, bounds, and private storage (`FILE-FETCH`, `WIRE-RECEIPTS`):**
   - Put all attachment classification, safe HTTP downloading, sanitization, storage, and retention logic in a new stdlib-only module `src/forge/slack_files.py` (keeping `src/forge/slack_transport.py` under 1,200 lines and leaving `src/forge/slack_inbox.py` untouched).
   - Supported text/Markdown types:
     - Extensions: `.md`, `.markdown`, `.txt`, `.json`, `.yaml`, `.yml`, `.toml`, `.csv`, `.tsv`, `.log`, `.xml`, `.sql`, `.py`, `.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`, `.sh`, `.css`, `.html`, `.ini`, `.cfg`, `.conf`, `.diff`, `.patch`, `.env.example`, or Slack `filetype` in `{"markdown", "text", "json", "yaml", "toml", "csv", "tsv", "xml", "sql", "python", "typescript", "javascript", "shell", "css", "html", "diff", "post"}`
     - Or `mimetype` starting with `text/` or in `{"application/json", "application/xml", "application/x-yaml", "application/toml", "application/javascript"}`
     - Explicitly skip binary/media/archive/office/PDF types (`image/*`, `audio/*`, `video/*`, `application/pdf`, `application/zip`, etc.) with `"status": "skipped_unsupported"`.
   - Bounds:
     - Max download size per file: `256 * 1024` bytes (256 KiB). Check both declared `size` and streamed bytes (read in chunks up to `MAX_BYTES + 1` so missing/forged `Content-Length` cannot exhaust memory). Mark larger files `"status": "skipped_too_large"`.
     - Max files downloaded per message: 5 (additional supported files on the same message get `"status": "skipped_limit"` while keeping their metadata).
     - Validate strict UTF-8 decoding (and reject NUL bytes `\x00`) before saving; non-UTF-8/binary payloads get `"status": "skipped_binary"`.
   - Private local storage:
     - Store downloaded files under `slack_state_dir / "files"` using `slack_platform.ensure_private_dir` (`0700` on POSIX, user-only ACL on Windows, rejecting symlinks/reparse points) and `slack_platform.write_private_text` (`0600` atomic write).
     - Build safe filenames from sanitized Slack file ID + sanitized basename (`[A-Za-z0-9._-]`, stripping path separators and `..`, bounded length, verifying resolved path stays inside the `files` directory).
     - Bound retention to the newest 100 files in `files/` (pruning oldest regular files after writing).
   - Receipt shape:
     - Only include `"files"` on delivered receipts when `message.get("files")` is a non-empty list (messages without attachments keep the exact existing receipt keys).
     - Each entry in `receipt["files"]` contains `id`, `name`, `title`, `mimetype`, `filetype`, `size`, `status` (`"downloaded"`, `"missing_scope"`, `"skipped_unsupported"`, `"skipped_too_large"`, `"skipped_binary"`, `"skipped_limit"`, `"download_failed"`), plus `"path"` (absolute path string) when `"status" == "downloaded"`, or `"note"` when `"missing_scope"` / `"download_failed"`.
   - Proved by `tests/test_slack_files.py::test_1_manifest_includes_files_read_and_downloader_protects_tokens_and_bounds` and `test_2_listener_attaches_files_routes_captionless_thread_uploads_and_degrades_on_missing_scope`.

3. **Token-safe redirects and post-authorization download gating (`FILE-FETCH`, `WIRE-RECEIPTS`):**
   - In `src/forge/slack_files.py`, build a custom `urllib.request.HTTPRedirectHandler` (with an injectable opener/transport for offline tests) that:
     - Requires `https://` scheme on initial URL and every redirect target (refusing `http://`, `file://`, etc., and refusing redirect chains over 5 hops).
     - Attaches `Authorization: Bearer <bot_token>` ONLY when the URL host is `files.slack.com` or ends with `.slack.com` (case-insensitive, exact label boundary, no userinfo).
     - Strips `Authorization` on ANY redirect whose host differs from the Slack host (so signed S3/CDN download redirects never receive the bot token).
     - Uses a bounded socket timeout (10 seconds).
   - In `src/forge/slack_transport.py`, call `slack_files.process_attachments(...)` ONLY after authorization, target routing, and event deduplication confirm at least one local session will receive the message — unauthorized senders, unconfigured bots, plain unaddressed top-level uploads, and duplicate events never trigger any HTTP download or disk write.
   - Proved by `tests/test_slack_files.py::test_1_manifest_includes_files_read_and_downloader_protects_tokens_and_bounds` (cross-host redirect strips `Authorization`, non-HTTPS refused) and `test_2_listener_attaches_files_routes_captionless_thread_uploads_and_degrades_on_missing_scope` (unauthorized/unaddressed uploads make zero download calls).

4. **Captionless `file_share` in tracked threads, guides, and new/upgraded repo delivery (`WIRE-RECEIPTS`):**
   - In `src/forge/slack_transport.py`:
     - Allow `text == ""` (normalizing `None` to `""`) at line 477 when `message.get("files")` is a non-empty list of dicts.
     - Keep top-level unaddressed captionless uploads silent (anti-noise preserved: top-level uploads still require an explicit `<@USER>`/`<@BOT>`/`forge-all`/broadcast in `text` to wake a session).
     - When `is_thread_reply` is True in a tracked thread from a trusted human (or listed bot with valid non-self origin), deliver the captionless `file_share` message to `[tracked]` with `"via": "thread_follow"`, `"text": ""`, `"kind": "fyi"` (or `"ask"` matching existing tracked-thread default), and `"files": [...]`.
   - Update `src/forge/templates/run-reference.md` (and synced `.claude/skills/forge/run-reference.md` and `.codex/skills/forge/run-reference.md`) documenting `files:read`, the `files` receipt field, supported text/Markdown attachment reading, and what new repos vs upgraded repos get (including adding `files:read` to existing Slack apps and restarting the listener). Do not grow `src/forge/templates/skill.md` past its 61,500-byte limit.
   - Proved by `tests/test_slack_files.py::test_2_listener_attaches_files_routes_captionless_thread_uploads_and_degrades_on_missing_scope`, extending `tests/test_guide_loads_by_topic.py` (new repo gets manifest + guide), and extending `tests/test_upgrade_to_installed_release.py` (existing repo gets updated manifest + guide + attachment receipt handling on upgrade).

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| FILE-FETCH | Safe Slack text attachment downloader and manifest scope | Add `files:read` to `slack-app-manifest.json` and create `src/forge/slack_files.py` for text/Markdown classification, token-safe HTTPS redirect downloads, size/count/UTF-8 bounds, private `0600` storage with retention, and `missing_scope` tips. | 1, 2, 3 | `src/forge/templates/slack-app-manifest.json`, `src/forge/slack_files.py`, `tests/test_slack_files.py` | `tests/test_slack_files.py::test_1_manifest_includes_files_read_and_downloader_protects_tokens_and_bounds` | none | yes | |
| WIRE-RECEIPTS | Wire attachments into Slack receipts, captionless thread uploads, and guides | Wire `slack_files` into `slack_transport.py` post-authorization, allow captionless `file_share` in tracked threads, update `run-reference.md` (and synced copies), and prove listener, new-repo, and upgraded-repo behavior. | 1, 2, 4 | `src/forge/slack_transport.py`, `src/forge/templates/run-reference.md`, `.claude/skills/forge/run-reference.md`, `.codex/skills/forge/run-reference.md`, `tests/test_slack_files.py`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | `tests/test_slack_files.py::test_2_listener_attaches_files_routes_captionless_thread_uploads_and_degrades_on_missing_scope`, `tests/test_guide_loads_by_topic.py`, `tests/test_upgrade_to_installed_release.py` | FILE-FETCH | yes | |

New moving parts: none

## Notes

- **Module size and guide ceilings:** `src/forge/slack_inbox.py` is 1,198 lines (keep untouched), `src/forge/slack_transport.py` is 1,101 lines (keep additions <= ~35 lines so it stays well below 1,200), and `src/forge/templates/skill.md` is 61,480 / 61,500 bytes (keep documentation updates in `run-reference.md`). Run `uv run --frozen --python 3.11 pytest -q tests/test_rules.py::test_4_one_test_per_rule tests/test_rules.py::test_5_forge_stays_small tests/test_prompt_template_byte_limits.py` every round.
- **Test rules:** Set `STORY = "FORGE-SLACK-FILES-1"` in `tests/test_slack_files.py`, use `test_<n>_<rule>` functions with no `Test*` classes, run 100% offline using local fake HTTP/Slack servers (no live Slack network calls), and invoke Forge/Slack CLI entry points through subprocesses for end-to-end verification.
- **Ruling: save downloaded text files to private local paths instead of inlining full file bodies into receipt JSON** — keeps `LocalInbox` queue payloads, Codex 0600 handoff files, and terminal stdout compact while letting coordinators read the exact `.md`/`.txt` file via normal file tools.
- **Ruling: 256 KiB per file, 5 files per message, 100 retained files** — covers virtually all specs, logs, diffs, and Markdown docs shared in Slack while protecting memory and disk.
- **Ruling: keep captionless top-level uploads silent** — preserves Slack anti-noise on shared channels; captionless uploads deliver automatically only inside already-tracked threads (and top-level uploads deliver whenever the message caption mentions the coordinator or broadcasts).
