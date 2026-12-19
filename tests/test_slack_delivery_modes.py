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
def test_3_deliver_all_receives_ordinary_traffic_and_default_keeps_addressed():
    with tempfile.TemporaryDirectory(prefix="sdel-all-", dir="/tmp") as temporary:
        root = Path(temporary)
        repo_a = _init_git_repo(root / "repo-alpha", user_name="Ravi")
        repo_b = _init_git_repo(root / "repo-beta", user_name="Ravi")

        # 1. Config validation in forge.toml and slack.toml (invalid deliver refused loudly).
        (repo_a / "forge.toml").write_text(
            'version = "v0.0.0"\n'
            '[slack]\nchannel = "C1"\nalias = "alpha"\ndeliver = "bogus"\n\n'
            '[slack.bots]\nB1 = "U1"\nB2 = "U2"\n\n'
            '[slack.people]\nalice = "U3"\n',
            encoding="utf-8",
        )
        (repo_b / "forge.toml").write_text(
            '[slack]\nchannel = "C1"\nalias = "beta"\n\n'
            '[slack.bots]\nB1 = "U1"\nB2 = "U2"\n\n'
            '[slack.people]\nalice = "U3"\n',
            encoding="utf-8",
        )
        harness = _ListenerHarness(root, user_id="U1", bot_user_id="UBOT1", bot_id="B1")
        harness.default_cwd = repo_a
        base_cfg = (
            'app_token = "xapp-U1"\n'
            'bot_token = "xoxb-U1"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n'
            'bot_user_id = "UBOT1"\n\n'
            '[bots]\nB1 = "U1"\nB2 = "U2"\n\n'
            f'[projects.{json.dumps(str(repo_a))}]\n'
            'channel = "C1"\n'
            'alias = "alpha"\n'
            'main = true\n'
            'sessions = ["alpha-main", "alpha-ui"]\n\n'
            f'[projects.{json.dumps(str(repo_b))}]\n'
            'channel = "C1"\n'
            'alias = "beta"\n'
            'main = false\n'
            'sessions = ["beta-main"]\n'
        )
        harness.write_config(base_cfg)

        bad_repo_slack = harness.run("status", cwd=repo_a)
        assert bad_repo_slack.returncode != 0
        assert "deliver" in bad_repo_slack.stderr

        bad_repo_forge = subprocess.run(
            [sys.executable, "-P", "-c", "import sys; from forge.cli import main; raise SystemExit(main(sys.argv[1:]))", "doctor"],
            cwd=repo_a, env=harness.env, capture_output=True, text=True, timeout=15,
        )
        assert bad_repo_forge.returncode != 0
        assert "deliver" in (bad_repo_forge.stderr + bad_repo_forge.stdout)

        # Fix repo_a to deliver = "all"; verify private slack.toml invalid value refused.
        (repo_a / "forge.toml").write_text(
            '[slack]\nchannel = "C1"\nalias = "alpha"\ndeliver = "all"\n\n'
            '[slack.bots]\nB1 = "U1"\nB2 = "U2"\n\n'
            '[slack.people]\nalice = "U3"\n',
            encoding="utf-8",
        )
        harness.write_config(base_cfg.replace('alias = "alpha"\n', 'alias = "alpha"\ndeliver = "nope"\n'))
        bad_priv = harness.run("status", cwd=repo_a)
        assert bad_priv.returncode != 0
        assert "deliver" in bad_priv.stderr

        # Private slack.toml "addressed" overrides repo forge.toml "all".
        harness.write_config(base_cfg.replace('alias = "alpha"\n', 'alias = "alpha"\ndeliver = "addressed"\n'))
        override_st = harness.run("status", "--json", cwd=repo_a)
        assert override_st.returncode == 0, override_st.stderr
        proj_by_alias = {p["alias"]: p for p in json.loads(override_st.stdout)["projects"]}
        assert proj_by_alias["alpha"]["deliver"] == "addressed"
        assert "deliver" not in proj_by_alias["beta"]

        # Remove private override so repo_a inherits deliver = "all" and beta omits deliver.
        harness.write_config(base_cfg)
        inherited_st = harness.run("status", "--json", cwd=repo_a)
        assert inherited_st.returncode == 0, inherited_st.stderr
        proj_by_alias = {p["alias"]: p for p in json.loads(inherited_st.stdout)["projects"]}
        assert proj_by_alias["alpha"]["deliver"] == "all"
        assert "deliver" not in proj_by_alias["beta"]

        try:
            started = harness.run("listen", "--background")
            assert started.returncode == 0, started.stderr

            # 2. Ordinary top-level and thread messages from listed human and listed bot reach
            #    alpha-main (primary) with via="channel_all" and no reactions; alpha-ui and
            #    default project beta-main stay silent.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            w_au = harness.start_wait("alpha-ui", cwd=repo_a)
            w_bm = harness.start_wait("beta-main", cwd=repo_b)

            ts_top_h = "1700003001.000100"
            harness.push_event("ev-all-top-h", _human_payload("ev-all-top-h", "U1", "casual human update", ts_top_h))
            rec_top_h = harness.finish_wait(w_am)
            assert rec_top_h["event_id"] == "ev-all-top-h"
            assert rec_top_h["via"] == "channel_all"
            assert rec_top_h["sender"] == "U1"
            assert harness.reactions_for(ts_top_h) == []
            assert w_au.poll() is None
            assert w_bm.poll() is None

            # Separately listed teammate ([slack.people] alice = "U3") reaches alpha-main via
            # channel_all on both top-level messages and untracked thread replies without reactions.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            ts_top_mate = "1700003001.000200"
            harness.push_event("ev-all-top-mate", _human_payload("ev-all-top-mate", "U3", "teammate status", ts_top_mate))
            rec_top_mate = harness.finish_wait(w_am)
            assert rec_top_mate["event_id"] == "ev-all-top-mate"
            assert rec_top_mate["via"] == "channel_all"
            assert rec_top_mate["sender"] == "U3"
            assert harness.reactions_for(ts_top_mate) == []
            assert w_au.poll() is None
            assert w_bm.poll() is None

            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            ts_thr_mate = "1700003001.000300"
            harness.push_event(
                "ev-all-thr-mate",
                _human_payload("ev-all-thr-mate", "U3", "teammate thread note", ts_thr_mate, thread_ts="1700003001.000250"),
            )
            rec_thr_mate = harness.finish_wait(w_am)
            assert rec_thr_mate["event_id"] == "ev-all-thr-mate"
            assert rec_thr_mate["via"] == "channel_all"
            assert rec_thr_mate["sender"] == "U3"
            assert harness.reactions_for(ts_thr_mate) == []
            assert w_au.poll() is None
            assert w_bm.poll() is None

            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            ts_thr_b = "1700003002.000200"
            harness.push_event(
                "ev-all-thr-b",
                _bot_payload(
                    "ev-all-thr-b", "B2", "From U2 ops\n[fyi] deploy note",
                    ts_thr_b, thread_ts="1700003002.000100",
                ),
            )
            rec_thr_b = harness.finish_wait(w_am)
            assert rec_thr_b["event_id"] == "ev-all-thr-b"
            assert rec_thr_b["via"] == "channel_all"
            assert rec_thr_b["sender"] == "U2"
            assert rec_thr_b["sender_session"] == "ops"
            assert rec_thr_b["kind"] == "fyi"
            assert harness.reactions_for(ts_thr_b) == []
            assert w_au.poll() is None
            assert w_bm.poll() is None

            # 3. Unlisted senders, malformed addressed bot posts, and spoofed metadata NEVER
            #    fall back to channel_all; self-echoes are excluded; sibling bot posts deliver.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            rejected = [
                ("ev-all-unlisted-h", _human_payload("ev-all-unlisted-h", "UUNLISTED", "hi all", "1700003003.000101")),
                ("ev-all-unlisted-b", _bot_payload("ev-all-unlisted-b", "B_UNLISTED", "hi all", "1700003003.000102")),
                ("ev-all-bad-at", _bot_payload("ev-all-bad-at", "B2", "<@U999> missing From", "1700003003.000103")),
                ("ev-all-bad-env", _bot_payload("ev-all-bad-env", "B2", "<@U1> extra\nFrom U2 ops\nmalformed", "1700003003.000104")),
                ("ev-all-bad-all", _bot_payload("ev-all-bad-all", "B2", "forge-all\nmissing From", "1700003003.000105")),
                ("ev-all-spoof-from", _bot_payload("ev-all-spoof-from", "B2", "From U1 alpha-ui\nspoof", "1700003003.000106")),
                ("ev-all-disagree", _bot_payload(
                    "ev-all-disagree", "B1", "From U1 alpha-ui\nmismatch", "1700003003.000107",
                    blocks=[{"type": "context", "block_id": "forge:U1:alpha-main", "elements": []}],
                )),
                ("ev-all-self-bot", _bot_payload(
                    "ev-all-self-bot", "B1", "[fyi] self echo", "1700003003.000108",
                    blocks=[{"type": "context", "block_id": "forge:U1:alpha-main", "elements": []}],
                )),
                ("ev-all-own-unattr", _bot_payload("ev-all-own-unattr", "B1", "unattributed own bot", "1700003003.000109")),
            ]
            for ev_id, payload in rejected:
                harness.push_event(ev_id, payload)
            assert w_am.poll() is None

            # Sibling session alpha-ui own-bot post reaches alpha-main via channel_all without reaction.
            ts_sib = "1700003003.000110"
            harness.push_event(
                "ev-all-sib-bot",
                _bot_payload(
                    "ev-all-sib-bot", "B1", "[fyi] from alpha-ui", ts_sib,
                    blocks=[{"type": "context", "block_id": "forge:U1:alpha-ui", "elements": []}],
                ),
            )
            rec_sib = harness.finish_wait(w_am)
            assert rec_sib["event_id"] == "ev-all-sib-bot"
            assert rec_sib["via"] == "channel_all"
            assert rec_sib["sender_session"] == "alpha-ui"
            assert harness.reactions_for(ts_sib) == []

            # 4. Shared-channel single-event proof: beta tracks t_beta (via thread_follow + eyes
            #    reaction) while deliver="all" project alpha gets channel_all without extra reaction.
            t_beta = "1700003004.000100"
            harness.push_event("ev-all-track-b", _human_payload("ev-all-track-b", "U1", "<@U1> beta-main: track", t_beta))
            assert harness.finish_wait(w_bm)["event_id"] == "ev-all-track-b"

            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            w_bm = harness.start_wait("beta-main", cwd=repo_b)
            ts_shared = "1700003004.000200"
            harness.push_event(
                "ev-all-shared-reply",
                _human_payload("ev-all-shared-reply", "U1", "shared follow-up", ts_shared, thread_ts=t_beta),
            )
            rec_b = harness.finish_wait(w_bm)
            rec_a = harness.finish_wait(w_am)
            assert rec_b["event_id"] == "ev-all-shared-reply"
            assert rec_b["via"] == "thread_follow"
            assert rec_a["event_id"] == "ev-all-shared-reply"
            assert rec_a["via"] == "channel_all"
            assert [r["name"] for r in harness.reactions_for(ts_shared)] == ["eyes"]
            assert w_au.poll() is None

            # With mixed delivery modes active (alpha=all, beta=default), a trusted broadcast
            # from the listed teammate still reaches every session including beta-main.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            w_bm = harness.start_wait("beta-main", cwd=repo_b)
            ts_bcast = "1700003004.000300"
            harness.push_event("ev-all-mixed-bcast", _human_payload("ev-all-mixed-bcast", "U3", "<!here> mixed broadcast", ts_bcast))
            rec_bcast_am = harness.finish_wait(w_am)
            rec_bcast_au = harness.finish_wait(w_au)
            rec_bcast_bm = harness.finish_wait(w_bm)
            for rec_bcast in (rec_bcast_am, rec_bcast_au, rec_bcast_bm):
                assert rec_bcast["event_id"] == "ev-all-mixed-bcast"
                assert rec_bcast["sender"] == "U3"
                assert "via" not in rec_bcast
            assert [r["name"] for r in harness.reactions_for(ts_bcast)] == ["eyes"]

            # 5. channel_all receipt persisted while re-arming drains after restart with NO reaction.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            harness.push_event("ev-all-arm-pop", _human_payload("ev-all-arm-pop", "U1", "trigger rearm", "1700003005.000100"))
            assert harness.finish_wait(w_am)["event_id"] == "ev-all-arm-pop"

            ts_rearm_all = "1700003005.000200"
            harness.push_event("ev-all-rearm", _human_payload("ev-all-rearm", "U1", "buffered during rearm", ts_rearm_all))
            assert harness.reactions_for(ts_rearm_all) == []

            stopped = harness.run("stop")
            assert stopped.returncode == 0, stopped.stderr
            restarted = harness.run("listen", "--background")
            assert restarted.returncode == 0, restarted.stderr

            w_am = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "wait", "alpha-main"],
                cwd=repo_a, env=harness.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            harness.child_procs.append(w_am)
            rec_rearm = harness.finish_wait(w_am)
            assert rec_rearm["event_id"] == "ev-all-rearm"
            assert rec_rearm["via"] == "channel_all"
            assert harness.reactions_for(ts_rearm_all) == []

            # 6. Live hot-reload toggle: deliver = "addressed" stops ordinary traffic; "all" resumes.
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            (repo_a / "forge.toml").write_text(
                '[slack]\nchannel = "C1"\nalias = "alpha"\ndeliver = "addressed"\n\n'
                '[slack.bots]\nB1 = "U1"\nB2 = "U2"\n\n'
                '[slack.people]\nalice = "U3"\n',
                encoding="utf-8",
            )
            harness.push_event("ev-all-off", _human_payload("ev-all-off", "U1", "should be ignored now", "1700003006.000100"))
            assert w_am.poll() is None

            (repo_a / "forge.toml").write_text(
                '[slack]\nchannel = "C1"\nalias = "alpha"\ndeliver = "all"\n\n'
                '[slack.bots]\nB1 = "U1"\nB2 = "U2"\n\n'
                '[slack.people]\nalice = "U3"\n',
                encoding="utf-8",
            )
            harness.push_event("ev-all-on", _human_payload("ev-all-on", "U1", "should wake again", "1700003006.000200"))
            rec_on = harness.finish_wait(w_am)
            assert rec_on["event_id"] == "ev-all-on"
            assert rec_on["via"] == "channel_all"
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


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_4_unlisted_bot_mention_warns_and_increments_status_count():
    with tempfile.TemporaryDirectory(prefix="sdel-unlisted-", dir="/tmp") as temporary:
        root = Path(temporary)
        repo_a = _init_git_repo(root / "repo-alpha", user_name="Ravi")
        repo_b = _init_git_repo(root / "repo-beta", user_name="Ravi")
        repo_c = _init_git_repo(root / "repo-gamma", user_name="Ravi")

        # Shared channel C1: alpha (main=true) trusts U1, B1=U1, UA1; beta (main=false) trusts U1, BBETA=U1, UB1.
        # Channel C2: gamma (main=false) — all projects on C2 have main=false.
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
        (repo_c / "forge.toml").write_text(
            '[slack]\nchannel = "C2"\nalias = "gamma"\n\n'
            '[slack.bots]\nBG = "U1"\n',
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
            'sessions = ["beta-main"]\n\n'
            f'[projects.{json.dumps(str(repo_c))}]\n'
            'channel = "C2"\n'
            'alias = "gamma"\n'
            'main = false\n'
            'sessions = ["gamma-main"]\n',
        )
        log_path = harness.xdg / "forge" / "slack" / "listener.log"

        def _status_json() -> dict:
            res = harness.run("status", "--json", cwd=repo_a)
            assert res.returncode == 0, res.stderr
            return json.loads(res.stdout)

        def _status_plain() -> str:
            res = harness.run("status", cwd=repo_a)
            assert res.returncode == 0, res.stderr
            return res.stdout

        try:
            # 1. Stopped listener reports 0 in JSON.
            assert _status_json()["dropped_unlisted_mentions"] == 0

            started = harness.run("listen", "--background")
            assert started.returncode == 0, started.stderr
            assert _status_json()["dropped_unlisted_mentions"] == 0
            assert "Dropped unlisted bot mentions: 0" in _status_plain()

            secret_phrase = "SUPER_SECRET_BODY_DO_NOT_LOG"
            # 2. Channel-wide unlisted human mentioning <@UBOT1> increments (count = 1).
            harness.push_event(
                "ev-uh-1",
                _human_payload("ev-uh-1", "U_UNLISTED", f"<@UBOT1> {secret_phrase}", "1700004001.000100"),
            )
            assert _status_json()["dropped_unlisted_mentions"] == 1
            assert "Dropped unlisted bot mentions: 1" in _status_plain()

            # 3. Retry of same event_id does not double-increment (count = 1).
            harness.push_event(
                "ev-uh-1",
                _human_payload("ev-uh-1", "U_UNLISTED", f"<@UBOT1> {secret_phrase}", "1700004001.000100"),
            )
            assert _status_json()["dropped_unlisted_mentions"] == 1

            # 4. Channel-wide unlisted bot mentioning <@UBOT1> (in recipient list and in body
            #    of a valid envelope addressed to another user) increments (count = 3).
            harness.push_event(
                "ev-ub-1",
                _bot_payload(
                    "ev-ub-1", "B_UNLISTED", f"<@UBOT1> alpha-main:\nFrom U9 other\n{secret_phrase}",
                    "1700004002.000100",
                ),
            )
            assert _status_json()["dropped_unlisted_mentions"] == 2
            harness.push_event(
                "ev-ub-body",
                _bot_payload(
                    "ev-ub-body", "B_UNLISTED", f"<@U9>\nFrom U9 other\nhey <@UBOT1> {secret_phrase}",
                    "1700004002.000200",
                ),
            )
            assert _status_json()["dropped_unlisted_mentions"] == 3

            # 5. Non-incrementing cases: owner-only <@U1>, plain chat, unknown session token,
            #    and bare mention (human or unlisted bot body) on C2 where all projects have
            #    main = false (count stays 3).
            for idx, payload in enumerate([
                _human_payload("ev-no-1", "U_UNLISTED", "<@U1> hello owner only", "1700004003.000101"),
                _human_payload("ev-no-2", "U_UNLISTED", "just plain chat", "1700004003.000102"),
                _human_payload("ev-no-3", "U_UNLISTED", "<@UBOT1> unknown-sess: hi", "1700004003.000103"),
                _human_payload("ev-no-4", "U_UNLISTED", "<@UBOT1> bare on no-main channel", "1700004003.000104", channel="C2"),
                _bot_payload(
                    "ev-no-5", "B_UNLISTED", "<@U9>\nFrom U9 other\nhey <@UBOT1> on C2",
                    "1700004003.000105", channel="C2",
                ),
            ], start=1):
                harness.push_event(f"ev-no-{idx}", payload)
            assert _status_json()["dropped_unlisted_mentions"] == 3

            # 6. Shared-channel project-scoped unlisted human (UB1 is only in beta) targeting alpha-main (count = 4).
            harness.push_event(
                "ev-sc-h",
                _human_payload("ev-sc-h", "UB1", "<@UBOT1> alpha-main: hi from beta human", "1700004004.000100"),
            )
            assert _status_json()["dropped_unlisted_mentions"] == 4

            # 7. Shared-channel project-scoped unlisted bot (BBETA is only in beta) targeting alpha-main
            #    inside beta's tracked thread: untracks beta AND increments inside one event gate (count = 5).
            w_bm = harness.start_wait("beta-main", cwd=repo_b)
            t_beta = "1700004005.000100"
            harness.push_event(
                "ev-track-beta",
                _human_payload("ev-track-beta", "UB1", "<@U1> beta-main: watch this", t_beta),
            )
            assert harness.finish_wait(w_bm)["event_id"] == "ev-track-beta"
            w_bm = harness.start_wait("beta-main", cwd=repo_b)
            harness.push_event(
                "ev-sc-b",
                _bot_payload(
                    "ev-sc-b", "BBETA", "<@UBOT1> alpha-main:\nFrom U1 beta-main\n[handoff] cross-project",
                    "1700004005.000200", thread_ts=t_beta,
                ),
            )
            assert _status_json()["dropped_unlisted_mentions"] == 5
            harness.push_event(
                "ev-after-beta-untrack",
                _human_payload("ev-after-beta-untrack", "UB1", "still following?", "1700004005.000300", thread_ts=t_beta),
            )
            assert w_bm.poll() is None

            # 7b. Mixed authorized + unauthorized recipients for BBETA: delivers to beta-main AND
            #     counts/warns for dropped alpha-main within one dedup gate (count = 6); retry keeps 6.
            harness.push_event(
                "ev-sc-b-mixed",
                _bot_payload(
                    "ev-sc-b-mixed", "BBETA",
                    "<@UBOT1> beta-main: <@UBOT1> alpha-main:\nFrom U1 beta-ui\n[ask] mixed recipients",
                    "1700004005.000400",
                ),
            )
            rec_mixed = harness.finish_wait(w_bm)
            assert rec_mixed["event_id"] == "ev-sc-b-mixed"
            assert _status_json()["dropped_unlisted_mentions"] == 6
            harness.push_event(
                "ev-sc-b-mixed",
                _bot_payload(
                    "ev-sc-b-mixed", "BBETA",
                    "<@UBOT1> beta-main: <@UBOT1> alpha-main:\nFrom U1 beta-ui\n[ask] mixed recipients",
                    "1700004005.000400",
                ),
            )
            assert _status_json()["dropped_unlisted_mentions"] == 6

            # 7c. Mixed recipients where the authorized recipient is a self-echo still counts
            #     the dropped unauthorized recipient (count = 7).
            w_bm = harness.start_wait("beta-main", cwd=repo_b)
            harness.push_event(
                "ev-sc-b-mixed-self",
                _bot_payload(
                    "ev-sc-b-mixed-self", "BBETA",
                    "<@UBOT1> beta-main: <@UBOT1> alpha-main:\nFrom U1 beta-main\n[ask] mixed self-echo",
                    "1700004005.000500",
                ),
            )
            assert w_bm.poll() is None
            assert _status_json()["dropped_unlisted_mentions"] == 7

            # 8. Listed mention delivers normally and does not increment (count stays 7).
            w_am = harness.start_wait("alpha-main", cwd=repo_a)
            harness.push_event(
                "ev-listed",
                _human_payload("ev-listed", "UA1", "<@UBOT1> alpha-main: legitimate ping", "1700004006.000100"),
            )
            rec = harness.finish_wait(w_am)
            assert rec["event_id"] == "ev-listed"
            assert _status_json()["dropped_unlisted_mentions"] == 7

            # 9. Warning log names channel, unlisted IDs, and config sections, never message text or tokens.
            log_text = log_path.read_text(encoding="utf-8")
            for expected in ("C1", "U_UNLISTED", "B_UNLISTED", "UB1", "BBETA", "[people]", "[bots]"):
                assert expected in log_text, expected
            for forbidden in (secret_phrase, "xapp-U1", "xoxb-U1"):
                assert forbidden not in log_text, forbidden

            # 10. Older running listener omitting dropped_unlisted_mentions reports null / unavailable.
            harness.stop()
            forge_dir = harness.xdg / "forge"
            legacy_ready = root / "legacy-ready"
            legacy_script = (
                "import json, os, signal, sys\n"
                "from pathlib import Path\n"
                "from forge import slack_inbox\n"
                "inbox_path = slack_inbox.inbox(Path(sys.argv[1]), 'U1')\n"
                "stop = False\n"
                "def _sig(*_a):\n"
                "    global stop\n"
                "    stop = True\n"
                "signal.signal(signal.SIGTERM, _sig)\n"
                "with slack_inbox.open_inbox(inbox_path) as server:\n"
                "    server.settimeout(0.1)\n"
                "    Path(sys.argv[2]).write_text('ready', encoding='utf-8')\n"
                "    while not stop:\n"
                "        try:\n"
                "            conn, _ = server.accept()\n"
                "        except TimeoutError:\n"
                "            continue\n"
                "        with conn:\n"
                "            conn.recv(4096)\n"
                "            reply = {'ok': True, 'running': True, 'connected': True, 'pid': os.getpid(), 'sessions': []}\n"
                "            conn.sendall(json.dumps(reply).encode() + b'\\n')\n"
            )
            legacy_proc = subprocess.Popen(
                [sys.executable, "-P", "-c", legacy_script, str(forge_dir), str(legacy_ready)],
                cwd=root, env=harness.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            harness.child_procs.append(legacy_proc)
            _wait_until(legacy_ready.exists, message="legacy listener stub did not bind inbox")
            old_json = _status_json()
            assert old_json["running"] is True
            assert old_json["dropped_unlisted_mentions"] is None
            old_plain = _status_plain()
            assert (
                "Dropped unlisted bot mentions: unavailable (older listener; "
                "restart with: forge-slack stop && forge-slack listen --background)"
            ) in old_plain
            legacy_proc.terminate()
            legacy_proc.wait(timeout=5)
        finally:
            harness.stop()
