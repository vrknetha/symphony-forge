"""An upgrade drains the running fix and holds the next one through installation."""
import json
import os
import signal
import subprocess
import sys

import pytest

from conftest import _install
from test_close import env  # noqa: F401
from test_fix_agent_runs_wait_in_line import _until
from test_lanes_agents import alive, finish, hold_agents, make_work
from test_runner_moves_approved_work_to_merge import _idle_macos_memory, _runner_exited, runner_cleanup  # noqa: F401
from test_upgrade_command import NAME, RELEASE, unsynced_up, up  # noqa: F401

STORY = "upgrade-pauses-the-runner"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("mode", ["install", "cancel", "sleeping"])
def test_1_upgrade_waits_and_then_releases_ready_work(up, tmp_path, monkeypatch, mode):
    cancel = mode == "cancel"
    sleeping = mode == "sleeping"
    hold_agents(up.env)
    _idle_macos_memory(up.repo)
    bin_dir = up.repo.bin
    # Inline runner children need the same idle CPU reading as the command harness.
    (bin_dir / "sitecustomize.py").write_text("import os\nos.getloadavg = lambda: (0.0,) * 3\n", "utf-8")
    installer = bin_dir / "uv"
    _install(bin_dir, "uv", installer.read_text("utf-8").replace(
        'if args[:2] == ["tool", "install"]:\n',
        'if args[:2] == ["tool", "install"]:\n'
        '    import time\n'
        '    (here / "install-started").touch()\n'
        '    while not (here / "install-go").exists(): time.sleep(0.05)\n',
    ).replace(
        'release = release_of(args[3])\n',
        'release = release_of(args[3])\n'
        'if release == ' + repr(RELEASE) + ' and args[5:] == ["sync"]:\n'
        '    import time\n'
        '    (here / "sync-started").touch()\n'
        '    while not (here / "sync-go").exists(): time.sleep(0.05)\n',
    ))
    monkeypatch.setenv("FORGE_RUNNER_TICK", "3600" if sleeping else "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "3600")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    monkeypatch.delenv("FORGE_WORKER", raising=False)
    processes = []
    try:
        if sleeping:
            # Keep the runner alive and asleep on an unchanged held lock with no running child.
            monkeypatch.setenv("FORGE_NO_RUNNER", "1")
            second, second_folder = make_work(up.repo, "Second fix")
            # Declare a unique scope so file-queue ordering lets second run beside the upgrade fix.
            second_record = up.repo.path.parent / second_folder / f".factory/fixes/{second}.json"
            second_record.write_text(json.dumps({**json.loads(second_record.read_text("utf-8")), "scope": [f"{second}.txt"]}), "utf-8")
            lock_file = up.repo.path / ".git" / "forge" / f"land-{second}.lock"
            lock_file.parent.mkdir(parents=True, exist_ok=True)
            lock_file.touch()
            holder_code = (
                "import pathlib, sys\n"
                "f = pathlib.Path(sys.argv[1]).open('ab')\n"
                "if sys.platform == 'win32':\n"
                "    import msvcrt; f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)\n"
                "else:\n"
                "    import fcntl; fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
                "print('LOCKED', flush=True)\n"
                "sys.stdin.read()\n"
            )
            holder = subprocess.Popen(
                [sys.executable, "-c", holder_code, lock_file.as_posix()],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            )
            try:
                assert holder.stdout.readline().strip() == "LOCKED"
                monkeypatch.delenv("FORGE_NO_RUNNER")
                assert up.repo.forge("lanes").returncode == 0
                runner_info = tmp_path / "config" / "forge" / "runner.json"
                _until(runner_info.exists, "the sleeping runner to write runner.json")
                old_runner = json.loads(runner_info.read_text("utf-8"))["pid"]
                assert alive(old_runner), "The runner exited instead of sleeping on the held lock"
                lanes_state = json.loads(up.repo.forge("lanes", "--json").stdout)
                assert not lanes_state["agents"]["entries"] and not lanes_state["tests"]["entries"], lanes_state
                output = tmp_path / "upgrade.out"
                with output.open("w", encoding="utf-8") as sink:
                    upgrade = subprocess.Popen(
                        [sys.executable, str(bin_dir / "forge"), "upgrade", RELEASE], cwd=up.repo.path,
                        stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT)
                processes.append(upgrade)
                _until(lambda: (bin_dir / "install-started").exists(),
                       "upgrade to wake and pause the sleeping runner")
                assert not alive(old_runner), "The sleeping runner was not stopped before install"
            finally:
                if holder.stdin:
                    holder.stdin.close()
                holder.wait(timeout=10)
            (bin_dir / "install-go").touch()
            _until(lambda: (bin_dir / "sync-started").exists(), "the upgrade to start sync")
            second_started = bin_dir / f"started-{second_folder}"
            _until(second_started.exists, f"the restarted runner to start {second}")
            (bin_dir / "go-all").touch()
            (bin_dir / "sync-go").touch()
            assert upgrade.wait(timeout=60) == 0, output.read_text("utf-8")
            return
        first, first_folder = make_work(up.repo, "First fix")
        # Declare disjoint scopes so file-queue ordering lets second start beside first.
        first_record = up.repo.path.parent / first_folder / f".factory/fixes/{first}.json"
        first_record.write_text(json.dumps({**json.loads(first_record.read_text("utf-8")), "scope": [f"{first}.txt"]}), "utf-8")
        _until(lambda: (bin_dir / f"started-{first_folder}").exists(), "the first runner round")
        runner_info = tmp_path / "config" / "forge" / "runner.json"
        old_runner = json.loads(runner_info.read_text("utf-8"))["pid"]
        output = tmp_path / "upgrade.out"
        with output.open("w", encoding="utf-8") as sink:
            upgrade = subprocess.Popen(
                [sys.executable, str(bin_dir / "forge"), "upgrade", RELEASE], cwd=up.repo.path,
                stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT)
        processes.append(upgrade)
        waiting = f"Waiting for {up.repo.path.name}: {first}"
        _until(lambda: upgrade.poll() is not None or waiting in output.read_text("utf-8"),
               "the upgrade to name the first round")
        assert waiting in output.read_text("utf-8")
        second, second_folder = make_work(up.repo, "Second fix")
        second_record = up.repo.path.parent / second_folder / f".factory/fixes/{second}.json"
        second_record.write_text(json.dumps({**json.loads(second_record.read_text("utf-8")), "scope": [f"{second}.txt"]}), "utf-8")
        second_started = bin_dir / f"started-{second_folder}"
        assert not (bin_dir / "install-started").exists()

        if cancel:
            if os.name == "nt":
                upgrade.terminate()
            else:
                upgrade.send_signal(signal.SIGINT)
            assert upgrade.wait(timeout=30) != 0
        (bin_dir / "go-all").touch()
        if not cancel:
            _until(lambda: (bin_dir / "install-started").exists(), "the installer after the first round")
            assert not second_started.exists()
            assert not alive(old_runner), "The old runner still used the tool environment at install"
            (bin_dir / "install-go").touch()
            _until(lambda: (bin_dir / "sync-started").exists(), "the upgrade to start sync")
        _until(second_started.exists, f"the runner to start {second}")
        if not cancel:
            assert not (bin_dir / f"started-{up.folder.name}").exists()
            (bin_dir / "sync-go").touch()
            assert upgrade.wait(timeout=60) == 0, output.read_text("utf-8")
    finally:
        (bin_dir / "install-go").touch()
        (bin_dir / "sync-go").touch()
        finish(up.repo, processes)
        _until(lambda: _runner_exited(tmp_path), "the runner to exit")
    if not cancel:
        log = up.repo.path / ".git" / "forge" / "runner.log"
        assert f"Building {NAME}." not in log.read_text("utf-8")
