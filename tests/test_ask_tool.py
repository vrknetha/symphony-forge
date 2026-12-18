"""Host question-tool stop prompts, option formatting, and synced coordinator/worker guides.

Test-audit:
1. Protects the contract that review/cold-read/sign-off/stuck stops and worker questions with
   options emit the active host's exact interactive question tool (plus Codex Default-mode typed
   confirmation line), keep saved stuck/worker text host-independent, parse inline comma+or
   choices cleanly, leave plain worker questions unchanged, and sync AGENTS.md, SKILL.md,
   run-reference.md, and brief.md.
2. Regressions: wrong or missing host tool name, baking host text into saved stuck/worker state so
   another host renders the wrong tool, omitting target-specific Codex typed confirmation on worker
   options or native handback, combining the last two inline comma+or alternatives into one option,
   breaking plain worker questions, or missing guide instructions.
3. Closest existing tests: test_pending_owner_choices.py, test_stuck_worker_asks.py,
   test_steer_question.py, and test_short_guide.py. None tests host-specific question-tool routing
   across Antigravity, Claude Code, Codex (Default + Plan Mode), and no-host environments, real
   cross-host stuck-stop creation and wait-notice rendering, inline comma+or option parsing, or
   Claude/Codex native handback option formatting.
4. Drives real forge CLI commands via subprocesses with no production test seams.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import Repo
from test_agy_chat_approval import _answer as _agy_answer
from test_agy_chat_approval import _event as _agy_event
from test_close import ROOT, STORY_DOC, env  # noqa: F401 -- pytest fixture
from test_land import land  # noqa: F401 -- pytest fixture
from test_setup import _fresh_client
from test_slack_wake import (
    _open_channel,
    _setup_workspace,
    _start_listener,
    _stop_listener,
    _wait_until,
)
from test_story import hook, new_story, setup as setup_story
from test_stuck_worker_asks import _rounds
from test_tools_session_hold import Session

STORY = "FORGE-ASKTOOL-1"

HOST_ENVS = {
    "antigravity": {"ANTIGRAVITY_CONVERSATION_ID": "conv-ask-tool"},
    "claude": {"CLAUDECODE": "1"},
    "codex": {"CODEX_THREAD_ID": "thr-ask-tool"},
    "none": {},
}


def _set_host(monkeypatch, host: str) -> None:
    for var in ("ANTIGRAVITY_CONVERSATION_ID", "CLAUDECODE", "CODEX_THREAD_ID",
                "FORGE_RUNNER", "FORGE_RUNNER_AS", "FORGE_WORKER"):
        monkeypatch.delenv(var, raising=False)
    for key, value in HOST_ENVS[host].items():
        monkeypatch.setenv(key, value)


def _assert_host_stop(text: str, host: str, *, target: str, prompt: str,
                      options: list[str], codex_choices: str, switch_note: bool = False) -> None:
    quoted = ", ".join(f'"{opt}"' for opt in options)
    slug = re.sub(r"[^a-z0-9]+", "_", target.lower()).strip("_") or "stop"
    qid = f"resolve_{slug}"
    typed = f"resolve {target} <{codex_choices}>"
    if host == "antigravity":
        assert f'Ask the owner with ask_question (single-choice), prompt "{prompt}", options: {quoted}.' in text, text
        assert "AskUserQuestion" not in text and "request_user_input" not in text
    elif host == "claude":
        assert f'Ask the owner with AskUserQuestion (single-choice), prompt "{prompt}", options: {quoted}.' in text, text
        assert "ask_question" not in text and "request_user_input" not in text
    elif host == "codex":
        assert f"`{typed}`" in text, text
        if switch_note:
            assert f"`resolve {target} switch <claude|codex|antigravity>`" in text, text
        assert f'request_user_input (id "{qid}", prompt "{prompt}", options: {quoted})' in text, text
        assert "ask_question" not in text and "AskUserQuestion" not in text
    else:
        assert f'ask_question (Antigravity) or AskUserQuestion (Claude Code), prompt "{prompt}", options: {quoted}' in text, text
        assert f"`{typed}`" in text and f'request_user_input (id "{qid}")' in text, text


def _assert_host_worker_options(text: str, host: str, *, target: str, options: list[str]) -> None:
    quoted = ", ".join(f'"{opt}"' for opt in options)
    slug = re.sub(r"[^a-z0-9]+", "_", target.lower()).strip("_") or "stop"
    qid = f"resolve_{slug}"
    typed = f"resolve {target} <choice>"
    if host == "antigravity":
        assert f"Ask the owner with ask_question (single-choice) using options: {quoted}." in text, text
        assert "AskUserQuestion" not in text and "request_user_input" not in text
    elif host == "claude":
        assert f"Ask the owner with AskUserQuestion (single-choice) using options: {quoted}." in text, text
        assert "ask_question" not in text and "request_user_input" not in text
    elif host == "codex":
        assert (f"In Codex Default chat, ask the owner to reply with `{typed}` choosing one of: {quoted}; "
                f'in Codex Plan Mode, use request_user_input (id "{qid}") with those options.') in text, text
        assert "ask_question" not in text and "AskUserQuestion" not in text
    else:
        assert (f"Ask the owner with ask_question (Antigravity) or AskUserQuestion (Claude Code), "
                f'or in Codex ask them to reply with `{typed}` in Default chat or use request_user_input (id "{qid}") '
                f"in Plan Mode, using options: {quoted}.") in text, text


def test_1_stop_messages_and_synced_guides_name_the_host_question_tool(land, gh, tmp_path, monkeypatch):
    # 1. Real two-round stuck-worker stop created under Claude, displayed under other hosts
    #    through close, next, and wait notice (Plan check 8).
    stuck_item = _rounds(land, "failing")
    _set_host(monkeypatch, "claude")
    claude_host = Session(land.repo, tmp_path / "claude-stuck", "claude-session")
    try:
        created = claude_host.forge("work", stuck_item)
    finally:
        claude_host.close()
    assert created.returncode == 1, created.stdout + created.stderr
    stuck_prompt = "How should Forge handle Readme greets new readers?"
    stuck_opts = ["Switch to Codex", "Keep Claude for one more round", "Narrow", "Split"]
    _assert_host_stop(created.stderr, "claude", target=stuck_item, prompt=stuck_prompt,
                      options=stuck_opts, codex_choices="switch|same|narrow|split", switch_note=True)

    saved_stop = json.loads(
        land.repo.git("show", f"fix/{stuck_item}:.factory/fixes/{stuck_item}.json")
    )["stop"]
    for forbidden in ("ask_question", "AskUserQuestion", "request_user_input", f"resolve {stuck_item}"):
        assert forbidden not in saved_stop["question"]

    for host in ("codex", "antigravity", "claude", "none"):
        _set_host(monkeypatch, host)
        closed = land.close(stuck_item)
        assert closed.returncode == 1
        _assert_host_stop(closed.stderr, host, target=stuck_item, prompt=stuck_prompt,
                          options=stuck_opts, codex_choices="switch|same|narrow|split", switch_note=True)
        shown = land.repo.forge("next")
        assert shown.returncode == 0, shown.stderr
        _assert_host_stop(shown.stdout, host, target=stuck_item, prompt=stuck_prompt,
                          options=stuck_opts, codex_choices="switch|same|narrow|split", switch_note=True)

    # Wait notice (stops._remote_wait_stop via forge next --wait) in peer clones renders the active host.
    origin_url = land.repo.git("remote", "get-url", "origin")
    for host in ("codex", "antigravity"):
        peer_dir = tmp_path / f"peer-{host}"
        land.repo.git("clone", "--no-local", "-q", origin_url, str(peer_dir))
        peer = Repo(peer_dir, land.repo.bin)
        _set_host(monkeypatch, host)
        waited = peer.forge("next", "--wait")
        assert waited.returncode == 0, waited.stdout + waited.stderr
        assert f"{stuck_item} needs you:" in waited.stdout
        _assert_host_stop(waited.stdout, host, target=stuck_item, prompt=stuck_prompt,
                          options=stuck_opts, codex_choices="switch|same|narrow|split", switch_note=True)

    # 2. Review round-limit stop (normal task + split fix without Split) across all four host modes.
    _set_host(monkeypatch, "codex")
    item, tree = land.start_approved_task(STORY_DOC)
    state_path = tree / ".factory/stories/SHOP/tasks/T1.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["stop"] = {"round": 2, "at": "2026-10-01T11:00:00+00:00", "wait_id": "task-stop"}
    state_path.write_text(json.dumps(state), encoding="utf-8")

    review_prompt = "How should Forge handle Save a basket (part of Shoppers can save a basket)?"
    for host in HOST_ENVS:
        _set_host(monkeypatch, host)
        closed = land.close(item)
        assert closed.returncode == 1
        _assert_host_stop(closed.stderr, host, target=item, prompt=review_prompt,
                          options=["One more round", "Split", "Accept"], codex_choices="more|split|accept")
        shown = land.repo.forge("next")
        assert shown.returncode == 0, shown.stderr
        _assert_host_stop(shown.stdout, host, target=item, prompt=review_prompt,
                          options=["One more round", "Split", "Accept"], codex_choices="more|split|accept")

    split_item, _ = land.start(
        "split-gap", "fix/split-gap", ".factory/fixes/split-gap.json",
        {"kind": "fix", "why": "Repair split gap", "done_when": "The gap is closed",
         "split_fix": True, "stop": {"round": 2, "at": "2026-10-01T11:00:00+00:00"}},
        {"gap.txt": "gap\n"})
    _set_host(monkeypatch, "codex")
    split_closed = land.close(split_item)
    assert split_closed.returncode == 1
    _assert_host_stop(split_closed.stderr, "codex", target=split_item,
                      prompt="How should Forge handle Repair split gap?",
                      options=["One more round", "Accept"], codex_choices="more|accept")
    assert '"Split"' not in split_closed.stderr

    # A predicted_files size stop is not a stuck-worker choice and must not get stuck options.
    land.start(
        "size-stop", "fix/size-stop", ".factory/fixes/size-stop.json",
        {"kind": "fix", "why": "Big edit", "done_when": "Big edit lands",
         "stop": {"question": "Allow changing 9 code files?", "predicted_files": 9}},
        {"big.txt": "big\n"})
    _set_host(monkeypatch, "antigravity")
    size_next = land.repo.forge("next").stdout
    assert "Allow changing 9 code files?" in size_next
    assert "Switch to" not in size_next.split("Allow changing 9 code files?", 1)[1].split("Next:", 1)[0]

    # 3. Cold-read round-limit stop + client sign-off stop.
    setup_story(land.repo)
    story_tree = new_story(land.repo, "READS")
    spec = story_tree / "docs/specs/billing.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("# Billing emails\n\n## Why\nSend bills.\n\n## Behaviour\nBills arrive.\n", encoding="utf-8")
    spec_hash = land.repo.git("hash-object", "--", "docs/specs/billing.md", cwd=story_tree)
    (story_tree / "docs/specs/billing.read.md").write_text(
        f"---\nreader: codex\nread_at: 2026-10-09T11:00:00+00:00\nread_hash: {spec_hash}\n"
        "round: 2\npassed: no\n---\n\n"
        "## Round 1\n\n1. Earlier issue.\n   Gain 4, Work 1, Harm 4\n   Disposition: cut\n\n"
        "## Round 2\n\n2. Missing retry.\n   Gain 4, Work 1, Harm 4\n",
        encoding="utf-8",
    )
    signoff_path = land.repo.path / ".factory/client-signoff.json"
    signoff_path.parent.mkdir(parents=True, exist_ok=True)
    signoff_path.write_text(json.dumps({
        "stop": True,
        "review": {"findings": [{"title": "Gap", "priority": "P1", "file": "app.py", "line": 1,
                                 "body": "Gain 5, Work 2, Harm 4\nCase: normal use - Missing button."}]},
    }), encoding="utf-8")
    for host in ("antigravity", "claude", "codex", "none"):
        _set_host(monkeypatch, host)
        read_refused = land.repo.forge("read", "billing", cwd=story_tree)
        assert read_refused.returncode == 1
        _assert_host_stop(read_refused.stderr, host, target="billing",
                          prompt="How should Forge handle Billing emails?",
                          options=["One more round", "Split", "Accept"], codex_choices="more|split|accept")
        shown = land.repo.forge("next")
        assert shown.returncode == 0, shown.stderr
        _assert_host_stop(shown.stdout, host, target="billing",
                          prompt="How should Forge handle Billing emails?",
                          options=["One more round", "Split", "Accept"], codex_choices="more|split|accept")
        _assert_host_stop(shown.stdout, host, target="client-signoff",
                          prompt="How should Forge handle Client sign-off?",
                          options=["One more round", "Split", "Accept"], codex_choices="more|split|accept")

    # 4. Worker questions: plain unchanged, bulleted + inline comma+or choices across all hosts,
    #    and native handback under both Claude and Codex (Plan check 7).
    plain_item, _ = land.start(
        "plain-q", "fix/plain-q", ".factory/fixes/plain-q.json",
        {"kind": "fix", "why": "Plain question", "done_when": "Plain question answered"},
        {"plain.txt": "plain\n"})
    plain_record = land.repo.path / ".git/forge/threads/fix/plain-q.json"
    plain_record.parent.mkdir(parents=True, exist_ok=True)
    plain_q = "Question: May I use the existing parser?"
    plain_record.write_text(json.dumps({"question": plain_q}), encoding="utf-8")
    _set_host(monkeypatch, "claude")
    plain_close = land.close(plain_item)
    assert plain_close.stderr == (
        f"The worker is waiting for an answer:\n{plain_q}\n"
        'Next: forge work plain-q --note "<answer>"\n'
    )

    opt_item, _ = land.start(
        "opt-q", "fix/opt-q", ".factory/fixes/opt-q.json",
        {"kind": "fix", "why": "Option question", "done_when": "Option question answered"},
        {"opt.txt": "opt\n"})
    opt_q = "Question: Which export format should this fix use?\nChoices: CSV, JSON or XML"
    opt_record = land.repo.path / ".git/forge/threads/fix/opt-q.json"
    opt_record.write_text(json.dumps({"question": opt_q}), encoding="utf-8")
    for host in HOST_ENVS:
        _set_host(monkeypatch, host)
        closed = land.close(opt_item)
        assert closed.returncode == 1
        _assert_host_worker_options(closed.stderr, host, target=opt_item, options=["CSV", "JSON", "XML"])
        assert '"JSON or XML"' not in closed.stderr
        shown = land.repo.forge("next")
        assert shown.returncode == 0
        _assert_host_worker_options(shown.stdout, host, target=opt_item, options=["CSV", "JSON", "XML"])

    # Native handback prints formatted host instruction under both Claude and Codex without mutating raw text.
    for host_name, session_bin, tool_arg, slug in (
        ("claude", "claude-session", "claude", "native-claude"),
        ("codex", "codex-session", "codex", "native-codex"),
    ):
        native_item, native_tree = land.start(
            slug, f"fix/{slug}", f".factory/fixes/{slug}.json",
            {"kind": "fix", "why": f"Native {host_name} handback", "done_when": "Native handback formats options"},
            {f"{slug}.txt": f"{slug}\n"})
        if host_name == "codex":
            toml = native_tree / "forge.toml"
            land.commit(native_tree, "forge.toml", toml.read_text(encoding="utf-8") + 'codex_fast = "needed"\n')
            codex_home = tmp_path / "codex-home"
            codex_home.mkdir()
            (codex_home / "config.toml").write_text(
                f'[projects.{json.dumps(str(land.repo.path))}]\ntrust_level = "trusted"\n', encoding="utf-8")
            monkeypatch.setenv("CODEX_HOME", str(codex_home))
        _set_host(monkeypatch, host_name)
        session = Session(land.repo, tmp_path / f"native-{host_name}", session_bin)
        try:
            given = session.forge("work", native_item, "--tool", tool_arg, cwd=native_tree)
            assert given.returncode == 0, given.stdout + given.stderr
            round_num = re.search(rf"forge handback {native_item} --round (\d+) --subagent", given.stdout)[1]
            handback_q = "Question: Which format should the export use?\n- CSV\n- JSON\n- XML"
            handed = session.forge("handback", native_item, "--round", round_num, "--subagent", "w1",
                                   input=f"Report: Need one choice.\n\n{handback_q}", cwd=native_tree)
            assert handed.returncode == 0, handed.stdout + handed.stderr
            _assert_host_worker_options(handed.stdout, host_name, target=native_item, options=["CSV", "JSON", "XML"])
            raw_saved = json.loads(
                (land.repo.path / f".git/forge/threads/fix/{native_item}.json").read_text(encoding="utf-8")
            )["question"]
            assert raw_saved == handback_q
        finally:
            session.close()

    # 5. Synced guides in this repo and freshly initialized client repo.
    _set_host(monkeypatch, "codex")
    for path in (
        ROOT / "AGENTS.md",
        ROOT / ".claude/skills/forge/run-reference.md",
        ROOT / ".codex/skills/forge/run-reference.md",
        ROOT / "src/forge/templates/skill.md",
    ):
        text = path.read_text(encoding="utf-8")
        for token in ("ask_question", "AskUserQuestion", "request_user_input",
                      "resolve <target> <choice>", "--resolve", "forge-slack"):
            assert token in text, (path, token)
    def _assert_worker_paragraph(path):
        normalized = " ".join(path.read_text(encoding="utf-8").split())
        start = "When a worker question lists options"
        end = " The answer returns to the same conversation"
        assert start in normalized and end in normalized, path
        worker_section = normalized.split(start, 1)[1].split(end, 1)[0]
        assert "The stop rule:" not in worker_section, (path, worker_section)
        for token in ("ask_question", "AskUserQuestion", "request_user_input", "`resolve <target> <choice>`"):
            assert token in worker_section, (path, token, worker_section)

    for ref_path in (
        ROOT / ".claude/skills/forge/run-reference.md",
        ROOT / ".codex/skills/forge/run-reference.md",
    ):
        _assert_worker_paragraph(ref_path)
    brief_tpl = (ROOT / "src/forge/templates/brief.md").read_text(encoding="utf-8")
    assert "`- <option>`" in brief_tpl and "question tool" in brief_tpl

    client, made = _fresh_client(land.repo, gh, tmp_path / "fresh-client")
    assert made.returncode == 0, made.stdout + made.stderr
    for rel in ("AGENTS.md", ".claude/skills/forge/SKILL.md", ".codex/skills/forge/SKILL.md",
                ".claude/skills/forge/run-reference.md", ".codex/skills/forge/run-reference.md"):
        text = (client / rel).read_text(encoding="utf-8")
        for token in ("ask_question", "AskUserQuestion", "request_user_input",
                      "resolve <target> <choice>", "--resolve", "forge-slack"):
            assert token in text, (rel, token)
    for rel in (".claude/skills/forge/run-reference.md", ".codex/skills/forge/run-reference.md"):
        _assert_worker_paragraph(client / rel)


def _store_files(repo_path: Path) -> dict[str, dict]:
    store = repo_path / ".git/forge/resolve-exchanges"
    if not store.is_dir():
        return {}
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted(store.glob("*.json"))}


def _read_single_new(before: set[str], repo_path: Path) -> tuple[str, dict]:
    current = _store_files(repo_path)
    added = sorted(set(current) - before)
    assert len(added) == 1, f"expected 1 new exchange, got {added}"
    return added[0], current[added[0]]


def _task_touches(tree: Path) -> int:
    return json.loads((tree / ".factory/stories/SHOP/tasks/T1.json").read_text(encoding="utf-8")).get("touches", 0)


def _send_slack(process, event_id: str, *, text: str, ts: str, thread_ts: str,
                team: str = "T1", channel: str = "C1", user: str | None = "U1", bot: str | None = None) -> None:
    event = {"type": "message", "channel": channel, "text": text, "ts": ts, "thread_ts": thread_ts}
    if bot is not None:
        event["bot_id"] = bot
        event["subtype"] = "bot_message"
    elif user is not None:
        event["user"] = user
    payload = {"team_id": team, "event_id": event_id, "event": event}
    process.stdin.write(json.dumps({"envelope_id": f"env-{event_id}", "payload": payload}) + "\n")
    process.stdin.flush()


@pytest.mark.platform
def test_2_hooks_and_slack_record_only_verified_owner_answers(land, tmp_path, monkeypatch):
    # Use a real approved task checkout so we verify recording never dirties tracked .factory files.
    _set_host(monkeypatch, "codex")
    item, tree = land.start_approved_task(STORY_DOC)
    _set_host(monkeypatch, "claude")
    repo = land.repo
    assert repo.git("status", "--porcelain", cwd=tree) == ""
    refusal_file = repo.path / ".git/forge/approval-refused.txt"
    refusal_file.parent.mkdir(parents=True, exist_ok=True)
    refusal_file.write_text("keep-me\n", encoding="utf-8")

    # 1. Claude Code AskUserQuestion: valid record + rejections.
    claude_ok = {
        "hook_event_name": "PostToolUse",
        "cwd": tree.as_posix(),
        "session_id": "claude-sess-1",
        "tool_use_id": "toolu-claude-1",
        "tool_name": "AskUserQuestion",
        "tool_input": {
            "questions": [{
                "question": "How should Forge handle Save a basket?",
                "options": [{"label": "One more round"}, {"label": "Split"}, {"label": "Accept"}],
                "multiSelect": False,
            }],
        },
        "tool_response": {"status": "success", "answers": {"How should Forge handle Save a basket?": "Split"}},
    }
    res = hook(repo, claude_ok)
    assert res.returncode == 0, res.stderr
    name, rec = _read_single_new(set(), repo.path)
    assert rec["runtime"] == "claude" and rec["source"] == "tool"
    assert rec["session"] == "claude-sess-1" and rec["item"] == item
    assert rec["consumed"] is False and rec["answer"] == "Split"
    assert rec["options"] == ["One more round", "Split", "Accept"]
    assert repo.git("status", "--porcelain", cwd=tree) == ""

    # Replay must not overwrite existing marker.
    replay = dict(claude_ok, tool_response={"status": "success", "answers": {"How should Forge handle Save a basket?": "Accept"}})
    assert hook(repo, replay).returncode == 0
    assert _store_files(repo.path)[name]["answer"] == "Split"

    before = set(_store_files(repo.path))
    bad_claude = [
        {**claude_ok, "tool_use_id": "bad-turn", "turn_id": "t1"},  # wrong runtime
        {**claude_ok, "tool_use_id": "bad-agy", "conversationId": "c1"},  # Antigravity-shaped
        {**claude_ok, "tool_use_id": "bad-hook", "hookEventName": "PreInvocation"},  # Antigravity-shaped
        {**claude_ok, "tool_use_id": "bad-agent", "agent_id": "sub1"},  # subagent
        {**claude_ok, "tool_use_id": "bad-nosess", "session_id": ""},  # missing session
        {**claude_ok, "tool_use_id": ""},  # missing event id
        {**claude_ok, "tool_use_id": "bad-cancel", "tool_response": {"status": "cancelled", "answers": {"How should Forge handle Save a basket?": "Split"}}},
        {**claude_ok, "tool_use_id": "bad-skip", "tool_response": {"status": "success", "answers": {"How should Forge handle Save a basket?": "User Skipped"}}},
        {**claude_ok, "tool_use_id": "bad-blank", "tool_response": {"status": "success", "answers": {"How should Forge handle Save a basket?": "   "}}},
        {**claude_ok, "tool_use_id": "bad-multi", "tool_input": {"questions": [{**claude_ok["tool_input"]["questions"][0], "multiSelect": True}]}},
        {**claude_ok, "tool_use_id": "bad-key", "tool_response": {"status": "success", "answers": {"Different question?": "Split"}}},
        {**claude_ok, "tool_use_id": "bad-extra-key", "tool_response": {"status": "success", "answers": {"How should Forge handle Save a basket?": "Split", "Extra?": "Accept"}}},
        {**claude_ok, "tool_use_id": "bad-freetext", "tool_response": {"status": "success", "answers": {"How should Forge handle Save a basket?": "Wait until tomorrow"}}},
    ]
    for bad in bad_claude:
        assert hook(repo, bad).returncode == 0
    for env_key in ("FORGE_WORKER", "FORGE_RUNNER"):
        with monkeypatch.context() as mp:
            mp.setenv(env_key, "1")
            assert hook(repo, {**claude_ok, "tool_use_id": f"bad-{env_key}"}).returncode == 0
    assert set(_store_files(repo.path)) == before

    # 2. Codex Plan Mode request_user_input: valid record + wrong runtime/async rejected.
    codex_ok = {
        "hook_event_name": "PostToolUse",
        "cwd": tree.as_posix(),
        "session_id": "codex-sess-1",
        "turn_id": "codex-turn-tool-1",
        "tool_use_id": "toolu-codex-1",
        "tool_name": "request_user_input",
        "tool_input": {
            "questions": [{
                "id": "resolve_shop_t1",
                "question": "How should Forge handle Save a basket?",
                "options": [{"label": "One more round"}, {"label": "Accept"}],
            }],
        },
        "tool_response": {"status": "completed", "answers": {"resolve_shop_t1": {"answers": ["Accept"]}}},
    }
    before = set(_store_files(repo.path))
    no_turn = dict(codex_ok)
    no_turn.pop("turn_id")
    assert hook(repo, {**no_turn, "tool_use_id": "codex-noturn"}).returncode == 0
    assert hook(repo, {**codex_ok, "tool_use_id": "codex-async", "async": True}).returncode == 0
    # Answer keyed to another question id or only to question text when an id is present -> rejected.
    assert hook(repo, {**codex_ok, "tool_use_id": "codex-wrong-id",
                       "tool_response": {"status": "completed", "answers": {"resolve_shop_t2": {"answers": ["Accept"]}}}}).returncode == 0
    assert hook(repo, {**codex_ok, "tool_use_id": "codex-text-key",
                       "tool_response": {"status": "completed", "answers": {"How should Forge handle Save a basket?": {"answers": ["Accept"]}}}}).returncode == 0
    assert hook(repo, {**codex_ok, "tool_use_id": "codex-extra-key",
                       "tool_response": {"status": "completed", "answers": {"resolve_shop_t1": {"answers": ["Accept"]}, "resolve_shop_t2": {"answers": ["Split"]}}}}).returncode == 0
    assert hook(repo, {**codex_ok, "tool_use_id": "codex-freetext",
                       "tool_response": {"status": "completed", "answers": {"resolve_shop_t1": {"answers": ["Let us wait"]}}}}).returncode == 0
    assert set(_store_files(repo.path)) == before
    assert hook(repo, {**codex_ok, "tool_use_id": "toolu-codex-real"}).returncode == 0
    _, codex_rec = _read_single_new(before, repo.path)
    assert codex_rec["runtime"] == "codex" and codex_rec["source"] == "tool"
    assert codex_rec["id"] == "resolve_shop_t1" and codex_rec["answer"] == "Accept"
    assert _task_touches(tree) == 0

    # 3. Codex Default-mode UserPromptSubmit typed replies.
    typed_base = {
        "hook_event_name": "UserPromptSubmit",
        "cwd": tree.as_posix(),
        "session_id": "codex-chat-1",
        "turn_id": "chat-turn-1",
    }
    before = set(_store_files(repo.path))
    for bad_prompt in (
        "please resolve SHOP/T1 accept",
        "ordinary chat message",
        "resolve SHOP/T1 accept codex",
        "resolve SHOP/T1 split antigravity",
    ):
        r = hook(repo, {**typed_base, "prompt": bad_prompt, "turn_id": f"bad-{hash(bad_prompt)}"})
        assert r.returncode == 0 and r.stdout == ""
    for bad in (
        {**typed_base, "prompt": f"resolve {item} accept", "turn_id": "t-agent", "agent_id": "sub"},
        {**typed_base, "prompt": f"resolve {item} accept", "turn_id": ""},
        {**typed_base, "prompt": f"resolve {item} accept", "session_id": ""},
        {**typed_base, "prompt": f"resolve {item} accept", "turn_id": "t-agy", "conversationId": "c1"},
    ):
        assert hook(repo, bad).returncode == 0
    for env_key in ("FORGE_WORKER", "FORGE_RUNNER"):
        with monkeypatch.context() as mp:
            mp.setenv(env_key, "1")
            assert hook(repo, {**typed_base, "prompt": f"resolve {item} accept", "turn_id": f"t-{env_key}"}).returncode == 0
    assert set(_store_files(repo.path)) == before

    first = hook(repo, {**typed_base, "prompt": f"  RESOLVE {item.lower()} Accept  "})
    assert first.returncode == 0 and "Recorded resolve confirmation" in first.stdout
    typed_name, typed_rec = _read_single_new(before, repo.path)
    assert typed_rec["runtime"] == "codex" and typed_rec["source"] == "typed"
    assert typed_rec["target"] == item.lower() and typed_rec["choice"] == "accept" and typed_rec["tool"] == ""
    assert refusal_file.read_text(encoding="utf-8") == "keep-me\n"
    assert repo.git("status", "--porcelain", cwd=tree) == ""

    # Replay is silent and does not overwrite.
    again = hook(repo, {**typed_base, "prompt": f"resolve {item} split"})
    assert again.returncode == 0 and again.stdout == ""
    assert _store_files(repo.path)[typed_name]["choice"] == "accept"

    before = set(_store_files(repo.path))
    sw = hook(repo, {**typed_base, "turn_id": "chat-turn-2", "prompt": f"resolve {item} switch antigravity"})
    assert sw.returncode == 0 and "antigravity" in sw.stdout
    _, sw_rec = _read_single_new(before, repo.path)
    assert sw_rec["choice"] == "switch" and sw_rec["tool"] == "antigravity"

    # 4. Antigravity ask_question via PreInvocation transcript.
    home = tmp_path / "agy-home"
    log = home / ".gemini/antigravity-cli/brain/agy-chat/.system_generated/logs/transcript_full.jsonl"
    log.parent.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "agy-chat")
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)

    def _agy_step(idx: int, prompt: str, question: str, options: list[str], choice: str, **q_extra):
        planner = {
            "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE", "content": "",
            "tool_calls": [{"name": "ask_question", "args": {"questions": [{"question": question, "options": options, **q_extra}]}}],
        }
        ev = _agy_event(repo, log, idx, prompt, planner, _agy_answer(choice))
        ev["conversationId"] = "agy-chat"
        ev["rootConversationId"] = "agy-chat"
        ev["cwd"] = tree.as_posix()
        return ev

    # Multi-select and free-text resolve questions are rejected and skip _touch.
    before = set(_store_files(repo.path))
    multi_ev = _agy_step(0, "review", "How should Forge handle Save a basket?",
                         ["One more round", "Split", "Accept"], "Split", is_multi_select=True)
    assert hook(repo, multi_ev).returncode == 0
    free_ev = _agy_step(3, "review", "How should Forge handle Save a basket?",
                        ["One more round", "Split", "Accept"], "Maybe later", is_multi_select=False)
    assert hook(repo, free_ev).returncode == 0
    assert set(_store_files(repo.path)) == before
    assert repo.git("status", "--porcelain", cwd=tree) == ""

    # Valid single-choice resolve question records cleanly and skips _touch.
    ok_ev = _agy_step(6, "review", "How should Forge handle Save a basket?",
                      ["One more round", "Split", "Accept"], "Split", is_multi_select=False)
    assert hook(repo, ok_ev).returncode == 0
    _, agy_rec = _read_single_new(before, repo.path)
    assert agy_rec["runtime"] == "antigravity" and agy_rec["source"] == "tool"
    assert agy_rec["session"] == "agy-chat" and agy_rec["item"] == item and agy_rec["answer"] == "Split"
    assert repo.git("status", "--porcelain", cwd=tree) == ""

    # Mixed Antigravity call (resolve + ordinary) records resolve AND preserves ordinary touch.
    before = set(_store_files(repo.path))
    mixed_planner = {
        "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE", "content": "",
        "tool_calls": [{"name": "ask_question", "args": {"questions": [
            {"question": "How should Forge handle Save a basket?", "options": ["One more round", "Split", "Accept"], "is_multi_select": False},
            {"question": "Which export colour?", "options": ["Blue", "Red"], "is_multi_select": False},
        ]}}],
    }
    mixed_ev = _agy_event(repo, log, 9, "mixed", mixed_planner, _agy_answer("Accept\nA2: Blue"))
    mixed_ev["conversationId"] = "agy-chat"
    mixed_ev["rootConversationId"] = "agy-chat"
    mixed_ev["cwd"] = tree.as_posix()
    assert hook(repo, mixed_ev).returncode == 0
    _, mixed_rec = _read_single_new(before, repo.path)
    assert mixed_rec["answer"] == "Accept"
    assert _task_touches(tree) == 1

    # Ordinary Antigravity question containing "Accept" (not a full resolve option set) calls _touch.
    before = set(_store_files(repo.path))
    accept_ev = _agy_step(12, "terms", "Accept the draft?", ["Accept", "Decline"], "Accept")
    assert hook(repo, accept_ev).returncode == 0
    assert set(_store_files(repo.path)) == before
    assert _task_touches(tree) == 2

    # Ordinary non-resolve Antigravity question records nothing in resolve-exchanges and calls _touch.
    before = set(_store_files(repo.path))
    ord_ev = _agy_step(15, "colour", "Which colour?", ["Blue", "Red"], "Blue")
    assert hook(repo, ord_ev).returncode == 0
    assert set(_store_files(repo.path)) == before
    assert _task_touches(tree) == 3

    # Claude/Codex incomplete option sets, resolve_ ids, and mixed multi-question calls.
    _set_host(monkeypatch, "claude")
    before = set(_store_files(repo.path))
    touches = _task_touches(tree)
    for idx, ord_q, ord_ans in (
        (1, {"question": "Accept terms?", "options": [{"label": "Accept"}, {"label": "Decline"}]}, {"Accept terms?": "Accept"}),
        (2, {"id": "resolve_colour", "question": "Pick colour?", "options": [{"label": "Blue"}, {"label": "Red"}]}, {"resolve_colour": "Blue"}),
        (3, {"question": "Incomplete?", "options": [{"label": "One more round"}, {"label": "Accept"}, {"label": "Cancel"}]}, {"Incomplete?": "Accept"}),
    ):
        r = hook(repo, {
            **claude_ok, "tool_use_id": f"claude-ord-{idx}",
            "tool_input": {"questions": [ord_q]},
            "tool_response": {"status": "success", "answers": ord_ans},
        })
        assert r.returncode == 0
        touches += 1
        assert _task_touches(tree) == touches
    assert set(_store_files(repo.path)) == before

    # Mixed Claude call with both answered records resolve AND keeps the ordinary touch.
    mixed_claude = {
        **claude_ok, "tool_use_id": "claude-mixed-1",
        "tool_input": {"questions": [
            claude_ok["tool_input"]["questions"][0],
            {"question": "Which theme?", "options": [{"label": "Light"}, {"label": "Dark"}]},
        ]},
        "tool_response": {"status": "success", "answers": {
            "How should Forge handle Save a basket?": "One more round",
            "Which theme?": "Dark",
        }},
    }
    assert hook(repo, mixed_claude).returncode == 0
    _, mc_rec = _read_single_new(before, repo.path)
    assert mc_rec["runtime"] == "claude" and mc_rec["answer"] == "One more round"
    touches += 1
    assert _task_touches(tree) == touches

    # Mixed Claude call with ordinary question skipped records resolve and skips _touch.
    before = set(_store_files(repo.path))
    mixed_skip = {
        **mixed_claude, "tool_use_id": "claude-mixed-skip",
        "tool_response": {"status": "success", "answers": {
            "How should Forge handle Save a basket?": "Accept",
            "Which theme?": "User Skipped",
        }},
    }
    assert hook(repo, mixed_skip).returncode == 0
    _, mcs_rec = _read_single_new(before, repo.path)
    assert mcs_rec["answer"] == "Accept"
    assert _task_touches(tree) == touches

    # Mixed Codex call with both answered records resolve AND keeps the ordinary touch.
    before = set(_store_files(repo.path))
    mixed_codex = {
        **codex_ok, "tool_use_id": "codex-mixed-1",
        "tool_input": {"questions": [
            codex_ok["tool_input"]["questions"][0],
            {"id": "theme", "question": "Which theme?", "options": [{"label": "Light"}, {"label": "Dark"}]},
        ]},
        "tool_response": {"status": "completed", "answers": {
            "resolve_shop_t1": {"answers": ["One more round"]},
            "theme": {"answers": ["Light"]},
        }},
    }
    assert hook(repo, mixed_codex).returncode == 0
    _, mcx_rec = _read_single_new(before, repo.path)
    assert mcx_rec["runtime"] == "codex" and mcx_rec["answer"] == "One more round"
    touches += 1
    assert _task_touches(tree) == touches

    # Mixed Codex call with duplicate question IDs rejects both ambiguous resolve questions
    # while recording a non-ambiguous resolve question and preserving an ordinary touch.
    before = set(_store_files(repo.path))
    dup_codex = {
        **codex_ok, "tool_use_id": "codex-dup-ids",
        "tool_input": {"questions": [
            {"id": "resolve_dup", "question": "How should Forge handle Stop A?", "options": [{"label": "One more round"}, {"label": "Accept"}]},
            {"id": "resolve_dup", "question": "How should Forge handle Stop B?", "options": [{"label": "One more round"}, {"label": "Accept"}]},
            {"id": "resolve_unique", "question": "How should Forge handle Stop C?", "options": [{"label": "One more round"}, {"label": "Split"}, {"label": "Accept"}]},
            {"id": "theme_dup_check", "question": "Which theme?", "options": [{"label": "Light"}, {"label": "Dark"}]},
        ]},
        "tool_response": {"status": "completed", "answers": {
            "resolve_dup": {"answers": ["Accept"]},
            "resolve_unique": {"answers": ["Split"]},
            "theme_dup_check": {"answers": ["Dark"]},
        }},
    }
    assert hook(repo, dup_codex).returncode == 0
    _, dup_cx_rec = _read_single_new(before, repo.path)
    assert dup_cx_rec["runtime"] == "codex" and dup_cx_rec["id"] == "resolve_unique" and dup_cx_rec["answer"] == "Split"
    touches += 1
    assert _task_touches(tree) == touches

    # Mixed Claude call with duplicate question texts rejects both ambiguous resolve questions
    # while recording a non-ambiguous resolve question and preserving an ordinary touch.
    before = set(_store_files(repo.path))
    dup_claude = {
        **claude_ok, "tool_use_id": "claude-dup-texts",
        "tool_input": {"questions": [
            {"question": "How should Forge handle Save a basket?", "options": [{"label": "One more round"}, {"label": "Split"}, {"label": "Accept"}]},
            {"question": "How should Forge handle Save a basket?", "options": [{"label": "One more round"}, {"label": "Split"}, {"label": "Accept"}]},
            {"question": "How should Forge handle Checkout?", "options": [{"label": "One more round"}, {"label": "Accept"}]},
            {"question": "Which colour?", "options": [{"label": "Blue"}, {"label": "Red"}]},
        ]},
        "tool_response": {"status": "success", "answers": {
            "How should Forge handle Save a basket?": "Split",
            "How should Forge handle Checkout?": "Accept",
            "Which colour?": "Blue",
        }},
    }
    assert hook(repo, dup_claude).returncode == 0
    _, dup_cl_rec = _read_single_new(before, repo.path)
    assert dup_cl_rec["runtime"] == "claude" and dup_cl_rec["question"] == "How should Forge handle Checkout?" and dup_cl_rec["answer"] == "Accept"
    touches += 1
    assert _task_touches(tree) == touches

    # Resolve and ordinary question sharing one key record neither a receipt nor a touch.
    before = set(_store_files(repo.path))
    shared_key_codex = {
        **codex_ok, "tool_use_id": "codex-shared-key",
        "tool_input": {"questions": [
            {"id": "shared_key", "question": "How should Forge handle Stop D?", "options": [{"label": "One more round"}, {"label": "Accept"}]},
            {"id": "shared_key", "question": "Accept terms?", "options": [{"label": "Accept"}, {"label": "Decline"}]},
        ]},
        "tool_response": {"status": "completed", "answers": {
            "shared_key": {"answers": ["Accept"]},
        }},
    }
    assert hook(repo, shared_key_codex).returncode == 0
    assert set(_store_files(repo.path)) == before
    assert _task_touches(tree) == touches

    # 5. Bounded store pruning: >7 days old removed and capped at 200 entries on write.
    store = repo.path / ".git/forge/resolve-exchanges"
    stale_path = store / "stale-entry.json"
    stale_path.write_text(json.dumps({"at": "2020-01-01T00:00:00+00:00", "consumed": True}), encoding="utf-8")
    now = datetime.now(timezone.utc)
    for idx in range(205):
        ts = (now - timedelta(minutes=300 - idx)).isoformat()
        (store / f"seed-{idx:03d}.json").write_text(json.dumps({"at": ts, "consumed": True}), encoding="utf-8")
    _set_host(monkeypatch, "claude")
    assert hook(repo, {**claude_ok, "tool_use_id": "prune-trigger"}).returncode == 0
    remaining = list(store.glob("*.json"))
    assert not stale_path.exists()
    assert len(remaining) <= 200

    # 6. forge-slack owner replies: accept only valid resolve syntax from local owner with a valid timestamp.
    tmp_dir = "/tmp" if os.name == "posix" and Path("/tmp").is_dir() else None
    now_epoch = int(datetime.now(timezone.utc).timestamp())
    thread_ts = f"{now_epoch - 10}.0"
    ok_ts = f"{now_epoch - 5}.000109"
    delayed_ts = f"{now_epoch - 3600}.500000"
    expected_ok_at = datetime.fromtimestamp(now_epoch - 5, tz=timezone.utc).replace(microsecond=109).isoformat()
    expected_delayed_at = datetime.fromtimestamp(now_epoch - 3600, tz=timezone.utc).replace(microsecond=500000).isoformat()
    with tempfile.TemporaryDirectory(prefix="at-", dir=tmp_dir) as temporary:
        slack_root = Path(temporary)
        s_home, s_checkout, s_cfg, s_fake = _setup_workspace(slack_root)
        # Add teammate U3 under [people] in slack.toml so U3 is an authorized human but not the local owner U1.
        toml_path = s_cfg / "forge" / "slack.toml"
        toml_path.write_text(
            toml_path.read_text(encoding="utf-8") + '\n[people]\nteammate = "U3"\n',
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
        proc, _out_q, _err, _lock, threads = _start_listener(slack_root, s_home, s_checkout, s_cfg, s_fake)
        try:
            _open_channel(s_checkout, ch_env, "main", ch_procs, ch_readers)
            # Bot message without sender_session -> rejected.
            _send_slack(proc, "101", text="<@U1> resolve fix-1 accept", ts=f"{now_epoch - 8}.000101", thread_ts=thread_ts, bot="B2")
            # Teammate human message -> rejected.
            _send_slack(proc, "102", text="<@U1> resolve fix-1 accept", ts=f"{now_epoch - 8}.000102", thread_ts=thread_ts, user="U3")
            # Broadcast from local owner -> rejected.
            _send_slack(proc, "103", text="forge-all resolve fix-1 accept", ts=f"{now_epoch - 8}.000103", thread_ts=thread_ts, user="U1")
            # Ordinary owner prose -> rejected (must not store conversation text).
            _send_slack(proc, "104", text="<@U1> please check the prod secret token", ts=f"{now_epoch - 7}.000104", thread_ts=thread_ts, user="U1")
            # Bare choice -> rejected.
            _send_slack(proc, "105", text="<@U1> accept", ts=f"{now_epoch - 7}.000105", thread_ts=thread_ts, user="U1")
            # Invalid tool on non-switch -> rejected.
            _send_slack(proc, "106", text="<@U1> resolve fix-1 accept claude", ts=f"{now_epoch - 6}.000106", thread_ts=thread_ts, user="U1")
            # Invalid Slack timestamp -> rejected.
            _send_slack(proc, "107", text="<@U1> resolve fix-1 accept", ts="not-a-ts", thread_ts=thread_ts, user="U1")
            # Expired Slack timestamp (>7 days old) -> rejected.
            _send_slack(proc, "108", text="<@U1> resolve fix-1 accept", ts="1700000000.000108", thread_ts=thread_ts, user="U1")
            # Valid local owner resolve reply -> recorded without raw text.
            _send_slack(proc, "109", text="<@U1> resolve fix-1 accept", ts=ok_ts, thread_ts=thread_ts, user="U1")
            # Delayed local owner switch reply -> recorded with original message timestamp.
            _send_slack(proc, "110", text="<@U1> main: resolve fix-1 switch antigravity", ts=delayed_ts, thread_ts=thread_ts, user="U1")
            _wait_until(
                lambda: len(_store_files(s_checkout)) >= 2,
                timeout=5.0,
                message="expected local owner Slack resolve receipts to be recorded",
            )
            acks = slack_root / "acks.log"
            expected_ids = tuple(str(n) for n in range(101, 111))
            _wait_until(
                lambda: acks.is_file() and all(f"env-{eid}" in acks.read_text(encoding="utf-8")
                                               for eid in expected_ids),
                timeout=5.0,
                message="expected all Slack test events to be acked",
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
        slack_recs = {rec["event_id"]: rec for rec in _store_files(s_checkout).values()}
        assert set(slack_recs) == {"109", "110"}, slack_recs
        rec_ok = slack_recs["109"]
        assert rec_ok["runtime"] == "slack" and rec_ok["source"] == "slack" and rec_ok["sender"] == "U1"
        assert rec_ok["target"] == "fix-1" and rec_ok["choice"] == "accept" and rec_ok["tool"] == ""
        assert rec_ok["at"] == expected_ok_at and "text" not in rec_ok
        rec_delayed = slack_recs["110"]
        assert rec_delayed["target"] == "fix-1" and rec_delayed["choice"] == "switch" and rec_delayed["tool"] == "antigravity"
        assert rec_delayed["at"] == expected_delayed_at and "text" not in rec_delayed


def _claude_hook(repo: Repo, *, cwd: Path, session_id: str, event_id: str, question: str,
                 options: list[str], answer: str) -> None:
    payload = {
        "hook_event_name": "PostToolUse",
        "cwd": cwd.as_posix(),
        "session_id": session_id,
        "tool_use_id": event_id,
        "tool_name": "AskUserQuestion",
        "tool_input": {"questions": [{"question": question,
                                      "options": [{"label": opt} for opt in options],
                                      "multiSelect": False}]},
        "tool_response": {"status": "success", "answers": {question: answer}},
    }
    res = hook(repo, payload)
    assert res.returncode == 0, res.stdout + res.stderr


def _codex_hook(repo: Repo, *, cwd: Path, session_id: str, event_id: str, qid: str,
                question: str, options: list[str], answer: str) -> None:
    payload = {
        "hook_event_name": "PostToolUse",
        "cwd": cwd.as_posix(),
        "session_id": session_id,
        "turn_id": f"turn-{event_id}",
        "tool_use_id": event_id,
        "tool_name": "request_user_input",
        "tool_input": {"questions": [{"id": qid, "question": question,
                                      "options": [{"label": opt} for opt in options]}]},
        "tool_response": {"status": "completed", "answers": {qid: {"answers": [answer]}}},
    }
    res = hook(repo, payload)
    assert res.returncode == 0, res.stdout + res.stderr


def _codex_typed_hook(repo: Repo, *, cwd: Path, session_id: str, turn_id: str, prompt: str) -> None:
    payload = {
        "hook_event_name": "UserPromptSubmit",
        "cwd": cwd.as_posix(),
        "session_id": session_id,
        "turn_id": turn_id,
        "prompt": prompt,
    }
    res = hook(repo, payload)
    assert res.returncode == 0, res.stdout + res.stderr


def _write_slack_receipt(repo: Repo, *, event_id: str, target: str, choice: str,
                         at_iso: str, tool: str = "") -> Path:
    store = repo.path / ".git/forge/resolve-exchanges"
    store.mkdir(parents=True, exist_ok=True)
    path = store / f"slack-{event_id}.json"
    path.write_text(json.dumps({
        "runtime": "slack",
        "source": "slack",
        "session": "C1",
        "item": "",
        "at": at_iso,
        "consumed": False,
        "target": target,
        "choice": choice,
        "tool": tool,
        "channel": "C1",
        "event_id": event_id,
        "sender": "U1",
        "ts": "1760000000.000001",
        "thread_ts": "",
    }), encoding="utf-8")
    return path


def _set_stop(tree: Path, rel: str, stop: dict) -> None:
    path = tree / rel
    state = json.loads(path.read_text(encoding="utf-8"))
    state["stop"] = stop
    path.write_text(json.dumps(state), encoding="utf-8")


@pytest.mark.platform
def test_3_resolve_verifies_host_exchange_and_keeps_terminal_and_slack_fallbacks(land, tmp_path, monkeypatch):
    repo = land.repo
    review_opts = ["One more round", "Split", "Accept"]
    now = datetime.now(timezone.utc)
    past_iso = (now - timedelta(hours=1)).isoformat()
    stop_iso = (now - timedelta(minutes=5)).isoformat()
    future_iso = (now - timedelta(minutes=1)).isoformat()

    # 1. Task review stop: unverified refusals, Claude session isolation (note 14),
    #    corrected answer precedence (note 13), preserved exchange on refusal,
    #    clean checkout Split (note 5), and replay refusal.
    _set_host(monkeypatch, "codex")
    item, task_tree = land.start_approved_task(STORY_DOC)
    _set_stop(task_tree, ".factory/stories/SHOP/tasks/T1.json",
              {"round": 2, "at": stop_iso, "wait_id": "t1-stop"})
    land.commit(task_tree, ".factory/stories/SHOP/tasks/T1.json",
                (task_tree / ".factory/stories/SHOP/tasks/T1.json").read_text(encoding="utf-8"))

    _set_host(monkeypatch, "claude")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "claude-sess-A")
    unverified = land.close(item, "--resolve", "split", "--reason", "Split later", verify=False)
    assert unverified.returncode == 1 and "Cannot verify owner's resolve choice" in unverified.stderr
    assert "AskUserQuestion" in unverified.stderr and "forge-slack" in unverified.stderr

    # Cross-session Claude answer refused (note 14).
    _claude_hook(repo, cwd=task_tree, session_id="claude-sess-A", event_id="cl-cross-1",
                 question="How should Forge handle Save a basket?", options=review_opts, answer="Split")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "claude-sess-B")
    cross = land.close(item, "--resolve", "split", "--reason", "Cross session", verify=False)
    assert cross.returncode == 1 and "Cannot verify owner's resolve choice" in cross.stderr

    # Corrected answer cannot be overridden by earlier answer (note 13).
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "claude-sess-A")
    _claude_hook(repo, cwd=task_tree, session_id="claude-sess-A", event_id="cl-correct-1",
                 question="How should Forge handle Save a basket?", options=review_opts, answer="Split")
    # Ensure earlier record has an older timestamp than the corrected record.
    for path in (repo.path / ".git/forge/resolve-exchanges").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("answer") == "Split":
            data["at"] = (now - timedelta(minutes=3)).isoformat()
            path.write_text(json.dumps(data), encoding="utf-8")
    _claude_hook(repo, cwd=task_tree, session_id="claude-sess-A", event_id="cl-correct-2",
                 question="How should Forge handle Save a basket?", options=review_opts, answer="One more round")
    # Earlier "Split" must NOT override newer "One more round".
    stale_choice = land.close(item, "--resolve", "split", "--reason", "Old choice", verify=False)
    assert stale_choice.returncode == 1 and "latest recorded answer is 'more'" in stale_choice.stderr
    # Refused attempt preserved the unconsumed answer -> retrying with "more" succeeds immediately.
    assert repo.git("status", "--porcelain", cwd=task_tree) == ""
    ok_more = land.close(item, "--resolve", "more", "--reason", "Owner corrected to more", verify=False)
    assert ok_more.returncode == 0, ok_more.stdout + ok_more.stderr

    # Clean checkout Split succeeds immediately (note 5), and replay is refused.
    _set_stop(task_tree, ".factory/stories/SHOP/tasks/T1.json",
              {"round": 2, "at": future_iso, "wait_id": "t1-stop-2"})
    land.commit(task_tree, ".factory/stories/SHOP/tasks/T1.json",
                (task_tree / ".factory/stories/SHOP/tasks/T1.json").read_text(encoding="utf-8"))
    # Clear older unconsumed records from prior step.
    for path in (repo.path / ".git/forge/resolve-exchanges").glob("*.json"):
        path.unlink()
    _claude_hook(repo, cwd=task_tree, session_id="claude-sess-A", event_id="cl-split-clean",
                 question="How should Forge handle Save a basket?", options=review_opts, answer="Split")
    assert repo.git("status", "--porcelain", cwd=task_tree) == ""
    # Wrong choice fails without consuming the exchange.
    wrong = land.close(item, "--resolve", "accept", "--reason", "Wrong choice", verify=False)
    assert wrong.returncode == 1
    assert any(not rec.get("consumed") for rec in _store_files(repo.path).values())
    # Retrying with Split succeeds.
    ok_split = land.close(item, "--resolve", "split", "--reason", "Repair separately", verify=False)
    assert ok_split.returncode == 0, ok_split.stdout + ok_split.stderr
    # Replay after success is refused.
    _set_stop(task_tree, ".factory/stories/SHOP/tasks/T1.json",
              {"round": 2, "at": future_iso, "wait_id": "t1-stop-3"})
    land.commit(task_tree, ".factory/stories/SHOP/tasks/T1.json",
                (task_tree / ".factory/stories/SHOP/tasks/T1.json").read_text(encoding="utf-8"))
    replay = land.close(item, "--resolve", "split", "--reason", "Replay", verify=False)
    assert replay.returncode == 1 and "Cannot verify owner's resolve choice" in replay.stderr

    # 2. Ambiguous duplicate-title fixes & conflicting identifier refusal (note 3).
    dup_a, dup_a_tree = land.start(
        "dup-a", "fix/dup-a", ".factory/fixes/dup-a.json",
        {"kind": "fix", "why": "Duplicate title", "done_when": "First done",
         "review": {"findings": [], "dismissals": [], "status": "blocked"},
         "stop": {"round": 2, "at": stop_iso}}, {"dupa.txt": "a\n"})
    dup_b, dup_b_tree = land.start(
        "dup-b", "fix/dup-b", ".factory/fixes/dup-b.json",
        {"kind": "fix", "why": "Duplicate title", "done_when": "Second done",
         "review": {"findings": [], "dismissals": [], "status": "blocked"},
         "stop": {"round": 2, "at": stop_iso}}, {"dupb.txt": "b\n"})
    _set_host(monkeypatch, "codex")
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-dup")
    # Unbound Codex hook (no id, root cwd) matches both dup-a and dup-b -> refused as ambiguous.
    _codex_hook(repo, cwd=repo.path, session_id="thr-dup", event_id="cx-ambig", qid="dup_question",
                question="How should Forge handle Duplicate title?", options=review_opts, answer="Accept")
    ambig = land.close(dup_a, "--resolve", "accept", "--reason", "Ambiguous", verify=False)
    assert ambig.returncode == 1 and "more than one open stop" in ambig.stderr

    # Conflicting id -> refused.
    _codex_hook(repo, cwd=dup_a_tree, session_id="thr-dup", event_id="cx-conflict", qid="resolve_dup_b",
                question="How should Forge handle Duplicate title?", options=review_opts, answer="Accept")
    conflict = land.close(dup_a, "--resolve", "accept", "--reason", "Conflict", verify=False)
    assert conflict.returncode == 1 and "Cannot verify owner's resolve choice" in conflict.stderr

    # Explicit matching id -> succeeds for dup-a.
    _codex_hook(repo, cwd=dup_a_tree, session_id="thr-dup", event_id="cx-exact-a", qid="resolve_dup_a",
                question="How should Forge handle Duplicate title?", options=review_opts, answer="Accept")
    ok_a = land.close(dup_a, "--resolve", "accept", "--reason", "Accept A", verify=False)
    assert ok_a.returncode == 0, ok_a.stdout + ok_a.stderr

    # Codex Default-mode typed reply works in matching thread, refused in wrong thread or Claude.
    _codex_typed_hook(repo, cwd=dup_b_tree, session_id="thr-dup", turn_id="typed-b-1",
                      prompt=f"resolve {dup_b} accept")
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-other")
    bad_thr = land.close(dup_b, "--resolve", "accept", "--reason", "Wrong thread", verify=False)
    assert bad_thr.returncode == 1
    _set_host(monkeypatch, "claude")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "claude-sess-A")
    bad_host = land.close(dup_b, "--resolve", "accept", "--reason", "Wrong host", verify=False)
    assert bad_host.returncode == 1
    _set_host(monkeypatch, "codex")
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-dup")
    ok_b = land.close(dup_b, "--resolve", "accept", "--reason", "Accept B via typed", verify=False)
    assert ok_b.returncode == 0, ok_b.stdout + ok_b.stderr

    # 3. Stuck-worker switch destination binding & non-default builder (notes 4 & 17).
    stuck_item, stuck_tree = land.start(
        "stuck-sw", "fix/stuck-sw", ".factory/fixes/stuck-sw.json",
        {"kind": "fix", "why": "Stuck fix", "done_when": "Stuck fixed",
         "stop": {"question": "Stuck fix is stuck.\nChoose one.", "tool": "claude", "at": stop_iso}},
        {"stuck.txt": "s\n"})
    # Unverified stuck resolve refused.
    assert land.close(stuck_item, "--resolve", "switch", "--tool", "antigravity",
                      "--reason", "Try Gemini", verify=False).returncode == 1
    # Selecting "Switch to Codex" is refused for --resolve switch --tool antigravity (note 4).
    _codex_hook(repo, cwd=stuck_tree, session_id="thr-dup", event_id="cx-sw-codex", qid="resolve_stuck_sw",
                question="How should Forge handle Stuck fix?",
                options=["Switch to Codex", "Keep Claude for one more round", "Narrow", "Split"],
                answer="Switch to Codex")
    wrong_dest = land.close(stuck_item, "--resolve", "switch", "--tool", "antigravity",
                            "--reason", "Wrong dest", verify=False)
    assert wrong_dest.returncode == 1 and "destination is 'codex', not 'antigravity'" in wrong_dest.stderr
    # Typed `resolve stuck-sw switch` (defaults to codex) is refused for --tool antigravity.
    _codex_typed_hook(repo, cwd=stuck_tree, session_id="thr-dup", turn_id="typed-sw-default",
                      prompt=f"resolve {stuck_item} switch")
    wrong_typed = land.close(stuck_item, "--resolve", "switch", "--tool", "antigravity",
                             "--reason", "Wrong typed dest", verify=False)
    assert wrong_typed.returncode == 1 and "destination is 'codex', not 'antigravity'" in wrong_typed.stderr
    # Non-default builder option "Switch to Antigravity" succeeds (note 17).
    _codex_hook(repo, cwd=stuck_tree, session_id="thr-dup", event_id="cx-sw-agy", qid="resolve_stuck_sw",
                question="How should Forge handle Stuck fix?",
                options=["Switch to Antigravity", "Keep Claude for one more round", "Narrow", "Split"],
                answer="Switch to Antigravity")
    ok_sw = land.close(stuck_item, "--resolve", "switch", "--tool", "antigravity",
                       "--reason", "Try Gemini", verify=False)
    assert ok_sw.returncode == 0, ok_sw.stdout + ok_sw.stderr

    # 4. Antigravity ask_question verification (wrong session refused, matching succeeds).
    agy_item, agy_tree = land.start(
        "agy-fix", "fix/agy-fix", ".factory/fixes/agy-fix.json",
        {"kind": "fix", "why": "Agy fix", "done_when": "Agy done",
         "review": {"findings": [], "dismissals": [], "status": "blocked"},
         "stop": {"round": 2, "at": stop_iso}}, {"agy.txt": "g\n"})
    agy_home = tmp_path / "agy-enforce-home"
    log = agy_home / ".gemini/antigravity-cli/brain/agy-sess-1/.system_generated/logs/transcript_full.jsonl"
    log.parent.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(agy_home))
    monkeypatch.setenv("USERPROFILE", str(agy_home))
    _set_host(monkeypatch, "antigravity")
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "agy-sess-1")
    planner = {
        "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE", "content": "",
        "tool_calls": [{"name": "ask_question", "args": {"questions": [{
            "question": "How should Forge handle Agy fix?",
            "options": review_opts, "is_multi_select": False,
        }]}}],
    }
    ev = _agy_event(repo, log, 0, "resolve", planner, _agy_answer("Accept"))
    ev["conversationId"] = "agy-sess-1"
    ev["rootConversationId"] = "agy-sess-1"
    ev["cwd"] = agy_tree.as_posix()
    assert hook(repo, ev).returncode == 0
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "agy-sess-other")
    assert land.close(agy_item, "--resolve", "accept", "--reason", "Wrong agy sess", verify=False).returncode == 1
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "agy-sess-1")
    ok_agy = land.close(agy_item, "--resolve", "accept", "--reason", "Accepted in agy", verify=False)
    assert ok_agy.returncode == 0, ok_agy.stdout + ok_agy.stderr

    # 5. Cold-read and client-signoff unverified refusals + Slack fallback (notes 2 & 15).
    setup_story(repo)
    story_tree = new_story(repo, "ENFREAD")
    spec = story_tree / "docs/specs/enf.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("# Enforce spec\n\n## Why\nVerify.\n\n## Behaviour\nRefuses unverified.\n", encoding="utf-8")
    spec_hash = repo.git("hash-object", "--", "docs/specs/enf.md", cwd=story_tree)
    (story_tree / "docs/specs/enf.read.md").write_text(
        f"---\nreader: codex\nread_at: {stop_iso}\nread_hash: {spec_hash}\n"
        "round: 2\npassed: no\n---\n\n## Round 1\n\n1. Issue.\n   Gain 4, Work 1, Harm 4\n   Disposition: cut\n\n"
        "## Round 2\n\n2. Still open.\n   Gain 4, Work 1, Harm 4\n", encoding="utf-8")
    _set_host(monkeypatch, "codex")
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-dup")
    assert repo.forge("read", "enf", "--resolve", "more", "--reason", "No proof", cwd=story_tree).returncode == 1
    # Stale Slack catch-up message (before stop_at) must be refused (note 15).
    _write_slack_receipt(repo, event_id="stale-1", target="enf", choice="more", at_iso=past_iso)
    assert repo.forge("read", "enf", "--resolve", "more", "--reason", "Stale slack", cwd=story_tree).returncode == 1
    # Fresh unambiguous owner Slack reply succeeds (note 2).
    _write_slack_receipt(repo, event_id="fresh-1", target="enf", choice="more", at_iso=future_iso)
    assert repo.forge("read", "enf", "--resolve", "more", "--reason", "Owner slack", cwd=story_tree).returncode == 0

    signoff_path = repo.path / ".factory/client-signoff.json"
    signoff_path.parent.mkdir(parents=True, exist_ok=True)
    signoff_path.write_text(json.dumps({
        "stop": True,
        "owner_wait": {"wait_id": "sw-1", "at": stop_iso},
        "review": {"findings": [{"title": "Gap", "priority": "P1", "file": "app.py", "line": 1,
                                 "body": "Gain 5, Work 2, Harm 4\nCase: normal use - Missing."}]},
    }), encoding="utf-8")
    assert repo.forge("decision", "accept", "client-signoff", "--by", "Ravi",
                      "--resolve", "accept", "--reason", "No proof").returncode == 1

    # 6. Terminal fallback: non-TTY refused, POSIX PTY succeeds.
    _set_host(monkeypatch, "none")
    term_item, _ = land.start(
        "term-fix", "fix/term-fix", ".factory/fixes/term-fix.json",
        {"kind": "fix", "why": "Terminal fix", "done_when": "Term done",
         "review": {"findings": [], "dismissals": [], "status": "blocked"},
         "stop": {"round": 2, "at": stop_iso}}, {"term.txt": "t\n"})
    assert land.close(term_item, "--resolve", "accept", "--reason", "Non-TTY", verify=False).returncode == 1
    if os.name != "nt":  # reason: POSIX PTY terminal fallback test
        import pty
        import select
        import subprocess
        master, slave = pty.openpty()
        try:
            proc = subprocess.Popen(
                [repo.bin / "forge", "close", term_item, "--resolve", "accept", "--reason", "Owner PTY"],
                cwd=repo.path, stdin=slave, stdout=slave, stderr=slave, env=dict(os.environ),
            )
            os.close(slave)
            slave = -1
            chunks = []
            while True:
                ready, _, _ = select.select([master], [], [], 10.0)
                if not ready:
                    break
                try:
                    data = os.read(master, 4096)
                except OSError:
                    break
                if not data:
                    break
                chunks.append(data)
            proc.wait(timeout=10)
            out = b"".join(chunks).decode("utf-8", errors="replace")
            assert proc.returncode == 0, out
        finally:
            if slave >= 0:
                os.close(slave)
            os.close(master)


@pytest.mark.platform
def test_4_init_and_adoption_deliver_hooks_templates_and_verification(land, gh, tmp_path, monkeypatch):
    _set_host(monkeypatch, "codex")
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-client")

    def _assert_client_delivery(client_dir: Path, label: str) -> None:
        claude_cfg = (client_dir / ".claude/settings.json").read_text(encoding="utf-8")
        assert "AskUserQuestion" in claude_cfg and "approval" in claude_cfg, label
        codex_cfg = (client_dir / ".codex/hooks.json").read_text(encoding="utf-8")
        assert "UserPromptSubmit" in codex_cfg and "request_user_input" in codex_cfg and "approval" in codex_cfg, label
        agy_cfg = (client_dir / ".agents/hooks.json").read_text(encoding="utf-8")
        assert "PreInvocation" in agy_cfg and "approval" in agy_cfg, label
        for rel in ("AGENTS.md", ".claude/skills/forge/SKILL.md", ".codex/skills/forge/SKILL.md",
                    ".claude/skills/forge/run-reference.md", ".codex/skills/forge/run-reference.md"):
            text = (client_dir / rel).read_text(encoding="utf-8")
            for token in ("ask_question", "AskUserQuestion", "request_user_input", "--resolve", "forge-slack"):
                assert token in text, (label, rel, token)
        # End-to-end --resolve verification inside the client repo.
        client_repo = Repo(client_dir, land.repo.bin)
        client_repo.git("checkout", "-q", "-b", "fix/client-stop")
        stop_at = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        fix_path = client_dir / ".factory/fixes/client-stop.json"
        fix_path.parent.mkdir(parents=True, exist_ok=True)
        fix_path.write_text(json.dumps({
            "kind": "fix", "why": "Client stop", "done_when": "Client done",
            "branch": "fix/client-stop",
            "review": {"findings": [], "dismissals": [], "status": "blocked"},
            "stop": {"round": 2, "at": stop_at},
        }), encoding="utf-8")
        client_repo.git("add", ".factory/fixes/client-stop.json")
        client_repo.git("commit", "-qm", "Add client stop fixture")
        refused = client_repo.forge("close", "client-stop", "--resolve", "accept", "--reason", "No proof")
        assert refused.returncode == 1 and "Cannot verify owner's resolve choice" in refused.stderr, (label, refused.stderr)
        _codex_hook(client_repo, cwd=client_dir, session_id="thr-client", event_id=f"ev-{label}",
                    qid="resolve_client_stop", question="How should Forge handle Client stop?",
                    options=["One more round", "Split", "Accept"], answer="Accept")
        ok = client_repo.forge("close", "client-stop", "--resolve", "accept", "--reason", "Owner accepted")
        assert ok.returncode == 0, (label, ok.stdout + ok.stderr)

    # Fresh forge init repo.
    inited, made = _fresh_client(land.repo, gh, tmp_path / "init-client")
    assert made.returncode == 0, made.stdout + made.stderr
    _assert_client_delivery(inited, "init")

    # Fresh adoption of a repo with existing history.
    adopted_origin = tmp_path / "adopt-origin.git"
    adopted_dir = tmp_path / "adopt-client"
    adopted_dir.mkdir()
    r = Repo(adopted_dir, land.repo.bin)
    r.git("init", "-q", "--bare", str(adopted_origin))
    r.git("init", "-q", "-b", "main")
    r.git("config", "user.email", "owner@example.com")
    r.git("config", "user.name", "Owner")
    r.git("remote", "add", "origin", str(adopted_origin))
    (adopted_dir / "README.md").write_text("# Existing app\n", encoding="utf-8")
    r.git("add", "README.md")
    r.git("commit", "-qm", "Initial commit")
    r.git("push", "-q", "-u", "origin", "main")
    adopted = r.forge("init", "--tools", "both", "--actions", "no", "--test", "pytest",
                      "--interfaces", "src/**", "--approver", "owner", "--merger", "owner")
    assert adopted.returncode == 0, adopted.stdout + adopted.stderr
    adopt_tree = next(
        Path(line[9:].strip()) for line in r.git("worktree", "list", "--porcelain").splitlines()
        if line.startswith("worktree ") and Path(line[9:].strip()) != adopted_dir
    )
    _assert_client_delivery(adopt_tree, "adopt")
