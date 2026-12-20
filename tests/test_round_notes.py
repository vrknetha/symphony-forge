"""Notes reach the build round that the coordinator sees, from another Forge process."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import ROOT
from test_antigravity_build import install_agy
from test_close import GREEN, env, run  # noqa: F401
from test_codex_worker import NOW, _codex_repo, _left, _sent, sdk_data  # noqa: F401 -- pytest discovers sdk_data here
from test_land import ITEM, RUNS, _agent, _fix, _queue, _red_checks, _runs, _workers, land
from test_tools_native_work import _fresh_client
from test_tools_session_hold import Session
from test_worker import calls, install_claude

STORY = "FORGE-ROUNDNOTE-1"
NOTE = "Keep the repair focused on the failed test."
SECOND_NOTE = "Leave the approved scope unchanged."


def _until(check, what: str) -> None:
    deadline = time.monotonic() + 60
    while not check():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.05)


def _spawn_forge(repo, tmp_path: Path, name: str, *args: str):
    out, err = tmp_path / f"{name}.out", tmp_path / f"{name}.err"
    with out.open("w", encoding="utf-8") as stdout, err.open("w", encoding="utf-8") as stderr:
        process = subprocess.Popen([sys.executable, str(repo.bin / "forge"), *args], cwd=repo.path,
                                   stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr)
    return process, out, err


def _note(repo, command: str, note: str = NOTE, *, live=False):
    result = repo.forge(command, ITEM, "--note", note)
    assert result.returncode == 0, result.stdout + result.stderr
    expected = "Codex received the note" if live else "Note queued"
    assert result.stdout == f"{expected} for {ITEM}.\n"
    assert not result.stderr


def _provider_setup(provider: str, env, monkeypatch, sdk_data: Path, tmp_path: Path) -> tuple[Path, Path]:
    repo = env.repo
    if provider == "codex":
        folder, log = _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
        return folder, log
    if provider == "claude":
        return repo.path, install_claude(repo)
    if provider == "antigravity":
        log = install_agy(repo, monkeypatch)
        version = repo.forge("--version").stdout.split()[-1]
        repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n'
                   'workers = "antigravity"\nchecks = ["tests", "forge-pr-check"]\n'
                   'models.build.antigravity = { model = "gemini-4-neon", effort = "low" }\n'
                   'models.fix.antigravity = { model = "gemini-3.8-flash", effort = "medium" }\n')
        repo.git("add", "forge.toml")
        repo.git("commit", "-q", "-m", "Use Antigravity workers")
        repo.git("push", "-q", "origin", "main")
        return repo.path, log
    raise AssertionError(provider)


def _codex_exit_during_note(repo, tmp_path, log, build, steered):
    note, note_out, note_err = _spawn_forge(repo, tmp_path, "codex-exit-note", "work", ITEM,
                                            "--note", NOTE)
    try:
        _until(steered.exists, "the app server to wait for the steer reply")
        git_dir = Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir"))
        record = git_dir / "forge" / "threads" / "fix" / f"{ITEM}.json"
        driver_pid = json.loads(record.read_text("utf-8"))["driver"]["pid"]
        os.kill(driver_pid, signal.SIGTERM)
        assert note.wait(timeout=180) != 0
        build.wait(timeout=180)
        note_error = note_err.read_text("utf-8")
        assert "Forge could not confirm delivery" in note_error
        assert "Check the work log" in note_error
        assert "Note queued" not in note_out.read_text("utf-8")
        _until(lambda: not _left(git_dir / "forge" / f"work-{ITEM}.log", log),
               "the app server to stop")
    finally:
        if note.poll() is None:
            note.terminate()
            note.wait(timeout=30)


def _native_round(repo, gh, monkeypatch, tmp_path: Path, claude_session) -> None:
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    install_claude(repo)
    repo.write("forge.local.toml", 'workers = "claude"\n')
    started = repo.forge("fix", "start", "Tidy the words", "--done", "The words read well",
                         "--kind", "mechanical")
    assert started.returncode == 0, started.stdout + started.stderr
    item = "tidy-the-words"
    host = Session(repo, tmp_path / "native-host", "claude-session")
    try:
        offered = host.forge("work", item)
        assert offered.returncode == 0, offered.stdout + offered.stderr
        number = re.search(r"--round (\d+)", offered.stdout)[1]
        assert "Start a new fixer subagent with" in offered.stdout
        queued = repo.forge("land", item, "--note", NOTE)
        assert queued.returncode == 0, queued.stdout + queued.stderr
        assert queued.stdout == f"Note queued for {item}.\n"
        handback = host.forge("handback", item, "--round", number, "--subagent", "w1",
                              input="Report: The work is ready.")
        assert handback.returncode == 0, handback.stdout + handback.stderr
        assert handback.stdout == (f"Send this to subagent w1, then hand back again:\n"
                                   f"## From the coordinator\n\n{NOTE}\n")
        completed = host.forge("handback", item, "--round", number, "--subagent", "w1",
                               input="Report: The coordinator note is complete.")
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert "Send this to subagent" not in completed.stdout
        lanes = repo.forge("lanes", "--json")
        assert lanes.returncode == 0, lanes.stdout + lanes.stderr
        assert all(entry.get("item") != item for entry in
                   json.loads(lanes.stdout)["agents"]["entries"])
        next_round = host.forge("work", item)
        assert next_round.returncode == 0, next_round.stdout + next_round.stderr
        assert "Continue subagent w1 with" in next_round.stdout
        fresh = Path(re.search(r"Read (.+?\.fresh\.md) and follow it", next_round.stdout)[1])
        assert NOTE not in fresh.read_text("utf-8")
        number = re.search(r"--round (\d+)", next_round.stdout)[1]
        finished = host.forge("handback", item, "--round", number, "--subagent", "w1",
                              input="Report: The next round is complete.")
        assert finished.returncode == 0, finished.stdout + finished.stderr
        lanes = repo.forge("lanes", "--json")
        assert lanes.returncode == 0, lanes.stdout + lanes.stderr
        assert all(entry.get("item") != item for entry in
                   json.loads(lanes.stdout)["agents"]["entries"])
    finally:
        host.close()


def test_1_starting_repair_gets_the_note_in_its_first_brief(land, monkeypatch, tmp_path):
    """Both note commands queue before the actual land repair asks its first builder."""
    _agent(land)
    _fix(land, "working", worked=True)
    _queue(land, RUNS, *_runs([run("tests", "failure"), run("forge-pr-check")], GREEN))
    _red_checks(land)
    announcement = "Fix round 1 of 1: the worker fixes the failing checks."
    with _pause_refusal(land, "startup", "land", "say",
                        f"a[0] == {json.dumps(announcement)}", "land", ITEM) as (process, release):
        _note(land.repo, "work", "Keep the failed test visible.")
        _note(land.repo, "land", "Do not change the approved scope.")
        result = _finish_refusal_process(process, release)
    assert result.returncode == 0, result.stdout + result.stderr
    [request] = calls(land.repo.bin / "claude-sdk-calls.jsonl")
    brief = request["brief"]
    assert "### tests" in brief and "no greeting in README" in brief
    assert "## From the coordinator" in brief
    assert "Keep the failed test visible." in brief
    assert "Do not change the approved scope." in brief
    coordinator_notes = brief.split("## From the coordinator\n\n", 1)[1]
    assert coordinator_notes.index("Keep the failed test visible.") < coordinator_notes.index(
        "Do not change the approved scope.")
    assert "Note queued for" not in brief


@pytest.mark.parametrize("provider", ["codex", "codex-exit", "codex-rejected", "claude", "antigravity", "native"])
def test_2_running_builder_gets_the_note_in_the_same_round(
        request, monkeypatch, tmp_path, sdk_data, provider):
    """Codex now takes the note in the active turn. Other providers keep their queue."""
    rejected = provider == "codex-rejected"
    steered = None
    if rejected:
        monkeypatch.setenv("STUB_CODEX_REJECT_STEER", "1")
        provider = "codex"
    elif provider == "codex-exit":
        steered = tmp_path / "waiting-for-steer-reply"
        monkeypatch.setenv("STUB_CODEX_STEER_CLOSE", str(steered))
        provider = "codex"
    if provider == "native":
        request.getfixturevalue("claude_session")
        _native_round(request.getfixturevalue("repo"), request.getfixturevalue("gh"), monkeypatch,
                      tmp_path, None)
        return

    env = request.getfixturevalue("env")
    _, log = _provider_setup(provider, env, monkeypatch, sdk_data, tmp_path)
    _fix(env, "started")
    marker, release = tmp_path / f"{provider}-started", tmp_path / f"{provider}-release"
    note_command = "work" if provider in ("codex", "antigravity") else "land"
    if provider == "codex":
        monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "python -c \"print('tests passed')\"")
        monkeypatch.setenv("STUB_CODEX_WAIT_FOR", str(release))
        monkeypatch.setenv("STUB_CODEX_WAITING", str(marker))
    elif provider == "claude":
        monkeypatch.setenv("STUB_CLAUDE_ROUNDNOTE_GATE", str(release))
        monkeypatch.setenv("STUB_CLAUDE_ROUNDNOTE_WAITING", str(marker))
    else:
        monkeypatch.setenv("STUB_AGY_COMMIT", "1")
        monkeypatch.setenv("STUB_AGY_ROUNDNOTE_GATE", str(release))
        monkeypatch.setenv("STUB_AGY_ROUNDNOTE_WAITING", str(marker))

    process, out, err = _spawn_forge(env.repo, tmp_path, f"{provider}-work", "work", ITEM)
    try:
        _until(marker.exists, f"the {provider} builder's first request")
        if steered:
            _codex_exit_during_note(env.repo, tmp_path, log, process, steered)
            return
        _note(env.repo, note_command, live=provider == "codex" and not rejected)
        if provider == "claude":
            _note(env.repo, note_command, SECOND_NOTE)
        release.touch()
        assert process.wait(timeout=180) == 0, out.read_text("utf-8") + err.read_text("utf-8")
    finally:
        release.touch()
        if process.poll() is None:
            try:
                process.wait(timeout=180)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=30)

    if provider == "codex":
        turns = _sent(log, "turn/start")
        assert len(turns) == (2 if rejected else 1)
        if rejected:
            assert turns[0]["threadId"] == turns[1]["threadId"]
            assert NOTE in str(turns[1]["input"])
        steers = _sent(log, "turn/steer")
        assert len(steers) == 1
        assert steers[0]["threadId"] == turns[0]["threadId"]
        assert steers[0]["expectedTurnId"] == "turn-stub-1"
        assert NOTE in str(steers[0]["input"])
        work_log = env.repo.path / ".git" / "forge" / f"work-{ITEM}.log"
        receipts = [line for line in work_log.read_text("utf-8").splitlines() if NOTE in line]
        if rejected:
            assert not receipts
        else:
            [receipt] = receipts
            assert steers[0]["expectedTurnId"] in receipt and NOW in receipt
    elif provider == "claude":
        requests = calls(log)
        assert len(requests) == 2
        assert requests[0]["session_id"] == requests[1]["session_id"]
        assert NOTE in requests[1]["brief"]
        assert SECOND_NOTE in requests[1]["brief"]
        coordinator_notes = requests[1]["brief"].split("## From the coordinator\n\n", 1)[1]
        assert coordinator_notes.index(NOTE) < coordinator_notes.index(SECOND_NOTE)
    else:
        requests = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
        prompts = [row["params"] for row in requests if row.get("method") == "session/prompt"]
        assert len(prompts) == 2
        assert prompts[0]["sessionId"] == prompts[1]["sessionId"]
        assert NOTE in str(prompts[1]["prompt"])

    next_round = env.repo.forge("work", ITEM)
    assert next_round.returncode == 0, next_round.stdout + next_round.stderr
    if provider == "codex":
        turns = _sent(log, "turn/start")
        assert len(turns) == (3 if rejected else 2)
        assert NOTE not in str(turns[-1]["input"])
        assert len(_sent(log, "turn/steer")) == 1
    elif provider == "claude":
        requests = calls(log)
        assert len(requests) == 3
        assert NOTE not in requests[2]["brief"] and SECOND_NOTE not in requests[2]["brief"]
    else:
        requests = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
        prompts = [row["params"] for row in requests if row.get("method") == "session/prompt"]
        assert len(prompts) == 3
        assert NOTE not in str(prompts[2]["prompt"])


@contextmanager
def _pause_refusal(land, tag, owner, name, condition, *args):
    """Pause a real Forge command at a named boundary and let it finish on every exit."""
    repo = land.repo
    ready, release = (land.tmp / f"{tag}-{part}" for part in ("ready", "release"))
    launcher = repo.bin / f"pause-{tag}.py"
    source = (repo.bin / "forge").read_text(encoding="utf-8")
    adapter = f'''
from importlib import import_module
from pathlib import Path
import time
owner = import_module({json.dumps(f"forge.{owner}")})
original = getattr(owner, {json.dumps(name)})
def pause(*a, **kw):
    if {condition}:
        Path({json.dumps(ready.as_posix())}).touch()
        deadline = time.monotonic() + 90
        while not Path({json.dumps(release.as_posix())}).exists():
            assert time.monotonic() < deadline, "test did not release the Forge command"
            time.sleep(0.025)
    return original(*a, **kw)
setattr(owner, {json.dumps(name)}, pause)
'''
    launcher.write_text(source.replace("sys.exit(main())", adapter + "\nsys.exit(main())"), encoding="utf-8")
    with subprocess.Popen([sys.executable, str(launcher), *args], cwd=repo.path,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8") as process:
        try:
            deadline = time.monotonic() + 90
            while not ready.exists():
                if process.poll() is not None:
                    pytest.fail(f"Forge ended before {tag}: {process.communicate()}")
                if time.monotonic() >= deadline:
                    pytest.fail(f"Forge did not reach {tag}")
                time.sleep(0.025)
            yield process, release
        finally:
            release.touch()
            if process.poll() is None:
                try:
                    process.communicate(timeout=90)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    raise


def _checked_out(repo, where):
    return (repo.git("rev-parse", "HEAD", cwd=where),
            repo.git("status", "--porcelain", "-uall", cwd=where),
            repo.git("worktree", "list", "--porcelain"))


def _finish_refusal_process(process, release):
    release.touch()
    stdout, stderr = process.communicate(timeout=90)
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


@pytest.mark.parametrize("case,reason,next_step", [
    ("wait", f"The land run for {ITEM} has no active build round to receive the note.",
     "wait for the land run to end, then run forge next."),
    ("legacy", f"The current build of {ITEM} cannot receive notes.",
     "wait for the build to end, then run forge next."),
    ("final", f"That build round for {ITEM} no longer accepts notes.",
     "run forge next for the current step."),
    ("changed", f"That build round for {ITEM} no longer accepts notes.",
     "run forge next for the current step."),
])
def test_3_note_refuses_when_no_round_can_accept_it(land, case, reason, next_step):
    repo = land.repo
    where = _fix(land, "working", worked=True) if case == "wait" else _fix(land)
    git_dir = Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir"))
    lock = git_dir / "forge" / "threads" / "fix" / f"{ITEM}.lock"
    note = "Keep this refused note out of every builder brief."
    commands = ("work", "land")
    if case == "wait":
        boundary = ("checks", "_wait", "True", "land")
    elif case == "final":
        boundary = ("workflows.repo_runtime", "record_timing", "a[2] == 'worker round'", "work")
    else:
        boundary = ("worker", "_session_round", "True", "work")

    with _pause_refusal(land, case, *boundary, ITEM) as (owner, finish):
        if case == "legacy":
            # Represent a live lock written by Forge before it knew about round notes.
            current = json.loads(lock.read_text(encoding="utf-8"))
            old = {key: value for key, value in current.items()
                   if key not in ("note_round", "note_phase", "notes")}
            edit = lock.with_suffix(".legacy")
            edit.write_text(json.dumps(old), encoding="utf-8")
            os.replace(edit, lock)

        if case == "changed":
            # Both commands see the first owner's lock and pause before they can claim it.
            with ExitStack() as waiting:
                notes = [waiting.enter_context(_pause_refusal(
                    land, f"note-{cmd}", "workflows.round_notes", "_one_at_a_time",
                    f"a[0].name == {json.dumps(lock.name)}", cmd, ITEM, "--note", note))
                    for cmd in commands]
                first = _finish_refusal_process(owner, finish)
                assert first.returncode == 0, first.stdout + first.stderr
                with _pause_refusal(land, "replacement", *boundary, ITEM) as (later, end_later):
                    before, requests = _checked_out(repo, where), _workers(land)
                    results = [_finish_refusal_process(process, release) for process, release in notes]
                    assert _checked_out(repo, where) == before
                    assert _workers(land) == requests
                    done = _finish_refusal_process(later, end_later)
        else:
            before, requests = _checked_out(repo, where), _workers(land)
            results = [repo.forge(cmd, ITEM, "--note", note) for cmd in commands]
            assert _checked_out(repo, where) == before
            assert _workers(land) == requests
            done = _finish_refusal_process(owner, finish)

    for result in results:
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stderr.splitlines()[-2:] == [reason, f"Next: {next_step}"]
        assert "Note queued" not in result.stdout + result.stderr
    assert done.returncode == 0, done.stdout + done.stderr
    if case != "changed":
        done = repo.forge("work", ITEM)
        assert done.returncode == 0, done.stdout + done.stderr
    assert any(request["brief"] for request in _workers(land))
    assert all(note not in request["brief"] for request in _workers(land))
