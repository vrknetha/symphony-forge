"""An upgrade drains the running fix and holds the next one through installation."""
import os
import signal
import subprocess
import sys

import pytest

from conftest import _install
from test_close import env  # noqa: F401
from test_fix_agent_runs_wait_in_line import _until
from test_lanes_agents import finish, hold_agents, make_work
from test_runner_moves_approved_work_to_merge import _runner_exited, runner_cleanup  # noqa: F401
from test_upgrade_command import RELEASE, unsynced_up, up  # noqa: F401

STORY = "upgrade-pauses-the-runner"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("cancel", [False, True], ids=["install", "cancel"])
def test_1_upgrade_waits_and_then_releases_ready_work(up, tmp_path, monkeypatch, cancel):
    hold_agents(up.env)
    bin_dir = up.repo.bin
    installer = bin_dir / "uv"
    _install(bin_dir, "uv", installer.read_text("utf-8").replace(
        'if args[:2] == ["tool", "install"]:\n',
        'if args[:2] == ["tool", "install"]:\n'
        '    import time\n'
        '    (here / "install-started").touch()\n'
        '    while not (here / "install-go").exists(): time.sleep(0.05)\n',
    ))
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    monkeypatch.delenv("FORGE_WORKER", raising=False)
    processes = []
    try:
        first, first_folder = make_work(up.repo, "First fix")
        _until(lambda: (bin_dir / f"started-{first_folder}").exists(), "the first runner round")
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
            (bin_dir / "install-go").touch()
        _until(second_started.exists, f"the runner to start {second}")
        if not cancel:
            assert f"Installed Forge {RELEASE}." in output.read_text("utf-8")
    finally:
        (bin_dir / "install-go").touch()
        finish(up.repo, processes)
        _until(lambda: _runner_exited(tmp_path), "the runner to exit")
