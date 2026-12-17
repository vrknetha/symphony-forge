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
) -> dict:
    ev: dict[str, object] = {
        "type": "message", "subtype": "bot_message", "bot_id": bot_id,
        "channel": channel, "text": text, "ts": ts,
    }
    if thread_ts is not None:
        ev["thread_ts"] = thread_ts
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
