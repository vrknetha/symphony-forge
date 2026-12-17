"""Prove Slack built-in broadcasts, bot thread-follow, deliver=all, and unlisted mention status."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

from test_slack_ux2 import FAKE_THREAD_FOLLOW_CLIENT, _init_git_repo
from test_slack_wake import SOURCE, _wait_until

STORY = "FORGE-SLACK-DELIVERY-1"


class _ListenerHarness:
    """Compact offline forge-slack listener + wait harness shared by delivery-mode tests."""

    def __init__(self, root: Path, *, user_id: str = "U1", bot_user_id: str = "UBOT1", bot_id: str = "B1"):
        self.root = root
        self.home = root / "home"
        self.home.mkdir(exist_ok=True)
        self.xdg = root / f"cfg-{user_id}"
        self.stub = root / "stub"
        self.stub.mkdir(exist_ok=True)
        site = self.stub / "sitecustomize.py"
        if not site.exists():
            site.write_text(FAKE_THREAD_FOLLOW_CLIENT, encoding="utf-8")
        self.posts_log = root / "posts.jsonl"
        self.events_file = root / f"events-{user_id}.jsonl"
        self.acks_file = root / f"acks-{user_id}.log"
        self.done_file = root / f"done-{user_id}.log"
        self.reactions_file = root / f"reactions-{user_id}.jsonl"
        self.child_procs: list[subprocess.Popen] = []
        clean_env = {
            k: v for k, v in os.environ.items()
            if k not in (
                "FORGE_SLACK_APP_TOKEN", "FORGE_SLACK_BOT_TOKEN",
                "T3_ACP_MCP_NODE", "ANTIGRAVITY_CONVERSATION_ID",
                "ANTIGRAVITY_APP_DATA_DIR", "CODEX_THREAD_ID", "CLAUDECODE",
            )
            and not k.startswith("T3_CODE_")
        }
        self.env = {
            **clean_env,
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.xdg),
            "PYTHONPATH": os.pathsep.join([str(self.stub), str(SOURCE)]),
            "FORGE_TEST_POSTS": str(self.posts_log),
            "FORGE_TEST_EVENTS": str(self.events_file),
            "FORGE_TEST_ACKS": str(self.acks_file),
            "FORGE_TEST_DONE": str(self.done_file),
            "FORGE_TEST_REACTIONS": str(self.reactions_file),
            "FORGE_TEST_BOT_USER_ID": bot_user_id,
            "FORGE_TEST_BOT_ID": bot_id,
        }
        self.user_id = user_id
        self.bot_user_id = bot_user_id
        self.default_cwd: Path | None = None

    def write_config(self, toml_text: str) -> Path:
        cfg_dir = self.xdg / "forge"
        cfg_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        cfg_path = cfg_dir / "slack.toml"
        cfg_path.write_text(toml_text, encoding="utf-8")
        cfg_path.chmod(0o600)
        return cfg_path

    def run(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-P", "-m", "forge.slack", *args],
            cwd=cwd or self.default_cwd or self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def status_sessions(self, cwd: Path | None = None) -> dict[str, dict]:
        res = self.run("status", "--json", cwd=cwd)
        assert res.returncode == 0, res.stderr
        return {item["session"]: item for item in json.loads(res.stdout)["sessions"]}

    def start_wait(self, session: str, *, cwd: Path) -> subprocess.Popen:
        proc = subprocess.Popen(
            [sys.executable, "-P", "-m", "forge.slack", "wait", session],
            cwd=cwd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.child_procs.append(proc)
        _wait_until(
            lambda: self.status_sessions(cwd=cwd).get(session, {}).get("mode") == "wait",
            message=f"wait {session} did not arm",
        )
        return proc

    def finish_wait(self, proc: subprocess.Popen) -> dict:
        stdout, stderr = proc.communicate(timeout=5)
        assert proc.returncode == 0, f"wait exited {proc.returncode}: {stderr}"
        return json.loads(stdout)

    def push_event(self, env_id: str, payload: dict) -> None:
        record = json.dumps({"type": "event", "envelope_id": env_id, "payload": payload}) + "\n"
        with self.events_file.open("a", encoding="utf-8") as handle:
            handle.write(record)
        _wait_until(
            lambda: self.done_file.exists() and env_id in self.done_file.read_text(encoding="utf-8").splitlines(),
            message=f"event {env_id} did not finish processing",
        )

    def reactions_for(self, ts: str) -> list[dict]:
        if not self.reactions_file.exists():
            return []
        entries = [json.loads(line) for line in self.reactions_file.read_text(encoding="utf-8").splitlines() if line]
        return [entry for entry in entries if entry.get("ts") == ts]

    def read_posts(self) -> list[dict]:
        if not self.posts_log.exists():
            return []
        return [json.loads(line) for line in self.posts_log.read_text(encoding="utf-8").splitlines() if line]

    def stop(self) -> None:
        for proc in self.child_procs:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        for proc in self.child_procs:
            assert proc.poll() is not None, "wait subprocess still running"
        self.run("stop")


def _human_payload(
    ev_id: str,
    user: str,
    text: str,
    ts: str,
    *,
    channel: str = "C1",
    thread_ts: str | None = None,
) -> dict:
    ev: dict[str, object] = {"type": "message", "channel": channel, "user": user, "text": text, "ts": ts}
    if thread_ts is not None:
        ev["thread_ts"] = thread_ts
    return {"team_id": "T1", "event_id": ev_id, "event": ev}


def _bot_payload(
    ev_id: str,
    bot_id: str,
    text: str,
    ts: str,
    *,
    channel: str = "C1",
    thread_ts: str | None = None,
    blocks: list[dict] | None = None,
) -> dict:
    ev: dict[str, object] = {
        "type": "message", "subtype": "bot_message", "bot_id": bot_id,
        "channel": channel, "text": text, "ts": ts,
    }
    if thread_ts is not None:
        ev["thread_ts"] = thread_ts
    if blocks is not None:
        ev["blocks"] = blocks
    return {"team_id": "T1", "event_id": ev_id, "event": ev}


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_1_builtin_broadcasts_reach_all_configured_sessions():
    with tempfile.TemporaryDirectory(prefix="sdel-bc-", dir="/tmp") as temporary:
        root = Path(temporary)
        repo_a = _init_git_repo(root / "repo-alpha", user_name="Ravi")
        repo_b = _init_git_repo(root / "repo-beta", user_name="Ravi")

        # Shared channel C1 with project-scoped trust:
        # - alpha trusts U1 (owner), B1=U1, and UA1 (alice).
        # - beta trusts U1 (owner), BBETA=U1, and UB1 (bob); beta does NOT trust UA1.
        # - UUNLISTED is trusted by neither project.
        (repo_a / "forge.toml").write_text(
            '[slack]\nchannel = "C1"\nalias = "alpha"\n\n'
            '[slack.bots]\nB1 = "U1"\n\n'
            '[slack.people]\nalice = "UA1"\n',
            encoding="utf-8",
        )
        (repo_b / "forge.toml").write_text(
            '[slack]\nchannel = "C1"\nalias = "beta"\n\n'
            '[slack.bots]\nBBETA = "U1"\n\n'
            '[slack.people]\nbob = "UB1"\n',
            encoding="utf-8",
        )

        harness = _ListenerHarness(root, user_id="U1", bot_user_id="UBOT1", bot_id="B1")
        harness.default_cwd = repo_a
        harness.write_config(
            'app_token = "xapp-U1"\n'
            'bot_token = "xoxb-U1"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n'
            'bot_user_id = "UBOT1"\n\n'
            '[bots]\nB1 = "U1"\n\n'
            f'[projects.{json.dumps(str(repo_a))}]\n'
            'channel = "C1"\n'
            'alias = "alpha"\n'
            'main = true\n'
            'sessions = ["alpha-main", "alpha-ui"]\n\n'
            f'[projects.{json.dumps(str(repo_b))}]\n'
            'channel = "C1"\n'
            'alias = "beta"\n'
            'main = false\n'
            'sessions = ["beta-main"]\n',
        )

        try:
            started = harness.run("listen", "--background")
            assert started.returncode == 0, started.stderr

            # 1. Before any session is armed, <!channel> does not buffer (buffer_unarmed=False)
            #    and adds one warning reaction.
            ts_unarmed = "1700001000.000100"
            harness.push_event(
                "ev-unarmed-bc",
                _human_payload("ev-unarmed-bc", "UA1", "<!channel> while unarmed", ts_unarmed),
            )
            assert [r["name"] for r in harness.reactions_for(ts_unarmed)] == ["warning"]

            # 2. Leading <!channel> with [fyi] tag from owner U1 reaches all 3 configured sessions,
            #    strips leading token before parse_kind, omits via, and adds one eyes reaction
            #    (and alpha sessions receive ev-bc-1 directly, not the earlier unarmed broadcast).
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            w_au = harness.start_wait("alpha-ui", cwd=repo_a)
            w_bm = harness.start_wait("beta-main", cwd=repo_b)
            ts_1 = "1700001001.000100"
            harness.push_event("ev-bc-1", _human_payload("ev-bc-1", "U1", "<!channel> [fyi] deploy window open", ts_1))
            for proc in (w_am, w_au, w_bm):
                rec = harness.finish_wait(proc)
                assert rec["event_id"] == "ev-bc-1"
                assert rec["kind"] == "fyi"
                assert "via" not in rec
            assert [r["name"] for r in harness.reactions_for(ts_1)] == ["eyes"]

            # 2. Leading labeled <!here|here> from project-A-only teammate UA1 reaches alpha-main
            #    and alpha-ui only, not beta-main.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            w_au = harness.start_wait("alpha-ui", cwd=repo_a)
            w_bm = harness.start_wait("beta-main", cwd=repo_b)
            harness.push_event(
                "ev-bc-2",
                _human_payload("ev-bc-2", "UA1", "<!here|here> [shipped] alpha v2 live", "1700001002.000100"),
            )
            for proc in (w_am, w_au):
                rec = harness.finish_wait(proc)
                assert rec["event_id"] == "ev-bc-2"
                assert rec["kind"] == "shipped"
                assert "via" not in rec
            assert w_bm.poll() is None

            # 3. Mid-message broadcasts starting with another user's <@U999>, the local owner's
            #    <@U1>, or the local bot's <@UBOT1> (bare or with session) reach all 3 sessions.
            for idx, text in enumerate([
                "<@U999> heads up <!everyone> freeze merges",
                "<@U1> heads up <!everyone> freeze merges",
                "<@UBOT1> heads up <!channel> freeze merges",
                "<@UBOT1> alpha-ui: heads up <!here> freeze merges",
            ], start=1):
                w_am = harness.start_wait("alpha-main", cwd=repo_a)
                w_au = harness.start_wait("alpha-ui", cwd=repo_a)
                if idx > 1:
                    w_bm = harness.start_wait("beta-main", cwd=repo_b)
                ev_id = f"ev-bc-3-{idx}"
                harness.push_event(ev_id, _human_payload(ev_id, "U1", text, f"1700001003.000{idx:03d}"))
                for proc in (w_am, w_au, w_bm):
                    rec = harness.finish_wait(proc)
                    assert rec["event_id"] == ev_id
                    assert rec["kind"] == "ask"
                    assert "via" not in rec

            # 4. Unrelated special mentions (<!subteam^...>, <!date^...>) from trusted human and
            #    built-in broadcasts from unlisted human wake nobody.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            w_au = harness.start_wait("alpha-ui", cwd=repo_a)
            w_bm = harness.start_wait("beta-main", cwd=repo_b)
            for idx, (sender, text) in enumerate([
                ("U1", "<!subteam^S12345|@eng> hello"),
                ("U1", "<!date^1700000000^{date_short}|today> reminder"),
                ("UUNLISTED", "<!channel> urgent"),
                ("UUNLISTED", "<!here|here> urgent"),
                ("UUNLISTED", "<!everyone> urgent"),
            ], start=1):
                ev_id = f"ev-ignore-{idx}"
                harness.push_event(ev_id, _human_payload(ev_id, sender, text, f"1700001004.000{idx:03d}"))
            assert w_am.poll() is None
            assert w_au.poll() is None
            assert w_bm.poll() is None

            # 5. Mid-message <!here> inside a tracked thread from a trusted sender wakes every
            #    authorized session (broadcast beats thread_follow) and marks the thread ambiguous.
            t_alpha = "1700001005.000100"
            harness.push_event(
                "ev-track-a",
                _human_payload("ev-track-a", "UA1", "<@U1> alpha-ui: start review", t_alpha),
            )
            assert harness.finish_wait(w_au)["event_id"] == "ev-track-a"
            w_au = harness.start_wait("alpha-ui", cwd=repo_a)

            harness.push_event(
                "ev-bc-in-thread-a",
                _human_payload(
                    "ev-bc-in-thread-a", "UA1", "Quick <!here> pause this review",
                    "1700001005.000200", thread_ts=t_alpha,
                ),
            )
            for proc in (w_am, w_au):
                rec = harness.finish_wait(proc)
                assert rec["event_id"] == "ev-bc-in-thread-a"
                assert "via" not in rec
            assert w_bm.poll() is None

            # Because t_alpha was marked ambiguous, an unaddressed reply from UA1 wakes nobody.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            w_au = harness.start_wait("alpha-ui", cwd=repo_a)
            harness.push_event(
                "ev-after-ambig-a",
                _human_payload("ev-after-ambig-a", "UA1", "still paused?", "1700001005.000300", thread_ts=t_alpha),
            )
            assert w_am.poll() is None
            assert w_au.poll() is None
            assert w_bm.poll() is None

            # 6. Shared-channel project-scoped trust: UA1 (trusted only by alpha) broadcasting <!channel>
            #    inside beta's tracked thread wakes alpha sessions while preserving beta's subscription.
            t_beta = "1700001006.000100"
            harness.push_event(
                "ev-track-b",
                _human_payload("ev-track-b", "UB1", "<@U1> beta-main: check billing", t_beta),
            )
            assert harness.finish_wait(w_bm)["event_id"] == "ev-track-b"
            w_bm = harness.start_wait("beta-main", cwd=repo_b)

            harness.push_event(
                "ev-cross-bc",
                _human_payload("ev-cross-bc", "UA1", "<!channel> alpha outage", "1700001006.000200", thread_ts=t_beta),
            )
            for proc in (w_am, w_au):
                rec = harness.finish_wait(proc)
                assert rec["event_id"] == "ev-cross-bc"
                assert "via" not in rec
            assert w_bm.poll() is None

            # UB1's unaddressed follow-up in t_beta still reaches beta-main via thread_follow.
            harness.push_event(
                "ev-beta-followup",
                _human_payload("ev-beta-followup", "UB1", "billing logs attached", "1700001006.000300", thread_ts=t_beta),
            )
            beta_rec = harness.finish_wait(w_bm)
            assert beta_rec["event_id"] == "ev-beta-followup"
            assert beta_rec["via"] == "thread_follow"

            # 7. Empty-recipient bot broadcast from beta-only bot BBETA inside alpha's tracked thread
            #    preserves alpha's tracked-thread subscription (trust-gated ambiguity).
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            t_alpha_2 = "1700001007.000100"
            harness.push_event(
                "ev-track-a2",
                _human_payload("ev-track-a2", "UA1", "<@U1> alpha-main: watch deploy", t_alpha_2),
            )
            assert harness.finish_wait(w_am)["event_id"] == "ev-track-a2"
            w_am = harness.start_wait("alpha-main", cwd=repo_a)

            harness.push_event(
                "ev-empty-bot-bc",
                _bot_payload(
                    "ev-empty-bot-bc", "BBETA", "forge-all\nFrom U1 beta-main\n[fyi] beta solo broadcast",
                    "1700001007.000200", thread_ts=t_alpha_2,
                ),
            )
            assert w_am.poll() is None

            harness.push_event(
                "ev-alpha2-followup",
                _human_payload("ev-alpha2-followup", "UA1", "deploy green?", "1700001007.000300", thread_ts=t_alpha_2),
            )
            alpha2_rec = harness.finish_wait(w_am)
            assert alpha2_rec["event_id"] == "ev-alpha2-followup"
            assert alpha2_rec["via"] == "thread_follow"
        finally:
            harness.stop()


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_2_listed_bot_unaddressed_thread_replies_follow_without_self_echo():
    with tempfile.TemporaryDirectory(prefix="sdel-btf-", dir="/tmp") as temporary:
        root = Path(temporary)
        repo_a = _init_git_repo(root / "repo-alpha", user_name="Ravi")
        repo_b = _init_git_repo(root / "repo-beta", user_name="Ravi")

        # Shared channel C1 with project-scoped [slack.bots]:
        # - alpha trusts B1=U1, B1_VM=U1 (multi-machine same user), and B2=U2.
        # - beta trusts B1=U1 only (NOT B2).
        (repo_a / "forge.toml").write_text(
            '[slack]\nchannel = "C1"\nalias = "alpha"\n\n'
            '[slack.bots]\nB1 = "U1"\nB1_VM = "U1"\nB2 = "U2"\n',
            encoding="utf-8",
        )
        (repo_b / "forge.toml").write_text(
            '[slack]\nchannel = "C1"\nalias = "beta"\n\n'
            '[slack.bots]\nB1 = "U1"\n',
            encoding="utf-8",
        )

        harness = _ListenerHarness(root, user_id="U1", bot_user_id="UBOT1", bot_id="B1")
        harness.default_cwd = repo_a
        harness.write_config(
            'app_token = "xapp-U1"\n'
            'bot_token = "xoxb-U1"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n'
            'bot_user_id = "UBOT1"\n\n'
            '[bots]\nB1 = "U1"\n\n'
            f'[projects.{json.dumps(str(repo_a))}]\n'
            'channel = "C1"\n'
            'alias = "alpha"\n'
            'main = true\n'
            'sessions = ["alpha-main", "alpha-ui"]\n\n'
            f'[projects.{json.dumps(str(repo_b))}]\n'
            'channel = "C1"\n'
            'alias = "beta"\n'
            'main = false\n'
            'sessions = ["beta-main"]\n',
        )

        try:
            started = harness.run("listen", "--background")
            assert started.returncode == 0, started.stderr

            # Track thread t1 on alpha-main (leave beta-main unregistered until step 5).
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            w_au = harness.start_wait("alpha-ui", cwd=repo_a)
            t1 = "1700002001.000100"
            harness.push_event("ev-t1-init", _human_payload("ev-t1-init", "U1", "<@U1> alpha-main: track", t1))
            assert harness.finish_wait(w_am)["event_id"] == "ev-t1-init"

            # 1. End-to-end forge-slack send from sibling session alpha-ui in tracked thread t1:
            #    preserves fallback text and visible elements, attaches context block_id, wakes
            #    alpha-main with via="thread_follow" + eyes reaction, and leaves alpha-ui silent.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            sib_send = harness.run(
                "send", "--session", "alpha-ui", "--thread", t1, "--kind", "fyi", "ui checks green",
                cwd=repo_a,
            )
            assert sib_send.returncode == 0, sib_send.stderr
            sib_post = harness.read_posts()[-1]
            assert sib_post["text"] == "[fyi] ui checks green"
            context_blocks = [b for b in sib_post["blocks"] if b.get("type") == "context"]
            assert len(context_blocks) == 1
            assert context_blocks[0]["block_id"] == "forge:U1:alpha-ui"
            assert context_blocks[0]["elements"][0]["type"] == "plain_text"
            # Card footer uses project name, else project alias ("alpha"), else Symphony Forge.
            assert "⚒️ alpha" in context_blocks[0]["elements"][0]["text"]

            harness.push_event(
                "ev-sib-send",
                _bot_payload(
                    "ev-sib-send", "B1", sib_post["text"], sib_post["ts"],
                    thread_ts=t1, blocks=sib_post["blocks"],
                ),
            )
            rec_sib = harness.finish_wait(w_am)
            assert rec_sib["event_id"] == "ev-sib-send"
            assert rec_sib["via"] == "thread_follow"
            assert rec_sib["sender"] == "U1"
            assert rec_sib["sender_session"] == "alpha-ui"
            assert rec_sib["kind"] == "fyi"
            assert [r["name"] for r in harness.reactions_for(sib_post["ts"])] == ["eyes"]
            assert w_au.poll() is None

            # 2. End-to-end forge-slack send from the tracking session alpha-main itself:
            #    context block_id excludes self-echo.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            self_send = harness.run(
                "send", "--session", "alpha-main", "--thread", t1, "--kind", "shipped", "merged PR",
                cwd=repo_a,
            )
            assert self_send.returncode == 0, self_send.stderr
            self_post = harness.read_posts()[-1]
            assert self_post["text"] == "[shipped] merged PR"
            assert self_post["blocks"][1]["block_id"] == "forge:U1:alpha-main"
            harness.push_event(
                "ev-self-send",
                _bot_payload(
                    "ev-self-send", "B1", self_post["text"], self_post["ts"],
                    thread_ts=t1, blocks=self_post["blocks"],
                ),
            )
            assert w_am.poll() is None
            assert harness.reactions_for(self_post["ts"]) == []

            # 3. Unattributed own-bot post is conservatively excluded; multi-machine same-user
            #    sibling session (B1_VM / vm-main) delivers with via="thread_follow".
            harness.push_event(
                "ev-own-unattr",
                _bot_payload("ev-own-unattr", "B1", "unattributed own bot post", "1700002001.000200", thread_ts=t1),
            )
            assert w_am.poll() is None

            vm_blocks = [{"type": "context", "block_id": "forge:U1:vm-main", "elements": []}]
            harness.push_event(
                "ev-vm-sib",
                _bot_payload(
                    "ev-vm-sib", "B1_VM", "vm build finished", "1700002001.000250",
                    thread_ts=t1, blocks=vm_blocks,
                ),
            )
            rec_vm = harness.finish_wait(w_am)
            assert rec_vm["event_id"] == "ev-vm-sib"
            assert rec_vm["via"] == "thread_follow"
            assert rec_vm["sender"] == "U1"
            assert rec_vm["sender_session"] == "vm-main"
            assert rec_vm["kind"] == "ask"

            # 4. Other listed bot (B2 / U2) with From prefix strips prefix before parse_kind.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            harness.push_event(
                "ev-b2-from",
                _bot_payload("ev-b2-from", "B2", "From U2 ops\n[shipped] staging live", "1700002001.000300", thread_ts=t1),
            )
            rec_b2 = harness.finish_wait(w_am)
            assert rec_b2["event_id"] == "ev-b2-from"
            assert rec_b2["via"] == "thread_follow"
            assert rec_b2["sender"] == "U2"
            assert rec_b2["sender_session"] == "ops"
            assert rec_b2["kind"] == "shipped"

            # 5. Buffering and warning/eyes reactions (buffer_unarmed=True):
            #    5a. Re-arming buffer on alpha-main delivers queued B2 reply on re-arm with eyes.
            ts_rearm = "1700002001.000350"
            harness.push_event(
                "ev-b2-rearm",
                _bot_payload("ev-b2-rearm", "B2", "queued while re-arming", ts_rearm, thread_ts=t1),
            )
            w_am = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "wait", "alpha-main"],
                cwd=repo_a, env=harness.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            harness.child_procs.append(w_am)
            rec_buf = harness.finish_wait(w_am)
            assert rec_buf["event_id"] == "ev-b2-rearm"
            assert rec_buf["via"] == "thread_follow"
            assert rec_buf["sender"] == "U2"
            assert rec_buf["kind"] == "ask"
            assert "sender_session" not in rec_buf
            assert [r["name"] for r in harness.reactions_for(ts_rearm)] == ["eyes"]

            #    5b. Unregistered session beta-main tracks a thread root via send, receives a
            #        sibling-session bot reply with warning reaction + buffering, and drains it
            #        once armed.
            beta_root = harness.run("send", "--session", "beta-main", "beta root", cwd=repo_b)
            assert beta_root.returncode == 0, beta_root.stderr
            t_beta = json.loads(beta_root.stdout)["thread_ts"]
            ts_unreg = "1700002002.000150"
            harness.push_event(
                "ev-beta-unreg",
                _bot_payload(
                    "ev-beta-unreg", "B1", "[fyi] sibling check", ts_unreg, thread_ts=t_beta,
                    blocks=[{"type": "context", "block_id": "forge:U1:alpha-main", "elements": []}],
                ),
            )
            assert [r["name"] for r in harness.reactions_for(ts_unreg)] == ["warning"]
            w_bm = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "wait", "beta-main"],
                cwd=repo_b, env=harness.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            harness.child_procs.append(w_bm)
            rec_beta_unreg = harness.finish_wait(w_bm)
            assert rec_beta_unreg["event_id"] == "ev-beta-unreg"
            assert rec_beta_unreg["via"] == "thread_follow"
            assert rec_beta_unreg["sender"] == "U1"
            assert rec_beta_unreg["sender_session"] == "alpha-main"
            assert rec_beta_unreg["kind"] == "fyi"

            # 6. Reject spoofed From, spoofed block_id, disagreeing From vs block_id,
            #    malformed <@ / forge-all addressed envelopes, top-level bot post, and unlisted bot.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            rejected_events = [
                ("ev-rej-spoof-from", _bot_payload("ev-rej-spoof-from", "B2", "From U1 alpha-ui\n[ask] spoof", "1700002001.000401", thread_ts=t1)),
                ("ev-rej-spoof-blk", _bot_payload(
                    "ev-rej-spoof-blk", "B2", "[ask] spoof blk", "1700002001.000402", thread_ts=t1,
                    blocks=[{"type": "context", "block_id": "forge:U1:alpha-ui", "elements": []}],
                )),
                ("ev-rej-disagree", _bot_payload(
                    "ev-rej-disagree", "B1", "From U1 alpha-ui\n[fyi] mismatch", "1700002001.000403", thread_ts=t1,
                    blocks=[{"type": "context", "block_id": "forge:U1:alpha-main", "elements": []}],
                )),
                ("ev-rej-bad-at", _bot_payload("ev-rej-bad-at", "B2", "<@U999> directed elsewhere", "1700002001.000404", thread_ts=t1)),
                ("ev-rej-malformed-env", _bot_payload("ev-rej-malformed-env", "B2", "<@U1> extra\nFrom U2 ops\nmalformed", "1700002001.000408", thread_ts=t1)),
                ("ev-rej-bad-all", _bot_payload("ev-rej-bad-all", "B2", "forge-all\nmissing From line", "1700002001.000405", thread_ts=t1)),
                ("ev-rej-top", _bot_payload("ev-rej-top", "B2", "top-level bot post", "1700002001.000406")),
                ("ev-rej-unlisted", _bot_payload("ev-rej-unlisted", "B_UNLISTED", "unlisted bot reply", "1700002001.000407", thread_ts=t1)),
            ]
            for ev_id, payload in rejected_events:
                harness.push_event(ev_id, payload)
            assert w_am.poll() is None
            assert w_au.poll() is None

            # 7. Project-scoped [slack.bots]: B2 is listed in alpha only, NOT beta;
            #    unaddressed B2 reply in beta's tracked thread t_beta wakes nobody.
            w_bm = harness.start_wait("beta-main", cwd=repo_b)
            harness.push_event(
                "ev-b2-in-beta",
                _bot_payload("ev-b2-in-beta", "B2", "cross-project bot reply", "1700002002.000200", thread_ts=t_beta),
            )
            assert w_bm.poll() is None
            assert w_am.poll() is None

            # 8. Ambiguous broadcast thread preserves silence for unaddressed listed-bot replies.
            harness.push_event(
                "ev-t1-bc",
                _human_payload("ev-t1-bc", "U1", "<!channel> pause", "1700002001.000500", thread_ts=t1),
            )
            for proc in (w_am, w_au, w_bm):
                assert harness.finish_wait(proc)["event_id"] == "ev-t1-bc"
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            w_au = harness.start_wait("alpha-ui", cwd=repo_a)
            harness.push_event(
                "ev-b2-after-bc",
                _bot_payload("ev-b2-after-bc", "B2", "still paused?", "1700002001.000600", thread_ts=t1),
            )
            assert w_am.poll() is None
            assert w_au.poll() is None
        finally:
            harness.stop()
