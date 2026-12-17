"""Prove Slack flattened bot envelopes, leading-mention wake, and default fyi send kind.

Test-audit:
1. Protect three runtime contracts in `slack_transport`, `slack_format`, `slack_post`, and synced
   guides: (a) bot-to-bot delivery parses both multi-line and Slack-flattened single-line Block Kit
   fallback envelopes while rejecting unauthorized or malformed ones; (b) human messages starting
   with another user/bot mention still wake our primary main session when our user or bot ID is
   mentioned later, while preserving thread-handoff clearing when neither is mentioned; (c)
   `forge-slack send` without `--kind` defaults to `fyi` (Heads up) even when addressed with `--to`,
   reserving `ask` (Question) for explicit `--kind ask` or leading `[ask]`, with synced guides
   delivered to both new (`forge init`) and upgraded (`forge sync`) repos.
2. Dropping `_parse_bot_envelope` flattened matching, returning early on `target not in targets`
   before checking `HUMAN_MENTION`, reverting `normalize_kind` to default `"ask"` when addressed,
   dropping `[ask]` prefix handling in `_resolve_send_kind`, or omitting the `run-reference.md`
   template update fails the corresponding end-to-end test.
3. New; closest `tests/test_slack_ux.py::test_4_bot_user_mention_routing`,
   `tests/test_slack_zero_miss.py::test_1_mid_message_mentions_wake_main_while_preserving_precedence`,
   and `tests/test_slack_ux.py::test_1_slack_send_formats_compact_cards_and_signature` /
   `test_3_all_hosts_round_trip_and_new_client_skill_delivery`; none of those tests exercise
   Slack-flattened single-line bot envelopes, leading other-mention human wakes, `[ask]` prefix
   sending, or `forge sync` upgrading stale `run-reference.md` guides.
4. No test-only production seam; exercises real `forge-slack listen`, `forge-slack wait`,
   `forge-slack send`, `forge init`, and `forge sync` with only the existing fake Slack SDK edge.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

import pytest

from test_setup import _fresh_client
from test_slack_post import FAKE_WEB_CLIENT, _read_posts
from test_slack_ux import _assert_compact_blocks, _clean_env, _write_ux_config
from test_slack_wake import SOURCE, _read_line, _stop_listener, _wait_until
from test_slack_zero_miss import (
    FAKE_ZERO_MISS_SDK,
    _init_repo,
    _read_jsonl,
    _send_human,
    _start_zm_listener,
    _write_cfg,
)

STORY = "slack-bot-delivery-and-default-kind"


def _send_bot(
    proc: subprocess.Popen,
    event_id: str,
    *,
    text: str,
    ts: str,
    bot_id: str = "B2",
    channel: str = "C1",
    thread_ts: str | None = None,
) -> None:
    ev: dict[str, object] = {
        "type": "message",
        "subtype": "bot_message",
        "channel": channel,
        "bot_id": bot_id,
        "text": text,
        "ts": ts,
    }
    if thread_ts is not None:
        ev["thread_ts"] = thread_ts
    payload = {"team_id": "T1", "event_id": event_id, "event": ev}
    assert proc.stdin is not None
    proc.stdin.write(json.dumps({"envelope_id": f"env-{event_id}", "payload": payload}) + "\n")
    proc.stdin.flush()


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_1_flattened_and_multiline_bot_envelopes_deliver_reliably():
    with tempfile.TemporaryDirectory(prefix="sfe1-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        checkout = _init_repo(root / "project")
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_ZERO_MISS_SDK, encoding="utf-8")
        reactions_log = root / "reactions.jsonl"

        cfg = root / "cfg"
        _write_cfg(
            cfg, [(checkout, "C1", ["main", "ui"], True)],
            user_id="U1", bot_user_id="UBOT1", bot_token="xoxb-prim",
        )
        client_env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(cfg),
            "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        }
        waiters: list[subprocess.Popen] = []

        def arm_wait(session: str) -> subprocess.Popen:
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", session],
                cwd=checkout, env=client_env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(proc)
            assert _read_line(proc.stderr) == f"Waiting for Slack messages on session {session}."
            return proc

        listener, _, _, _, _, threads = _start_zm_listener(
            root, "prim", home, checkout, cfg, fake_modules,
            reactions_log=reactions_log, bot_user_id="UBOT1",
        )
        try:
            # 1. Slack-flattened single-line bare bot mention delivers to main with parsed kind and eyes.
            main_w = arm_wait("main")
            ui_w = arm_wait("ui")
            ts_flat_bare = "1700002001.000100"
            _send_bot(
                listener, "flat-bare",
                text="<@UBOT1> From U2 ops [fyi] Flattened bare bot message",
                ts=ts_flat_bare, bot_id="B2",
            )
            out, err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err
            bare_receipt = json.loads(out)
            assert bare_receipt["event_id"] == "flat-bare"
            assert bare_receipt["sender"] == "U2"
            assert bare_receipt["sender_session"] == "ops"
            assert bare_receipt["kind"] == "fyi"
            _wait_until(lambda: any(
                r["timestamp"] == ts_flat_bare and r["name"] == "eyes"
                for r in _read_jsonl(reactions_log)
            ))

            # 2. Slack-flattened single-line session mention delivers to ui only (not main).
            main_w = arm_wait("main")
            _send_bot(
                listener, "flat-ui",
                text="<@UBOT1> ui: From U2 ops [handoff] Flattened session bot message",
                ts="1700002001.000200", bot_id="B2",
            )
            out_ui, err_ui = ui_w.communicate(timeout=5)
            assert ui_w.returncode == 0, err_ui
            ui_receipt = json.loads(out_ui)
            assert ui_receipt["event_id"] == "flat-ui"
            assert ui_receipt["kind"] == "handoff"
            assert main_w.poll() is None

            # 3. Slack-flattened single-line forge-all broadcast wakes both main and ui.
            ui_w = arm_wait("ui")
            _send_bot(
                listener, "flat-all",
                text="forge-all From U2 ops [fyi] Flattened broadcast",
                ts="1700002001.000300", bot_id="B2",
            )
            out_m, err_m = main_w.communicate(timeout=5)
            out_u, err_u = ui_w.communicate(timeout=5)
            assert main_w.returncode == 0, err_m
            assert ui_w.returncode == 0, err_u
            assert json.loads(out_m)["event_id"] == "flat-all"
            assert json.loads(out_u)["event_id"] == "flat-all"

            # 4. Unauthorized/malformed flattened envelopes are ignored; multi-line still delivers.
            main_w = arm_wait("main")
            _send_bot(
                listener, "flat-rogue",
                text="<@UBOT1> From U2 ops [ask] Rogue bot",
                ts="1700002001.000400", bot_id="B_ROGUE",
            )
            _send_bot(
                listener, "flat-spoof",
                text="<@UBOT1> From U1 main [ask] Mismatched owner",
                ts="1700002001.000500", bot_id="B2",
            )
            _send_bot(
                listener, "flat-malformed",
                text="<@UBOT1> extra From U2 ops [ask] Malformed header",
                ts="1700002001.000600", bot_id="B2",
            )
            _send_bot(
                listener, "multiline-ok",
                text="<@UBOT1>\nFrom U2 ops\n[ask] Multi-line still works",
                ts="1700002001.000700", bot_id="B2",
            )
            out_ml, err_ml = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err_ml
            ml_receipt = json.loads(out_ml)
            assert ml_receipt["event_id"] == "multiline-ok"
            assert ml_receipt["kind"] == "ask"
        finally:
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            _stop_listener(listener, threads)


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_2_human_messages_leading_with_another_mention_wake_later_our_mention():
    with tempfile.TemporaryDirectory(prefix="sfe2-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        checkout = _init_repo(root / "project")
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_ZERO_MISS_SDK, encoding="utf-8")
        reactions_log = root / "reactions.jsonl"

        primary_cfg = root / "cfg-primary"
        secondary_cfg = root / "cfg-secondary"
        _write_cfg(
            primary_cfg, [(checkout, "C1", ["main", "ui"], True)],
            user_id="U1", bot_user_id="UBOT1", bot_token="xoxb-prim",
        )
        _write_cfg(
            secondary_cfg, [(checkout, "C1", ["vm-main"], False)],
            user_id="U1", bot_user_id="UBOT2", bot_token="xoxb-sec",
        )

        def client_env(cfg_root: Path) -> dict[str, str]:
            return {
                **os.environ,
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(cfg_root),
                "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
            }

        waiters: list[subprocess.Popen] = []

        def arm_wait(cfg_root: Path, session: str) -> subprocess.Popen:
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", session],
                cwd=checkout, env=client_env(cfg_root),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(proc)
            assert _read_line(proc.stderr) == f"Waiting for Slack messages on session {session}."
            return proc

        prim, _, _, _, _, prim_threads = _start_zm_listener(
            root, "prim", home, checkout, primary_cfg, fake_modules,
            reactions_log=reactions_log, bot_user_id="UBOT1",
        )
        sec, _, _, _, _, sec_threads = _start_zm_listener(
            root, "sec", home, checkout, secondary_cfg, fake_modules,
            reactions_log=reactions_log, bot_user_id="UBOT2",
        )
        try:
            # 1. Human starts with another user mention and mentions our bot ID later -> wakes primary main.
            main_w = arm_wait(primary_cfg, "main")
            sec_w = arm_wait(secondary_cfg, "vm-main")
            ts_lead_other_bot = "1700003001.000100"
            for proc in (prim, sec):
                _send_human(
                    proc, "lead-other-mid-bot",
                    text="<@U2> <@UBOT1> please review this PR together",
                    ts=ts_lead_other_bot, user="U3",
                )
            out, err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "lead-other-mid-bot"
            _wait_until(lambda: any(
                r["timestamp"] == ts_lead_other_bot and r["name"] == "eyes" and r["token"] == "xoxb-prim"
                for r in _read_jsonl(reactions_log)
            ))
            # Secondary (main=false) ignores bare/mid-message mention (proven by explicit barrier).
            _send_human(sec, "sec-barrier", text="<@U1> vm-main: barrier", ts="1700003001.000200", user="U3")
            sec_out, sec_err = sec_w.communicate(timeout=5)
            assert sec_w.returncode == 0, sec_err
            assert json.loads(sec_out)["event_id"] == "sec-barrier"

            # 2. Human starts with another bot mention and mentions our user ID later -> wakes primary main.
            main_w = arm_wait(primary_cfg, "main")
            _send_human(
                prim, "lead-bot-mid-user",
                text="<@UBOT2> can you coordinate with <@U1> on deploy?",
                ts="1700003002.000100", user="U3",
            )
            out2, err2 = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err2
            assert json.loads(out2)["event_id"] == "lead-bot-mid-user"

            # 3. Leading mention of another user WITHOUT mentioning our user or bot ID still clears tracking.
            main_w = arm_wait(primary_cfg, "main")
            t_ho = "1700003003.000100"
            _send_human(prim, "ho-start", text="<@U1> start thread", ts=t_ho, user="U3")
            assert json.loads(main_w.communicate(timeout=5)[0])["event_id"] == "ho-start"

            main_w = arm_wait(primary_cfg, "main")
            _send_human(prim, "ho-other", text="<@U2> please take this over", ts="1700003003.000200", user="U3", thread_ts=t_ho)
            _send_human(prim, "ho-untagged", text="logs attached", ts="1700003003.000300", user="U3", thread_ts=t_ho)
            _send_human(prim, "ho-barrier", text="<@U1> barrier", ts="1700003003.000400", user="U3")
            ho_out, ho_err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, ho_err
            assert json.loads(ho_out)["event_id"] == "ho-barrier"
        finally:
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            _stop_listener(prim, prim_threads)
            _stop_listener(sec, sec_threads)


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_3_send_defaults_to_fyi_and_syncs_guides_for_new_and_upgraded_repos(repo, gh, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    checkout = _init_repo(tmp_path / "project")
    fake_modules = tmp_path / "fake"
    fake_modules.mkdir()
    (fake_modules / "sitecustomize.py").write_text(FAKE_WEB_CLIENT, encoding="utf-8")
    posts_log = tmp_path / "posts.jsonl"
    cfg = tmp_path / "cfg"
    _write_ux_config(cfg, checkout=checkout)
    short_host = socket.gethostname().split(".", 1)[0].strip()

    env_map = _clean_env(dict(os.environ))
    env_map.update({
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(cfg),
        "PYTHONPATH": os.pathsep.join((str(fake_modules), str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        "FORGE_TEST_POSTS": str(posts_log),
        "FORGE_TEST_BOT_TOKENS": json.dumps({"xoxb-1": "B1"}),
    })

    def run_send(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "forge.slack", "send", *args],
            cwd=checkout, env=env_map, capture_output=True, text=True, timeout=5,
        )

    # 1. Addressed sends without --kind default to fyi (Heads up).
    res_sess = run_send("--to", "<@U2> ui:", "Ready for review.")
    assert res_sess.returncode == 0, res_sess.stderr
    assert json.loads(res_sess.stdout)["kind"] == "fyi"

    res_all = run_send("--to", "forge-all", "Main updated.")
    assert res_all.returncode == 0, res_all.stderr
    assert json.loads(res_all.stdout)["kind"] == "fyi"

    # 2. Explicit --kind ask and leading [ask] prefix produce ask (Question).
    res_flag = run_send("--to", "<@U2> ui:", "--kind", "ask", "Can you review?")
    assert res_flag.returncode == 0, res_flag.stderr
    assert json.loads(res_flag.stdout)["kind"] == "ask"

    res_prefix = run_send("--to", "<@U2> ui:", "[ask] Can you check CI?")
    assert res_prefix.returncode == 0, res_prefix.stderr
    assert json.loads(res_prefix.stdout)["kind"] == "ask"

    posts = _read_posts(posts_log)
    assert len(posts) == 4
    sig = f"⚒️ Symphony Forge · Forge Test (main) · {short_host}"
    assert posts[0]["text"] == "<@U2> ui:\nFrom U1 main\n[fyi] Ready for review."
    _assert_compact_blocks(posts[0], "<@U2> (ui) · *💬 Heads up*\nReady for review.", sig)
    assert posts[1]["text"] == "forge-all\nFrom U1 main\n[fyi] Main updated."
    _assert_compact_blocks(posts[1], "forge-all · *💬 Heads up*\nMain updated.", sig)
    assert posts[2]["text"] == "<@U2> ui:\nFrom U1 main\n[ask] Can you review?"
    _assert_compact_blocks(posts[2], "<@U2> (ui) · *❓ Question*\nCan you review?", sig)
    assert posts[3]["text"] == "<@U2> ui:\nFrom U1 main\n[ask] Can you check CI?"
    _assert_compact_blocks(posts[3], "<@U2> (ui) · *❓ Question*\nCan you check CI?", sig)

    # 3. New repo (forge init) and upgraded repo (forge sync) both get the synced guide wording.
    expected_tokens = (
        "`fyi` (default for `forge-slack send`, including addressed `--to` messages)",
        "`ask` (pass explicit `--kind ask` or start the message with `[ask]`)",
        "Slack-flattened single-line Block Kit fallback envelopes",
        "even when a human message begins with another user or bot mention",
    )
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    for host in (".claude", ".codex"):
        run_ref = (client / host / "skills/forge/run-reference.md").read_text(encoding="utf-8")
        for token in expected_tokens:
            assert token in run_ref, f"new repo {host} run-reference.md missing {token!r}"
        # Simulate an older repo with pre-fix wording, then upgrade via `forge sync`.
        (client / host / "skills/forge/run-reference.md").write_text(
            "`ask` (default when `--to` is set)\n", encoding="utf-8",
        )
    subprocess.run(["git", "-C", str(client), "checkout", "-qb", "upgrade-sync"], check=True)
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    for host in (".claude", ".codex"):
        run_ref = (client / host / "skills/forge/run-reference.md").read_text(encoding="utf-8")
        for token in expected_tokens:
            assert token in run_ref, f"upgraded repo {host} run-reference.md missing {token!r}"
