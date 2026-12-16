"""Close runs related tests, or all tests for shared inputs; workers stay bounded."""
from __future__ import annotations

import json
import os
import re
import sys
import tomllib
from pathlib import Path

import pytest

from conftest import machine_runners
from test_close import env, run  # noqa: F401 (pytest fixture)

STORY = "FIX-FORGE-S-OWN-CLOSES-STILL-RUN-THE-WHOLE-T"
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("shared_input", [None, "conftest.py", "pyproject.toml", "uv.lock"])
def test_1_close_runs_only_changed_and_module_related_tests_unless_shared_inputs_change(
        env, monkeypatch, shared_input):
    machine_runners(env.repo)
    # Use this repo's commands and dependencies, with tiny real tests so closing cannot
    # accidentally recurse into the enclosing suite. Only machine inputs, review and GitHub are faked.
    for rel in ("forge.toml", "pyproject.toml", "uv.lock"):
        source = ROOT / rel
        if source.exists():
            env.repo.write(rel, source.read_text("utf-8"))
    settings_path = env.repo.path / "forge.toml"
    settings = "\n".join(line for line in settings_path.read_text("utf-8").splitlines()
                           if line.partition("=")[0].strip() not in ("test_place", "test_select"))
    env.repo.write("forge.toml", 'test_place = "local"\ntest_select = "related"\n' + settings + "\n")
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", sys.prefix)
    monkeypatch.setenv("UV_NO_SYNC", "1")  # Reuse the enclosing run's installed test dependencies.
    log = env.tmp / "pytest-ran"
    log.mkdir()
    if shared_input is None:
        # Let the real picker reach pytest before close records the spawned process.
        # An admitted parent still holds the only allocation, so a second entry cannot start.
        launcher = env.repo.bin / "forge"
        launcher.write_text(launcher.read_text("utf-8").replace("from forge.cli import main", f'''
import time
from pathlib import Path

record_started = machine.started

def after_pytest(entry, pid):
    if entry["kind"] == "test":
        deadline = time.monotonic() + 30
        while not Path({(log / "test_changed").as_posix()!r}).is_file():
            if time.monotonic() >= deadline:
                raise RuntimeError("Nested pytest did not reuse the admitted test lane.")
            time.sleep(0.05)
    record_started(entry, pid)

machine.started = after_pytest
from forge.cli import main'''), "utf-8")
    env.repo.write("conftest.py", f'''import json, pathlib, sys
import pytest
sys.path.insert(0, str(pathlib.Path(__file__).parent / "src"))
@pytest.fixture(autouse=True)
def record_run(request):
    workers = request.config.workerinput["workercount"]
    (pathlib.Path({str(log)!r}) / request.node.name).write_text(json.dumps(workers))
''')
    env.repo.write("src/probe_module.py", "VALUE = 1\n")
    # Relatedness now comes from the filename or a qualified Forge reference,
    # rather than any bare module name appearing in the test's body.
    env.repo.write("tests/test_probe_module_related.py", "from probe_module import VALUE\n"
                   "def test_related():\n    assert VALUE >= 1\n")
    env.repo.write("tests/test_changed.py", "def test_changed():\n    assert 2 + 2 == 4\n")
    env.repo.write("tests/test_unrelated.py", "def test_unrelated():\n    assert 3 + 3 == 6\n")
    # Two related files stay at exactly a third, so close still exercises selection.
    for number in range(3):
        env.repo.write(f"tests/test_other_{number}.py",
                       f"def test_other_{number}():\n    assert 3 + 3 == 6\n")
    env.repo.git("add", "-A")
    env.repo.git("commit", "-q", "-m", "Use Forge's own test settings")
    env.repo.git("push", "-q", "origin", "main")
    changes = {"src/probe_module.py": "VALUE = 2\n",
               "tests/test_changed.py": "def test_changed():\n    assert 4 + 4 == 8\n"}
    if shared_input:
        original = (env.repo.path / shared_input).read_text("utf-8")
        # Lock selection compares dependency data; comments do not change that contract.
        changes[shared_input] = (re.sub(r'(name = "pytest"\nversion = )"[^"]+"',
                                      r'\1"999.0.0"', original, count=1)
                                 if shared_input == "uv.lock" else original + "\n# Changed\n")
        if shared_input == "pyproject.toml":
            changes[shared_input] += '[tool.pytest.ini_options]\naddopts = "-q"\n'
        assert changes[shared_input] != original
    item, _ = env.start_fix(changes)
    settings = tomllib.loads((env.repo.path / "forge.toml").read_text("utf-8"))
    env.checks([run(name) for name in settings["checks"]])

    closed = env.close(item)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    expected = {"test_changed", "test_related"}
    if shared_input:
        # Shared test inputs still select every file at close.
        expected |= {"test_unrelated", "test_other_0", "test_other_1", "test_other_2"}
    assert {path.name for path in log.iterdir()} == expected
    assert {json.loads(path.read_text()) for path in log.iterdir()} == {
        max(1, (os.cpu_count() or 1) // 2)}
