---
reader: codex (gpt-6.3-astra)
read_at: 2026-12-18T11:49:18.638244+00:00
seconds: 44.229
read_hash: e8b2eefc15e5d885923ebfab21aaa22d89d345e3
round: 2
passed: yes
doc_seen: e8b2eefc15e5d885923ebfab21aaa22d89d345e3
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: dbcac42465e76659520f45fa16a0c5b4cc28145f
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation: 01a288ea-6157-70d1-a167-52ea39de8355
session:
loop_choice: accept
loop_reason: round limit: builders must prove the open notes
read_bar: narrow
run_started_at: 2026-12-18T11:48:34.259668+00:00
run_ended_at: 2026-12-18T11:49:18.478397+00:00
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

1. Blocking: Not done: item 2 — Claude Code cannot receive the proposed attachment metadata unchanged.
   Raise: Functional. `src/forge/slack.py:666–669` copies every receipt field except `text` into `meta`. The [Claude Code channel contract](https://code.claude.com/docs/en/channels-reference#notification-format) requires string values. The attachment array specified at `plans/FORGE-SLACK-FILES-1.md:61` violates that contract. A test inspecting raw notification JSON would pass despite the incompatibility. Include `slack.py` in Scope, encode attachments as a JSON string for Claude, and verify that the string decodes to the original metadata.
   Case: normal use - A Claude coordinator receives a Markdown attachment through `forge-slack channel`.
   Gain 5, Work 2, Harm 3
   Disposition: keep - amended ATTACHMENTS to include src/forge/slack.py, JSON-encode non-string receipt meta values (attachments) in channel_session so every params.meta value is a string matching Claude Code's channel contract, and prove round-trip decoding in tests/test_slack_files.py.

2. Blocking: Attachment downloads can deliver private files to a different project after a routing change.
   Raise: Security. `src/forge/slack_transport.py:446–457,731–769` selects recipients before downloading. Lines 303–306 and 1082–1083 allow routing to change during the download. `src/forge/slack_inbox.py:1013–1038` then delivers or buffers by channel and session name using the current registration. A replacement checkout can receive a file authorized for the previous checkout. Require delivery to remain bound to the authorized checkout and prove refusal when ownership changes during a download.
   Case: normal use - A project changes ownership of a shared channel session while an attachment is downloading.
   Adds work: Verify checkout ownership at delivery and test reassignment during download; F 1 x H 3 = 3; 2 x C = 4
   Gain 5, Work 3, Harm 4
   Disposition: keep - amended ATTACHMENTS to include src/forge/slack_inbox.py, call _maybe_reload_config() after downloads, verify expected_checkout atomically under self._lock in LocalInbox.deliver via slack_platform.same_checkout (~12 lines, C=1, F*H=3 >= 2*C=2), and prove refusal when session ownership changes mid-download.

3. Blocking: Unproven: item 2: Slack Connect attachments arrive without download metadata.
   Raise: Plan gap. `plans/FORGE-SLACK-FILES-1.md:39,47,54` makes `files.info` optional and proves only its failure. [Slack documents](https://docs.slack.dev/apis/slack-connect/#check_file_info) that shared-channel uploads can arrive with only an ID and `file_access: check_file_info`, even when subsequently shared locally. `src/forge/slack_transport.py:823–828` passes the event directly to processing. Classification before lookup would discard supported files. Require lookup before classification for these entries and prove a successful download.
   Case: normal use - A teammate shares a Markdown file originally uploaded in a Slack Connect channel.
   Gain 4, Work 2, Harm 3
   Disposition: keep - amended ATTACHMENTS to require web_client.files_info(file=file_id) hydration before classification for file_access == "check_file_info" and URL-less non-tombstone entries (bounded by MAX_FILES_PER_MESSAGE) and added a proof test downloading a Slack Connect stub Markdown attachment.

4. Blocking: Trap: Windows text writes change downloaded files and can exceed the size limit: item 2.
   Raise: Data loss. `plans/FORGE-SLACK-FILES-1.md:55–57` requires `write_private_text`. `src/forge/slack_platform.py:613–617` opens a text stream with default [newline translation](https://docs.python.org/3.11/library/functions.html#open). On Windows, existing CRLF endings become CRCRLF and LF files grow. Require private atomic writes that preserve the validated bytes and prove byte equality with a CRLF attachment.
   Case: normal use - A Windows coordinator downloads a CSV or patch created on Windows.
   Gain 4, Work 3, Harm 4
   Disposition: keep - amended ATTACHMENTS to write validated UTF-8 bytes atomically in binary mode (O_BINARY + "wb", reusing slack_platform.restrict_private_path, private, and replace_file) instead of write_private_text so CRLF/LF bytes write verbatim without newline translation, with a CRLF byte-equality proof test.

5. Blocking: The first task can save Slack login pages as successful downloads.
   Raise: Plan gap. `plans/FORGE-SLACK-FILES-1.md:37–43,54–61,84–85` places login-page and missing-permission detection in the second task. The first task independently enables downloads and accepts UTF-8 HTML. The current manifest at `src/forge/templates/slack-app-manifest.json:15–22` lacks `files:read`. Move response validation and its refusal tests into the downloader task so its first merge handles existing apps safely.
   Case: normal use - An existing app receives a sign-in page when downloading a text attachment.
   Gain 4, Work 2, Harm 3
   Disposition: keep - moved all missing-files:read and Slack login-page detection, scope-tip logging, and their refusal tests into ATTACHMENTS so the first merged task handles existing apps safely without saving HTML sign-in pages.

6. Blocking: The empty-file receipt requirements contradict each other.
   Raise: Plan gap. `plans/FORGE-SLACK-FILES-1.md:42–47,60–61` requires a receipt-level `attachment_tip` for missing or empty `files`, unchanged receipts without `files`, and attachment-level `missing_scope` metadata in the empty-list test. `src/forge/slack_transport.py:757–765` has no attachment entry to annotate in that case. Specify `file_share` as the exception, with only `attachment_tip` when no file object exists, and align the test.
   Case: normal use - An older Slack app receives a tracked file share without a `files` array.
   Gain 4, Work 1, Harm 3
   Disposition: keep - specified ordinary non-file_share messages without files stay unchanged, file-bearing messages carry attachments entries (with missing_scope + tip per entry), and subtype == "file_share" with missing/empty files is the explicit exception carrying only receipt-level attachment_tip (no attachments key), with aligned test assertions.

7. Blocking: The coordinator setup change omits a required guide update.
   Raise: Gate. `AGENTS.md:52` requires changed coordinator steps to update `skill.md` or `brief.md`. `plans/FORGE-SLACK-FILES-1.md:45,85` changes Slack permissions and reinstall instructions while excluding both files. `src/forge/templates/skill.md:118` already contains the Slack setup entry. Update that entry and its synced copies within the byte limit enforced at `tests/test_slack_ux2.py:746–747`.
   Case: normal use - A coordinator upgrades an existing Slack app to enable downloads.
   Gain 4, Work 2, Harm 2
   Disposition: keep - amended MANIFEST-GUIDES to update the Connect on Slack entry in src/forge/templates/skill.md (tightening wording to stay strictly under 61,500 bytes while preserving existing tested substrings) alongside run-reference.md and synced .claude/.codex copies via forge sync.

8. Blocking: Split: SCOPE-THREADS → Slack permissions and rollout + captionless thread routing.
   Raise: Plan gap. `plans/FORGE-SLACK-FILES-1.md:33–49,71–78,85` combines two independently demonstrable outcomes. Manifest installation and permission guidance can be verified independently of the routing changes at `src/forge/slack_transport.py:477–479,530–532`. Give each outcome its own task and proof, with ordering where production files overlap.
   Case: normal use - A builder must deliver and review setup changes together with separate human and bot routing changes.
   Gain 4, Work 2, Harm 2
   Disposition: keep - split SCOPE-THREADS into THREAD-SHARE (captionless human and listed-bot file_share thread-follow routing, After: ATTACHMENTS) and MANIFEST-GUIDES (files:read manifest, skill.md/run-reference.md guides, and new/upgrade rollout, After: THREAD-SHARE), each with its own independent proof.

9. Advisory: Unproven: item 4: Captionless replies from listed bots.
   Raise: Test. `src/forge/slack_transport.py:530–532` independently rejects bot messages with no text lines. The proposed human-only proof at `plans/FORGE-SLACK-FILES-1.md:78` passes if that rejection remains. Existing bot coverage at `tests/test_slack_ux2.py:2330–2353` uses nonempty text. Prove that a listed bot's captionless reply reaches the tracked session while an unattributed own-bot reply triggers no download.
   Gain 3, Work 2, Harm 3

10. Advisory: Unproven: item 2: Attachment expiry can leave queued receipts pointing to missing files.
   Raise: Functional. `src/forge/slack_inbox.py:19,574–579,1031–1038` retains up to 64 messages per session across restarts. The 50 MiB cleanup limit at `plans/FORGE-SLACK-FILES-1.md:57` can evict the earliest files after just 13 messages carrying 4 MiB each. The receipt still reports `downloaded`. Define what a coordinator sees when a queued attachment has expired and prove that behavior.
   Adds work: Report unavailable attachments when queued receipts are consumed; F 1 x H 2 = 2; 2 x C = 4
   Gain 2, Work 3, Harm 3

## Round 2

11. Disputed keep 2: Failed delivery can restore private attachments under a replacement checkout.
   Raise: Security. The ownership check at `plans/FORGE-SLACK-FILES-1.md:65` covers initial delivery. `src/forge/slack_inbox.py:728–753` removes pending receipts, attempts Codex delivery outside the lock, then restores failed receipts without checking ownership again. Lines 593–596 save them under the current checkout. A reassignment during the 30-second Codex call can expose the previous project's files. Apply the ownership check when restoring failed deliveries and prove that reassignment prevents restoration.
   Case: normal use - A Codex delivery fails while a shared-channel session moves to another project.
   Adds work: Check ownership before restoring failed receipts and test reassignment; F 1 x H 3 = 3; 2 x C = 4
   Gain 5, Work 3, Harm 4
   Disposition: keep - must prove all: add a test that proves it

12. Advisory: The captionless bot rule can reject another coordinator with the same session name.
   Raise: Functional. `plans/FORGE-SLACK-FILES-1.md:81` describes `tracked == sender_session` alone as an echo. `src/forge/slack_transport.py:587,651` also requires the sender to be the local owner. `tests/test_slack_ux2.py:2152–2153` shows two people using `main`. Preserve the owner check and prove that a teammate's attributed `main` reply reaches the local `main` session.
   Gain 3, Work 2, Harm 3

13. Advisory: Trap: Platform-specific file flags: item 2.
   Raise: Plan gap. `plans/FORGE-SLACK-FILES-1.md:60` specifies both `O_NOFOLLOW` and `O_BINARY` in the write flags. `O_BINARY` is absent on this POSIX host, and `O_NOFOLLOW` is unavailable on Windows. Follow the conditional flag handling already used at `src/forge/slack_platform.py:596–598` so the proposed binary writer works on both platforms.
   Gain 3, Work 1, Harm 3
