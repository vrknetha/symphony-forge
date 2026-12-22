"""Codex workers: forge work builds a task or fix as one turn on a new, named Codex conversation.

The pinned SDK runs for real, without its 300 MB Codex program: the stub app-server in
tests/stubs/codex-app-server stands in for it, found through CODEX_BIN.
Each test is named test_<n>_<rule> after the Done-when item of STORY it proves.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import _install, _install_claude_sdk, patient, sdk_data  # noqa: F401
from test_task import story
from test_worker import calls as claude_calls, install_claude

pytestmark = pytest.mark.platform

STORY = "FORGE-WARM-1"
PIN = "0.179.0"
ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-09-26T10:00:00+00:00"
ACCEPT = {"decision": "accept"}
KNOWN, UNKNOWN = "item/commandExecution/requestApproval", "item/stubFuture/requestSomething"
SOL = {"model": "gpt-6-sol", "effort": "medium", "subagents": "gpt-6-luna", "subagent_effort": "max"}
MODELS = {"build": SOL, "fix": SOL, "lite": {"model": "gpt-6-sol", "effort": "low"}}
# The output policy is now mandatory alongside each kind's model settings.
QUIET = {"model_verbosity": "low", "model_reasoning_summary": "none",
         "memories.use_memories": False, "skills.bundled.enabled": False,
         "developer_instructions": "Write no progress commentary. Write only the final handoff and any question."}
# What [models.build] becomes on the new conversation: Codex's own names for those settings.
# Workers now explicitly enable delegation as well as selecting their models.
BUILDER_CONFIG = {**QUIET, "model_auto_compact_token_limit": 120_000,
                  "model_auto_compact_token_limit_scope": "total"}
BUILD = {**BUILDER_CONFIG, "features.multi_agent": True, "model": "gpt-6-sol", "model_reasoning_effort": "medium",
         "agents.default_subagent_model": "gpt-6-luna",
         "agents.default_subagent_reasoning_effort": "max"}
MODELS_REFUSAL = ("forge.toml's [models] table is not usable: {}.\n"
                  "Next: ask your agent to fix forge.toml's [models] table\n")

# A later SDK that keeps its approval handler under another name. On PYTHONPATH, every Python
# loads it; only the SDK's has openai_codex.
MOVED = """try:
    from openai_codex import client
except ImportError:
    pass
else:
    start = client.CodexClient.__init__

    def moved(self, *args, **kwargs):
        start(self, *args, **kwargs)
        self._request_handler = self.__dict__.pop("_approval_handler")

    client.CodexClient.__init__ = moved
"""
def _toml(version: str, workers: str, models: dict[str, dict],
          repo_kind: str = "forge-source") -> str:
    """A forge.toml with these workers and this [models] table."""
    lines = [f'version = "{version}"', f'repo = "{repo_kind}"', f'workers = "{workers}"']
    for kind, keys in models.items():
        lines += ["", f"[models.{kind}]", *(f"{key} = {json.dumps(value)}" for key, value in keys.items())]
    return "\n".join(lines) + "\n"


def _codex_repo(repo, monkeypatch, sdk_data: Path,
                client: bool = False, start_task: bool = True) -> tuple[Path, Path]:
    """Codex workers with the models table, a project Codex trusts, story BOARD approved and
    BOARD/PAGE started. Returns the task's folder and the stub app-server's log."""
    _install(repo.bin, "codex-app-server",
             (ROOT / "tests" / "stubs" / "codex-app-server").read_text(encoding="utf-8"))
    program = repo.bin / ("codex-app-server.cmd" if os.name == "nt" else "codex-app-server")
    monkeypatch.setenv("CODEX_BIN", str(program))
    monkeypatch.setenv("XDG_DATA_HOME", str(sdk_data))
    _install_claude_sdk(repo.bin, sdk_data)
    monkeypatch.setenv("FORGE_NOW", NOW)
    codex_home = repo.path.parent / "codex-home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text(
        f'[projects.{json.dumps(str(repo.path))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    # These Codex lifecycle tests exercise Forge's own configured route. The design route's
    # client task behavior is covered by test_design_route instead.
    repo.write("forge.toml", _toml(repo.forge("--version").stdout.split()[-1], "codex", MODELS,
                                   "client" if client else "forge-source"))
    repo.git("add", "forge.toml")
    repo.git("commit", "-q", "-m", "Pin Forge with Codex workers")
    repo.git("push", "-q", "origin", "main")
    if not start_task:
        return repo.path, repo.bin / "codex-app-server.jsonl"
    story(repo)
    started = repo.forge("task", "start", "BOARD/PAGE")
    assert started.returncode == 0, started.stderr
    return repo.path.parent / f"{repo.path.name}-BOARD-PAGE", repo.bin / "codex-app-server.jsonl"


def _stub(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text("utf-8").splitlines()] if log.exists() else []


def _sent(log: Path, method: str) -> list[dict]:
    """The params of each call the SDK made to the stub app-server with this method."""
    return [call["params"] for call in _stub(log) if call.get("method") == method]


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def _started(pid: int) -> int | None:
    """When the process with this id started, while it runs: a Windows start time there, the second
    elsewhere, as the stub app-server logs its own. None once no process has the id."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
        kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        # PROCESS_QUERY_LIMITED_INFORMATION and SYNCHRONIZE, to read its start time and wait on it
        handle = kernel32.OpenProcess(0x1000 | 0x100000, False, pid)
        if not handle:  # no process has the id, or one of another user's
            return None
        try:
            if kernel32.WaitForSingleObject(handle, 0) != 0x102:  # WAIT_TIMEOUT: not ended
                return None
            created = wintypes.FILETIME()
            kernel32.GetProcessTimes(handle, ctypes.byref(created),
                                     *(ctypes.byref(wintypes.FILETIME()) for _ in range(3)))
        finally:
            kernel32.CloseHandle(handle)
        return created.dwHighDateTime << 32 | created.dwLowDateTime
    said = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True,
                          env={**os.environ, "LC_ALL": "C"}).stdout
    if not said.strip():
        return None
    return int(time.mktime(time.strptime(" ".join(said.split()), "%a %b %d %H:%M:%S %Y")))


