"""The terminal runner view follows laptop work and leaves local state alone.

Test audit:
1. Protects the live terminal view through Forge's CLI and a pseudo-terminal, including
   the priority rows and footer when the viewport is short.
2. Credible regressions include losing a real lane or owner-stop transition, moving the
   test run into the held build's checkout, or scrolling the stop and error message away.
3. Extend the existing terminal lifecycle test. It covered refresh recovery in an idle
   view and did not check whether an active view fits the terminal height.
4. No production seam is needed; the CLI runs in a pseudo-terminal.

The read-only case checks saved machine state around an open terminal. The Windows cases
check the native console, its live output and mode restoration, which Linux cannot reach.

Proof list:
- 2: tests/test_runner_terminal_view.py::test_2_terminal_view_follows_runner_activity (extend tests/test_runner_terminal_view.py::test_2_terminal_view_follows_runner_activity)
"""
from __future__ import annotations

import json
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import _install, machine_cores
from test_close import CLEAN, GREEN, env  # noqa: F401
from test_fix_agent_runs_wait_in_line import _until
from test_lanes_agents import finish, hold_agents, make_work, start
from test_lanes_tests import accepted, configure, release, release_server  # noqa: F401
from test_runner_moves_approved_work_to_merge import runner_cleanup  # noqa: F401
from test_story import worktree

STORY = "FORGE-RUNVIEW-1"
pytestmark = [
    pytest.mark.platform,
    pytest.mark.skipif(sys.platform not in {"linux", "win32"}, reason="Requires a Linux or Windows pseudo-terminal."),
]
if sys.platform == "linux":
    import fcntl
    import pty
    import termios

_FRAME = b"\x1b[H\x1b[2J"
_END = b"\x1b[?1049l"
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_FOOTER = "q close · Ctrl+C close"
_OPEN_HERE = "Run forge next --watch in a terminal from a Forge repo."


class TerminalView:
    def __init__(self, repo, cwd: Path, width: int = 96):
        self.repo = repo
        self.master, slave = pty.openpty()
        self.resize(width)
        self.process = subprocess.Popen(
            [sys.executable, str(repo.bin / "forge"), "next", "--watch"], cwd=cwd,
            stdin=slave, stdout=slave, stderr=slave, close_fds=True,
            env={**os.environ, "TERM": "xterm-256color"})
        os.close(slave)
        self.output = bytearray()

    def resize(self, width: int, height: int = 24) -> None:
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", height, width, 0, 0))

    def read(self, timeout: float = 0.1) -> bool:
        if not select.select([self.master], [], [], timeout)[0]:
            return False
        try:
            chunk = os.read(self.master, 65536)
        except OSError:  # The PTY closes when Forge exits.
            return False
        self.output.extend(chunk)
        return bool(chunk)

    def frames(self) -> list[str]:
        pieces = bytes(self.output).split(_FRAME)[1:]
        frames = []
        for piece in pieces:
            piece = piece.split(_END, 1)[0]
            text = _ANSI.sub("", piece.decode("utf-8", errors="replace"))
            if _FOOTER in text:
                frames.append(text)
        return frames

    def wait_frame(self, predicate, *, after: int = 0, what: str, timeout: float = 25) -> tuple[int, str]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frames = self.frames()
            for index, frame in enumerate(frames[after:], start=after):
                if predicate(frame):
                    return index, frame
            if self.process.poll() is not None:
                break
            self.read(min(0.2, max(0, deadline - time.monotonic())))
        frames = self.frames()
        raise AssertionError(f"timed out waiting for {what}; last screen: {frames[-1:]}")

    def send(self, value: bytes) -> None:
        os.write(self.master, value)

    def close(self) -> bytes:
        if self.master == -1:
            return bytes(self.output)
        if self.process.poll() is None:
            self.send(b"q")
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        while self.read(0):
            pass
        os.close(self.master)
        self.master = -1
        return bytes(self.output)


