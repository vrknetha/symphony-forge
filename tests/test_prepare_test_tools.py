"""The setup command and pytest refuse unusable offline inputs at their entry points."""
import os
import subprocess
import sys

import pytest

from conftest import ROOT

STORY = "FORGE-TESTSETUP-1/TOOLS"
SETUP = "python3 scripts/prepare_test_tools.py"


@pytest.mark.parametrize("state, expected", [
    ("missing", "the directory is missing"),
    ("incomplete", "preparation is incomplete"),
    ("stale", "the prepared inputs are stale"),
    ("online", None),
    ("missing-prerequisites", "Install these required tools and put them on PATH"),
])
def test_2_offline_tool_setup_and_pytest_report_unusable_inputs(tmp_path, state, expected):
    # No suite fixture owns early configuration errors. A late or skipped check would collect this
    # probe with bad inputs. The subprocess uses the repository's real conftest and no new seam.
    directory = tmp_path / "tools"
    if state == "missing-prerequisites":
        environment = {**os.environ, "PATH": str(tmp_path), "HOME": str(tmp_path),
                       "USERPROFILE": str(tmp_path)}
        result = subprocess.run([sys.executable, "scripts/prepare_test_tools.py", str(directory)],
                                cwd=ROOT, env=environment, capture_output=True, text=True, timeout=60)
        assert result.returncode != 0
        assert expected in result.stderr and "corepack" in result.stderr
        assert SETUP in result.stderr
        return
    if state in {"incomplete", "stale"}:
        directory.mkdir()
    if state == "stale":
        (directory / "ready.json").write_text('{"inputs":"old"}', "utf-8")
    env = os.environ.copy()
    env.pop("FORGE_TEST_TOOLS_DIR", None)
    if state != "online":
        env["FORGE_TEST_TOOLS_DIR"] = str(directory)
    result = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q",
                             "-o", f"cache_dir={tmp_path / 'cache'}",
                             "tests/test_prepare_test_tools.py"], env=env, cwd=ROOT,
                            capture_output=True, text=True, timeout=60)
    if expected is None:
        assert result.returncode == 0, result.stdout + result.stderr
        assert "test_2_offline_tool_setup_and_pytest" in result.stdout
    else:
        assert result.returncode != 0, result.stdout
        assert expected in result.stderr
        assert SETUP in result.stderr
        assert str(directory) in result.stderr