def _running(pid: int, before: int | None = None) -> bool:
    """Whether the process runs. A process id soon passes to another process once its own has
    gone, on Windows above all, so with `before` only a process that started no later counts."""
    started = _started(pid)
    return started is not None and (before is None or started <= before)


def _left(work_log: Path, calls: Path) -> bool:
    """Whether the app-server the latest forge work reported in its log still runs. It started no
    later than the stub (on Windows it is the stub's launcher): a later process with its id is
    another."""
    pid = [line for line in work_log.read_text("utf-8").splitlines()
           if line.startswith("Codex app-server: process ")][-1].rpartition(" ")[2]
    return _running(int(pid), [call for call in _stub(calls) if "pid" in call][-1]["started"])


def test_1_codex_builds_on_a_named_conversation(repo, monkeypatch, sdk_data, tmp_path, claude_session):
    folder, calls = _codex_repo(repo, monkeypatch, sdk_data)
    # Output to a Windows pipe starts in its legacy code page; here on every OS. Forge's output,
    # the names' "·" included, must still reach its reader as UTF-8.
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")

    # Without the pinned SDK, forge work refuses before it records any status.
    head = repo.git("rev-parse", "HEAD", cwd=folder)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "no-sdk"))
    missing = repo.forge("work", "BOARD/PAGE")
    env = tmp_path / "no-sdk" / "forge" / "codex-sdk" / f"openai-codex-{PIN}"
    assert missing.stderr == (f"The Codex SDK {PIN} isn't installed in {env}.\n"
                              "Next: forge doctor --fix\n")
    assert repo.git("rev-parse", "HEAD", cwd=folder) == head and not calls.exists()
    monkeypatch.setenv("XDG_DATA_HOME", str(sdk_data))

    built = repo.forge("work", "BOARD/PAGE")
    assert built.returncode == 0, built.stdout + built.stderr

    # One new conversation in the task's folder, with full access and approvals sent to Forge, named
    # after the task; one turn with the same, carrying the same brief a Claude worker gets.
    [start] = _sent(calls, "thread/start")
    assert Path(start["cwd"]).resolve() == folder.resolve()
    assert (start["sandbox"], start["approvalPolicy"]) == ("danger-full-access", "on-request")
    assert [named["name"] for named in _sent(calls, "thread/name/set")] == [
        "BOARD · The page"]
    [turn] = _sent(calls, "turn/start")
    assert (turn["sandboxPolicy"], turn["approvalPolicy"]) == ({"type": "dangerFullAccess"}, "on-request")
    brief = turn["input"][0]["text"]
    assert "You are the worker." in brief and "| PAGE | The page | The board page |" in brief

    # Progress shows in the terminal and in the work log, and the task is working.
    expected = ["Codex app-server: process", 'Codex conversation "BOARD · The page": '
                "thr-stub-1", "stub codex: built it with", "$ touch ran-stub-ask-1 (declined)",
                "Changed web/board.py (declined)", "Codex ended the turn: completed"]
    log = (repo.path / ".git" / "forge" / "work-BOARD-PAGE.log").read_text(encoding="utf-8")
    for text in expected:
        assert text in built.stdout and text in log, text
    assert "Warning" not in log and "Traceback" not in log
    # A finished command's output follows it, its last 40 lines, so a failing test shows why; the
    # streamed deltas don't.
    run = log.split("$ pytest -q (failed)\n", 1)[1].splitlines()
    assert run[:2] == ["(… 5 earlier lines in Codex's own log)", "stub test line 6"]
    assert run[40] == "FAILED stub diagnostic" and "FAILED stub diagnostic" in built.stdout
    assert "stub test line 5\n" not in log and "stub delta chunk" not in log
    state = json.loads((folder / ".factory/stories/BOARD/tasks/PAGE.json").read_text("utf-8"))
    assert state["status"] == "working"
    # Forge leaves nothing behind; the files are what the stub's accepted requests wrote.
    assert repo.git("status", "--porcelain", "--ignored", cwd=folder) == (
        "!! ran-stub-ask-1\n!! ran-stub-ask-2")

    # A fix gets a Lite conversation named after the fix and its why.
    fixed = repo.forge("fix", "start", "Fix the login typo", "--done", "The login page says Log in")
    assert fixed.returncode == 0, fixed.stderr
    fix_record = Path(fixed.stdout.splitlines()[0].rsplit(" in ", 1)[1]) / ".factory/fixes/fix-the-login-typo.json"
    fix_record.write_text(json.dumps({**json.loads(fix_record.read_text("utf-8")), "scope": ["login.txt"]}), "utf-8")
    built = repo.forge("work", "fix-the-login-typo")
    assert built.returncode == 0, built.stdout + built.stderr
    assert _sent(calls, "thread/name/set")[-1]["name"] == (
        "Fix · Fix the login typo")
    assert "Why: Fix the login typo" in _sent(calls, "turn/start")[-1]["input"][0]["text"]