def _screen_text(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def _path_state(path: Path) -> tuple[bool, bytes]:
    return path.exists(), path.read_bytes() if path.exists() else b""


def _release(repo, name: str) -> None:
    (repo.bin / f"go-{name}").touch()


def _assert_short_view(frame: str, height: int, *, stop: str, error: bool = False) -> None:
    lines = frame.splitlines()
    assert len(lines) <= height, lines
    assert lines[0].startswith("Forge · ")
    assert ("Forge did not answer." in frame) is error
    assert ("Last update " in frame) is error
    assert "1 item needs you" in frame
    assert "Ask about the basket parser · " in frame
    assert "May I reuse the basket parser?" in frame
    assert f'Next: forge work {stop} --note "<answer>"' in frame
    assert lines[-1] == _FOOTER
    assert "Builds and reviews" not in frame
    assert not any(line in {"BUILDING", "TESTS", "REVIEW", "WAITING"} for line in lines)
    assert not any(line.startswith(("● ", "○ ")) for line in lines)


@pytest.mark.parametrize("mode", ["windows-q", "windows-ctrl-c"] if os.name == "nt" else ["activity", "read-only"])
def test_2_terminal_view_follows_runner_activity(env, tmp_path, monkeypatch, release_server, mode):
    """A single open view follows builds, tests, reviews, stops, idle and local Git changes."""
    if os.name == "nt":
        from runner_windows_console import check_windows_console_view

        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        check_windows_console_view(env.repo, tmp_path, b"q" if mode == "windows-q" else b"\x03")
        return
    if mode == "read-only":
        _read_only_and_refusals(env, tmp_path, monkeypatch)
        return

    repo = env.repo
    machine_cores(repo, 4)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    server, connections = release_server
    configure(env, server)
    hold_agents(env)

    watcher = TerminalView(repo, repo.path)
    processes = []
    try:
        _, frame = watcher.wait_frame(lambda screen: "Nothing is running. Nothing needs you." in screen,
                                      what="the idle screen")
        assert "Last merge:" not in frame

        title = "Long progress title for this terminal"
        item, name = make_work(repo, title)
        folder = worktree(repo, "fix/" + item)
        builder, _ = start(folder, tmp_path / "build", repo, "work", item)
        processes.append(builder)
        _until(lambda: (repo.bin / f"started-{name}").exists(), "the build to start")
        frame_count = len(watcher.frames())
        _, frame = watcher.wait_frame(lambda screen: "BUILDING" in screen and title in screen,
                                      after=frame_count - 1, what="the running build")
        assert "● " + title in frame

        watcher.resize(36)
        frame_count = len(watcher.frames())
        _, narrow = watcher.wait_frame(lambda screen: "BUILDING" in screen and "…" in screen,
                                       after=frame_count, what="the narrow build screen")
        lines = narrow.splitlines()
        section = lines[lines.index("BUILDING") + 1:]
        title_line = next(line for line in section if line.startswith("● "))
        title_index = lines.index(title_line)
        assert title_line.endswith("…")
        assert lines[title_index + 1].startswith("  ")
        assert "Builds and reviews" not in narrow
        watcher.resize(96)

        item_review, review_folder = env.start_fix({"README.md": "Review this change.\n"},
                                                    why="Review this terminal change")
        test_run, output = start(review_folder, tmp_path / "test", repo, "test")
        processes.append(test_run)
        connection, _ = accepted(server, connections, review_folder, test_run, output)
        frame_count = len(watcher.frames())
        _, frame = watcher.wait_frame(lambda screen: "BUILDING" in screen and "TESTS" in screen,
                                      after=frame_count, what="the test lane")
        assert "1 of 2 tests" in frame
        assert "Builds and reviews" in frame
        connection.sendall(b"x")
        assert test_run.wait(timeout=60) == 0, output.read_text("utf-8")
        (review_folder / "test-started.json").unlink(missing_ok=True)

        env.reviews(CLEAN)
        env.checks(GREEN)
        (repo.bin / "started-review").unlink(missing_ok=True)
        (repo.bin / "go-review").unlink(missing_ok=True)
        reviewer, review_output = start(review_folder, tmp_path / "review", repo, "close", item_review)
        processes.append(reviewer)
        _until(lambda: (repo.bin / "started-review").exists(), "the review to start")
        frame_count = len(watcher.frames())
        _, frame = watcher.wait_frame(lambda screen: "REVIEW" in screen and "Review this terminal change" in screen,
                                      after=frame_count, what="the review lane")
        assert "REVIEW" in frame
        _release(repo, "review")
        assert reviewer.wait(timeout=90) == 0, review_output.read_text("utf-8")

        monkeypatch.setenv("STUB_CLAUDE_RESULT", "\n\nQuestion: May I reuse the basket parser?")
        # Isolate the second repo's remote to main only: under FORGE-ORPHAN-1 the runner recovers
        # pushed unfinished branches and start tags from origin, whereas this check verifies that
        # an isolated repo with only the stopped item exits once its stop is recorded.
        stop_remote = tmp_path / "owner-stop-remote.git"
        seeded = subprocess.run(
            ["git", "clone", "--bare", "-q", "--no-tags", "--single-branch", "--branch", "main",
             repo.git("remote", "get-url", "origin"), str(stop_remote)],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        assert seeded.returncode == 0, seeded.stdout + seeded.stderr
        stop_repo_path = tmp_path / "owner-stop-repo"
        cloned = subprocess.run(["git", "clone", "-q", str(stop_remote), str(stop_repo_path)],
                                capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert cloned.returncode == 0, cloned.stdout + cloned.stderr
        stop_repo = repo.at(stop_repo_path)
        stopped, stop_name = make_work(stop_repo, "Ask about the basket parser")
        stop_folder = worktree(stop_repo, "fix/" + stopped)
        registry = Path(os.environ["XDG_CONFIG_HOME"]) / "forge" / "repos"
        registry.parent.mkdir(parents=True, exist_ok=True)
        registry.write_text(stop_repo_path.resolve().as_posix() + "\n", "utf-8")
        with monkeypatch.context() as runner_enabled:
            runner_enabled.delenv("FORGE_NO_RUNNER")
            question, question_output = start(stop_folder, tmp_path / "question", stop_repo, "work", stopped)
        processes.append(question)
        _until(lambda: (repo.bin / f"started-{stop_name}").exists(), "the owner-stop question")
        _release(repo, stop_name)
        assert question.wait(timeout=60) == 0, question_output.read_text("utf-8")
        stop_record = stop_repo.path / ".git" / "forge" / "runner.json"
        _until(lambda: stop_record.is_file() and
               json.loads(stop_record.read_text("utf-8")).get("told", {}).get(stopped),
               "the runner to record the owner stop")
        frame_count = len(watcher.frames())
        _, frame = watcher.wait_frame(lambda screen: "1 item needs you" in screen and
                                      "Ask about the basket parser · " + stop_repo.path.name in screen,
                                      after=frame_count, what="the owner stop")
        assert "May I reuse the basket parser?" in frame
        assert f'Next: forge work {stopped} --note "<answer>"' in frame
        # The isolated runner has no work left after it records this stop. Wait for it to
        # exit before answering so it cannot pick up the held activity checkout.
        _until(lambda: not (Path(os.environ["XDG_CONFIG_HOME"]) / "forge" / "runner.json").exists(),
               "the isolated runner to finish after recording the stop")

        real_git = shutil.which("git")
        assert real_git
        fail_log = tmp_path / "fail-next-history-read"
        _install(repo.bin, "git", f'''#!{sys.executable}
import pathlib, subprocess, sys
flag = pathlib.Path({str(fail_log)!r})
if sys.argv[1:2] == ["log"] and "--grep=^Forge-merged: " in sys.argv and flag.exists():
    flag.unlink()
    raise SystemExit(1)
raise SystemExit(subprocess.call([{real_git!r}, *sys.argv[1:]]))
''')
        watcher.resize(76, 8)
        short_index, short = watcher.wait_frame(
            lambda screen: "1 item needs you" in screen and
            "Ask about the basket parser · " + stop_repo.path.name in screen,
            after=len(watcher.frames()), what="the short screen")
        _assert_short_view(short, 8, stop=stopped)
        fail_log.touch()
        error_index, short_error = watcher.wait_frame(
            lambda screen: "Last update " in screen and "Forge did not answer." in screen,
            after=short_index + 1, what="the short failed refresh")
        _assert_short_view(short_error, 8, stop=stopped, error=True)
        _, short_recovered = watcher.wait_frame(
            lambda screen: "1 item needs you" in screen and "Last update " not in screen,
            after=error_index + 1, what="the recovered short screen")
        _assert_short_view(short_recovered, 8, stop=stopped)

        monkeypatch.delenv("STUB_CLAUDE_RESULT")
        (repo.bin / f"started-{stop_name}").unlink(missing_ok=True)
        (repo.bin / f"go-{stop_name}").unlink(missing_ok=True)
        answer, answer_output = start(stop_folder, tmp_path / "answer", stop_repo, "work", stopped,
                                     "--note", "Yes, reuse the basket parser")
        processes.append(answer)
        _until(lambda: (repo.bin / f"started-{stop_name}").exists(), "the answer round")
        _release(repo, stop_name)
        assert answer.wait(timeout=60) == 0, answer_output.read_text("utf-8")
        frame_count = len(watcher.frames())
        _, frame = watcher.wait_frame(lambda screen: "1 item needs you" not in screen and
                                      "Nothing is running." not in screen,
                                      after=frame_count, what="the resolved stop")
        assert "Ask about the basket parser" not in frame

        _release(repo, name)
        assert builder.wait(timeout=60) == 0
        frame_count = len(watcher.frames())
        _, idle = watcher.wait_frame(lambda screen: "Nothing is running. Nothing needs you." in screen,
                                     after=frame_count, what="the idle screen after work")
        assert "Last merge:" not in idle

        repo.git("switch", "-q", "-c", "runview-merge-source")
        repo.write("runview-merge.txt", "A local merge for the terminal view.\n")
        repo.git("add", "runview-merge.txt")
        repo.git("commit", "-q", "-m", "Add local merge evidence")
        repo.git("switch", "-q", "main")
        repo.git("merge", "--no-ff", "-q", "-m", "Runner view proof",
                 "-m", "Forge-merged: runner-view-proof", "runview-merge-source")
        frame_count = len(watcher.frames())
        _, merged = watcher.wait_frame(lambda screen: "Last merge: Runner view proof" in screen,
                                       after=frame_count, what="the local Forge merge")
        assert "Nothing is running." in merged

        good_frame_count = len(watcher.frames())
        fail_log.touch()
        error_index, error = watcher.wait_frame(lambda screen: "Last update " in screen and
                                                "Forge did not answer." in screen,
                                                after=good_frame_count, what="the failed refresh")
        assert "Nothing is running." in error and "Last merge: Runner view proof" in error
        _, recovered = watcher.wait_frame(lambda screen: "Last merge: Runner view proof" in screen and
                                          "Last update " not in screen,
                                          after=error_index + 1, what="the recovered refresh")
        assert "Forge did not answer." not in recovered

        saved = watcher.close()
        assert watcher.process.returncode == 0
        assert _END in saved
    finally:
        release(connections)
        watcher.close()
        finish(repo, processes)

    second = TerminalView(repo, repo.path)
    try:
        second.wait_frame(lambda screen: "Nothing is running." in screen,
                          what="the second terminal view")
        second.process.send_signal(signal.SIGINT)
        second.process.wait(timeout=10)
        assert second.process.returncode == 130
        assert _END in second.close()
    finally:
        second.close()


def _read_only_and_refusals(env, tmp_path, monkeypatch):
    """A refresh cannot prune stale runs or wake/register a repo, and bad launch contexts fail."""
    repo = env.repo
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    item, folder = env.start_fix({"README.md": "A completed change.\n"})
    repo.git("merge", "--ff-only", "fix/" + item)
    repo.git("push", "-q", "origin", "main")

    config = Path(os.environ["XDG_CONFIG_HOME"]) / "forge"
    registry = config / "repos"
    registry.unlink(missing_ok=True)
    queue = config / "agent-runs.json"
    queue.parent.mkdir(parents=True, exist_ok=True)
    queue.write_text(json.dumps([{
        "id": "dead-run", "kind": "work",
        "item": item, "checkout_root": folder.as_posix(),
        "repo_root": repo.path.as_posix(), "repo_name": repo.path.name,
        "process": {"pid": 987654321, "started": "stale process"},
        "forge": {"pid": 987654321, "started": "stale process"},
    }]), "utf-8")
    queue_before = queue.read_bytes()
    history = repo.path / ".git" / "forge" / "events.jsonl"
    runner_wake = config / "runner.wake"
    runner_state = config / "runner.json"
    gh_before = _path_state(env.gh.log)
    event_before = _path_state(history)
    wake_before = _path_state(runner_wake)
    runner_before = _path_state(runner_state)
    starts_before = sorted(path.name for path in repo.bin.glob("started-*"))
    worktree_path = folder
    assert worktree_path.is_dir()

    watcher = TerminalView(repo, repo.path)
    try:
        first_count = len(watcher.frames())
        _, idle = watcher.wait_frame(lambda screen: "Nothing is running. Nothing needs you." in screen,
                                     after=first_count, what="the read-only idle screen")
        assert "A build" not in idle and "Work item" not in idle
        next_count = len(watcher.frames())
        watcher.wait_frame(lambda screen: "Nothing is running. Nothing needs you." in screen,
                           after=next_count, what="the next read-only refresh")
        output = watcher.close()
        assert watcher.process.returncode == 0 and _END in output
    finally:
        watcher.close()

    assert not registry.exists() or str(repo.path.resolve()) not in registry.read_text("utf-8").splitlines()
    assert queue.read_bytes() == queue_before
    assert _path_state(history) == event_before
    assert _path_state(runner_wake) == wake_before
    assert _path_state(runner_state) == runner_before
    assert _path_state(env.gh.log) == gh_before
    assert sorted(path.name for path in repo.bin.glob("started-*")) == starts_before
    assert not (repo.bin / "go-all").exists()
    assert worktree_path.is_dir()

    conflicting = repo.forge("next", "--wait", "--watch")
    assert conflicting.returncode != 0 and "Choose --wait or --watch." in _screen_text(conflicting)

    piped = repo.forge("next", "--watch")
    assert piped.returncode != 0 and _OPEN_HERE in _screen_text(piped)

    outside = tmp_path / "outside-forge"
    outside.mkdir()
    not_repo = subprocess.run([sys.executable, str(repo.bin / "forge"), "next", "--watch"],
                              cwd=outside, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert not_repo.returncode != 0 and _OPEN_HERE in _screen_text(not_repo)

    master, slave = pty.openpty()
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    try:
        output_piped = subprocess.run([sys.executable, str(repo.bin / "forge"), "next", "--watch"],
                                      cwd=repo.path, stdin=slave, capture_output=True, text=True,
                                      encoding="utf-8", timeout=30)
        assert output_piped.returncode != 0 and _OPEN_HERE in output_piped.stderr
    finally:
        os.close(slave)
        os.close(master)

    master, slave = pty.openpty()
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    process = subprocess.Popen([sys.executable, str(repo.bin / "forge"), "next", "--watch"],
                               cwd=repo.path, stdin=subprocess.PIPE, stdout=slave,
                               stderr=subprocess.PIPE, text=True, encoding="utf-8")
    os.close(slave)
    try:
        _, stderr = process.communicate(input="", timeout=30)
        assert process.returncode != 0 and _OPEN_HERE in stderr
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        os.close(master)
