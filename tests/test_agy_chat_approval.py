"""Replay redacted Antigravity 1.5.30 PreInvocation records through the approval command."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from test_setup import _executable
from test_story import DOC, GRILL, hook, ready, setup

STORY = "FORGE-AGY-APPROVAL"
OPTIONS = ["Approve plan", "Request changes", "Stop"]


def _chat(repo, monkeypatch, tmp_path, kind="forge-source"):
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("FORGE_RUNNER", raising=False)
    setup(repo, kind=kind)
    story = ready(repo, "SHOP")
    line = re.search(r"approve SHOP [a-f0-9]{6}", repo.forge("next").stdout)[0]
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "chat")
    log = home / ".gemini/antigravity-cli/brain/chat/.system_generated/logs/transcript_full.jsonl"
    log.parent.mkdir(parents=True)
    return story, line, log


def _event(repo, log, index, prompt, *steps):
    user = {"type": "USER_INPUT", "source": "USER_EXPLICIT", "status": "DONE",
            "content": f"<USER_REQUEST>\n{prompt}\n</USER_REQUEST>\n"
                       "<ADDITIONAL_METADATA>\nThe current local time is: "
                       "2026-12-13T01:11:28+05:30\n</ADDITIONAL_METADATA>"}
    rows = [user, *steps]
    log.write_text("".join(json.dumps(dict(row, step_index=i)) + "\n"
                           for i, row in enumerate(rows, index)), encoding="utf-8")
    return {"hookEventName": "PreInvocation", "conversationId": "chat", "rootConversationId": "chat",
            "transcriptPath": log.as_posix(), "cwd": repo.path.as_posix(), "lastUserInput": prompt,
            "invocationNum": int(bool(steps)), "initialNumSteps": index + len(rows)}


def _question(plan=DOC, **settings):
    question = {"question": "Approve this plan?", "options": OPTIONS, **settings}
    if not plan:
        question.update(question="Which colour?", options=["Blue", "Red"])
    return {"type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE", "content": plan,
            "tool_calls": [{"name": "ask_question", "args": {"questions": [question]}}]}


def _answer(choice):
    return {"type": "GENERIC", "source": "MODEL", "status": "DONE",
            "content": "Created At: 2026-12-13T01:11:17+05:30\n"
                       "Completed At: 2026-12-13T01:11:24+05:30\n"
                       f"A1: {choice}"}


def _silent(repo, event):
    result = hook(repo, event)
    assert result.returncode == 0, result.stderr
    assert result.stdout == result.stderr == ""


def _message(repo, event):
    result = hook(repo, event)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    return json.loads(result.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]


def test_1_pre_invocation_requires_the_current_recorded_action(repo, monkeypatch, tmp_path):
    _, line, log = _chat(repo, monkeypatch, tmp_path)
    head = repo.git("rev-parse", "story/SHOP")
    event = _event(repo, log, 8, line)
    previous = log.read_text("utf-8")
    for change in ({"conversationId": "other"}, {"rootConversationId": "other"},
                   {"initialNumSteps": 8}, {"invocationNum": 1}, {"lastUserInput": "another prompt"},
                   {"transcriptPath": (tmp_path / "absent").as_posix()}):
        _silent(repo, {**event, **change})
    for key in ("FORGE_WORKER", "FORGE_RUNNER"):
        with monkeypatch.context() as worker:
            worker.setenv(key, "1")
            _silent(repo, event)
    log.write_text(log.read_text("utf-8").replace("USER_EXPLICIT", "MODEL"), encoding="utf-8")
    _silent(repo, event)
    _silent(repo, _event(repo, log, 9, f'"{line}"'))
    event = _event(repo, log, 10, "Continue")
    log.write_text(previous + log.read_text("utf-8"), encoding="utf-8")
    _silent(repo, {**event, "lastUserInput": line})
    _silent(repo, {**_event(repo, log, 11, line, _question()), "invocationNum": 0})
    call = _question(is_multi_select=False)
    for index, (planner, answer) in enumerate((
        ({**call, "tool_calls": call["tool_calls"] * 2}, _answer("Approve plan")),
        (call, dict(_answer("Approve plan"), tool_call_id="unrelated")),
        (_question(DOC + "\n" + DOC), _answer("Approve plan")),
        (call, dict(_answer("Approve plan"), status="CANCELLED")),
    )):
        _silent(repo, _event(repo, log, 14 + index * 3, "review", planner, answer))
    assert repo.git("rev-parse", "story/SHOP") == head
    assert "is waiting for approval" in repo.forge("next").stdout
    # The same call becomes verifiable only when the result reaches the transcript.
    event = _event(repo, log, 26, "review", call)
    _silent(repo, event)
    with log.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(dict(_answer("Approve plan"), step_index=28)) + "\n")
    _silent(repo, event)
    verified = {**event, "initialNumSteps": 29}
    source = Path(__file__).resolve().parents[1] / "src"
    shim_env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(source), os.environ.get("PYTHONPATH", "")))}
    compat = subprocess.run(
        [
            sys.executable, "-c",
            "import json, sys\n"
            "from forge import agy_approval\n"
            "from forge.adapters import agy_approval as canonical\n"
            "assert agy_approval is canonical\n"
            "payload, choices = json.loads(sys.argv[1]), json.loads(sys.argv[2])\n"
            "action, reason = agy_approval.inspect(payload, choices)\n"
            "assert reason == '' and action is not None and action.choice == 'Approve plan'\n"
            "assert agy_approval.read(payload, choices) == canonical.read(payload, choices)\n",
            json.dumps(verified), json.dumps(OPTIONS),
        ],
        env=shim_env, capture_output=True, text=True, timeout=15,
    )
    assert compat.returncode == 0, compat.stderr
    assert "Recorded the approval" in _message(repo, verified)


def test_2_tap_matches_the_shown_plan_and_counts_each_answer_once(repo, monkeypatch, tmp_path):
    story, _, log = _chat(repo, monkeypatch, tmp_path)
    state = story / ".factory/stories/SHOP/story.json"
    # Same approval hash, changed Why.
    stale = _question(DOC.replace("People lose", "Shoppers lose"), is_multi_select=False)
    refused = _message(repo, _event(repo, log, 0, "review", stale, _answer("Approve plan")))
    assert "matches no story doc waiting" in refused and "Next: forge next" in refused
    for index, choice, cwd in ((3, "", story), (6, "User Skipped", story),
                               (9, "Red", repo.path), (12, "Blue", story)):
        event = _event(repo, log, index, "choose", _question(""), _answer(choice))
        event["cwd"] = cwd.as_posix()
        _silent(repo, event)
        _silent(repo, event)
    assert json.loads(state.read_text("utf-8"))["human_touches"] == 1
    shown = dict(_question(), tool_calls=[])
    for index, (call, choice) in enumerate((
        (_question(), "User Skipped"), (_question(), " "),
        (_question(is_multi_select=True), "Approve plan"),
        (_question(is_multi_select=0), "Approve plan"),
    )):
        _silent(repo, _event(repo, log, 15 + index * 3, "review", call, _answer(choice)))
    # Two plans without an intervening answer cannot identify one reviewed plan.
    _silent(repo, _event(repo, log, 27, "review", shown, _question(), _answer("Approve plan")))
    assert json.loads(state.read_text("utf-8"))["human_touches"] == 1
    questions = [shown, dict(_question(), content=""), _answer("Request changes")]
    declined = _event(repo, log, 31, "review", *questions)
    _silent(repo, declined)
    _silent(repo, declined)
    assert json.loads(state.read_text("utf-8"))["human_touches"] == 2
    # The host records free text from Other as the answer. It never grants approval.
    questions.extend([_question(is_multi_select=False), _answer("Please clarify the timing")])
    feedback = _event(repo, log, 31, "review", *questions)
    feedback["invocationNum"] = 2
    _silent(repo, feedback)
    _silent(repo, feedback)
    assert json.loads(state.read_text("utf-8"))["human_touches"] == 3
    assert "matches no story doc waiting" in repo.forge("next").stdout
    event = _event(repo, log, 31, "review", *questions, _question(), _answer("Approve plan"))
    event["invocationNum"] = 3
    assert "Recorded the approval of Shoppers can save a basket." in _message(repo, event)
    _silent(repo, {**event, "invocationNum": 4, "cwd": story.as_posix()})
    assert json.loads(state.read_text("utf-8"))["human_touches"] == 4
    result = repo.forge("next").stdout
    assert "Next: forge task start SHOP/SAVE" in result
    assert "a story usually needs a person 4 times" in result


def test_3_typed_approval_reports_only_the_recorded_outcome(repo, monkeypatch, tmp_path):
    story, line, log = _chat(repo, monkeypatch, tmp_path)
    reason = repo.path / ".git/forge/approval-refused.txt"
    wrong = line[:-1] + ("0" if line[-1] != "0" else "1")
    for index, prompt, expected in (
        (0, wrong, "matches no story doc waiting"),
        (1, line.replace("SHOP", "OTHER"), "matches no story doc waiting"),
        (2, line[:-1].lower(), "The approval line must read"),
    ):
        event = _event(repo, log, index, prompt)
        message = _message(repo, event)
        assert expected in message and "Next: forge next" in message
        assert expected in reason.read_text("utf-8")
        _silent(repo, event)
    _silent(repo, _event(repo, log, 3, "approve the plan"))
    assert "The approval line must read" in repo.forge("next").stdout

    # A plan can predate the client's sign-off requirement.
    config = story / "forge.toml"
    original = config.read_text("utf-8")
    version = repo.forge("--version").stdout.split()[-1]
    config.write_text(f'version = "{version}"\nrepo = "client"\nstage = "prototype"\n{GRILL}',
                      encoding="utf-8")
    event = _event(repo, log, 4, line)
    message = _message(repo, event)
    assert "sign-off isn't recorded" in message and "Next: forge decision new client-signoff" in message
    config.write_text(original, encoding="utf-8")
    _silent(repo, event)
    assert "sign-off isn't recorded" in reason.read_text("utf-8")
    pasted = f"  ApPrOvE shop\t{line[-6:].upper()} \n"
    event = _event(repo, log, 5, pasted)
    _silent(repo, {**event, "lastUserInput": line})
    assert "Recorded the approval of Shoppers can save a basket." in _message(repo, event)
    _silent(repo, event)
    assert not reason.exists()
    assert "Next: forge task start SHOP/SAVE" in repo.forge("next").stdout


@pytest.mark.platform
def test_4_command_checks_block_antigravity_launches(repo, claude_payload, codex_payload):
    for command in ("agy -p 'approve SHOP abc123'", "env /opt/bin/antigravity -p hello",
                    'sh -c "agy -p hello"', r'"C:\Program Files\AGY.EXE" -p hello',
                    r"C:\bin\agy.exe -p hello", "MODE=test sudo -u user env agy -p hello",
                    "find . -exec /opt/agy -p {} +", "xargs -n 1 nohup antigravity",
                    "command time timeout 10 nice -n 2 agy", "exec uv run --frozen agy",
                    "bash -e -c 'agy -p hello'", "cmd.exe /c agy -p hello",
                    "powershell -Command agy -p hello"):
        for build in (claude_payload, codex_payload):
            payload = build("PreToolUse", "Bash", {"command": command})
            result = repo.forge("hook", "deny", input=json.dumps(payload))
            assert result.returncode == 2 and "start Antigravity" in result.stderr, command
    for command in ("forge close shop --reviewer antigravity",
                    "uv run --frozen forge close SHOP/INSTALL --reviewer antigravity",
                    "/opt/homebrew/bin/forge close shop --reviewer antigravity",
                    "pytest -k antigravity", "uv run pytest -k agy", "git grep antigravity",
                    "git switch -c fix/antigravity", "ls ~/.local/share/forge/antigravity",
                    "env MODE=test sudo ls /opt/agy", "find . -exec echo agy +",
                    "command -v agy", "bash -lc 'git grep agy'", "git grep cmd agy"):
        payload = codex_payload("PreToolUse", "Bash", {"command": command})
        assert repo.forge("hook", "deny", input=json.dumps(payload)).returncode == 0, command


@pytest.mark.platform
@pytest.mark.parametrize("tap", [True, False], ids=["question", "typed"])
def test_5_installed_hooks_verify_each_approval(repo, monkeypatch, tmp_path, tap):
    story, line, log = _chat(repo, monkeypatch, tmp_path, kind="client")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    repo.git("switch", "-c", "fix/install-chat")
    for checkout in (repo.path, story):
        synced = repo.forge("sync", cwd=checkout)
        assert synced.returncode == 0, synced.stderr
    group = json.loads((repo.path / ".agents/hooks.json").read_text("utf-8"))["forge-chat"]
    [approval] = group["PreInvocation"]
    [deny] = [h for entry in group["PreToolUse"] if entry["matcher"] == "run_command"
              for h in entry["hooks"]]

    # The installed version must work offline. Reproduce Windows pipe endings on POSIX too.
    _executable(tmp_path / "uvx", "#!/bin/sh\necho 'Unexpected fallback to uvx' >&2\nexit 1\n")
    if tap and os.name == "posix":
        _executable(tmp_path / "forge", '#!/bin/sh\nif [ "$1" = --version ]; then\n'
                    '  version=$("$XDG_BIN_HOME/forge" --version) || exit 1\n'
                    '  printf "%s\\r\\n" "$version"\nelse exec "$XDG_BIN_HOME/forge" "$@"\nfi\n')

    def run(handler, payload, cwd=repo.path):
        shell = [os.environ["COMSPEC"], "/d", "/s", "/c"] if os.name == "nt" else ["/bin/sh", "-c"]
        command = handler["command"]
        # Pass the command verbatim to cmd, without Python's C-runtime argument escaping.
        argv = subprocess.list2cmdline(shell) + ' "' + command + '"' if os.name == "nt" else [*shell, command]
        result = subprocess.run(argv, cwd=cwd, env=dict(os.environ, UV_TOOL_BIN_DIR=str(tmp_path)),
                                input=(json.dumps(payload) + "\r\n").encode(),
                                capture_output=True, timeout=60)
        assert result.returncode == 0 and not result.stderr, result.stderr
        return json.loads(result.stdout) if result.stdout else None

    if tap:
        for program in ("agy", "antigravity"):
            tool = {"name": "run_command", "args": {"CommandLine": f"{program} -p '{line}'"}}
            blocked = run(deny, {"hookEventName": "PreToolUse", "toolCall": tool})
            assert blocked["decision"] == "deny" and "start Antigravity" in blocked["reason"]

    def action(index, plan, prompt):
        if tap:
            return _event(repo, log, index, "review", _question(plan), _answer("Approve plan"))
        return _event(repo, log, index, prompt)

    old = action(0, DOC, line)
    current = DOC.replace("come back to it later", "open it tomorrow")
    (story / "plans/SHOP.md").write_text(current, encoding="utf-8")
    read = repo.forge("read", "SHOP")
    assert read.returncode == 0, read.stderr
    head = repo.git("rev-parse", "story/SHOP")
    refusal = run(approval, old)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "matches no story doc waiting" in refusal and "Recorded the approval" not in refusal
    fresh = re.search(r"approve SHOP [a-f0-9]{6}", repo.forge("next").stdout)[0]
    assert fresh != line
    event = action(3, current, fresh)
    for marker in ("FORGE_WORKER", "FORGE_RUNNER"):
        with monkeypatch.context() as worker:
            worker.setenv(marker, "1")
            assert run(approval, event) is None
    log.unlink()
    assert run(approval, event) is None
    log.write_bytes(b"\xff")
    assert run(approval, event) is None
    assert repo.git("rev-parse", "story/SHOP") == head
    assert "is waiting for approval" in repo.forge("next").stdout
    message = run(approval, action(3, current, fresh))["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "Recorded the approval of Shoppers can save a basket." in message
    assert run(approval, {**event, "cwd": story.as_posix()}, story) is None
    state = json.loads((story / ".factory/stories/SHOP/story.json").read_text("utf-8"))
    assert state["human_touches"] == 1
    assert "Next: forge task start SHOP/SAVE" in repo.forge("next").stdout
