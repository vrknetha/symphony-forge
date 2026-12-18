"""Host question-tool stop prompts, option formatting, and synced coordinator/worker guides.

Test-audit:
1. Protects the contract that review/cold-read/sign-off/stuck stops and worker questions with
   options emit the active host's exact interactive question tool (plus Codex Default-mode typed
   confirmation line), keep saved stuck/worker text host-independent, leave plain worker questions
   unchanged, and sync AGENTS.md, SKILL.md, run-reference.md, and brief.md.
2. Regressions: wrong or missing host tool name, baking host text into saved stuck/worker state so
   another host renders the wrong tool, omitting native handback option formatting, breaking plain
   worker questions, or missing guide instructions.
3. Closest existing tests: test_pending_owner_choices.py, test_stuck_worker_asks.py,
   test_steer_question.py, and test_short_guide.py. None tests host-specific question-tool routing
   across Antigravity, Claude Code, Codex (Default + Plan Mode), and no-host environments, cross-host
   stuck-stop rendering, or native handback option formatting.
4. Drives real forge CLI commands via subprocesses with no production test seams.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from test_tools_session_hold import Session
from test_close import ROOT, STORY_DOC, env  # noqa: F401 -- pytest fixture
from test_setup import _fresh_client
from test_story import new_story, setup as setup_story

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


def test_1_stop_messages_and_synced_guides_name_the_host_question_tool(env, gh, tmp_path, monkeypatch):
    # 1. Review round-limit stop (normal task + split fix without Split) across all four host modes.
    item, tree = env.start_approved_task(STORY_DOC)
    state_path = tree / ".factory/stories/SHOP/tasks/T1.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["stop"] = {"round": 2, "at": "2026-10-01T11:00:00+00:00", "wait_id": "task-stop"}
    state_path.write_text(json.dumps(state), encoding="utf-8")

    review_prompt = "How should Forge handle Save a basket (part of Shoppers can save a basket)?"
    for host in HOST_ENVS:
        _set_host(monkeypatch, host)
        closed = env.close(item)
        assert closed.returncode == 1
        _assert_host_stop(closed.stderr, host, target=item, prompt=review_prompt,
                          options=["One more round", "Split", "Accept"], codex_choices="more|split|accept")
        shown = env.repo.forge("next")
        assert shown.returncode == 0, shown.stderr
        _assert_host_stop(shown.stdout, host, target=item, prompt=review_prompt,
                          options=["One more round", "Split", "Accept"], codex_choices="more|split|accept")

    split_item, split_tree = env.start(
        "split-gap", "fix/split-gap", ".factory/fixes/split-gap.json",
        {"kind": "fix", "why": "Repair split gap", "done_when": "The gap is closed",
         "split_fix": True, "stop": {"round": 2, "at": "2026-10-01T11:00:00+00:00"}},
        {"gap.txt": "gap\n"})
    _set_host(monkeypatch, "codex")
    split_closed = env.close(split_item)
    assert split_closed.returncode == 1
    _assert_host_stop(split_closed.stderr, "codex", target=split_item,
                      prompt="How should Forge handle Repair split gap?",
                      options=["One more round", "Accept"], codex_choices="more|accept")
    assert '"Split"' not in split_closed.stderr

    # 2. Stuck-worker stop saved host-independently under one host, displayed under another (note 8).
    raw_stuck = (
        "Readme greets new readers is stuck. It should deliver: The readme opens with a greeting\n"
        "Two rounds in a row left close's tests failing.\n"
        "The worker tried: Worker round.\n"
        "Choose one: switch this item to Codex; keep Claude for one more round; or narrow or split it."
    )
    _set_host(monkeypatch, "claude")
    stuck_item, stuck_tree = env.start(
        "stuck-host", "fix/stuck-host", ".factory/fixes/stuck-host.json",
        {"kind": "fix", "why": "Readme greets new readers", "done_when": "The readme opens with a greeting",
         "tool": "claude", "stop": {"question": raw_stuck, "tool": "claude"}},
        {"stuck.txt": "stuck\n"})
    saved_stop = json.loads((stuck_tree / ".factory/fixes/stuck-host.json").read_text(encoding="utf-8"))["stop"]
    for forbidden in ("ask_question", "AskUserQuestion", "request_user_input", "resolve stuck-host"):
        assert forbidden not in saved_stop["question"]

    stuck_opts = ["Switch to Codex", "Keep Claude for one more round", "Narrow", "Split"]
    for host in ("antigravity", "codex", "claude", "none"):
        _set_host(monkeypatch, host)
        closed = env.close(stuck_item)
        assert closed.returncode == 1
        _assert_host_stop(closed.stderr, host, target=stuck_item,
                          prompt="How should Forge handle Readme greets new readers?",
                          options=stuck_opts, codex_choices="switch|same|narrow|split", switch_note=True)
        shown = env.repo.forge("next")
        assert shown.returncode == 0, shown.stderr
        _assert_host_stop(shown.stdout, host, target=stuck_item,
                          prompt="How should Forge handle Readme greets new readers?",
                          options=stuck_opts, codex_choices="switch|same|narrow|split", switch_note=True)

    # A predicted_files size stop is not a stuck-worker choice and must not get stuck options.
    size_item, _ = env.start(
        "size-stop", "fix/size-stop", ".factory/fixes/size-stop.json",
        {"kind": "fix", "why": "Big edit", "done_when": "Big edit lands",
         "stop": {"question": "Allow changing 9 code files?", "predicted_files": 9}},
        {"big.txt": "big\n"})
    _set_host(monkeypatch, "antigravity")
    size_next = env.repo.forge("next").stdout
    assert "Allow changing 9 code files?" in size_next
    assert "Switch to" not in size_next.split("Allow changing 9 code files?", 1)[1].split("Next:", 1)[0]

    # 3. Cold-read round-limit stop + client sign-off stop.
    setup_story(env.repo)
    story_tree = new_story(env.repo, "READS")
    spec = story_tree / "docs/specs/billing.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("# Billing emails\n\n## Why\nSend bills.\n\n## Behaviour\nBills arrive.\n", encoding="utf-8")
    spec_hash = env.repo.git("hash-object", "--", "docs/specs/billing.md", cwd=story_tree)
    (story_tree / "docs/specs/billing.read.md").write_text(
        f"---\nreader: codex\nread_at: 2026-10-09T11:00:00+00:00\nread_hash: {spec_hash}\n"
        "round: 2\npassed: no\n---\n\n"
        "## Round 1\n\n1. Earlier issue.\n   Gain 4, Work 1, Harm 4\n   Disposition: cut\n\n"
        "## Round 2\n\n2. Missing retry.\n   Gain 4, Work 1, Harm 4\n",
        encoding="utf-8",
    )
    signoff_path = env.repo.path / ".factory/client-signoff.json"
    signoff_path.parent.mkdir(parents=True, exist_ok=True)
    signoff_path.write_text(json.dumps({
        "stop": True,
        "review": {"findings": [{"title": "Gap", "priority": "P1", "file": "app.py", "line": 1,
                                 "body": "Gain 5, Work 2, Harm 4\nCase: normal use - Missing button."}]},
    }), encoding="utf-8")
    for host in ("antigravity", "claude", "codex", "none"):
        _set_host(monkeypatch, host)
        read_refused = env.repo.forge("read", "billing", cwd=story_tree)
        assert read_refused.returncode == 1
        _assert_host_stop(read_refused.stderr, host, target="billing",
                          prompt="How should Forge handle Billing emails?",
                          options=["One more round", "Split", "Accept"], codex_choices="more|split|accept")
        shown = env.repo.forge("next")
        assert shown.returncode == 0, shown.stderr
        _assert_host_stop(shown.stdout, host, target="billing",
                          prompt="How should Forge handle Billing emails?",
                          options=["One more round", "Split", "Accept"], codex_choices="more|split|accept")
        _assert_host_stop(shown.stdout, host, target="client-signoff",
                          prompt="How should Forge handle Client sign-off?",
                          options=["One more round", "Split", "Accept"], codex_choices="more|split|accept")

    # 4. Worker questions with options vs plain questions, including native handback (note 7).
    plain_item, _ = env.start(
        "plain-q", "fix/plain-q", ".factory/fixes/plain-q.json",
        {"kind": "fix", "why": "Plain question", "done_when": "Plain question answered"},
        {"plain.txt": "plain\n"})
    plain_record = env.repo.path / ".git/forge/threads/fix/plain-q.json"
    plain_record.parent.mkdir(parents=True, exist_ok=True)
    plain_q = "Question: May I use the existing parser?"
    plain_record.write_text(json.dumps({"question": plain_q}), encoding="utf-8")
    _set_host(monkeypatch, "claude")
    plain_close = env.close(plain_item)
    assert plain_close.stderr == (
        f"The worker is waiting for an answer:\n{plain_q}\n"
        'Next: forge work plain-q --note "<answer>"\n'
    )

    opt_item, _ = env.start(
        "opt-q", "fix/opt-q", ".factory/fixes/opt-q.json",
        {"kind": "fix", "why": "Option question", "done_when": "Option question answered"},
        {"opt.txt": "opt\n"})
    opt_q = "Question: Which cache backend should this fix use?\n- Redis\n- Postgres"
    opt_record = env.repo.path / ".git/forge/threads/fix/opt-q.json"
    opt_record.write_text(json.dumps({"question": opt_q}), encoding="utf-8")
    for host, marker in (
        ("antigravity", 'Ask the owner with ask_question (single-choice) using options: "Redis", "Postgres".'),
        ("claude", 'Ask the owner with AskUserQuestion (single-choice) using options: "Redis", "Postgres".'),
        ("codex", 'In Codex Default chat, ask the owner in ordinary chat to choose one of: "Redis", "Postgres"; '
                  'in Codex Plan Mode, use request_user_input with those options.'),
        ("none", 'Ask the owner with ask_question (Antigravity), AskUserQuestion (Claude Code), '
                 'or in Codex ask in Default chat or use request_user_input in Plan Mode, '
                 'using options: "Redis", "Postgres".'),
    ):
        _set_host(monkeypatch, host)
        closed = env.close(opt_item)
        assert closed.returncode == 1
        assert marker in closed.stderr, closed.stderr
        shown = env.repo.forge("next")
        assert shown.returncode == 0 and marker in shown.stdout, shown.stdout

    # Native handback prints the formatted host instruction without mutating the saved raw question.
    native_item, native_tree = env.start(
        "native-opt", "fix/native-opt", ".factory/fixes/native-opt.json",
        {"kind": "fix", "why": "Native option handback", "done_when": "Native handback formats options"},
        {"native.txt": "native\n"})
    _set_host(monkeypatch, "claude")
    host = Session(env.repo, tmp_path / "native-host", "claude-session")
    try:
        given = host.forge("work", native_item, "--tool", "claude", cwd=native_tree)
        assert given.returncode == 0, given.stdout + given.stderr
        round_num = re.search(rf"forge handback {native_item} --round (\d+) --subagent", given.stdout)[1]
        handback_q = "Question: Which format should the export use?\n- CSV\n- JSON"
        handed = host.forge("handback", native_item, "--round", round_num, "--subagent", "w1",
                            input=f"Report: Need one choice.\n\n{handback_q}", cwd=native_tree)
        assert handed.returncode == 0, handed.stdout + handed.stderr
        assert 'Ask the owner with AskUserQuestion (single-choice) using options: "CSV", "JSON".' in handed.stdout
        raw_saved = json.loads(
            (env.repo.path / ".git/forge/threads/fix/native-opt.json").read_text(encoding="utf-8")
        )["question"]
        assert raw_saved == handback_q
    finally:
        host.close()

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
    brief_tpl = (ROOT / "src/forge/templates/brief.md").read_text(encoding="utf-8")
    assert "`- <option>`" in brief_tpl and "question tool" in brief_tpl

    client, made = _fresh_client(env.repo, gh, tmp_path / "fresh-client")
    assert made.returncode == 0, made.stdout + made.stderr
    for rel in ("AGENTS.md", ".claude/skills/forge/SKILL.md", ".codex/skills/forge/SKILL.md",
                ".claude/skills/forge/run-reference.md", ".codex/skills/forge/run-reference.md"):
        text = (client / rel).read_text(encoding="utf-8")
        for token in ("ask_question", "AskUserQuestion", "request_user_input",
                      "resolve <target> <choice>", "--resolve", "forge-slack"):
            assert token in text, (rel, token)