def test_2_every_request_is_answered(repo, monkeypatch, sdk_data, tmp_path, claude_session):
    folder, calls = _codex_repo(repo, monkeypatch, sdk_data)
    built = repo.forge("work", "BOARD/PAGE")
    assert built.returncode == 0, built.stdout + built.stderr

    # The stub asked to run a command and sent a method no SDK knows: a full-access worker turn
    # accepts both, with no human to ask, and both ran. Each is logged. (Before, both were
    # declined; a read-only turn still declines, in test_fix_codex_worker_turns_decline_every_approva.)
    answers = [(call["answered"], call["result"], call["ran"]) for call in _stub(calls)
               if "answered" in call]
    assert answers == [(KNOWN, ACCEPT, True), (UNKNOWN, ACCEPT, True)]
    log = (repo.path / ".git" / "forge" / "work-BOARD-PAGE.log").read_text(encoding="utf-8")
    for method in (KNOWN, UNKNOWN):
        assert f"Accepted Codex's request {method}" in built.stdout
        assert f"Accepted Codex's request {method}" in log

    # An SDK whose handler moved: forge work refuses before it records any status, and before
    # it starts Codex at all. An unchanged install now reuses its check, so model a changed
    # installation in a private environment, without changing the shared SDK fixture.
    moved = tmp_path / "moved"
    moved.mkdir()
    (moved / "sitecustomize.py").write_text(MOVED, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(moved))
    relative = Path("forge/codex-sdk") / f"openai-codex-{PIN}"
    env = moved / relative
    patient(lambda: shutil.copytree(sdk_data / relative, env, symlinks=os.name != "nt"))
    monkeypatch.setenv("XDG_DATA_HOME", str(moved))
    head, before = repo.git("rev-parse", "HEAD", cwd=folder), len(_stub(calls))
    refused = repo.forge("work", "BOARD/PAGE")
    assert refused.stderr == (
        f"The Codex SDK in {env} should be openai-codex {PIN}, openai-codex-cli-bin {PIN}, "
        f"codex-cli {PIN}, but its Python says: the SDK client has no _approval_handler for Forge "
        "to replace\nNext: forge doctor --fix\n")
    assert repo.git("rev-parse", "HEAD", cwd=folder) == head
    assert len(_stub(calls)) == before


