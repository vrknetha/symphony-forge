"""Prove compact Slack message formatting, intent tags, host detection, naming and claim cards."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading

import pytest

from test_close import env  # noqa: F401 -- pytest fixture
from test_setup import _fresh_client
from test_slack_post import FAKE_WEB_CLIENT, STORY_ASSIGNED, _read_posts
from test_slack_wake import (
    FAKE_SOCKET_MODE,
    SOURCE,
    UUID_API,
    _read_line,
    _stop_listener,
    _wait_until,
)
from test_story import approved_constitution, claude_plan, hook, ready

STORY = "FORGE-SLACK-UX-1"

HOST_ENV_KEYS = (
    "T3_ACP_MCP_NODE",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_APP_DATA_DIR",
    "CODEX_THREAD_ID",
    "CLAUDECODE",
)


def _write_ux_config(
    config_root: Path,
    *,
    checkout: Path,
    user_id: str = "U1",
    machine: str | None = None,
    coordinator_name: str | None = None,
    names: dict[str, str] | None = None,
    extra_top: str = "",
    extra_project: str = "",
    extra_tail: str = "",
) -> Path:
    forge_dir = config_root / "forge"
    forge_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = forge_dir / "slack.toml"
    lines = [
        'app_token = "xapp-ux"',
        'bot_token = "xoxb-ux"',
        'team_id = "T1"',
        f"user_id = {json.dumps(user_id)}",
    ]
    if machine is not None:
        lines.append(f"machine = {json.dumps(machine)}")
    if coordinator_name is not None:
        lines.append(f"coordinator_name = {json.dumps(coordinator_name)}")
    if extra_top:
        lines.append(extra_top)
    lines.extend([
        "",
        "[bots]",
        'B1 = "U1"',
        'B2 = "U2"',
        "",
        f"[projects.{json.dumps(str(checkout.resolve()))}]",
        'channel = "C1"',
        'sessions = ["main", "ui"]',
    ])
    if extra_project:
        lines.append(extra_project)
    if names:
        lines.append("")
        lines.append(f"[projects.{json.dumps(str(checkout.resolve()))}.names]")
        for sess, label in names.items():
            lines.append(f"{sess} = {json.dumps(label)}")
    if extra_tail:
        lines.append("")
        lines.append(extra_tail)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def _clean_env(base: dict[str, str]) -> dict[str, str]:
    return {
        k: v for k, v in base.items()
        if k not in HOST_ENV_KEYS and not k.startswith("T3_CODE_")
    }


def _assert_compact_blocks(post: dict, expected_section: str, expected_signature: str) -> None:
    blocks = post["blocks"]
    assert isinstance(blocks, list) and len(blocks) == 2
    section, context = blocks
    assert section == {
        "type": "section",
        "text": {"type": "mrkdwn", "text": expected_section},
    }
    assert context["type"] == "context"
    elements = context["elements"]
    assert isinstance(elements, list) and len(elements) == 1
    assert elements[0] == {
        "type": "plain_text",
        "text": expected_signature,
        "emoji": True,
    }
    assert "<@" not in expected_signature
    assert "· ·" not in expected_signature


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_1_slack_send_formats_compact_cards_and_signature(env, claude_payload, tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    checkout = tmp_path / "project"
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    subprocess.run(
        ["git", "-C", str(checkout), "-c", "user.name=Test", "-c",
         "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "init"],
        check=True,
    )
    fake_modules = tmp_path / "fake"
    fake_modules.mkdir()
    (fake_modules / "sitecustomize.py").write_text(FAKE_WEB_CLIENT, encoding="utf-8")
    posts_log = tmp_path / "posts.jsonl"
    cfg = tmp_path / "cfg"
    pythonpath = os.pathsep.join((str(fake_modules), str(SOURCE), os.environ.get("PYTHONPATH", "")))

    def run_send(*args: str, extra_env: dict[str, str] | None = None):
        env_map = _clean_env(dict(os.environ))
        env_map.update({
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "XDG_CONFIG_HOME": str(cfg),
            "PYTHONPATH": pythonpath,
            "FORGE_TEST_POSTS": str(posts_log),
            "FORGE_TEST_BOT_TOKENS": json.dumps({"xoxb-ux": "B1"}),
        })
        if extra_env:
            env_map.update(extra_env)
        return subprocess.run(
            [sys.executable, "-m", "forge.slack", "send", *args],
            cwd=checkout, env=env_map, capture_output=True, text=True, timeout=5,
        )

    # 1. Unnamed coordinator, no git user.name (plain non-notifying user_id fallback),
    #    no auto-detected hostname (omitted unless machine is set in slack.toml),
    #    plain terminal (host omitted), default kinds.
    _write_ux_config(cfg, checkout=checkout)

    res_addr = run_send("--to", "<@U2> ui:", "--session", "main", "Can you review the button spacing?")
    assert res_addr.returncode == 0, res_addr.stderr
    assert json.loads(res_addr.stdout)["kind"] == "fyi"

    res_unaddr = run_send("Release notes are staged.")
    assert res_unaddr.returncode == 0, res_unaddr.stderr
    assert json.loads(res_unaddr.stdout)["kind"] == "fyi"

    posts = _read_posts(posts_log)
    assert len(posts) == 2
    assert posts[0]["text"] == "<@U2> ui:\nFrom U1 main\n[fyi] Can you review the button spacing?"
    _assert_compact_blocks(
        posts[0],
        "<@U2> (ui) · *💬 Heads up*\nCan you review the button spacing?",
        "⚒️ Symphony Forge · U1 (main)",
    )

    assert posts[1]["text"] == "[fyi] Release notes are staged."
    _assert_compact_blocks(
        posts[1],
        "*💬 Heads up*\nRelease notes are staged.",
        "⚒️ Symphony Forge · U1 (main)",
    )

    # Configure git user.name so the signature uses the person's plain human name without pinging them.
    subprocess.run(["git", "-C", str(checkout), "config", "user.name", "Ravi"], check=True)

    # 2. All seven intent kinds + bare user mention + broadcast + --item inclusion/omission.
    expected_kinds = [
        ("ask", "<@U2> ui:", "<@U2> (ui) · *❓ Question*"),
        ("handoff", "<@U2> ui:", "<@U2> (ui) · *🤝 Handoff*"),
        ("blocked", "<@U2>", "<@U2> · *🚧 Blocked*"),
        ("decision", "<@U2>", "<@U2> · *🧭 Your call*"),
        ("fyi", "forge-all", "forge-all · *💬 Heads up*"),
        ("claimed", None, "*🔨 Claimed*"),
        ("shipped", None, "*✅ Shipped*"),
    ]
    for kind, target, expected_lead in expected_kinds:
        cmd = ["--kind", kind]
        if target is not None:
            cmd.extend(["--to", target])
        if kind == "shipped":
            cmd.extend(["--item", "FORGE-SLACK-UX-1"])
        cmd.append(f"Body for {kind}.")
        sent = run_send(*cmd)
        assert sent.returncode == 0, sent.stderr
        post = _read_posts(posts_log)[-1]
        if target is not None:
            assert post["text"] == f"{target}\nFrom U1 main\n[{kind}] Body for {kind}."
        else:
            assert post["text"] == f"[{kind}] Body for {kind}."
        expected_sig = "⚒️ Symphony Forge · Ravi (main)"
        if kind == "shipped":
            expected_sig = f"{expected_sig} · FORGE-SLACK-UX-1"
        _assert_compact_blocks(post, f"{expected_lead}\nBody for {kind}.", expected_sig)

    # 3. Nested replies carry distinct --thread (parent thread_ts) and --ack-ts (triggering message ts).
    nested = run_send(
        "--to", "<@U2> ui:",
        "--thread", "1700000000.000100",
        "--ack-ts", "1700000000.000250",
        "--kind", "handoff",
        "Passing the build back to you.",
    )
    assert nested.returncode == 0, nested.stderr
    nested_out = json.loads(nested.stdout)
    assert nested_out["thread_ts"] == "1700000000.000100"
    assert nested_out["ack_ts"] == "1700000000.000250"
    nested_post = _read_posts(posts_log)[-1]
    assert nested_post["thread_ts"] == "1700000000.000100"
    assert nested_post["text"] == "<@U2> ui:\nFrom U1 main\n[handoff] Passing the build back to you."
    _assert_compact_blocks(
        nested_post,
        "<@U2> (ui) · *🤝 Handoff*\nPassing the build back to you.",
        "⚒️ Symphony Forge · Ravi (main)",
    )

    # 4. Custom coordinator names (default, per-session override, --name override) + configured machine.
    _write_ux_config(
        cfg, checkout=checkout, machine="ravi-mbp",
        coordinator_name="Atlas", names={"ui": "Pixel"},
    )
    default_named = run_send("--session", "main", "Using default name.")
    assert default_named.returncode == 0, default_named.stderr
    _assert_compact_blocks(
        _read_posts(posts_log)[-1],
        "*💬 Heads up*\nUsing default name.",
        "⚒️ Symphony Forge · Atlas (Ravi · main) · ravi-mbp",
    )

    session_named = run_send("--to", "<@U2> ui:", "--session", "ui", "Using per-session name.")
    assert session_named.returncode == 0, session_named.stderr
    post_session = _read_posts(posts_log)[-1]
    assert post_session["text"] == "<@U2> ui:\nFrom U1 ui\n[fyi] Using per-session name."
    _assert_compact_blocks(
        post_session,
        "<@U2> (ui) · *💬 Heads up*\nUsing per-session name.",
        "⚒️ Symphony Forge · Pixel (Ravi · ui) · ravi-mbp",
    )

    cli_named = run_send("--session", "ui", "--name", "Spark", "Using CLI override.")
    assert cli_named.returncode == 0, cli_named.stderr
    _assert_compact_blocks(
        _read_posts(posts_log)[-1],
        "*💬 Heads up*\nUsing CLI override.",
        "⚒️ Symphony Forge · Spark (Ravi · ui) · ravi-mbp",
    )

    # 5. Host detection across T3 Code, Antigravity, Codex, Claude Code, plus --host override.
    host_cases = [
        ({"T3_ACP_MCP_NODE": "1", "ANTIGRAVITY_CONVERSATION_ID": "conv-1"}, "T3 Code · Antigravity"),
        ({"T3_CODE_WORKSPACE": "1", "CODEX_THREAD_ID": "11111111-1111-4111-8111-111111111111"}, "T3 Code · Codex"),
        ({"T3_CODE_WORKSPACE": "1", "CLAUDECODE": "1"}, "T3 Code · Claude"),
        ({"ANTIGRAVITY_CONVERSATION_ID": "conv-2"}, "Antigravity"),
        ({"ANTIGRAVITY_APP_DATA_DIR": "/tmp/agy"}, "Antigravity"),
        ({"CODEX_THREAD_ID": "11111111-1111-4111-8111-111111111111"}, "Codex"),
        ({"CLAUDECODE": "1"}, "Claude Code"),
    ]
    for env_vars, expected_host in host_cases:
        res = run_send("--session", "main", "Host check.", extra_env=env_vars)
        assert res.returncode == 0, res.stderr
        _assert_compact_blocks(
            _read_posts(posts_log)[-1],
            "*💬 Heads up*\nHost check.",
            f"⚒️ Symphony Forge · Atlas (Ravi · main) · {expected_host} · ravi-mbp",
        )

    override_host = run_send(
        "--session", "main", "--host", "Custom IDE", "Host override.",
        extra_env={"CLAUDECODE": "1"},
    )
    assert override_host.returncode == 0, override_host.stderr
    _assert_compact_blocks(
        _read_posts(posts_log)[-1],
        "*💬 Heads up*\nHost override.",
        "⚒️ Symphony Forge · Atlas (Ravi · main) · Custom IDE · ravi-mbp",
    )

    # 6. Subprocess refusal coverage for every new CLI flag and slack.toml option.
    posts_before_refusals = len(_read_posts(posts_log))
    flag_refusals = [
        (["--kind", "urgent", "Bad kind."],
         "Choose --kind from ask, handoff, blocked, decision, fyi, claimed, shipped."),
        (["--thread", "   ", "Empty thread."],
         "Pass a non-empty Slack timestamp for --thread."),
        (["--ack-ts", "  ", "Empty ack."],
         "Pass a non-empty Slack timestamp for --ack-ts."),
        (["--item", "  ", "Empty item."],
         "Pass a non-empty item key for --item."),
        (["--host", "  ", "Empty host."],
         "Pass a non-empty host label for --host."),
        (["--name", "  ", "Empty name."],
         "Pass a non-empty coordinator name for --name."),
    ]
    for flag_args, expected_error in flag_refusals:
        refused = run_send(*flag_args)
        assert refused.returncode == 1
        assert expected_error in refused.stderr
        assert refused.stdout == ""

    config_refusals = [
        ({"extra_top": "machine = 123"},
         "Set machine to a string in slack.toml."),
        ({"extra_top": "coordinator_name = 456"},
         "Set coordinator_name to a string in slack.toml."),
        ({"extra_project": 'names = "not-a-table"'},
         "Set [projects.<path>.names] to a session-to-name map in slack.toml."),
        ({"extra_tail": f'[projects.{json.dumps(str(checkout.resolve()))}.names]\nui = 7'},
         "Set [projects.<path>.names] to a session-to-name map in slack.toml."),
    ]
    for cfg_kwargs, expected_error in config_refusals:
        _write_ux_config(cfg, checkout=checkout, **cfg_kwargs)
        refused = run_send("Bad config.")
        assert refused.returncode == 1
        assert expected_error in refused.stderr
        assert refused.stdout == ""
    assert len(_read_posts(posts_log)) == posts_before_refusals

    # 7. Claim notices from forge task start use the compact claimed 2-block format and non-notifying signature.
    repo = env.repo
    gh = env.gh
    claim_posts = tmp_path / "claim-ux-posts.jsonl"
    claim_cfg = tmp_path / "claim-cfg"
    _write_ux_config(
        claim_cfg, checkout=repo.path, machine="claim-box", coordinator_name="ForgeBot",
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(claim_cfg))
    monkeypatch.setenv("PYTHONPATH", pythonpath)
    monkeypatch.setenv("FORGE_TEST_POSTS", str(claim_posts))
    monkeypatch.setenv("FORGE_TEST_BOT_TOKENS", json.dumps({"xoxb-ux": "B1"}))
    approved_constitution(repo)
    plan = ready(repo, "UXCL", STORY_ASSIGNED)
    repo.git("config", "user.name", "Plan Approver")
    repo.git("config", "user.email", "approver@example.test")
    approved = hook(repo, claude_plan(claude_payload, STORY_ASSIGNED, cwd=plan))
    assert approved.returncode == 0, approved.stdout + approved.stderr
    repo.git("push", "-q", "origin", "story/UXCL", cwd=plan)

    for key in list(os.environ):
        if key in HOST_ENV_KEYS or key.startswith("T3_CODE_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-claim")

    gh.respond("api", "user", "--jq", ".login", stdout="basket-dev\n")
    repo.git("config", "user.name", "Ravi")
    started = repo.forge("task", "start", "UXCL/SAVE")
    assert started.returncode == 0, started.stdout + started.stderr

    claimed = _read_posts(claim_posts)
    assert len(claimed) == 1
    # Concise plain-English claim notice omits raw branch jargon and "dibs locked in Git",
    # and the footer omits the item key when already present in the card body.
    assert claimed[0]["text"] == "[claimed] Ravi claimed UXCL/SAVE."
    _assert_compact_blocks(
        claimed[0],
        "*🔨 Claimed*\nRavi claimed UXCL/SAVE.",
        "⚒️ Symphony Forge · ForgeBot (Ravi · main) · Antigravity · claim-box",
    )


def _read_reactions(log_path: Path) -> list[dict]:
    if not log_path.exists():
        return []
    return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]


def _active_reactions(log_path: Path, timestamp: str, *, bot_id: str | None = None) -> set[str]:
    active: set[str] = set()
    for entry in _read_reactions(log_path):
        if entry["timestamp"] != timestamp:
            continue
        if bot_id is not None and entry["bot_id"] != bot_id:
            continue
        if entry["op"] == "add":
            active.add(entry["name"])
        elif entry["op"] == "remove":
            active.discard(entry["name"])
    return active


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_2_reactions_intent_and_multi_machine_routing():
    with tempfile.TemporaryDirectory(prefix="sux2-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        checkout = root / "project"
        git_env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(root / "git-xdg"),
            "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        subprocess.run(["git", "init", "-q", str(checkout)], env=git_env, check=True)
        subprocess.run(
            ["git", "-C", str(checkout), "-c", "user.name=Ravi", "-c",
             "user.email=ravi@example.invalid", "commit", "--allow-empty", "-qm", "init"],
            env=git_env, check=True,
        )
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(
            FAKE_SOCKET_MODE + FAKE_WEB_CLIENT, encoding="utf-8",
        )
        posts_log = root / "posts.jsonl"
        reactions_log = root / "reactions.jsonl"
        pythonpath = os.pathsep.join((str(fake_modules), str(SOURCE), os.environ.get("PYTHONPATH", "")))
        bot_tokens = json.dumps({"xoxb-primary": "B1", "xoxb-secondary": "B1_VM"})

        # 1. Shipped manifest includes reactions:write.
        manifest_proc = subprocess.run(
            [sys.executable, "-m", "forge.slack", "manifest"],
            cwd=checkout,
            env={**git_env, "PYTHONPATH": pythonpath},
            capture_output=True, text=True, timeout=5,
        )
        assert manifest_proc.returncode == 0, manifest_proc.stderr
        manifest_data = json.loads(manifest_proc.stdout)
        assert "reactions:write" in manifest_data["oauth_config"]["scopes"]["bot"]

        def write_cfg(cfg_dir: Path, *, app_token: str, bot_token: str,
                      sessions: list[str], extra_project: str = "") -> Path:
            forge_dir = cfg_dir / "forge"
            forge_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = forge_dir / "slack.toml"
            lines = [
                f"app_token = {json.dumps(app_token)}",
                f"bot_token = {json.dumps(bot_token)}",
                'team_id = "T1"',
                'user_id = "U1"',
                "",
                "[bots]",
                'B1 = "U1"',
                'B2 = "U2"',
                "",
                f"[projects.{json.dumps(str(checkout.resolve()))}]",
                'channel = "C1"',
                f"sessions = {json.dumps(sessions)}",
            ]
            if extra_project:
                lines.append(extra_project)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            path.chmod(0o600)
            return path

        # 2. Invalid non-boolean main in slack.toml is refused cleanly.
        bad_cfg = root / "bad-cfg"
        write_cfg(
            bad_cfg, app_token="xapp-bad", bot_token="xoxb-primary",
            sessions=["main"], extra_project='main = "no"',
        )
        bad_res = subprocess.run(
            [sys.executable, "-m", "forge.slack", "send", "Should fail."],
            cwd=checkout,
            env={**git_env, "XDG_CONFIG_HOME": str(bad_cfg), "PYTHONPATH": pythonpath},
            capture_output=True, text=True, timeout=5,
        )
        assert bad_res.returncode == 1
        assert "Set main to true or false in [projects] in slack.toml." in bad_res.stderr

        # Fake codex binary that returns queued-only (exit 0 + stderr warning) to test warning -> check swap.
        fake_bin = root / "bin"
        fake_bin.mkdir()
        codex_script = fake_bin / "codex"
        codex_script.write_text(
            f'''#!{sys.executable}
import sys
args = sys.argv[1:]
thread = args[args.index("--thread") + 1]
print(f"Queued message for session {{thread}}")
print(f"Warning: failed to resume session {{thread}}: daemon stopped", file=sys.stderr)
raise SystemExit(0)
''',
            encoding="utf-8",
        )
        codex_script.chmod(0o755)

        primary_cfg = root / "primary-cfg"
        secondary_cfg = root / "secondary-cfg"
        write_cfg(
            primary_cfg, app_token="xapp-primary", bot_token="xoxb-primary",
            sessions=["main", "ui", "api"], extra_project="main = true",
        )
        write_cfg(
            secondary_cfg, app_token="xapp-secondary", bot_token="xoxb-secondary",
            sessions=["vm-main"], extra_project="main = false",
        )

        def make_env(cfg_dir: Path, **extra: str) -> dict[str, str]:
            env_map = _clean_env(dict(os.environ))
            env_map.update({
                "HOME": str(home),
                "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
                "GIT_CONFIG_NOSYSTEM": "1",
                "XDG_CONFIG_HOME": str(cfg_dir),
                "PYTHONPATH": pythonpath,
                "PATH": os.pathsep.join((str(fake_bin), os.environ.get("PATH", ""))),
                "FORGE_TEST_POSTS": str(posts_log),
                "FORGE_TEST_REACTIONS": str(reactions_log),
                "FORGE_TEST_BOT_TOKENS": bot_tokens,
                **extra,
            })
            return env_map

        listeners: list[tuple[subprocess.Popen, list]] = []
        waiters: list[subprocess.Popen] = []

        def start_listener(label: str, cfg_dir: Path, app_token: str, **extra: str):
            ack_log = root / f"acks-{label}.log"
            closed_log = root / f"closed-{label}.log"
            env_map = make_env(
                cfg_dir,
                FORGE_TEST_APP_TOKEN=app_token,
                FORGE_TEST_ACKS=str(ack_log),
                FORGE_TEST_CLOSED=str(closed_log),
                **extra,
            )
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "listen"],
                cwd=checkout, env=env_map,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            stderr_lines: list[str] = []
            stderr_lock = threading.Lock()

            def read_err():
                for line in proc.stderr:
                    with stderr_lock:
                        stderr_lines.append(line)

            err_thread = threading.Thread(target=read_err)
            err_thread.start()
            listeners.append((proc, [err_thread]))
            assert _read_line(proc.stdout) == "READY"
            return proc, ack_log, stderr_lines, stderr_lock

        def arm_wait(cfg_dir: Path, session: str) -> subprocess.Popen:
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", session],
                cwd=checkout, env=make_env(cfg_dir),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(proc)
            assert _read_line(proc.stderr) == f"Waiting for Slack messages on session {session}."
            return proc

        def run_send(cfg_dir: Path, *args: str, **extra: str):
            return subprocess.run(
                [sys.executable, "-m", "forge.slack", "send", *args],
                cwd=checkout, env=make_env(cfg_dir, **extra),
                capture_output=True, text=True, timeout=5,
            )

        def send_thread_event(proc, event_id: str, *, text: str, ts: str, thread_ts: str,
                              channel: str = "C1", user: str | None = "U2", bot: str | None = None):
            ev = {
                "type": "message", "channel": channel, "text": text,
                "ts": ts, "thread_ts": thread_ts,
            }
            if bot is not None:
                ev["bot_id"] = bot
                ev["subtype"] = "bot_message"
            elif user is not None:
                ev["user"] = user
            payload = {"team_id": "T1", "event_id": event_id, "event": ev}
            proc.stdin.write(json.dumps({"envelope_id": f"env-{event_id}", "payload": payload}) + "\n")
            proc.stdin.flush()

        try:
            primary, ack_primary, _, _ = start_listener("primary", primary_cfg, "xapp-primary")
            secondary, ack_secondary, _, _ = start_listener("secondary", secondary_cfg, "xapp-secondary")

            # 3. Plain human chat, wrong channel, unverified bot, and claim notices get zero reactions.
            send_thread_event(primary, "ign-chat", text="regular human chat", ts="1700000100.0001", thread_ts="1700000100.0001")
            send_thread_event(primary, "ign-chan", text="<@U1> wrong channel", channel="C_OTHER", ts="1700000100.0002", thread_ts="1700000100.0002")
            send_thread_event(primary, "ign-bot", text="<@U1>\nFrom U2 ops\n[ask] rogue", bot="B_ROGUE", ts="1700000100.0003", thread_ts="1700000100.0003")
            send_thread_event(primary, "ign-claim", text="[claimed] Claimed X on task/X", bot="B2", ts="1700000100.0004", thread_ts="1700000100.0004")
            _wait_until(
                lambda: ack_primary.is_file() and "env-ign-claim" in ack_primary.read_text(encoding="utf-8"),
                message="ignored events were not acknowledged",
            )
            assert _read_reactions(reactions_log) == []

            # 3b. Entirely unarmed forge-all broadcast adds warning once (no eyes).
            unarmed_bcast_ts = "1700000150.0001"
            send_thread_event(
                primary, "bcast-all-unarmed",
                text="forge-all\nFrom U2 ops\n[ask] Anyone awake?",
                bot="B2", ts=unarmed_bcast_ts, thread_ts=unarmed_bcast_ts,
            )
            _wait_until(
                lambda: _active_reactions(reactions_log, unarmed_bcast_ts, bot_id="B1") == {"warning"},
                message="entirely unarmed forge-all did not add warning",
            )
            unarmed_bcast_events = [
                e for e in _read_reactions(reactions_log) if e["timestamp"] == unarmed_bcast_ts
            ]
            assert [e["name"] for e in unarmed_bcast_events] == ["warning"]

            # 4. fyi vs ask addressed messages produce distinct verified receipt["kind"] via forge-slack wait.
            main_w = arm_wait(primary_cfg, "main")
            send_thread_event(
                primary, "kind-fyi",
                text="<@U1> main:\nFrom U2 ops\n[fyi] Cache warmed.",
                bot="B2", ts="1700000200.0001", thread_ts="1700000200.0001",
            )
            fyi_out, fyi_err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, fyi_err
            fyi_receipt = json.loads(fyi_out)
            assert fyi_receipt["kind"] == "fyi"
            _wait_until(
                lambda: _active_reactions(reactions_log, "1700000200.0001", bot_id="B1") == {"eyes"},
                message="fyi wake did not add eyes",
            )

            main_w = arm_wait(primary_cfg, "main")
            send_thread_event(
                primary, "kind-ask-human",
                text="<@U1> main: Can you check the diff?",
                user="U2", ts="1700000200.0002", thread_ts="1700000200.0002",
            )
            ask_out, ask_err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, ask_err
            ask_receipt = json.loads(ask_out)
            assert ask_receipt["kind"] == "ask"
            _wait_until(
                lambda: _active_reactions(reactions_log, "1700000200.0002", bot_id="B1") == {"eyes"},
                message="ask wake did not add eyes",
            )

            # 5. Nested reply (--thread <root_ts> --ack-ts <reply_ts>) posts under <root_ts>
            #    while swapping eyes -> white_check_mark on <reply_ts>.
            root_ts = "1700000300.0001"
            reply_ts = "1700000300.0002"
            main_w = arm_wait(primary_cfg, "main")
            send_thread_event(
                primary, "nested-wake",
                text="<@U1> main:\nFrom U2 ops\n[ask] Follow-up in thread?",
                bot="B2", ts=reply_ts, thread_ts=root_ts,
            )
            nested_out, nested_err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, nested_err
            nested_receipt = json.loads(nested_out)
            assert nested_receipt["kind"] == "ask"
            assert nested_receipt["ts"] == reply_ts
            assert nested_receipt["thread_ts"] == root_ts
            _wait_until(
                lambda: _active_reactions(reactions_log, reply_ts, bot_id="B1") == {"eyes"},
                message="nested wake did not add eyes on reply_ts",
            )

            replied = run_send(
                primary_cfg,
                "--to", "<@U2> ops:",
                "--session", "main",
                "--thread", root_ts,
                "--ack-ts", reply_ts,
                "--kind", "handoff",
                "Checked and updated.",
            )
            assert replied.returncode == 0, replied.stderr
            last_post = _read_posts(posts_log)[-1]
            assert last_post["thread_ts"] == root_ts
            assert _active_reactions(reactions_log, reply_ts, bot_id="B1") == {"white_check_mark"}
            assert _active_reactions(reactions_log, root_ts, bot_id="B1") == set()

            # 6. Threaded reply to an unaddressed human post adds zero reactions.
            human_ts = "1700000100.0001"
            reactions_before_human_reply = len(_read_reactions(reactions_log))
            human_reply = run_send(
                primary_cfg,
                "--session", "main",
                "--thread", human_ts,
                "--ack-ts", human_ts,
                "--kind", "fyi",
                "Replying to unaddressed chat.",
            )
            assert human_reply.returncode == 0, human_reply.stderr
            assert len(_read_reactions(reactions_log)) == reactions_before_human_reply
            assert _active_reactions(reactions_log, human_ts, bot_id="B1") == set()

            # 7. forge-all broadcast with one armed (main), one re-arming/buffered (ui),
            #    and one unarmed (api) adds only eyes; after main replies (swapping eyes ->
            #    white_check_mark), ui re-arming and receiving the buffered broadcast must
            #    leave only white_check_mark (never restoring eyes).
            ui_prime = arm_wait(primary_cfg, "ui")
            send_thread_event(
                primary, "ui-prime",
                text="<@U1> ui: prime ui into re-arm",
                user="U2", ts="1700000399.0001", thread_ts="1700000399.0001",
            )
            prime_out, prime_err = ui_prime.communicate(timeout=5)
            assert ui_prime.returncode == 0, prime_err
            assert json.loads(prime_out)["event_id"] == "ui-prime"

            main_w = arm_wait(primary_cfg, "main")
            broadcast_ts = "1700000400.0001"
            send_thread_event(
                primary, "bcast-mixed",
                text="forge-all\nFrom U2 ops\n[shipped] Merged PR #10.",
                bot="B2", ts=broadcast_ts, thread_ts=broadcast_ts,
            )
            bcast_out, bcast_err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, bcast_err
            assert json.loads(bcast_out)["kind"] == "shipped"
            _wait_until(
                lambda: _active_reactions(reactions_log, broadcast_ts, bot_id="B1") == {"eyes"},
                message="mixed forge-all did not add eyes",
            )
            bcast_events = [e for e in _read_reactions(reactions_log) if e["timestamp"] == broadcast_ts]
            assert [e["name"] for e in bcast_events] == ["eyes"]

            bcast_reply = run_send(
                primary_cfg,
                "--to", "<@U2> ops:",
                "--session", "main",
                "--thread", broadcast_ts,
                "--ack-ts", broadcast_ts,
                "--kind", "fyi",
                "Acknowledged.",
            )
            assert bcast_reply.returncode == 0, bcast_reply.stderr
            assert _active_reactions(reactions_log, broadcast_ts, bot_id="B1") == {"white_check_mark"}

            ui_rearm_bcast = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=make_env(primary_cfg),
                capture_output=True, text=True, timeout=5,
            )
            assert ui_rearm_bcast.returncode == 0, ui_rearm_bcast.stderr
            assert json.loads(ui_rearm_bcast.stdout)["event_id"] == "bcast-mixed"
            assert _active_reactions(reactions_log, broadcast_ts, bot_id="B1") == {"white_check_mark"}

            # 8. Buffered re-arm delivery adds eyes only on actual delivery, while a buffered
            #    channel replay whose client closes before write fails with warning (never eyes).
            # main and ui are both in _rearming now.
            buffered_ts = "1700000500.0001"
            send_thread_event(
                primary, "rearm-buf",
                text="<@U1> main: buffered while re-arming",
                user="U2", ts=buffered_ts, thread_ts=buffered_ts,
            )
            _wait_until(
                lambda: "env-rearm-buf" in ack_primary.read_text(encoding="utf-8"),
                message="rearm-buf was not acknowledged",
            )
            assert _active_reactions(reactions_log, buffered_ts, bot_id="B1") == set()

            main_rearm = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=checkout, env=make_env(primary_cfg),
                capture_output=True, text=True, timeout=5,
            )
            assert main_rearm.returncode == 0, main_rearm.stderr
            assert json.loads(main_rearm.stdout)["event_id"] == "rearm-buf"
            _wait_until(
                lambda: _active_reactions(reactions_log, buffered_ts, bot_id="B1") == {"eyes"},
                message="buffered re-arm delivery did not add eyes on actual delivery",
            )

            failed_buf_ts = "1700000550.0001"
            send_thread_event(
                primary, "rearm-chan-fail",
                text="<@U1> ui: buffered before dead channel reconnect",
                user="U2", ts=failed_buf_ts, thread_ts=failed_buf_ts,
            )
            _wait_until(
                lambda: "env-rearm-chan-fail" in ack_primary.read_text(encoding="utf-8"),
                message="rearm-chan-fail was not acknowledged",
            )
            assert _active_reactions(reactions_log, failed_buf_ts, bot_id="B1") == set()

            [primary_sock] = list((primary_cfg / "forge").rglob("*.sock"))
            dead_chan = socket.socket(socket.AF_UNIX)
            dead_chan.connect(str(primary_sock))
            # Omit trailing newline so server's readline waits until close() delivers EOF,
            # guaranteeing the peer is already closed before the channel writer writes.
            dead_chan.sendall(
                json.dumps({
                    "action": "channel", "channel": "C1", "session": "ui",
                    "checkout": str(checkout.resolve()),
                }).encode()
            )
            dead_chan.close()
            _wait_until(
                lambda: _active_reactions(reactions_log, failed_buf_ts, bot_id="B1") == {"warning"},
                message="failed buffered channel replay did not add warning",
            )
            failed_buf_events = [
                e for e in _read_reactions(reactions_log) if e["timestamp"] == failed_buf_ts
            ]
            assert [e["name"] for e in failed_buf_events] == ["warning"]

            # 9. Queued-unresumed Codex adds warning once; recovered reply removes warning and adds white_check_mark.
            bind_api = subprocess.run(
                [sys.executable, "-m", "forge.slack", "bind", "api", "--thread", UUID_API],
                cwd=checkout, env=make_env(primary_cfg),
                capture_output=True, text=True, timeout=5,
            )
            assert bind_api.returncode == 0, bind_api.stderr
            codex_ts = "1700000600.0001"
            send_thread_event(
                primary, "codex-unresumed",
                text="<@U1> api: please check migration",
                user="U2", ts=codex_ts, thread_ts=codex_ts,
            )
            _wait_until(
                lambda: _active_reactions(reactions_log, codex_ts, bot_id="B1") == {"warning"},
                message="unresumed Codex delivery did not add warning",
            )
            recovered = run_send(
                primary_cfg,
                "--to", "<@U2>",
                "--session", "api",
                "--thread", codex_ts,
                "--ack-ts", codex_ts,
                "--kind", "handoff",
                "Resumed and finished the migration check.",
            )
            assert recovered.returncode == 0, recovered.stderr
            assert _active_reactions(reactions_log, codex_ts, bot_id="B1") == {"white_check_mark"}

            # 10. Multi-machine routing: bare <@U1> wakes only primary (main=true),
            #     while <@U1> vm-main: wakes secondary (main=false).
            primary_w = arm_wait(primary_cfg, "main")
            secondary_w = arm_wait(secondary_cfg, "vm-main")
            bare_ts = "1700000700.0001"
            for proc in (primary, secondary):
                send_thread_event(
                    proc, "bare-multi",
                    text="<@U1> handle this on main",
                    user="U2", ts=bare_ts, thread_ts=bare_ts,
                )
            prim_out, prim_err = primary_w.communicate(timeout=5)
            assert primary_w.returncode == 0, prim_err
            assert json.loads(prim_out)["event_id"] == "bare-multi"
            _wait_until(
                lambda: ack_secondary.is_file() and "env-bare-multi" in ack_secondary.read_text(encoding="utf-8"),
                message="secondary did not ack bare-multi",
            )
            assert secondary_w.poll() is None, "main=false secondary must ignore bare mention"
            _wait_until(
                lambda: _active_reactions(reactions_log, bare_ts, bot_id="B1") == {"eyes"},
                message="primary did not add eyes on bare mention",
            )
            assert _active_reactions(reactions_log, bare_ts, bot_id="B1_VM") == set()

            primary_w = arm_wait(primary_cfg, "main")
            vm_ts = "1700000700.0002"
            for proc in (primary, secondary):
                send_thread_event(
                    proc, "explicit-vm",
                    text="<@U1> vm-main: run the Linux build",
                    user="U2", ts=vm_ts, thread_ts=vm_ts,
                )
            sec_out, sec_err = secondary_w.communicate(timeout=5)
            assert secondary_w.returncode == 0, sec_err
            assert json.loads(sec_out)["event_id"] == "explicit-vm"
            assert primary_w.poll() is None, "primary must ignore unknown session vm-main"
            _wait_until(
                lambda: _active_reactions(reactions_log, vm_ts, bot_id="B1_VM") == {"eyes"},
                message="secondary did not add eyes on explicit vm-main mention",
            )
            assert _active_reactions(reactions_log, vm_ts, bot_id="B1") == set()

            # 11. missing_scope never blocks delivery or send, and never leaks secrets or text.
            primary_w.terminate()
            primary_w.wait(timeout=5)
            for proc, ths in listeners:
                _stop_listener(proc, ths)
            listeners.clear()

            ms_listener, _, ms_err, ms_lock = start_listener(
                "missing-scope", primary_cfg, "xapp-primary",
                FORGE_TEST_REACTION_ERROR="missing_scope",
            )
            ms_w = arm_wait(primary_cfg, "main")
            ms_ts = "1700000800.0001"
            send_thread_event(
                ms_listener, "ms-wake",
                text="<@U1> main: top-secret-payload-xyz",
                user="U2", ts=ms_ts, thread_ts=ms_ts,
            )
            ms_out, ms_werr = ms_w.communicate(timeout=5)
            assert ms_w.returncode == 0, ms_werr
            assert json.loads(ms_out)["event_id"] == "ms-wake"
            _wait_until(
                lambda: "missing_scope" in "".join(ms_err),
                message="missing_scope reaction error was not logged",
            )
            with ms_lock:
                logged = "".join(ms_err)
            assert "top-secret-payload-xyz" not in logged
            assert "xoxb-primary" not in logged

            ms_send = run_send(
                primary_cfg,
                "--to", "<@U2>",
                "--session", "main",
                "--thread", ms_ts,
                "--ack-ts", ms_ts,
                "Reply still succeeds without reactions:write.",
                FORGE_TEST_REACTION_ERROR="missing_scope",
            )
            assert ms_send.returncode == 0, ms_send.stderr
            assert json.loads(ms_send.stdout)["ok"] is True

            # 12. Truncated HTTP response (IncompleteRead) during reaction ack never fails
            #     an already succeeded send, uses a short bounded timeout, and fails fast.
            calls_log = root / "reaction-calls.jsonl"
            trunc_send = run_send(
                primary_cfg,
                "--to", "<@U2>",
                "--session", "main",
                "--thread", ms_ts,
                "--ack-ts", ms_ts,
                "Reply survives IncompleteRead on reactions.",
                FORGE_TEST_REACTION_ERROR="incomplete_read",
                FORGE_TEST_REACTION_CALLS=str(calls_log),
            )
            assert trunc_send.returncode == 0, trunc_send.stderr
            assert json.loads(trunc_send.stdout)["ok"] is True
            assert "Reply survives IncompleteRead" not in trunc_send.stderr
            assert "xoxb-primary" not in trunc_send.stderr
            trunc_calls = [
                json.loads(line) for line in calls_log.read_text(encoding="utf-8").splitlines() if line
            ]
            assert len(trunc_calls) == 1
            assert trunc_calls[0]["timeout"] is not None and trunc_calls[0]["timeout"] <= 5
        finally:
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
            for proc, ths in listeners:
                _stop_listener(proc, ths)


SLACK_GUIDE_TOKENS = (
    "reactions:write", "reinstall the app to the workspace", "coordinator_name", ".names]",
    "bot_user_id", "<@BOT_USER_ID>",
    "separate Slack app", "main = false", "Antigravity", "T3 Code · Codex",
    "T3 Code · Antigravity", "--session <session> --thread <thread_ts> --ack-ts <ts> --kind <kind>",
    "`fyi` (default for `forge-slack send`, including addressed `--to` messages), `ask` (pass explicit `--kind ask` or start the message with `[ask]`), `handoff`, `blocked`, `decision`, `claimed`, or `shipped`",
    "dry developer wit", "zero puns", "starting work", "still running", "retrying CI", "thanks / got it",
    "never reply to incoming receipts whose `kind` is `fyi`, `claimed`, or `shipped`",
    "3 turns", "--kind decision", "approval or merge gates",
)


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_3_all_hosts_round_trip_and_new_client_skill_delivery(repo, gh, tmp_path):
    with tempfile.TemporaryDirectory(prefix="sux3-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        checkout = root / "project"
        git_env = {
            **_clean_env(dict(os.environ)),
            "HOME": str(home), "XDG_CONFIG_HOME": str(root / "git-xdg"),
            "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
        }
        subprocess.run(["git", "init", "-q", str(checkout)], env=git_env, check=True)
        subprocess.run(
            ["git", "-C", str(checkout), "-c", "user.name=Ravi", "-c",
             "user.email=ravi@example.invalid", "commit", "--allow-empty", "-qm", "init"],
            env=git_env, check=True,
        )
        subprocess.run(["git", "-C", str(checkout), "config", "user.name", "Ravi"], env=git_env, check=True)

        fake_modules, fake_bin = root / "fake", root / "bin"
        fake_modules.mkdir()
        fake_bin.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_SOCKET_MODE + FAKE_WEB_CLIENT, encoding="utf-8")
        posts_log, reactions_log, codex_log = root / "posts.jsonl", root / "reactions.jsonl", root / "codex.jsonl"
        codex_script = fake_bin / "codex"
        codex_script.write_text(
            f"#!{sys.executable}\nimport json, os, re, stat, sys\nfrom pathlib import Path\n"
            'args = sys.argv[1:]\n'
            'if not (args[:1] == ["queue"] and "--resume" in args and "--thread" in args and "--message" in args and "-C" in args):\n'
            '    print(f"bad codex args: {args}", file=sys.stderr); raise SystemExit(2)\n'
            'thread = args[args.index("--thread") + 1]\n'
            'prompt = args[args.index("--message") + 1]\n'
            'cwd_arg = args[args.index("-C") + 1]\n'
            'match = re.search(r"in (\\S+\\.json)", prompt)\n'
            'if not match:\n'
            '    print(f"missing receipt path: {prompt}", file=sys.stderr); raise SystemExit(2)\n'
            'rpath = Path(match.group(1))\n'
            'if stat.S_IMODE(os.lstat(rpath).st_mode) != 0o600:\n'
            '    print("receipt file not 0600", file=sys.stderr); raise SystemExit(2)\n'
            'receipt = json.loads(rpath.read_text(encoding="utf-8"))\n'
            'rpath.unlink()\n'
            'with open(os.environ["FORGE_TEST_CODEX_LOG"], "a", encoding="utf-8") as fh:\n'
            '    fh.write(json.dumps({"thread": thread, "cwd": cwd_arg, "args": args, "receipt": receipt}) + "\\n")\n'
            'print(f"Resumed session {thread}")\n',
            encoding="utf-8",
        )
        codex_script.chmod(0o755)

        cfg = root / "cfg"
        (cfg / "forge").mkdir(mode=0o700, parents=True)
        cfg_path = cfg / "forge" / "slack.toml"
        cfg_path.write_text(
            'app_token = "xapp-hosts"\nbot_token = "xoxb-hosts"\nteam_id = "T1"\nuser_id = "U1"\n'
            'machine = "dev-box"\ncoordinator_name = "Atlas"\n\n[bots]\nB1 = "U1"\nB2 = "U2"\n\n'
            f'[projects.{json.dumps(str(checkout.resolve()))}]\nchannel = "C1"\n'
            'sessions = ["agy", "t3-agy", "t3-codex", "codex", "claude"]\n',
            encoding="utf-8",
        )
        cfg_path.chmod(0o600)
        pythonpath = os.pathsep.join((str(fake_modules), str(SOURCE), os.environ.get("PYTHONPATH", "")))

        def make_env(extra: dict[str, str] | None = None) -> dict[str, str]:
            return {
                **git_env, "XDG_CONFIG_HOME": str(cfg), "PYTHONPATH": pythonpath,
                "PATH": os.pathsep.join((str(fake_bin), os.environ.get("PATH", ""))),
                "FORGE_TEST_POSTS": str(posts_log), "FORGE_TEST_REACTIONS": str(reactions_log),
                "FORGE_TEST_BOT_TOKENS": json.dumps({"xoxb-hosts": "B1"}),
                "FORGE_TEST_CODEX_LOG": str(codex_log), **(extra or {}),
            }

        listener = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "listen"], cwd=checkout,
            env=make_env({"FORGE_TEST_APP_TOKEN": "xapp-hosts", "FORGE_TEST_ACKS": str(root / "acks.log"),
                          "FORGE_TEST_CLOSED": str(root / "closed.log")}),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        waiters: list[subprocess.Popen] = []
        try:
            assert _read_line(listener.stdout) == "READY"

            def send_event(event_id: str, session: str, ts: str, thread_ts: str):
                ev = {"type": "message", "channel": "C1", "user": "U2",
                      "text": f"<@U1> {session}: Check build on {session}", "ts": ts, "thread_ts": thread_ts}
                listener.stdin.write(json.dumps({"envelope_id": f"env-{event_id}",
                                                 "payload": {"team_id": "T1", "event_id": event_id, "event": ev}}) + "\n")
                listener.stdin.flush()

            def reply_and_check(session: str, host_env: dict[str, str], expected_host: str, receipt: dict):
                sender_to = f"<@{receipt['sender']}>"
                reply = subprocess.run(
                    [sys.executable, "-m", "forge.slack", "send", "--to", sender_to, "--session", session,
                     "--thread", receipt["thread_ts"], "--ack-ts", receipt["ts"], "--kind", "handoff",
                     f"Ready from {expected_host}."],
                    cwd=checkout, env=make_env(host_env), capture_output=True, text=True, timeout=5,
                )
                assert reply.returncode == 0, reply.stderr
                post = _read_posts(posts_log)[-1]
                assert post["thread_ts"] == receipt["thread_ts"]
                _assert_compact_blocks(
                    post, f"{sender_to} · *🤝 Handoff*\nReady from {expected_host}.",
                    f"⚒️ Symphony Forge · Atlas (Ravi · {session}) · {expected_host} · dev-box",
                )
                assert _active_reactions(reactions_log, receipt["ts"], bot_id="B1") == {"white_check_mark"}

            wait_hosts = [
                ("agy", {"ANTIGRAVITY_CONVERSATION_ID": "conv-agy"}, "Antigravity"),
                ("t3-agy", {"T3_ACP_MCP_NODE": "1", "ANTIGRAVITY_CONVERSATION_ID": "conv-t3"}, "T3 Code · Antigravity"),
                ("claude", {"CLAUDECODE": "1"}, "Claude Code"),
            ]
            for idx, (session, host_env, expected_host) in enumerate(wait_hosts, start=1):
                w = subprocess.Popen(
                    [sys.executable, "-m", "forge.slack", "wait", session], cwd=checkout,
                    env=make_env(host_env), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                waiters.append(w)
                assert _read_line(w.stderr) == f"Waiting for Slack messages on session {session}."
                root_ts, msg_ts = f"170000090{idx}.0001", f"170000090{idx}.0002"
                send_event(f"host-wait-{idx}", session, msg_ts, root_ts)
                out, err = w.communicate(timeout=5)
                assert w.returncode == 0, err
                receipt = json.loads(out)
                assert receipt["kind"] == "ask" and receipt["ts"] == msg_ts and receipt["thread_ts"] == root_ts
                _wait_until(lambda t=msg_ts: _active_reactions(reactions_log, t, bot_id="B1") == {"eyes"},
                            message=f"{session} wake did not add eyes")
                reply_and_check(session, host_env, expected_host, receipt)

            bind_hosts = [
                ("t3-codex", "22222222-2222-4222-8222-222222222222", {"T3_CODE_WORKSPACE": "1"}, "T3 Code · Codex"),
                ("codex", "33333333-3333-4333-8333-333333333333", {}, "Codex"),
            ]
            for idx, (session, thread_uuid, extra_env, expected_host) in enumerate(bind_hosts, start=1):
                host_env = {**extra_env, "CODEX_THREAD_ID": thread_uuid}
                bound = subprocess.run([sys.executable, "-m", "forge.slack", "bind", session],
                                       cwd=checkout, env=make_env(host_env), capture_output=True, text=True, timeout=5)
                assert bound.returncode == 0, bound.stderr
                root_ts, msg_ts = f"170000091{idx}.0001", f"170000091{idx}.0002"
                send_event(f"host-bind-{idx}", session, msg_ts, root_ts)
                _wait_until(lambda u=thread_uuid: codex_log.is_file() and u in codex_log.read_text(encoding="utf-8"),
                            message=f"{session} codex bind did not wake thread {thread_uuid}")
                codex_entries = [json.loads(line) for line in codex_log.read_text(encoding="utf-8").splitlines() if line]
                entry = next(row for row in codex_entries if row["thread"] == thread_uuid)
                assert entry["args"][0] == "queue" and "--resume" in entry["args"]
                assert Path(entry["cwd"]).resolve() == checkout.resolve()
                receipt = entry["receipt"]
                assert receipt["kind"] == "ask" and receipt["ts"] == msg_ts and receipt["thread_ts"] == root_ts
                assert receipt["sender"] == "U2"
                _wait_until(lambda t=msg_ts: _active_reactions(reactions_log, t, bot_id="B1") == {"eyes"},
                            message=f"{session} codex wake did not add eyes")
                reply_and_check(session, host_env, expected_host, receipt)
        finally:
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
            _stop_listener(listener, [])

    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    for host in (".claude", ".codex"):
        folder = client / host / "skills/forge"
        assert "](run-reference.md#slack-coordinator-setup)" in (folder / "SKILL.md").read_text(encoding="utf-8")
        run_ref = (folder / "run-reference.md").read_text(encoding="utf-8")
        for token in SLACK_GUIDE_TOKENS:
            assert token in run_ref, f"{host} run-reference.md missing {token!r}"
    manifest_proc = subprocess.run(
        [sys.executable, "-m", "forge.slack", "manifest"], cwd=client,
        env={**os.environ, "PYTHONPATH": str(SOURCE)}, capture_output=True, text=True, timeout=5,
    )
    assert manifest_proc.returncode == 0, manifest_proc.stderr
    assert "reactions:write" in json.loads(manifest_proc.stdout)["oauth_config"]["scopes"]["bot"]


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_4_bot_user_mention_routing():
    with tempfile.TemporaryDirectory(prefix="sux4-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        checkout = root / "project"
        git_env = {
            **_clean_env(dict(os.environ)),
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(root / "git-xdg"),
            "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        subprocess.run(["git", "init", "-q", str(checkout)], env=git_env, check=True)
        subprocess.run(
            ["git", "-C", str(checkout), "-c", "user.name=Ravi", "-c",
             "user.email=ravi@example.invalid", "commit", "--allow-empty", "-qm", "init"],
            env=git_env, check=True,
        )
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(
            FAKE_SOCKET_MODE + FAKE_WEB_CLIENT, encoding="utf-8",
        )
        reactions_log = root / "reactions.jsonl"
        pythonpath = os.pathsep.join((str(fake_modules), str(SOURCE), os.environ.get("PYTHONPATH", "")))
        bot_tokens = json.dumps({"xoxb-primary": "B1", "xoxb-secondary": "B1_VM"})
        bot_users = json.dumps({"xoxb-primary": "U_BOT1", "xoxb-secondary": "U_BOT2"})

        def write_cfg(
            cfg_dir: Path,
            *,
            app_token: str,
            bot_token: str,
            sessions: list[str],
            extra_top: str = "",
            extra_project: str = "",
        ) -> Path:
            forge_dir = cfg_dir / "forge"
            forge_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = forge_dir / "slack.toml"
            lines = [
                f"app_token = {json.dumps(app_token)}",
                f"bot_token = {json.dumps(bot_token)}",
                'team_id = "T1"',
                'user_id = "U1"',
            ]
            if extra_top:
                lines.append(extra_top)
            lines.extend([
                "",
                "[bots]",
                'B1 = "U1"',
                'B1_VM = "U1"',
                'B2 = "U2"',
                "",
                f"[projects.{json.dumps(str(checkout.resolve()))}]",
                'channel = "C1"',
                f"sessions = {json.dumps(sessions)}",
            ])
            if extra_project:
                lines.append(extra_project)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            path.chmod(0o600)
            return path

        # 1. Invalid optional bot_user_id in slack.toml is refused cleanly.
        for bad_line in ('bot_user_id = "B1"', "bot_user_id = 123"):
            bad_cfg = root / f"bad-{abs(hash(bad_line))}"
            write_cfg(
                bad_cfg, app_token="xapp-bad", bot_token="xoxb-primary",
                sessions=["main"], extra_top=bad_line,
            )
            refused = subprocess.run(
                [sys.executable, "-m", "forge.slack", "send", "Should fail."],
                cwd=checkout,
                env={**git_env, "XDG_CONFIG_HOME": str(bad_cfg), "PYTHONPATH": pythonpath},
                capture_output=True, text=True, timeout=5,
            )
            assert refused.returncode == 1
            assert "Set a valid bot_user_id in slack.toml." in refused.stderr

        primary_cfg = root / "primary-cfg"
        secondary_cfg = root / "secondary-cfg"
        write_cfg(
            primary_cfg, app_token="xapp-primary", bot_token="xoxb-primary",
            sessions=["main", "ui"], extra_project="main = true",
        )
        write_cfg(
            secondary_cfg, app_token="xapp-secondary", bot_token="xoxb-secondary",
            sessions=["vm-main"], extra_project="main = false",
        )

        def make_env(cfg_dir: Path, **extra: str) -> dict[str, str]:
            return {
                **git_env,
                "XDG_CONFIG_HOME": str(cfg_dir),
                "PYTHONPATH": pythonpath,
                "FORGE_TEST_REACTIONS": str(reactions_log),
                "FORGE_TEST_BOT_TOKENS": bot_tokens,
                "FORGE_TEST_BOT_USERS": bot_users,
                **extra,
            }

        listeners: list[tuple[subprocess.Popen, list]] = []
        waiters: list[subprocess.Popen] = []

        def start_listener(label: str, cfg_dir: Path, app_token: str, **extra: str):
            ack_log = root / f"acks-{label}.log"
            closed_log = root / f"closed-{label}.log"
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "listen"],
                cwd=checkout,
                env=make_env(
                    cfg_dir,
                    FORGE_TEST_APP_TOKEN=app_token,
                    FORGE_TEST_ACKS=str(ack_log),
                    FORGE_TEST_CLOSED=str(closed_log),
                    **extra,
                ),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            stderr_lines: list[str] = []
            stderr_lock = threading.Lock()

            def read_err():
                for line in proc.stderr:
                    with stderr_lock:
                        stderr_lines.append(line)

            err_thread = threading.Thread(target=read_err)
            err_thread.start()
            listeners.append((proc, [err_thread]))
            assert _read_line(proc.stdout) == "READY"
            return proc, ack_log, stderr_lines, stderr_lock

        def arm_wait(cfg_dir: Path, session: str) -> subprocess.Popen:
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", session],
                cwd=checkout, env=make_env(cfg_dir),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(proc)
            assert _read_line(proc.stderr) == f"Waiting for Slack messages on session {session}."
            return proc

        def send_event(
            proc, event_id: str, *, text: str, ts: str,
            user: str | None = "U2", bot: str | None = None, team_id: str = "T1",
        ):
            ev = {"type": "message", "channel": "C1", "text": text, "ts": ts, "thread_ts": ts}
            if bot is not None:
                ev["bot_id"] = bot
                ev["subtype"] = "bot_message"
            elif user is not None:
                ev["user"] = user
            payload = {"team_id": team_id, "event_id": event_id, "event": ev}
            proc.stdin.write(json.dumps({"envelope_id": f"env-{event_id}", "payload": payload}) + "\n")
            proc.stdin.flush()

        try:
            primary, ack_primary, _, _ = start_listener("primary", primary_cfg, "xapp-primary")
            secondary, ack_secondary, _, _ = start_listener("secondary", secondary_cfg, "xapp-secondary")

            # 2. Human-to-bot mention (<@U_BOT1>) wakes main (both teammate U2 and owner U1).
            main_w = arm_wait(primary_cfg, "main")
            send_event(primary, "human-bot-teammate", text="<@U_BOT1> check the PR", ts="1700001000.0001", user="U2")
            out, err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err
            receipt = json.loads(out)
            assert receipt["event_id"] == "human-bot-teammate"
            assert receipt["sender"] == "U2"
            assert receipt["kind"] == "ask"
            _wait_until(
                lambda: _active_reactions(reactions_log, "1700001000.0001", bot_id="B1") == {"eyes"},
                message="human-to-bot mention did not add eyes",
            )

            main_w = arm_wait(primary_cfg, "main")
            send_event(primary, "human-bot-owner", text="<@U_BOT1> run checks", ts="1700001000.0002", user="U1")
            out, err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "human-bot-owner"

            # 3. Bot-to-bot mention from listed Forge bot B2 wakes main.
            main_w = arm_wait(primary_cfg, "main")
            send_event(
                primary, "bot-to-bot",
                text="<@U_BOT1>\nFrom U2 ops\n[ask] Ready to review?",
                ts="1700001000.0003", bot="B2",
            )
            out, err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err
            receipt = json.loads(out)
            assert receipt["event_id"] == "bot-to-bot"
            assert receipt["sender"] == "U2"
            assert receipt["sender_session"] == "ops"
            assert receipt["kind"] == "ask"
            _wait_until(
                lambda: _active_reactions(reactions_log, "1700001000.0003", bot_id="B1") == {"eyes"},
                message="bot-to-bot mention did not add eyes",
            )

            # 4. Session targeting on bot mention (<@U_BOT1> ui:) wakes only ui for human and bot.
            main_w = arm_wait(primary_cfg, "main")
            ui_w = arm_wait(primary_cfg, "ui")
            send_event(primary, "human-bot-ui", text="<@U_BOT1> ui: check spacing", ts="1700001000.0004", user="U2")
            out, err = ui_w.communicate(timeout=5)
            assert ui_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "human-bot-ui"
            assert main_w.poll() is None, "main must stay idle when ui session is targeted"

            ui_w = arm_wait(primary_cfg, "ui")
            send_event(
                primary, "bot-to-bot-ui",
                text="<@U_BOT1> ui:\nFrom U2 ops\n[handoff] UI ready.",
                ts="1700001000.0005", bot="B2",
            )
            out, err = ui_w.communicate(timeout=5)
            assert ui_w.returncode == 0, err
            receipt = json.loads(out)
            assert receipt["event_id"] == "bot-to-bot-ui"
            assert receipt["kind"] == "handoff"
            assert main_w.poll() is None, "main must stay idle on bot-to-bot ui mention"

            # 5. Self-loop prevention and unknown-bot / unlisted-human / wrong-team refusal.
            ui_w = arm_wait(primary_cfg, "ui")
            refused_ts = [
                "1700001000.0010", "1700001000.0011", "1700001000.0012",
                "1700001000.0013", "1700001000.0014", "1700001000.0015", "1700001000.0016",
            ]
            send_event(primary, "self-bare", text="<@U_BOT1>\nFrom U1 main\n[ask] self bare", ts=refused_ts[0], bot="B1")
            send_event(primary, "self-explicit", text="<@U_BOT1> main:\nFrom U1 main\n[ask] self exp", ts=refused_ts[1], bot="B1")
            send_event(primary, "self-user", text="<@U1> main:\nFrom U1 main\n[ask] self user", ts=refused_ts[2], bot="B1")
            send_event(primary, "bot-as-human", text="<@U_BOT1> synthetic", ts=refused_ts[3], user="U_BOT1")
            send_event(primary, "unknown-bot", text="<@U_BOT1>\nFrom U2 ops\n[ask] rogue", ts=refused_ts[4], bot="B_ROGUE")
            send_event(primary, "unlisted-human", text="<@U_BOT1> stranger", ts=refused_ts[5], user="U_STRANGER")
            send_event(primary, "wrong-team", text="<@U_BOT1> wrong team", ts=refused_ts[6], user="U2", team_id="T_OTHER")
            _wait_until(
                lambda: "env-wrong-team" in ack_primary.read_text(encoding="utf-8"),
                message="refused events were not acknowledged",
            )
            assert main_w.poll() is None, "refused/self-loop events must not wake main"
            assert ui_w.poll() is None, "refused/self-loop events must not wake ui"
            for ts in refused_ts:
                assert _active_reactions(reactions_log, ts, bot_id="B1") == set()

            # Cross-session handoff from own bot B1 main -> ui still works without waking main.
            send_event(
                primary, "own-bot-cross-session",
                text="<@U_BOT1> ui:\nFrom U1 main\n[handoff] Passing to sibling.",
                ts="1700001000.0017", bot="B1",
            )
            out, err = ui_w.communicate(timeout=5)
            assert ui_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "own-bot-cross-session"
            assert main_w.poll() is None

            # 6. Multi-machine main=false guard + unrelated-bot rejection + person mention alongside auth.test:
            #    bare <@U_BOT2> is ignored on both primary (wrong bot) and secondary (main=false),
            #    <@U_BOT2> main: is ignored on primary (wrong bot even for an existing session),
            #    while <@U1> still wakes primary after successful auth.test resolution,
            #    and <@U_BOT2> vm-main: wakes secondary only.
            secondary_w = arm_wait(secondary_cfg, "vm-main")
            bare_sec_ts = "1700001000.0020"
            for proc in (primary, secondary):
                send_event(proc, "bare-bot-secondary", text="<@U_BOT2> run on secondary", ts=bare_sec_ts, user="U2")
            wrong_bot_session_ts = "1700001000.0022"
            send_event(primary, "wrong-bot-valid-session", text="<@U_BOT2> main: wrong bot valid session", ts=wrong_bot_session_ts, user="U2")
            _wait_until(
                lambda: ack_secondary.is_file() and "env-bare-bot-secondary" in ack_secondary.read_text(encoding="utf-8"),
                message="secondary did not ack bare bot mention",
            )
            _wait_until(
                lambda: "env-wrong-bot-valid-session" in ack_primary.read_text(encoding="utf-8"),
                message="primary did not ack unrelated bot mentions",
            )
            assert secondary_w.poll() is None, "main=false secondary must ignore bare <@bot_user_id> mention"
            assert main_w.poll() is None, "primary must ignore unrelated bot mentions (bare or configured session)"
            assert _active_reactions(reactions_log, bare_sec_ts, bot_id="B1_VM") == set()
            assert _active_reactions(reactions_log, bare_sec_ts, bot_id="B1") == set()
            assert _active_reactions(reactions_log, wrong_bot_session_ts, bot_id="B1") == set()

            person_ts = "1700001000.0023"
            send_event(primary, "person-after-auth-test", text="<@U1> wake primary by person id", ts=person_ts, user="U2")
            out, err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "person-after-auth-test"
            _wait_until(
                lambda: _active_reactions(reactions_log, person_ts, bot_id="B1") == {"eyes"},
                message="primary did not add eyes on person mention after successful auth.test",
            )

            main_w = arm_wait(primary_cfg, "main")
            vm_bot_ts = "1700001000.0021"
            for proc in (primary, secondary):
                send_event(proc, "explicit-bot-vm", text="<@U_BOT2> vm-main: run Linux build", ts=vm_bot_ts, user="U2")
            out, err = secondary_w.communicate(timeout=5)
            assert secondary_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "explicit-bot-vm"
            assert main_w.poll() is None, "primary must ignore secondary bot mention"
            _wait_until(
                lambda: _active_reactions(reactions_log, vm_bot_ts, bot_id="B1_VM") == {"eyes"},
                message="secondary did not add eyes on explicit bot-session mention",
            )
            assert _active_reactions(reactions_log, vm_bot_ts, bot_id="B1") == set()

            # 7. Optional bot_user_id in slack.toml works even when auth.test fails;
            #    missing bot_user_id with failing auth.test warns cleanly and still wakes on <@user_id>.
            main_w.terminate()
            main_w.wait(timeout=5)
            for proc, ths in listeners:
                _stop_listener(proc, ths)
            listeners.clear()

            explicit_cfg = root / "explicit-cfg"
            write_cfg(
                explicit_cfg, app_token="xapp-explicit", bot_token="xoxb-primary",
                sessions=["main"], extra_top='bot_user_id = "U_EXPLICIT"',
            )
            explicit_l, _, _, _ = start_listener(
                "explicit", explicit_cfg, "xapp-explicit",
                FORGE_TEST_AUTH_ERROR="invalid_auth",
            )
            exp_w = arm_wait(explicit_cfg, "main")
            send_event(explicit_l, "explicit-bot-id", text="<@U_EXPLICIT> configured directly", ts="1700001000.0030", user="U2")
            out, err = exp_w.communicate(timeout=5)
            assert exp_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "explicit-bot-id"

            fallback_l, _, fb_err, fb_lock = start_listener(
                "fallback", primary_cfg, "xapp-primary",
                FORGE_TEST_AUTH_ERROR="network",
            )
            fb_w = arm_wait(primary_cfg, "main")
            send_event(fallback_l, "fallback-user-id", text="<@U1> user id still works", ts="1700001000.0031", user="U2")
            out, err = fb_w.communicate(timeout=5)
            assert fb_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "fallback-user-id"
            _wait_until(
                lambda: "auth.test" in "".join(fb_err),
                message="auth.test failure warning was not logged",
            )
            with fb_lock:
                fb_logged = "".join(fb_err)
            assert "xoxb-primary" not in fb_logged
        finally:
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
            for proc, ths in listeners:
                _stop_listener(proc, ths)
