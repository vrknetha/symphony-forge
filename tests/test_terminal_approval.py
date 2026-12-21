"""Terminal approval at the Forge command boundary."""
import errno
import json
import os
import select
import subprocess
import sys
import time
from contextlib import contextmanager

import pytest

from test_story import DOC, ready, setup

pytestmark = pytest.mark.platform

STORY = "FORGE-SETUPAPPROVAL-1"
OWNER_ONLY = "Only a person can approve, in their own terminal. Nothing changed."


@contextmanager
def terminal(repo):
    import pty

    master, slave = pty.openpty()
    try:
        with subprocess.Popen([sys.executable, str(repo.bin / "forge"), "story", "approve", "SHOP"],
                              cwd=repo.path, stdin=slave, stdout=slave, stderr=slave) as process:
            os.close(slave)
            slave = None
            output = bytearray()

            def read_until(wanted):
                deadline = time.monotonic() + 20
                while wanted not in output and select.select(
                        [master], [], [], max(0, deadline - time.monotonic()))[0]:
                    try:
                        chunk = os.read(master, 4096)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        break
                    if not chunk:
                        break
                    output.extend(chunk)
                assert wanted in output, output.decode(errors="replace")
                return output.decode()

            try:
                yield process, read_until, lambda answer: os.write(master, answer)
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        if slave is not None:
            os.close(slave)
        os.close(master)


@pytest.mark.skipif(os.name == "nt", reason="This terminal walkthrough uses a POSIX pseudo-terminal")
@pytest.mark.parametrize("handoff", [False, True], ids=["direct", "changed-after-handoff"])
def test_1_terminal_approval_binds_the_current_plan(repo, monkeypatch, handoff):
    """Rule: Only a fresh yes to the displayed plan records terminal approval."""
    setup(repo)
    path = ready(repo, "SHOP") / "plans" / "SHOP.md"
    updated = DOC.replace("come back to it later", "open it on another day")
    if handoff:
        with monkeypatch.context() as agent:
            agent.setenv("ANTIGRAVITY_CONVERSATION_ID", "chat")
            offered = repo.forge("next")
            assert "forge story approve SHOP" in offered.stdout
        path.write_text(updated, encoding="utf-8")
        read = repo.forge("read", "SHOP")
        assert read.returncode == 0, read.stderr
        board = repo.forge("board", "--json")
        assert board.returncode == 0, board.stderr
        assert "waiting for approval" in board.stdout
        runner = subprocess.run(
            [sys.executable, "-c", "from forge.planrun import main; raise SystemExit(main())", "SHOP"],
            cwd=repo.path, env={**os.environ, "FORGE_RUNNER": "1"},
            capture_output=True, text=True, timeout=60,
        )
        assert "The plan is ready for your approval." in runner.stdout, runner.stderr
    else:
        updated = DOC
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    head = repo.git("rev-parse", "story/SHOP")
    with terminal(repo) as (process, read_until, type_answer):
        shown = read_until(b"[y/N]")
        assert "What changes for you" in shown
        assert "The basket page says when it was saved." in shown
        assert ("This plan changed at" in shown) == handoff
        expected = "open it on another day" if handoff else "come back to it later"
        assert expected in shown
        path.write_text(updated.replace("when it was saved", "who saved it"), encoding="utf-8")
        type_answer(b"y\n")
        read_until(b"Nothing changed")
        assert process.wait(timeout=20) != 0
    assert repo.git("rev-parse", "story/SHOP") == head
    path.write_text(updated, encoding="utf-8")
    with terminal(repo) as (process, read_until, type_answer):
        read_until(b"[y/N]")
        type_answer(b"y\n")
        read_until(b"Approved.")
        assert process.wait(timeout=20) == 0
    approved = repo.git("rev-parse", "story/SHOP")
    assert approved != head
    with terminal(repo) as (process, read_until, _):
        read_until(b"No plan waits for approval")
        assert process.wait(timeout=20) != 0
    assert repo.git("rev-parse", "story/SHOP") == approved
    path.write_text(updated + "\n## For the builders\n\nUse the basket service.\n", encoding="utf-8")
    with terminal(repo) as (process, read_until, _):
        read_until(b"No plan waits for approval")
        assert process.wait(timeout=20) != 0
    assert repo.git("rev-parse", "story/SHOP") == approved


@pytest.mark.skipif(os.name == "nt", reason="This terminal walkthrough uses a POSIX pseudo-terminal")
def test_2_agent_terminals_leave_approval_pending(repo, monkeypatch):
    """Rule: Having a terminal does not let an agent, worker or runner approve."""
    setup(repo)
    ready(repo, "SHOP")
    head = repo.git("rev-parse", "story/SHOP")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    for marker in ("ANTIGRAVITY_CONVERSATION_ID", "CLAUDECODE", "CODEX_THREAD_ID",
                   "FORGE_WORKER", "FORGE_RUNNER"):
        with monkeypatch.context() as agent:
            agent.setenv(marker, "1")
            with terminal(repo) as (process, read_until, _):
                read_until(OWNER_ONLY.encode())
                assert process.wait(timeout=20) != 0, marker
        assert repo.git("rev-parse", "story/SHOP") == head, marker


def test_3_shell_hooks_block_agent_approval(repo, claude_payload, codex_payload):
    """Rule: The host's shell hook refuses agent-issued terminal approval before the command runs."""
    command = "forge story approve SHOP"
    for build in (claude_payload, codex_payload):
        payload = build("PreToolUse", "Bash", {"command": command})
        result = repo.forge("hook", "deny", input=json.dumps(payload))
        assert result.returncode == 2
        assert OWNER_ONLY in result.stderr
    payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
    result = repo.forge("hook", "deny", input=json.dumps(payload))
    response = json.loads(result.stdout)
    assert response["decision"] == "deny"
    assert OWNER_ONLY in response["reason"]
