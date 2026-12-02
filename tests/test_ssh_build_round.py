"""SSH build rounds through `forge work`.

Test audit:
- Protects that a Codex build runs `forge test` in its remote worktree, streams progress, and
  returns the resulting commit; fallback keeps the same Codex worker on the laptop.
- Regressions include ignoring SSH setup, losing the remote commit, hiding the test command, or
  falling back without telling the developer why.
- Both cases are new. The closest tests are
  test_codex_worker.test_1_codex_builds_on_a_named_conversation and
  test_host_setup.test_1_setup_checks_the_machine_and_says_what_is_missing; neither proves a
  remote work round or local fallback after remote admission fails.
- No production seam is needed; tests use `forge work` and stub only SSH and the Codex app-server.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ssh_host import setup_machine
from test_codex_worker import _codex_repo
from test_task import story

pytestmark = [pytest.mark.platform,
              pytest.mark.skipif(os.name == "nt", reason="the test machine runs shell scripts")]

STORY = "REMOTE-2"
ROOT = Path(__file__).resolve().parents[1]


def _task(repo, monkeypatch, sdk_data):
    _codex_repo(repo, monkeypatch, sdk_data, client=True, start_task=False)
    settings = (repo.path / "forge.toml").read_text(encoding="utf-8")
    head, models, tail = settings.partition("\n[models.")
    assert models, "the Codex worker fixture must keep its model settings"
    repo.write("forge.toml", head + '\nboxes = "ssh"\ntest_place = "local"\n'
               'test = "python3 remote_test.py"\n\n[models.' + tail)
    repo.write("remote_test.py", "import json, os\nfrom pathlib import Path\n"
               "Path('remote-proof.json').write_text(json.dumps({"
               "'cwd': str(Path.cwd()), 'worker': os.environ.get('FORGE_WORKER')}))\n"
               "print('Forge test ran in the Codex worktree')\n")
    repo.git("add", "forge.toml", "remote_test.py")
    repo.git("commit", "-q", "-m", "Enable SSH build round tests")
    repo.git("push", "-q", "origin", "main")

    host, clone = setup_machine(repo, monkeypatch, sdk_data)
    story(repo)
    started = repo.forge("task", "start", "BOARD/PAGE")
    assert started.returncode == 0, started.stderr
    task = repo.path.parent / f"{repo.path.name}-BOARD-PAGE"
    return host, clone, task, repo.bin / "codex-app-server.jsonl"


def _stub(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()] if path.exists() else []


def test_1_build_tests_logs_and_commits_follow_the_selected_tool(repo, monkeypatch, sdk_data):
    host, clone, task, local_log = _task(repo, monkeypatch, sdk_data)
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "forge test")
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    gate = host.home / "release-codex-turn"
    monkeypatch.setenv("STUB_CODEX_WAIT_FOR", str(gate))
    command = [sys.executable, str(repo.bin / "forge"), "work", "BOARD/PAGE"]
    process = subprocess.Popen(command, cwd=repo.path, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                               start_new_session=True)
    work_log = repo.path / ".git/forge/work-BOARD-PAGE.log"
    progress = "$ forge test (completed)"
    final = "Codex ended the turn: completed"
    deadline = time.monotonic() + 60
    progress_received = still_running = final_before_release = False
    run_directory = None
    output = ""
    try:
        while time.monotonic() < deadline:
            if work_log.exists() and progress in work_log.read_text(encoding="utf-8"):
                progress_received = True
                break
            if process.poll() is not None:
                break
            time.sleep(0.05)
        if progress_received:
            still_running = process.poll() is None
            final_before_release = final in work_log.read_text(encoding="utf-8")
            lanes = json.loads(repo.forge("lanes", "--json").stdout)
            entry = next(run for run in lanes["agents"]["entries"] if run["item"] == "BOARD/PAGE")
            assert entry["provider"] == "ssh" and entry["host"] == "devbox"
            assert entry["round_id"] and entry["free"] is True
            run_directory = clone.parent / "runs" / entry["round_id"]
            marker = json.loads((run_directory / "process.json").read_text(encoding="utf-8"))
            assert marker["pid"] > 0 and marker["pgid"] == marker["pid"]
            proc_stat = Path(f"/proc/{marker['pid']}/stat")
            if proc_stat.is_file():
                expected_started = proc_stat.read_text(encoding="utf-8").rsplit(")", 1)[1].split()[19]
                assert marker["started"] == expected_started
            else:
                assert marker["started"] is None
            assert not (run_directory / ".done").exists()
    finally:
        gate.touch()
        try:
            output = process.communicate(timeout=60)[0]
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                output = process.communicate(timeout=5)[0]
            except subprocess.TimeoutExpired:
                process.kill()
                output = process.communicate(timeout=5)[0]
            pytest.fail("the SSH build did not finish after releasing the Codex stub: " + output)
    assert progress_received, "the laptop did not receive forge test progress before the remote turn ended"
    assert still_running, "the remote turn ended before the laptop received progress"
    assert not final_before_release, "the final result reached the laptop before progress was checked"
    built = subprocess.CompletedProcess(command, process.returncode, output, "")

    assert built.returncode == 0, built.stdout + built.stderr
    assert run_directory is not None and (run_directory / ".done").read_text(encoding="utf-8") == "0"
    assert "Building BOARD/PAGE with Codex" in built.stdout and "on devbox" in built.stdout
    assert "Codex app-server: process" in built.stdout
    log = work_log.read_text(encoding="utf-8")
    assert progress in built.stdout and progress in log
    assert final in built.stdout and final in log
    assert log.index(progress) < log.index(final)

    proof = json.loads((task / "remote-proof.json").read_text(encoding="utf-8"))
    run_worktree = Path(proof["cwd"])
    assert run_worktree.is_relative_to(host.home / "forge-host")
    assert "/runs/" in run_worktree.as_posix() and run_worktree.name == "worktree"
    assert proof["worker"] == "1"
    remote_head = host.git("-C", str(run_worktree), "rev-parse", "HEAD")
    assert repo.git("rev-parse", "HEAD", cwd=task) == remote_head
    assert repo.git("status", "--porcelain", cwd=task) == ""
    assert any("uv tool dir" in call for call in host.calls())
    assert any("-I -m forge.box_rounds --version" in call for call in host.calls())
    assert any("nohup" in call and "request.json" in call for call in host.calls())
    assert any("pid" in call for call in _stub(host.home / ".local/bin/codex-app-server.jsonl"))
    assert not any("pid" in call for call in _stub(local_log))
    assert clone.exists()


def test_2_unavailable_host_explains_laptop_fallback(repo, monkeypatch, sdk_data):
    host, _, task, local_log = _task(repo, monkeypatch, sdk_data)
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "forge test")
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")

    host.down()
    unreachable = repo.forge("work", "BOARD/PAGE")
    assert unreachable.returncode == 0, unreachable.stdout + unreachable.stderr
    assert "Forge will build on this laptop because ssh: Could not resolve hostname devbox." in unreachable.stdout
    assert "Codex ended the turn: completed" in unreachable.stdout
    assert "Forge test ran in the Codex worktree" in unreachable.stdout

    host.down(False)
    host.forge(load=8.0)
    busy = repo.forge("work", "BOARD/PAGE")
    assert busy.returncode == 0, busy.stdout + busy.stderr
    assert "Forge will build on this laptop because devbox is busy." in busy.stdout
    assert "Codex ended the turn: completed" in busy.stdout
    assert "Forge test ran in the Codex worktree" in busy.stdout

    host.forge(load=0)
    host.fail("input.bundle")
    transfer = repo.forge("work", "BOARD/PAGE")
    assert transfer.returncode == 0, transfer.stdout + transfer.stderr
    assert ("Forge will build on this laptop because it could not send the build to devbox: "
            "ssh: connect to host devbox failed.") in transfer.stdout
    assert "Codex ended the turn: completed" in transfer.stdout
    assert "Forge test ran in the Codex worktree" in transfer.stdout

    assert len([call for call in _stub(local_log) if "pid" in call]) == 3
    assert not (host.home / ".local/bin/codex-app-server.jsonl").exists()
    assert not any("nohup" in call for call in host.calls())
    proof = json.loads((task / "remote-proof.json").read_text(encoding="utf-8"))
    assert Path(proof["cwd"]).resolve() == task.resolve()
    assert proof["worker"] == "1"
