"""Run the installed Forge from the real Claude /forge hook with a system-only PATH.

The pane data test supplies Forge's answer to the plugin test runner. This test
lets Claude launch the executable, so a missing lookup or a short process
deadline loses a real row. No production test seam is needed.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT, patient
from test_close import env  # noqa: F401
from test_fix_agent_runs_wait_in_line import _until
from test_lanes_agents import start
from test_pane_data import hold_tests, lanes

STORY = "FIX-DESKTOP-PANE-TOOL-PATH"
pytestmark = pytest.mark.platform
MOD = ROOT / "src/forge/mod"
CLAUDE = os.environ.get("FORGE_PANE_CLAUDE") or shutil.which("claude")


def test_1_first_forge_command_shows_a_live_row_with_only_system_paths(env, tmp_path):
    if not CLAUDE:
        pytest.skip("This check needs real Claude Code. The nightly pane job installs it.")

    home = tmp_path / "user home"
    patient(lambda: home.mkdir())
    shell_path = (str(Path(os.environ["SystemRoot"]) / "System32") if os.name == "nt"
                  else "/usr/bin:/bin:/usr/sbin:/sbin")
    system = {key: value for key, value in os.environ.items()
              if not key.startswith(("ANTHROPIC", "CLAUDE", "XDG_", "UV_TOOL_"))
              and key.upper() not in {"HOME", "USERPROFILE", "PATH", "PYTHONPATH"}}
    system.update(HOME=str(home), USERPROFILE=str(home), PATH=shell_path,
                  XDG_CONFIG_HOME=os.environ.get("XDG_CONFIG_HOME", str(tmp_path / "config")),
                  APPDATA=os.environ["APPDATA"] if os.name == "nt" else str(tmp_path / "app-data"),
                  LOCALAPPDATA=str(tmp_path / "local-app-data"),
                  CLAUDE_CONFIG_DIR=str(home / ".claude"), CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    if os.environ.get("CLAUDE_CODE_GIT_BASH_PATH"):
        system["CLAUDE_CODE_GIT_BASH_PATH"] = os.environ["CLAUDE_CODE_GIT_BASH_PATH"]
    assert shutil.which("forge", path=shell_path) is None
    if os.name == "nt":
        assert shutil.which("git", path=shell_path) is None

    uv = shutil.which("uv")
    assert uv
    installed = subprocess.run([uv, "tool", "install", "--python", sys.executable, str(ROOT)],
                               env={**system, "PATH": os.environ["PATH"], "UV_TOOL_DIR": str(tmp_path / "tools")},
                               capture_output=True, encoding="utf-8", timeout=90)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert (home / ".local" / "bin" / ("forge.exe" if os.name == "nt" else "forge")).is_file()

    # Delay the installed interpreter before Forge imports. Release it after the
    # previous five-second deadline, once the process has proved it started.
    startup = tmp_path / "startup"
    patient(lambda: startup.mkdir())
    reached, release = startup / "reached", startup / "release"
    patient(lambda: (startup / "sitecustomize.py").write_text(
        "import os, pathlib, time\n"
        "if os.environ.get('PANE_STARTUP') == 'fail': os._exit(7)\n"
        f"pathlib.Path({json.dumps(reached.as_posix())}).touch()\n"
        "end = time.monotonic() + 25\n"
        f"while not pathlib.Path({json.dumps(release.as_posix())}).exists() and time.monotonic() < end:\n"
        "    time.sleep(0.02)\n", "utf-8"))
    slow = {**system, "PYTHONPATH": str(startup)}

    # Hold a real Forge test in the lane. Claude reads the lane from a plain
    # folder so no project hooks or trust settings affect the /forge call.
    gate = hold_tests(env, env.repo.path, "release-pane-test")
    tester, output = start(env.repo.path, tmp_path / "held-run", env.repo, "test", "--pytest", "HEAD")
    command = [CLAUDE, "--plugin-dir", str(MOD), "-p", "/forge"]
    try:
        _until(lambda: lanes(env)["tests"]["entries"] or tester.poll() is not None, "the live test row")
        assert tester.poll() is None, output.read_text("utf-8")
        with subprocess.Popen(command, cwd=home, env=slow, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, encoding="utf-8") as claude:
            try:
                _until(lambda: reached.exists() or claude.poll() is not None, "Forge to start")
                assert reached.exists(), claude.communicate(timeout=1)
                with pytest.raises(subprocess.TimeoutExpired):
                    claude.wait(timeout=6)
                patient(release.touch)
                shown, errors = claude.communicate(timeout=35)
                assert claude.returncode == 0 and "A test run" in shown, shown + errors
            finally:
                patient(release.touch)
                if claude.poll() is None:
                    claude.kill()
    finally:
        patient(gate.touch)
        try:
            tester.wait(timeout=20)
        except subprocess.TimeoutExpired:
            tester.kill()
            tester.wait(timeout=10)
    assert tester.returncode == 0, output.read_text("utf-8")

    empty_home = tmp_path / "empty home"
    patient(empty_home.mkdir)
    missing = {**system, "HOME": str(empty_home), "USERPROFILE": str(empty_home)}
    patient(release.unlink)
    try:
        for launch_env, message in [
            (missing, "Forge executable was not found."),
            ({**slow, "PANE_STARTUP": "fail"}, "Forge command failed."),
            (slow, "Forge took too long to answer."),
        ]:
            shown = subprocess.run(command, cwd=home, env=launch_env, capture_output=True,
                                   encoding="utf-8", timeout=35)
            assert shown.returncode == 0 and message in shown.stdout, shown.stdout + shown.stderr
    finally:
        patient(release.touch)
