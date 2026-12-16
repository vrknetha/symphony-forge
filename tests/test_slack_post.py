"""Prove Slack sends, threaded replies, broadcast without self-wake, assignment refusals and Git claim notices."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

from conftest import Repo
from test_close import env  # noqa: F401 -- pytest fixture
from test_slack_wake import (
    FAKE_SOCKET_MODE,
    SOURCE,
    _read_line,
    _stop_listener,
    _wait_until,
)
from test_story import approved_constitution, claude_plan, hook, ready, worktree

STORY = "FORGE-SLACK-1"

FAKE_WEB_CLIENT = '''
import fcntl as _fcntl
import http.client as _http_client
import json as _json
import os as _os
from pathlib import Path as _Path
import slack_sdk as _slack_sdk
from slack_sdk.errors import SlackApiError as _SlackApiError


class FakeWebClient:
    def __init__(self, *, token, logger=None, **kwargs):
        self.token = token
        self.timeout = kwargs.get("timeout")

    def _bot_id(self):
        bot_map = _json.loads(_os.environ.get("FORGE_TEST_BOT_TOKENS", "{}"))
        return bot_map.get(self.token, "B1")

    def auth_test(self, **kwargs):
        err = _os.environ.get("FORGE_TEST_AUTH_ERROR")
        if err:
            if err == "network":
                raise OSError("temporary auth outage")
            raise _SlackApiError(f"Slack error: {err}", {"ok": False, "error": err})
        user_map = _json.loads(_os.environ.get("FORGE_TEST_BOT_USERS", "{}"))
        user_id = user_map.get(self.token)
        if user_id:
            return {"ok": True, "user_id": user_id, "bot_id": self._bot_id()}
        return {"ok": True, "bot_id": self._bot_id()}

    def _reaction_error(self):
        err = _os.environ.get("FORGE_TEST_REACTION_ERROR")
        if not err:
            return
        if err == "incomplete_read":
            raise _http_client.IncompleteRead(b"partial")
        if err == "network":
            raise OSError("temporary reaction outage")
        raise _SlackApiError(f"Slack error: {err}", {"ok": False, "error": err})

    def _mutate_reaction(self, op, *, channel, timestamp, name):
        calls_env = _os.environ.get("FORGE_TEST_REACTION_CALLS")
        if calls_env:
            with _Path(calls_env).open("a", encoding="utf-8") as handle:
                handle.write(_json.dumps({
                    "op": op, "name": name, "timeout": self.timeout,
                }) + "\\n")
        self._reaction_error()
        log_env = _os.environ.get("FORGE_TEST_REACTIONS")
        if not log_env:
            if op == "remove":
                raise _SlackApiError("Slack error: no_reaction", {"ok": False, "error": "no_reaction"})
            return {"ok": True}
        log_path = _Path(log_env)
        lock_path = log_path.with_suffix(log_path.suffix + ".lock")
        bot_id = self._bot_id()
        with lock_path.open("a+b") as lock_file:
            _fcntl.flock(lock_file, _fcntl.LOCK_EX)
            active = set()
            if log_path.exists():
                for raw in log_path.read_text(encoding="utf-8").splitlines():
                    if not raw:
                        continue
                    rec = _json.loads(raw)
                    key = (rec["bot_id"], rec["channel"], rec["timestamp"], rec["name"])
                    if rec["op"] == "add":
                        active.add(key)
                    elif rec["op"] == "remove":
                        active.discard(key)
            key = (bot_id, channel, timestamp, name)
            if op == "add":
                if key in active:
                    raise _SlackApiError(
                        "Slack error: already_reacted",
                        {"ok": False, "error": "already_reacted"},
                    )
            else:
                if key not in active:
                    raise _SlackApiError(
                        "Slack error: no_reaction",
                        {"ok": False, "error": "no_reaction"},
                    )
            entry = {
                "op": op,
                "bot_id": bot_id,
                "channel": channel,
                "timestamp": timestamp,
                "name": name,
            }
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(_json.dumps(entry) + "\\n")
        return {"ok": True}

    def reactions_add(self, *, channel, timestamp, name, **kwargs):
        return self._mutate_reaction("add", channel=channel, timestamp=timestamp, name=name)

    def reactions_remove(self, *, channel, timestamp, name, **kwargs):
        return self._mutate_reaction("remove", channel=channel, timestamp=timestamp, name=name)

    def chat_postMessage(self, *, channel, text, thread_ts=None, blocks=None, **kwargs):
        if _os.environ.get("FORGE_TEST_SLACK_OFFLINE"):
            raise OSError("temporary network outage")
        fail_code = _os.environ.get("FORGE_TEST_SLACK_FAIL")
        if fail_code:
            raise _SlackApiError(
                f"Slack error: {fail_code}",
                {"ok": False, "error": fail_code},
            )
        bad_ok = _os.environ.get("FORGE_TEST_SLACK_BAD_OK")
        if bad_ok:
            return {"ok": False, "error": bad_ok}
        log_path = _Path(_os.environ["FORGE_TEST_POSTS"])
        existing = log_path.read_text(encoding="utf-8").splitlines() if log_path.exists() else []
        seq = len(existing) + 1
        ts = f"1700000000.{seq:06d}"
        bot_map = _json.loads(_os.environ.get("FORGE_TEST_BOT_TOKENS", "{}"))
        entry = {
            "bot_id": bot_map.get(self.token, "B1"),
            "channel": channel,
            "text": text,
            "blocks": blocks,
            "ts": ts,
            "thread_ts": thread_ts,
            "event_id": f"ev-post-{seq}",
        }
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(_json.dumps(entry) + "\\n")
        return {"ok": True, "channel": channel, "ts": ts}


_slack_sdk.WebClient = FakeWebClient
'''


def _write_slack_config(config_root: Path, *, app_token: str, bot_token: str,
                        user_id: str, checkout: Path, channel: str = "C1",
                        sessions: list[str] | None = None) -> Path:
    forge_dir = config_root / "forge"
    forge_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = forge_dir / "slack.toml"
    session_list = json.dumps(sessions or ["main", "ui"])
    path.write_text(
        f'''app_token = {json.dumps(app_token)}
bot_token = {json.dumps(bot_token)}
team_id = "T1"
user_id = {json.dumps(user_id)}

[bots]
B1 = "U1"
B2 = "U2"

[projects.{json.dumps(str(checkout.resolve()))}]
channel = {json.dumps(channel)}
sessions = {session_list}
''',
        encoding="utf-8",
    )
    path.chmod(0o600)
    return path


def _read_posts(posts_log: Path) -> list[dict]:
    if not posts_log.exists():
        return []
    return [json.loads(line) for line in posts_log.read_text(encoding="utf-8").splitlines() if line]


def _deliver_post(post: dict, listeners: list[subprocess.Popen], ack_logs: list[Path]) -> None:
    payload = {
        "team_id": "T1",
        "event_id": post["event_id"],
        "event": {
            "type": "message",
            "subtype": "bot_message",
            "bot_id": post["bot_id"],
            "channel": post["channel"],
            "text": post["text"],
            "ts": post["ts"],
        },
    }
    if post.get("thread_ts"):
        payload["event"]["thread_ts"] = post["thread_ts"]
    envelope_id = f"env-{post['event_id']}"
    for listener in listeners:
        listener.stdin.write(json.dumps({"envelope_id": envelope_id, "payload": payload}) + "\n")
        listener.stdin.flush()
    for ack_log in ack_logs:
        _wait_until(
            lambda log=ack_log: log.is_file() and envelope_id in log.read_text(encoding="utf-8"),
            message=f"{envelope_id} was not acknowledged in {ack_log}",
        )


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack uses owner-only Unix sockets")
def test_4_send_reply_reply_to_reply_and_broadcast_between_two_apps():
    with tempfile.TemporaryDirectory(prefix="sp-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        checkout = root / "project"
        subprocess.run(["git", "init", "-q", str(checkout)], check=True)
        subprocess.run(
            ["git", "-C", str(checkout), "-c", "user.name=Test", "-c",
             "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "init"],
            check=True,
        )
        linked = root / "project-worktree"
        subprocess.run(
            ["git", "-C", str(checkout), "worktree", "add", "-q", "-b", "task/demo", str(linked)],
            check=True,
        )
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(
            FAKE_SOCKET_MODE + FAKE_WEB_CLIENT, encoding="utf-8",
        )
        posts_log = root / "posts.jsonl"
        bot_tokens = json.dumps({"xoxb-app1": "B1", "xoxb-app2": "B2"})

        cfg1 = root / "cfg1"
        cfg2 = root / "cfg2"
        _write_slack_config(cfg1, app_token="xapp-app1", bot_token="xoxb-app1",
                            user_id="U1", checkout=checkout, sessions=["main", "ui"])
        _write_slack_config(cfg2, app_token="xapp-app2", bot_token="xoxb-app2",
                            user_id="U2", checkout=checkout, sessions=["main", "ui"])

        base_pythonpath = os.pathsep.join((str(fake_modules), str(SOURCE), os.environ.get("PYTHONPATH", "")))

        def make_env(cfg: Path, **extra: str) -> dict[str, str]:
            return {
                **os.environ,
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(cfg),
                "PYTHONPATH": base_pythonpath,
                "FORGE_TEST_POSTS": str(posts_log),
                "FORGE_TEST_BOT_TOKENS": bot_tokens,
                **extra,
            }

        listeners: list[subprocess.Popen] = []
        waiters: list[subprocess.Popen] = []

        def start_app_listener(label: str, cfg: Path, app_token: str):
            ack_log = root / f"acks-{label}.log"
            closed_log = root / f"closed-{label}.log"
            env_map = make_env(
                cfg,
                FORGE_TEST_ACKS=str(ack_log),
                FORGE_TEST_CLOSED=str(closed_log),
                FORGE_TEST_APP_TOKEN=app_token,
            )
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "listen"],
                cwd=root, env=env_map,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            listeners.append(proc)
            assert _read_line(proc.stdout) == "READY"
            return proc, ack_log

        def arm(cfg: Path, session: str) -> subprocess.Popen:
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", session],
                cwd=checkout, env=make_env(cfg),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(proc)
            assert _read_line(proc.stderr) == f"Waiting for Slack messages on session {session}."
            return proc

        def run_send(cfg: Path, *args: str, cwd: Path = checkout, **extra: str):
            return subprocess.run(
                [sys.executable, "-m", "forge.slack", "send", *args],
                cwd=cwd, env=make_env(cfg, **extra),
                capture_output=True, text=True, timeout=5,
            )

        try:
            listener1, ack1 = start_app_listener("app1", cfg1, "xapp-app1")
            listener2, ack2 = start_app_listener("app2", cfg2, "xapp-app2")
            u1_main = arm(cfg1, "main")
            u1_ui = arm(cfg1, "ui")
            u2_main = arm(cfg2, "main")
            u2_ui = arm(cfg2, "ui")

            # 1. Named send from App 1 (from a linked worktree) to App 2's ui session.
            sent1 = run_send(cfg1, "--to", "<@U2> ui:", "--session", "main",
                             "Please check the login layout.", cwd=linked)
            assert sent1.returncode == 0, sent1.stderr
            res1 = json.loads(sent1.stdout)
            assert res1["ok"] is True and res1["channel"] == "C1"
            orig_ts = res1["ts"]
            assert res1["thread_ts"] == orig_ts

            posts = _read_posts(posts_log)
            assert len(posts) == 1
            # FORGE-SLACK-UX-1 adds the default [ask] intent tag to addressed plain-text envelopes.
            assert posts[0]["text"] == "<@U2> ui:\nFrom U1 main\n[ask] Please check the login layout."
            assert posts[0]["thread_ts"] is None

            _deliver_post(posts[0], [listener1, listener2], [ack1, ack2])
            out_u2_ui, err_u2_ui = u2_ui.communicate(timeout=5)
            assert u2_ui.returncode == 0, err_u2_ui
            wake1 = json.loads(out_u2_ui)
            assert wake1["sender"] == "U1"
            assert wake1["sender_session"] == "main"
            assert wake1["ts"] == orig_ts
            assert wake1["thread_ts"] == orig_ts
            assert "Please check the login layout." in wake1["text"]
            assert u2_main.poll() is None
            assert u1_main.poll() is None
            assert u1_ui.poll() is None

            # 2. Reply from App 2's ui to App 1's main in the original thread.
            u2_ui = arm(cfg2, "ui")
            reply_address = f"<@{wake1['sender']}> {wake1['sender_session']}:"
            sent2 = run_send(cfg2, "--to", reply_address, "--session", "ui",
                             "--thread", wake1["thread_ts"], "Looks good, ready to merge.")
            assert sent2.returncode == 0, sent2.stderr
            res2 = json.loads(sent2.stdout)
            assert res2["ok"] is True
            assert res2["ts"] != orig_ts
            assert res2["thread_ts"] == orig_ts

            posts = _read_posts(posts_log)
            assert len(posts) == 2
            assert posts[1]["thread_ts"] == orig_ts
            _deliver_post(posts[1], [listener1, listener2], [ack1, ack2])
            out_u1_main, err_u1_main = u1_main.communicate(timeout=5)
            assert u1_main.returncode == 0, err_u1_main
            wake2 = json.loads(out_u1_main)
            assert wake2["sender"] == "U2"
            assert wake2["sender_session"] == "ui"
            assert wake2["ts"] == res2["ts"]
            assert wake2["thread_ts"] == orig_ts
            assert u1_ui.poll() is None
            assert u2_main.poll() is None
            assert u2_ui.poll() is None

            # 3. Reply to that reply from App 1's main back to App 2's ui in the SAME original thread.
            u1_main = arm(cfg1, "main")
            reply2_address = f"<@{wake2['sender']}> {wake2['sender_session']}:"
            sent3 = run_send(cfg1, "--to", reply2_address, "--session", "main",
                             "--thread", wake2["thread_ts"], "Merged and closing now.")
            assert sent3.returncode == 0, sent3.stderr
            res3 = json.loads(sent3.stdout)
            assert res3["ok"] is True
            assert res3["ts"] != res2["ts"]
            assert res3["thread_ts"] == orig_ts

            posts = _read_posts(posts_log)
            assert len(posts) == 3
            assert posts[2]["thread_ts"] == orig_ts
            _deliver_post(posts[2], [listener1, listener2], [ack1, ack2])
            out_u2_ui2, err_u2_ui2 = u2_ui.communicate(timeout=5)
            assert u2_ui.returncode == 0, err_u2_ui2
            wake3 = json.loads(out_u2_ui2)
            assert wake3["sender"] == "U1"
            assert wake3["sender_session"] == "main"
            assert wake3["ts"] == res3["ts"]
            assert wake3["thread_ts"] == orig_ts

            # 4. Broadcast from App 1's main wakes App 1's ui and App 2's main+ui, NOT App 1's main.
            u2_ui = arm(cfg2, "ui")
            sent4 = run_send(cfg1, "--to", "forge-all", "--session", "main", "Main branch updated.")
            assert sent4.returncode == 0, sent4.stderr
            posts = _read_posts(posts_log)
            assert len(posts) == 4
            _deliver_post(posts[3], [listener1, listener2], [ack1, ack2])
            for proc in (u1_ui, u2_main, u2_ui):
                out, err = proc.communicate(timeout=5)
                assert proc.returncode == 0, err
                assert "Main branch updated." in json.loads(out)["text"]
            assert u1_main.poll() is None

            # 5. Slack rejections, network failures and invalid mention syntax explain what to do next.
            api_err = run_send(cfg1, "--to", "<@U2>", "Hello", FORGE_TEST_SLACK_FAIL="channel_not_found")
            assert api_err.returncode == 1
            assert "Slack rejected the post (channel_not_found)." in api_err.stderr
            assert "invite your Slack app" in api_err.stderr
            assert api_err.stdout == ""

            bad_ok = run_send(cfg1, "--to", "<@U2>", "Hello", FORGE_TEST_SLACK_BAD_OK="not_in_channel")
            assert bad_ok.returncode == 1
            assert "Slack rejected the post (not_in_channel)." in bad_ok.stderr
            assert "invite your Slack app" in bad_ok.stderr

            offline = run_send(cfg1, "--to", "<@U2>", "Hello", FORGE_TEST_SLACK_OFFLINE="1")
            assert offline.returncode == 1
            assert "Could not reach Slack to post the message." in offline.stderr
            assert "network connection and retry" in offline.stderr

            bad_mention = run_send(cfg1, "--to", "@Ravi", "Hello")
            assert bad_mention.returncode == 1
            assert "<@USER_ID>" in bad_mention.stderr

            bad_session = run_send(cfg1, "--to", "<@U2> ui", "Hello")
            assert bad_session.returncode == 1
            assert "<@USER_ID>" in bad_session.stderr

            empty_msg = run_send(cfg1, "--to", "<@U2>", "   ")
            assert empty_msg.returncode == 1
            assert len(_read_posts(posts_log)) == 4
        finally:
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
                assert proc.poll() is not None
            for listener in listeners:
                _stop_listener(listener, [])
                assert listener.poll() is not None


STORY_ASSIGNED = """# Shoppers can save a basket

