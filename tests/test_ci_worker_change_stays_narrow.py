"""Prove local worker and CI selection through the same public change command.

The closest test is test_worker_tests_stay_bounded's broad case, which uses
bare forge test and cannot catch --change bypassing worker selection.
Real pytest runs record which files ran. No production test seam is needed.
"""
import json
import sys
from pathlib import Path

from test_close import env  # noqa: F401

STORY = "FIX-CI-WORKER-CHANGE-STAYS-NARROW"


def test_1_worker_checks_touched_tests_and_types_before_ci_runs_the_full_suite(env, monkeypatch):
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
    command = f"{python} check_types.py && {python} -m pytest tests -q"
    config = (env.repo.path / "forge.toml").read_text("utf-8")
    config = "\n".join(line for line in config.splitlines()
                       if line.partition("=")[0].strip() not in {"test", "fast_test", "test_place"})
    env.repo.write("forge.toml", f"test = {json.dumps(command)}\ntest_place = 'ci'\n" + config)
    env.repo.write("record_run.py", record)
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
    _, where = env.start_fix({
        "shared.py": "def value() -> int:\n    return 2\n",
        "tests/test_0.py": "from shared import value\nfrom record_run import record\n"
                           "def test_value():\n    assert value() == 2\n    record('test-0')\n",
    })

    monkeypatch.setenv("FORGE_WORKER", "1")
    local = env.repo.forge("test", "--change", cwd=where)
    assert local.returncode == 0, local.stdout + local.stderr
    runs = env.tmp / "runs"
    assert runs.read_text("utf-8").splitlines() == ["types", "test-0"], local.stdout
    runs.unlink()

    monkeypatch.delenv("FORGE_WORKER")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("FORGE_GROUP", "1")
    monkeypatch.setenv("FORGE_GROUPS", "1")
    ci = env.repo.forge("test", "--change", cwd=where)
    assert ci.returncode == 0, ci.stdout + ci.stderr
    assert sorted(runs.read_text("utf-8").splitlines()) == ["test-0", "test-1", "test-2", "types"]
