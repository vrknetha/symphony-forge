"""A CI worker runs checks outside the test lane. The pull request runs pytest."""
import json
import re
import sys
from pathlib import Path

import pytest

from test_close import env  # noqa: F401
from test_tools_session_hold import Session

STORY = "FIX-BUILDERS-IN-CI-TEST-REPOS-CAN-WAIT-40-MI"


@pytest.mark.parametrize("bundled", [False, True], ids=["separate-checks", "bundled-suite"])
def test_1_worker_runs_lint_and_types_without_a_test_slot_and_ci_runs_tests(env, monkeypatch, bundled):
    monkeypatch.delenv("FORGE_WORKER", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("FORGE_GROUPS", raising=False)
    monkeypatch.delenv("FORGE_GROUP", raising=False)
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    receipt = json.dumps((env.tmp / "runs").as_posix())
    record = ("from pathlib import Path\n"
              "def record(name):\n"
              f"    with Path({receipt}).open('a', encoding='utf-8') as runs:\n"
              "        runs.write(name + '\\n')\n")
    python = json.dumps(Path(sys.executable).as_posix())
    command = f"{python} check_lint.py && {python} check_types.py && {python} -m pytest tests -q"
    if bundled:
        env.repo.write("run_suite.py", "import subprocess\n"
                       f"raise SystemExit(subprocess.call({command!r}, shell=True))\n")
        command = f"{python} run_suite.py"
    config = (env.repo.path / "forge.toml").read_text("utf-8")
    config = "\n".join(line for line in config.splitlines()
                       if line.partition("=")[0].strip() not in {"test", "fast_test", "test_place"})
    env.repo.write("forge.toml", f"test = {json.dumps(command)}\ntest_place = 'ci'\n" + config)
    env.repo.write("record_run.py", record)
    env.repo.write("check_lint.py", "import os\nfrom record_run import record\n"
                   "record('lint in lane' if os.getenv('FORGE_TEST_LANE') else 'lint')\n")
    env.repo.write("check_types.py", "from typing import get_type_hints\n"
                   "from shared import value\nfrom record_run import record\n"
                   "assert type(value()) is get_type_hints(value)['return']\nrecord('types')\n")
    env.repo.write("shared.py", "def value() -> int:\n    return 1\n")
    for index in range(3):
        env.repo.write(f"tests/test_{index}.py",
                       "from shared import value\nfrom record_run import record\n"
                       f"def test_value():\n    assert value() > 0\n    record('test-{index}')\n")
    env.repo.git("add", "-A")
    env.repo.git("commit", "-qm", "Set up client checks")
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_fix({
        "shared.py": "def value() -> int:\n    return 2\n",
        "tests/test_0.py": "from shared import value\nfrom record_run import record\n"
                           "def test_value():\n    assert value() == 2\n    record('test-0')\n",
    })

    monkeypatch.setenv("FORGE_WORKER", "1")
    local = env.repo.forge("test", "--change", cwd=where)
    assert local.returncode == 0, local.stdout + local.stderr
    runs = env.tmp / "runs"
    if bundled:
        assert not runs.exists(), local.stdout
    else:
        assert runs.read_text("utf-8").splitlines() == ["lint", "types"], local.stdout
        runs.unlink()
    assert "The pull request runs the tests." in local.stdout

    monkeypatch.delenv("FORGE_WORKER")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("HOME", str(env.tmp))
    monkeypatch.setenv("XDG_DATA_HOME", str(env.tmp / "without-sdk"))
    host = Session(env.repo, env.tmp / "host", "claude-session")
    try:
        offered = host.forge("work", item, cwd=where)
        assert offered.returncode == 0, offered.stdout + offered.stderr
        round_number = re.search(rf"forge handback {re.escape(item)} --round (\d+)", offered.stdout)
        assert round_number, offered.stdout

        local = host.forge("test", "--change", cwd=where)
        assert local.returncode == 0, local.stdout + local.stderr
        if bundled:
            assert not runs.exists(), local.stdout
        else:
            assert runs.read_text("utf-8").splitlines() == ["lint", "types"], local.stdout
            runs.unlink()

        # A CI run keeps its own selection even if this checkout holds a worker place.
        with monkeypatch.context() as ci_env:
            ci_env.setenv("GITHUB_ACTIONS", "true")
            ci_env.setenv("FORGE_GROUP", "1")
            ci_env.setenv("FORGE_GROUPS", "1")
            ci = env.repo.forge("test", "--change", cwd=where)
        assert ci.returncode == 0, ci.stdout + ci.stderr
        ran = runs.read_text("utf-8").splitlines()
        assert sorted(ran) == ["lint in lane", "test-0", "test-1", "test-2", "types"]

        returned = host.forge("handback", item, "--round", round_number[1], "--subagent", "worker",
                              "--text", "Report: Checked the change.", cwd=where)
        assert returned.returncode == 0, returned.stdout + returned.stderr
    finally:
        host.close()