## What changes for you
Shoppers can save a basket and view it later.

Design: none

## Why
Shoppers lose their basket when they leave.

## Done when
1. A shopper can save a basket.
2. A saved basket shows on reload.

## For the builders
Owner: story-owner

## Tasks
| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
|---|---|---|---|---|---|---|---|---|
| SAVE | Save basket | Save basket state | 1 | `basket.py` | `tests/test_basket.py` | none | no | basket-dev |
| SHOW | Show basket | Show saved basket | 2 | `show.py` | `tests/test_show.py` | none | no | |

New moving parts: none

## Risks
Risks: none
"""


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack uses owner-only Unix sockets")
def test_5_assignment_refusal_and_confirmed_remote_claim_notices(env, claude_payload, tmp_path, monkeypatch):
    repo = env.repo
    gh = env.gh
    posts_log = tmp_path / "claim-posts.jsonl"
    fake_modules = tmp_path / "fake-slack"
    fake_modules.mkdir()
    (fake_modules / "sitecustomize.py").write_text(FAKE_WEB_CLIENT, encoding="utf-8")

    cfg1 = tmp_path / "cfg-first"
    _write_slack_config(cfg1, app_token="xapp-1", bot_token="xoxb-1",
                        user_id="U1", checkout=repo.path, channel="C1")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg1))
    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join((str(fake_modules), str(SOURCE), os.environ.get("PYTHONPATH", ""))),
    )
    monkeypatch.setenv("FORGE_TEST_POSTS", str(posts_log))
    monkeypatch.setenv("FORGE_TEST_BOT_TOKENS", json.dumps({"xoxb-1": "B1", "xoxb-2": "B2"}))

    approved_constitution(repo)
    plan = ready(repo, "SHOP", STORY_ASSIGNED)
    repo.git("config", "user.name", "Plan Approver")
    repo.git("config", "user.email", "approver@example.test")
    approved = hook(repo, claude_plan(claude_payload, STORY_ASSIGNED, cwd=plan))
    assert approved.returncode == 0, approved.stdout + approved.stderr
    repo.git("push", "-q", "origin", "story/SHOP", cwd=plan)

    teammate_dir = tmp_path / "teammate"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(teammate_dir))
    teammate = Repo(teammate_dir, repo.bin)
    teammate.git("config", "user.name", "Second Starter")
    teammate.git("config", "user.email", "second@example.test")
    cfg2 = tmp_path / "cfg-second"
    _write_slack_config(cfg2, app_token="xapp-2", bot_token="xoxb-2",
                        user_id="U2", checkout=teammate.path, channel="C1")

    # 1. Refuse wrong-owner start (Developer column) before local branch or worktree is made.
    gh.respond("api", "user", "--jq", ".login", stdout="other-dev\n")
    refused_dev = repo.forge("task", "start", "SHOP/SAVE")
    assert refused_dev.returncode == 1
    assert "SHOP/SAVE is assigned to basket-dev, not other-dev." in refused_dev.stderr
    assert repo.git("branch", "--list", "task/SHOP-SAVE") == ""
    assert not (repo.path.parent / f"{repo.path.name}-SHOP-SAVE").exists()
    assert _read_posts(posts_log) == []

    # 2. Refuse wrong-owner start (story Owner fallback when part Developer is blank).
    refused_owner = repo.forge("task", "start", "SHOP/SHOW")
    assert refused_owner.returncode == 1
    assert "SHOP/SHOW is assigned to story-owner, not other-dev." in refused_owner.stderr
    assert repo.git("branch", "--list", "task/SHOP-SHOW") == ""
    assert _read_posts(posts_log) == []

    # 3. Refuse unavailable GitHub login for an assigned part before local branch or worktree is made.
    gh.respond("api", "user", "--jq", ".login", exit=1, stderr="not logged in")
    refused_unavail = repo.forge("task", "start", "SHOP/SAVE")
    assert refused_unavail.returncode == 1
    assert "SHOP/SAVE is assigned to basket-dev, and Forge could not read your GitHub login." in refused_unavail.stderr
    assert repo.git("branch", "--list", "task/SHOP-SAVE") == ""
    assert _read_posts(posts_log) == []

    # 4. Winner creates remote branch and announces the claim; second checkout is refused and silent.
    gh.respond("api", "user", "--jq", ".login", stdout="basket-dev\n")
    repo.git("config", "user.name", "First Starter")
    won = repo.forge("task", "start", "SHOP/SAVE")
    assert won.returncode == 0, won.stdout + won.stderr
    posts = _read_posts(posts_log)
    assert len(posts) == 1
    assert posts[0]["channel"] == "C1"
    # FORGE-SLACK-UX-1 emits compact [claimed] notices with one dry-wit line.
    assert posts[0]["text"] == "[claimed] Claimed SHOP/SAVE on task/SHOP-SAVE by First Starter — dibs locked in Git."
    assert not posts[0]["text"].startswith(("<@", "forge-all"))

    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg2))
    lost = teammate.forge("task", "start", "SHOP/SAVE")
    assert lost.returncode == 1
    assert "SHOP/SAVE is already started on task/SHOP-SAVE by First Starter." in lost.stderr
    assert len(_read_posts(posts_log)) == 1
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg1))

    # 5. Failed first push stays silent; later forge close from linked worktree recovers and announces
    #    using the starter in the start record (not a later contributor); losing and repeated pushes stay silent.
    remote = Path(repo.git("remote", "get-url", "origin"))
    hook_path = remote / "hooks" / "pre-receive"
    hook_path.write_text('#!/bin/sh\necho "Temporary outage" >&2\nexit 1\n', encoding="utf-8")
    hook_path.chmod(0o755)
    gh.respond("api", "user", "--jq", ".login", stdout="story-owner\n")
    repo.git("config", "user.name", "Original Starter")
    local_only = repo.forge("task", "start", "SHOP/SHOW")
    assert local_only.returncode == 0, local_only.stdout + local_only.stderr
    assert "Could not push task/SHOP-SHOW to GitHub; the work stays local." in local_only.stderr
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg2))
    teammate_local = teammate.forge("task", "start", "SHOP/SHOW")
    assert teammate_local.returncode == 0, teammate_local.stdout + teammate_local.stderr
    assert "Could not push task/SHOP-SHOW to GitHub; the work stays local." in teammate_local.stderr
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg1))
    assert len(_read_posts(posts_log)) == 1  # No notice while branches are local-only.
    hook_path.unlink()

    show_tree = worktree(repo, "task/SHOP-SHOW")
    (show_tree / "show.py").write_text("VALUE = 1\n", encoding="utf-8")
    (show_tree / "tests").mkdir(exist_ok=True)
    (show_tree / "tests/test_show.py").write_text(
        "def test_2_show():\n    assert True\n", encoding="utf-8",
    )
    repo.git("add", "show.py", "tests/test_show.py", cwd=show_tree)
    repo.git("-c", "user.name=Later Contributor", "-c", "user.email=later@example.test",
             "commit", "-qm",
             "Show saved basket\n\nProof list:\n- 2: tests/test_show.py::test_2_show "
             "(new; closest none; proves show)\n",
             cwd=show_tree)
    closed1 = repo.forge("close", "SHOP/SHOW", cwd=show_tree)
    assert closed1.returncode == 0, closed1.stdout + closed1.stderr
    winner_head = repo.git("ls-remote", "origin", "refs/heads/task/SHOP-SHOW").split()[0]
    assert winner_head == repo.git("rev-parse", "HEAD", cwd=show_tree)
    posts = _read_posts(posts_log)
    assert len(posts) == 2
    assert posts[1]["channel"] == "C1"
    assert posts[1]["text"] == "[claimed] Claimed SHOP/SHOW on task/SHOP-SHOW by Original Starter — dibs locked in Git."

    # Losing local-only checkout hits the diverged remote claim, keeps the winner's head, and stays silent.
    teammate_show = worktree(teammate, "task/SHOP-SHOW")
    (teammate_show / "show.py").write_text("VALUE = 1\n", encoding="utf-8")
    (teammate_show / "tests").mkdir(exist_ok=True)
    (teammate_show / "tests/test_show.py").write_text(
        "def test_2_show():\n    assert True\n", encoding="utf-8",
    )
    teammate.git("add", "show.py", "tests/test_show.py", cwd=teammate_show)
    teammate.git("commit", "-qm",
                 "Losing checkout work\n\nProof list:\n- 2: tests/test_show.py::test_2_show (reuse)\n",
                 cwd=teammate_show)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg2))
    teammate_lost = teammate.forge("close", "SHOP/SHOW", cwd=teammate_show)
    assert teammate_lost.returncode == 1, teammate_lost.stdout + teammate_lost.stderr
    assert ".factory/stories/SHOP/tasks/SHOW.json" in teammate_lost.stderr
    assert teammate.git("diff", "--name-only", "--diff-filter=U",
                        cwd=teammate_show) == ".factory/stories/SHOP/tasks/SHOW.json"
    assert repo.git("ls-remote", "origin", "refs/heads/task/SHOP-SHOW").split()[0] == winner_head
    assert len(_read_posts(posts_log)) == 2

    # After resolving the state conflict, the losing checkout's push reaches origin and is rejected
    # because the winner already holds the remote start tag; the winner's head stays intact and silent.
    teammate.git("checkout", "--theirs", ".factory/stories/SHOP/tasks/SHOW.json", cwd=teammate_show)
    teammate.git("add", ".factory/stories/SHOP/tasks/SHOW.json", cwd=teammate_show)
    teammate.git("commit", "-qm", "Keep winner claim record", cwd=teammate_show)
    (teammate_show / "show.py").write_text("VALUE = 3\n", encoding="utf-8")
    teammate.git("add", "show.py", cwd=teammate_show)
    teammate.git("commit", "-qm",
                 "Follow-up after reconciling\n\nProof list:\n- 2: tests/test_show.py::test_2_show (reuse)\n",
                 cwd=teammate_show)
    teammate_push = teammate.forge("close", "SHOP/SHOW", cwd=teammate_show)
    assert teammate_push.returncode == 1, teammate_push.stdout + teammate_push.stderr
    assert "Updates were rejected because the tag already exists in the remote." in teammate_push.stderr
    assert repo.git("ls-remote", "origin", "refs/heads/task/SHOP-SHOW").split()[0] == winner_head
    assert len(_read_posts(posts_log)) == 2
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg1))

    # Repeated close push on the already-created remote branch succeeds and stays silent.
    (show_tree / "show.py").write_text("VALUE = 2\n", encoding="utf-8")
    repo.git("add", "show.py", cwd=show_tree)
    repo.git("-c", "user.name=Later Contributor", "-c", "user.email=later@example.test",
             "commit", "-qm",
             "Update saved basket view\n\nProof list:\n- 2: tests/test_show.py::test_2_show "
             "(reuse)\n",
             cwd=show_tree)
    closed2 = repo.forge("close", "SHOP/SHOW", cwd=show_tree)
    assert closed2.returncode == 0, closed2.stdout + closed2.stderr
    assert repo.git("ls-remote", "origin", "refs/heads/task/SHOP-SHOW").split()[0] == repo.git(
        "rev-parse", "HEAD", cwd=show_tree,
    )
    assert len(_read_posts(posts_log)) == 2

    # 6. If Slack rejects the claim notice, Git still claimed the part, push is not retried,
    #    and stderr gives the manual forge-slack send command.
    push_count_file = tmp_path / "push-count.log"
    hook_path.write_text(
        f'#!/bin/sh\necho push >> "{push_count_file}"\nexit 0\n', encoding="utf-8",
    )
    hook_path.chmod(0o755)
    cart_doc = STORY_ASSIGNED.replace("# Shoppers can save a basket", "# Shoppers can clear a cart")
    cart_doc = cart_doc.replace("SAVE", "CLEAR").replace("basket.py", "cart.py")
    cart_plan = ready(repo, "CART", cart_doc)
    approved_cart = hook(repo, claude_plan(claude_payload, cart_doc, cwd=cart_plan))
    assert approved_cart.returncode == 0, approved_cart.stdout + approved_cart.stderr
    repo.git("push", "-q", "origin", "story/CART", cwd=cart_plan)
    push_count_file.unlink(missing_ok=True)

    gh.respond("api", "user", "--jq", ".login", stdout="basket-dev\n")
    repo.git("config", "user.name", "Slack Outage Starter")
    monkeypatch.setenv("FORGE_TEST_SLACK_FAIL", "channel_not_found")
    claimed = repo.forge("task", "start", "CART/CLEAR")
    assert claimed.returncode == 0, claimed.stdout + claimed.stderr
    assert repo.git("ls-remote", "origin", "refs/heads/task/CART-CLEAR")
    assert len(push_count_file.read_text(encoding="utf-8").splitlines()) == 1
    assert "Git claimed CART/CLEAR on task/CART-CLEAR" in claimed.stderr
    assert "Slack rejected the post (channel_not_found)." in claimed.stderr
    assert "invite your Slack app" in claimed.stderr
    assert (
        "forge-slack send --kind claimed --item CART/CLEAR "
        "'Claimed CART/CLEAR on task/CART-CLEAR by Slack Outage Starter — dibs locked in Git.'"
    ) in claimed.stderr