def test_3_models_per_kind(repo, monkeypatch, sdk_data, claude_session):
    folder, calls = _codex_repo(repo, monkeypatch, sdk_data)
    version = repo.forge("--version").stdout.split()[-1]
    toml = folder / "forge.toml"
    head = repo.git("rev-parse", "HEAD", cwd=folder)

    # A table that isn't right, in the item's own checkout, refuses and says what to fix, before
    # any status or any Codex call. An unused kind (fix, here) is checked too.
    lite = MODELS["lite"]
    for models, problem in (
            ({**MODELS, "lite": {**lite, "sandbox": "read-only"}}, "models.lite can't set sandbox"),
            ({**MODELS, "lite": {**lite, "effort": 3}}, "models.lite.effort must be a string"),
            ({**MODELS, "lite": {"model": "gpt-6-sol"}}, "models.lite has no effort"),
            ({**MODELS, "fix": {**lite, "subagents": "gpt-6-luna"}},
             "models.fix sets only one of subagents and subagent_effort; set both or neither"),
            ({**MODELS, "debug": lite},
             "debug is not a kind of work; the kinds are "
             "build, fix, lite, explore, grill, design, review, light_review and ask")):
        toml.write_text(_toml(version, "codex", models), encoding="utf-8")
        refused = repo.forge("work", "BOARD/PAGE")
        assert refused.stderr == MODELS_REFUSAL.format(problem), refused.stderr
    assert repo.git("rev-parse", "HEAD", cwd=folder) == head and not calls.exists()

    # The kind's models, subagents included, reach the new conversation as its settings. They are
    # read again on every call, from the item's checkout; the caller's forge.toml is another. The
    # second call is a fix round, on the fix kind's models, in the same conversation.
    toml.write_text(_toml(version, "codex", MODELS), encoding="utf-8")
    assert repo.forge("work", "BOARD/PAGE").returncode == 0
    assert _sent(calls, "thread/start")[-1]["config"] == BUILD
    nova = {"model": "gpt-6-nova", "effort": "high"}
    toml.write_text(_toml(version, "codex", {"build": nova, "fix": nova}), encoding="utf-8")
    again = repo.forge("work", "BOARD/PAGE")
    assert again.returncode == 0, again.stdout + again.stderr
    config = {**BUILDER_CONFIG, "features.multi_agent": True, "model": "gpt-6-nova"}
    assert _sent(calls, "thread/resume")[-1]["config"] == config
    assert _sent(calls, "turn/start")[-1]["effort"] == "high"
    assert f"stub codex: built it with {json.dumps(config, sort_keys=True)}" in again.stdout
    assert "gpt-6-nova" not in (repo.path / "forge.toml").read_text(encoding="utf-8")

    # A fix uses the lite kind.
    started_fix = repo.forge("fix", "start", "Fix the login typo", "--done", "It says Log in")
    assert started_fix.returncode == 0, started_fix.stderr
    fix_record = Path(started_fix.stdout.splitlines()[0].rsplit(" in ", 1)[1]) / ".factory/fixes/fix-the-login-typo.json"
    fix_record.write_text(json.dumps({**json.loads(fix_record.read_text("utf-8")), "scope": ["login.txt"]}), "utf-8")
    assert repo.forge("work", "fix-the-login-typo").returncode == 0
    assert _sent(calls, "thread/start")[-1]["config"] == {**BUILDER_CONFIG, "features.multi_agent": True,
                                                          "model": "gpt-6-sol",
                                                          "model_reasoning_effort": "low"}

    # Claude workers take the kind's model and effort; Codex-only subagent settings are ignored.
    claude = install_claude(repo)
    # PAGE is user-facing, and with workers = claude a source repo builds it on the design model.
    toml.write_text(_toml(version, "claude", {"build": {**SOL, "model": "opus", "effort": "high"}})
                    + '\n[models.design.claude]\nmodel = "opus"\neffort = "high"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    monkeypatch.delenv("CLAUDECODE")
    built = repo.forge("work", "BOARD/PAGE")
    assert built.returncode == 0, built.stdout + built.stderr
    sent = claude_calls(claude)
    assert sent
    # This test leaves forge.toml uncommitted, so the commit nudge uses the same settings too.
    for call in sent:
        assert (call["options"]["model"], call["options"]["effort"]) == ("opus", "high")
        assert SOL["subagents"] not in call["options"].values()
        assert SOL["subagent_effort"] not in call["options"].values()


def test_4_turn_log(repo, monkeypatch, sdk_data, claude_session):
    from test_codex_fast_when_work_waits import _policy

    folder, calls = _codex_repo(repo, monkeypatch, sdk_data)
    # This receipt contract requests Fast explicitly; omission now means normal speed.
    _policy(repo, folder, "needed")
    turns = repo.path / ".git" / "forge" / "threads" / "task" / "BOARD" / "PAGE.log"
    work_log = repo.path / ".git" / "forge" / "work-BOARD-PAGE.log"
    # Each turn records the speed it asked for; this stub reports no tier back.
    speed = {"model": "gpt-6-sol", "fast_wanted": True, "requested_tier": "default", "tier": None}
    started = {"conversation": "thr-stub-1", "turn": "turn-stub-1", "kind": "Build",
               "started": NOW, **speed}
    ended = {"conversation": "thr-stub-1", "turn": "turn-stub-1", "kind": "Build",
             "continued": False, "fresh_start": "first turn", "status": "completed",
             "started": NOW, **speed, "effort": "medium", "ended": NOW, "input_tokens": 1200, "cached_input_tokens": 1000,
             "output_tokens": 300}

    # A "started" line when the turn starts, and the end line when Codex reports the end. The
    # driver reports the Codex process first, and none is left once forge work returns.
    assert repo.forge("work", "BOARD/PAGE").returncode == 0
    assert _lines(turns) == [started, ended]
    # The Fast notice may come first; the app-server line follows it.
    pid = int(next(found[1] for line in work_log.read_text("utf-8").splitlines()
                   if (found := re.fullmatch(r"Codex app-server: process (\d+)", line))))
    stub = [call for call in _stub(calls) if "pid" in call][-1]
    # On Windows the stub runs through its .cmd shim, so the process the client started, and the
    # driver reports, is the shim's cmd.exe rather than the stub; the real Codex is its own .exe.
    assert pid == stub["pid"] if os.name != "nt" else pid not in (stub["pid"], os.getpid())
    assert not _left(work_log, calls)

    # A fix's turn log sits in its own folder.
    started_fix = repo.forge("fix", "start", "Fix the login typo", "--done", "It says Log in")
    assert started_fix.returncode == 0, started_fix.stderr
    fix_record = Path(started_fix.stdout.splitlines()[0].rsplit(" in ", 1)[1]) / ".factory/fixes/fix-the-login-typo.json"
    fix_record.write_text(json.dumps({**json.loads(fix_record.read_text("utf-8")), "scope": ["login.txt"]}), "utf-8")
    assert repo.forge("work", "fix-the-login-typo").returncode == 0
    fix = repo.path / ".git" / "forge" / "threads" / "fix" / "fix-the-login-typo.log"
    assert [line["kind"] for line in _lines(fix)] == ["Lite", "Lite"]
    assert not _left(repo.path / ".git" / "forge" / "work-fix-the-login-typo.log", calls)

    # A failed turn is logged as Codex reported it, with blank tokens when it reports none, and
    # forge work stops with the log's path. It is a fix round on the same conversation.
    monkeypatch.setenv("STUB_CODEX_STATUS", "failed")
    monkeypatch.setenv("STUB_CODEX_NO_USAGE", "1")
    failed = repo.forge("work", "BOARD/PAGE")
    assert failed.stderr == (f"The Codex turn didn't complete: Codex reported it failed; its log is "
                             f"{work_log}.\nNext: forge work BOARD/PAGE\n")
    assert "Codex ended the turn: failed (stub codex: the model gave up)" in failed.stdout
    assert not _left(work_log, calls)
    started, ended = {**started, "kind": "Fix"}, {
        **ended, "kind": "Fix", "continued": True, "fresh_start": None}
    assert _lines(turns)[2:] == [started, {**ended, "status": "failed", "input_tokens": None,
                                           "cached_input_tokens": None, "output_tokens": None}]

    # When Codex goes away before the turn ends, the turn log keeps only its "started" line:
    # Forge never writes a status Codex didn't report.
    monkeypatch.setenv("STUB_CODEX_STATUS", "vanish")
    vanished = repo.forge("work", "BOARD/PAGE")
    assert vanished.stderr == (f"The Codex turn didn't complete: Codex never reported its end; its "
                               f"log is {work_log}.\nNext: forge work BOARD/PAGE\n")
    assert _lines(turns)[4:] == [started]
    assert not _left(work_log, calls)
    reported = [int(line.rpartition(" ")[2]) for log in work_log.parent.glob("work-*.log")
                for line in log.read_text("utf-8").splitlines()
                if line.startswith("Codex app-server: process ")]
    assert len(reported) == 4
