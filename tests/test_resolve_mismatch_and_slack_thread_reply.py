"""Resolve refusals name the actual mismatch and Slack ask format; plain ask-thread replies verify resolve.

Test-audit:
1. Protects the contract that (a) ask_tool.verify_resolve names the actual prompt, item, or id
   mismatch instead of always saying "conflicting identifier", (b) the refusal message prints the
   exact Slack reply format ("resolve <target> <choice>"), and (c) plain choice replies such as
   "Accept" from the local owner in a forge-slack ask thread tracked for that item are recorded
   and accepted by forge close --resolve, while teammate, prose, and untracked replies are ignored.
2. Regressions: generic "conflicting identifier" refusal on prompt mismatch, missing
   "resolve <target> <choice>" hint in refusal output, or plain choice replies in a tracked ask
   thread failing to record or verify.
3. Closest existing tests: tests/test_ask_tool.py and tests/test_resolve_prompt_exact_title_match.py.
   Neither checks the mismatch reason text, the exact Slack format hint in refusals, or a plain
   choice reply inside a tracked forge-slack ask thread.
4. Drives real forge CLI commands, the real Antigravity ask_question hook, and a real forge-slack
   listener process with third-party Slack socket faking only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from test_ask_tool import _send_slack, _store_files
from test_close import blocked, env, finding  # noqa: F401 -- pytest fixture
from test_close_holds_after_three_blocked_reviews import client_item
from test_resolve_prompt_exact_title_match import _record_agy_answer, _set_agy, _stop_fix
from test_slack_wake import ROOT, _open_channel, _setup_workspace, _start_listener, _stop_listener, _wait_until

STORY = "FORGE-RESOLVE-MISMATCH-1"


def test_1_resolve_refusal_names_actual_mismatch_and_slack_format(env, tmp_path, monkeypatch):
    client_item(env, tmp_path, False)
    item, where = env.start(
        "mismatch-fix",
        "fix/mismatch-fix",
        ".factory/fixes/mismatch-fix.json",
        {"kind": "fix", "why": "Fix mismatch reporting", "done_when": "Refusals name the real mismatch."},
        {"app.py": "print('hello')\n"},
    )
    _stop_fix(env, item, where)
    _set_agy(monkeypatch, "conv-resolve-mismatch-1")

    # 1. Refusal with no answer prints the exact Slack reply format.
    no_answer = env.close(item, "--resolve", "accept", "--reason", "Owner accepted", verify=False)
    assert no_answer.returncode == 1
    assert "resolve <target> <choice>" in no_answer.stderr
    assert f"resolve {item} <more|split|accept>" in no_answer.stderr

    # 2. Prompt mismatch names the actual prompt instead of saying "conflicting identifier".
    wrong_prompt = "How should Forge handle some unrelated question?"
    _record_agy_answer(
        env.repo, monkeypatch, tmp_path / "agy-home-1", where, "conv-resolve-mismatch-1",
        wrong_prompt, ["One more round", "Split", "Accept"], "Accept", idx=0,
    )
    mismatch = env.close(item, "--resolve", "accept", "--reason", "Owner accepted", verify=False)
    assert mismatch.returncode == 1
    assert "conflicting identifier" not in mismatch.stderr
    assert wrong_prompt in mismatch.stderr
    assert "How should Forge handle Fix mismatch reporting?" in mismatch.stderr
    assert "resolve <target> <choice>" in mismatch.stderr

    # 3. Wrong-item binding names the captured item mismatch instead of "conflicting identifier".
    other_item, other_where = env.start(
        "other-fix",
        "fix/other-fix",
        ".factory/fixes/other-fix.json",
        {"kind": "fix", "why": "Other fix", "done_when": "Done."},
        {"other.py": "print('other')\n"},
    )
    _record_agy_answer(
        env.repo, monkeypatch, tmp_path / "agy-home-1", other_where, "conv-resolve-mismatch-1",
        "How should Forge handle Fix mismatch reporting?",
        ["One more round", "Split", "Accept"], "Accept", idx=1,
    )
    wrong_item = env.close(item, "--resolve", "accept", "--reason", "Owner accepted", verify=False)
    assert wrong_item.returncode == 1
    assert "conflicting identifier" not in wrong_item.stderr
    assert other_item in wrong_item.stderr and item in wrong_item.stderr


def test_2_plain_choice_reply_in_slack_ask_thread_verifies_resolve(env, tmp_path, monkeypatch):
    client_item(env, tmp_path, False)
    item, where = env.start(
        "slack-thread-fix",
        "fix/slack-thread-fix",
        ".factory/fixes/slack-thread-fix.json",
        {"kind": "fix", "why": "Accept plain Slack thread reply", "done_when": "Plain reply verifies resolve."},
        {"app.py": "print('hello')\n"},
    )
    _stop_fix(env, item, where)
    for var in ("ANTIGRAVITY_CONVERSATION_ID", "CLAUDECODE", "CODEX_THREAD_ID", "FORGE_RUNNER", "FORGE_WORKER"):
        monkeypatch.delenv(var, raising=False)

    now_epoch = int(datetime.now(timezone.utc).timestamp())
    ask_thread_ts = f"{now_epoch - 5}.0"
    other_thread_ts = f"{now_epoch - 4}.0"
    tmp_dir = "/tmp" if os.path.isdir("/tmp") and os.access("/tmp", os.W_OK) else None
    with tempfile.TemporaryDirectory(prefix="sr-", dir=tmp_dir) as temporary:
        slack_root = Path(temporary)
        s_home, _unused_checkout, s_cfg, s_fake = _setup_workspace(slack_root)
        toml_path = s_cfg / "forge" / "slack.toml"
        toml_path.write_text(
            toml_path.read_text(encoding="utf-8").replace(
                json.dumps(str(_unused_checkout.resolve())),
                json.dumps(str(env.repo.path.resolve())),
            ) + '\n[people]\nteammate = "U3"\n',
            encoding="utf-8",
        )
        os.chmod(toml_path, 0o600)
        ch_procs: list = []
        ch_readers: list = []
        ch_env = {
            **os.environ,
            "HOME": str(s_home),
            "XDG_CONFIG_HOME": str(s_cfg),
            "PYTHONPATH": os.pathsep.join((str(ROOT / "src"), os.environ.get("PYTHONPATH", ""))),
        }
        proc, _out_q, _err, _lock, threads = _start_listener(slack_root, s_home, env.repo.path, s_cfg, s_fake)
        try:
            _open_channel(env.repo.path, ch_env, "main", ch_procs, ch_readers)
            # Track the ask thread via the same notify_thread RPC that forge-slack send --kind ask --item uses.
            tracked = subprocess.run(
                [sys.executable, "-c", (
                    "from pathlib import Path; from forge.state import slack_inbox; "
                    f"p = slack_inbox.inbox(Path({json.dumps(str(s_cfg / 'forge'))}), 'U1'); "
                    f"assert slack_inbox.notify_thread(p, 'track_thread', 'C1', {json.dumps(ask_thread_ts)}, "
                    f"session='main', item={json.dumps(item)})"
                )],
                env=ch_env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            assert tracked.returncode == 0, tracked.stdout + tracked.stderr
            # Plain choice from teammate -> ignored.
            _send_slack(proc, "301", text="Accept", ts=f"{now_epoch + 1}.000301", thread_ts=ask_thread_ts, user="U3")
            # Non-choice prose from local owner in ask thread -> ignored.
            _send_slack(proc, "302", text="Thanks, looking now", ts=f"{now_epoch + 2}.000302", thread_ts=ask_thread_ts, user="U1")
            # Plain choice from local owner in an untracked thread -> ignored.
            _send_slack(proc, "303", text="<@U1> Accept", ts=f"{now_epoch + 3}.000303", thread_ts=other_thread_ts, user="U1")
            # Plain choice from local owner in the tracked ask thread -> recorded.
            _send_slack(proc, "304", text="Accept", ts=f"{now_epoch + 4}.000304", thread_ts=ask_thread_ts, user="U1")
            acks = slack_root / "acks.log"
            _wait_until(
                lambda: acks.is_file() and all(f"env-{eid}" in acks.read_text(encoding="utf-8")
                                               for eid in ("301", "302", "303", "304")),
                timeout=5.0,
                message="expected all Slack ask-thread events to be acked",
            )
            _wait_until(
                lambda: bool(_store_files(env.repo.path)),
                timeout=5.0,
                message="expected plain Accept reply in ask thread to be recorded",
            )
        finally:
            for ch_proc in ch_procs:
                if ch_proc.stdin:
                    ch_proc.stdin.close()
                if ch_proc.poll() is None:
                    ch_proc.terminate()
                ch_proc.wait(timeout=5)
                for stream in (ch_proc.stdout, ch_proc.stderr):
                    if stream:
                        stream.close()
            for reader in ch_readers:
                reader.join(timeout=5)
                assert not reader.is_alive()
            _stop_listener(proc, threads)

    recs = {rec["event_id"]: rec for rec in _store_files(env.repo.path).values()}
    assert set(recs) == {"304"}, recs
    assert recs["304"]["target"] == item and recs["304"]["choice"] == "accept"
    resolved = env.close(item, "--resolve", "accept", "--reason", "Owner accepted in Slack", verify=False)
    assert resolved.returncode == 0, resolved.stdout + resolved.stderr
