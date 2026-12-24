"""New clients get a smaller coordinator guide with reachable topic guidance."""

from test_setup import _fresh_client

STORY = "FORGE-GUIDECUT-1"
PREVIOUS_GUIDE_SIZE = 243_740


def test_1_init_ships_a_smaller_guide_with_topic_references(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    for host in (".claude", ".codex"):
        folder = client / host / "skills/forge"
        guide = (folder / "SKILL.md").read_text(encoding="utf-8")
        guide_body = guide.split("\n## Known Forge issues\n", 1)[0].rstrip("\n") + "\n"
        assert len(guide_body) <= PREVIOUS_GUIDE_SIZE - 50_000
        actions = guide.split("| The human says | Run |\n", 1)[1].split("\n\n", 1)[0]

        for name, rule in (
            ("slow-ci-reference.md", "Upgrade to the record-commit rerun fix"),
            ("prototype-reference.md", "the plan's demo steps come from the newest"),
            ("adopt-reference.md", "A script that runs only the changed test files must not be"),
            ("run-reference.md", "## Slack coordinator setup"),
        ):
            assert f"]({name}" in actions, name
            text = (folder / name).read_text(encoding="utf-8")
            assert rule in text, name
            if name == "run-reference.md":
                for expected in (
                    "forge-slack manifest",
                    "forge-slack setup",
                    "forge-slack status",
                    "forge-slack stop",
                    "listen --background",
                    "[people]",
                    "Shared-channel multi-project routing",
                    "Active thread-follow replies",
                    '"via": "thread_follow"',
                    "Enriched item cards",
                    "Unblocks:",
                    "message.channels",
                    "channels:history",
                    "reactions:write",
                    "reinstall the app to the workspace",
                    "message.groups",
                    "groups:history",
                    "0600",
                    "xapp-",
                    "xoxb-",
                    "coordinator_name",
                    "separate Slack app",
                    "main = false",
                    "Antigravity",
                    "T3 Code · Codex",
                    "forge-slack listen",
                    "forge-slack wait",
                    "forge-slack bind",
                    "codex resume",
                    "--replace",
                    "--session <session> --thread <thread_ts> --ack-ts <ts> --kind <kind>",
                    "`fyi` (default for `forge-slack send`, including addressed `--to` messages), `ask` (pass explicit `--kind ask` or start the message with `[ask]`), `handoff`, `blocked`, `decision`, `claimed`, or `shipped`",
                    "Slack-flattened single-line Block Kit fallback envelopes",
                    "even when a human message begins with another user or bot mention",
                    "dry developer wit",
                    "zero puns",
                    "starting work",
                    "still running",
                    "retrying CI",
                    "thanks / got it",
                    "never reply to incoming receipts whose `kind` is `fyi`, `claimed`, or `shipped`",
                    "3 turns",
                    "--kind decision",
                    "approval or merge gates",
                    "files:read",
                    "files.info",
                    "meta.attachments",
                    "attachment_tip",
                    "7 days, 200 files, and 50 MiB",
                    'Captionless `subtype: "file_share"` posts in tracked threads',
                    "dropped_unlisted_mentions",
                    "Dropped unlisted bot mentions: unavailable (older listener; restart with: forge-slack stop && forge-slack listen --background)",
                    "forge-slack stop && forge-slack listen --background",
                    "deliver = \"all\"",
                    "%APPDATA%\\forge\\slack.toml",
                    "owner-only NTFS permissions",
                    "authenticated loopback connection on Windows",
                    "native Windows without WSL",
                    "authenticated loopback shutdown request on Windows",
                ):
                    assert expected in text, expected

        for rule in (
            "| Topic | Question | Options (default first) | Ask by |",
            "Start with `forge next`",
            "use one chat to coordinate the repo",
            "Forge commands remove finished work folders",
            "### Keep CI fast",
            "`forge land <item> <item> ...`",
            "Forge checks each direct merge against the current default branch.",
            "`forge land --all`",
            "Queued checks keep their place",
            "conflict",
            "claim",
            "`forge assign <KEY/TASK> <login>`",
            "`forge-slack` (`setup`, `listen --background`, `status`, `stop`, macOS/Linux/Windows)",
            "`files:read`",
            "unlisted bot mentions warn & count in `status`",
            "item cards & anti-noise",
        ):
            assert rule in guide
        assert len(guide_body.encode("utf-8")) < 61_500
