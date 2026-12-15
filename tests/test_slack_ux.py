"""Prove compact Slack message formatting, intent tags, host detection, naming and claim cards."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

import pytest

from test_close import env  # noqa: F401 -- pytest fixture
from test_slack_post import FAKE_WEB_CLIENT, STORY_ASSIGNED, _read_posts
from test_slack_wake import SOURCE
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
    #    hostname fallback, plain terminal (host omitted), default kinds.
    _write_ux_config(cfg, checkout=checkout)
    short_host = socket.gethostname().split(".", 1)[0].strip()

    res_addr = run_send("--to", "<@U2> ui:", "--session", "main", "Can you review the button spacing?")
    assert res_addr.returncode == 0, res_addr.stderr
    assert json.loads(res_addr.stdout)["kind"] == "ask"

    res_unaddr = run_send("Release notes are staged.")
    assert res_unaddr.returncode == 0, res_unaddr.stderr
    assert json.loads(res_unaddr.stdout)["kind"] == "fyi"

    posts = _read_posts(posts_log)
    assert len(posts) == 2
    assert posts[0]["text"] == "<@U2> ui:\nFrom U1 main\n[ask] Can you review the button spacing?"
    _assert_compact_blocks(
        posts[0],
        "<@U2> (ui) · *❓ Question*\nCan you review the button spacing?",
        f"⚒️ Symphony Forge · U1 (main) · {short_host}",
    )

    assert posts[1]["text"] == "[fyi] Release notes are staged."
    _assert_compact_blocks(
        posts[1],
        "*💬 Heads up*\nRelease notes are staged.",
        f"⚒️ Symphony Forge · U1 (main) · {short_host}",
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
        expected_sig = f"⚒️ Symphony Forge · Ravi (main) · {short_host}"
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
        f"⚒️ Symphony Forge · Ravi (main) · {short_host}",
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
    assert post_session["text"] == "<@U2> ui:\nFrom U1 ui\n[ask] Using per-session name."
    _assert_compact_blocks(
        post_session,
        "<@U2> (ui) · *❓ Question*\nUsing per-session name.",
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
    assert claimed[0]["text"] == "[claimed] Claimed UXCL/SAVE on task/UXCL-SAVE by Ravi — dibs locked in Git."
    _assert_compact_blocks(
        claimed[0],
        "*🔨 Claimed*\nClaimed UXCL/SAVE on task/UXCL-SAVE by Ravi — dibs locked in Git.",
        "⚒️ Symphony Forge · ForgeBot (Ravi · main) · Antigravity · claim-box · UXCL/SAVE",
    )
