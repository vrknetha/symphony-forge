"""Small pytest selection at the command and generated pull request boundaries."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import machine_runners
from test_close import env  # noqa: F401

STORY = "FORGE-PRSMOKE-1"
ALL_TESTS = sorted(["tests/test_added.py::test_added",
                    *(f"tests/test_core_{n}.py::test_value" for n in range(11))])


@pytest.fixture
def suite(env, monkeypatch):
    machine_runners(env.repo)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.delenv("FORGE_GROUPS", raising=False)
    monkeypatch.delenv("FORGE_GROUP", raising=False)
    receipt = env.tmp / "pytest-ran"
    env.repo.write("conftest.py", f"""from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).parent))

@pytest.fixture(autouse=True)
def record_test(request):
    with Path({json.dumps(receipt.as_posix())}).open("a", encoding="utf-8") as log:
        log.write(request.node.nodeid + "\\n")
""")
    env.repo.write("core.py", "VALUE = 1\n")
    for number in range(11):
        env.repo.write(f"tests/test_core_{number}.py",
                       "from core import VALUE\n\ndef test_value():\n    assert VALUE > 0\n")
    env.repo.write(".forge/always-tests.txt", "tests/test_core_0.py\n")
    return receipt


def configure(env, place, selection):
    repo = env.repo
    version = repo.forge("--version").stdout.split()[-1]
    command = f'"{Path(sys.executable).as_posix()}" -m pytest tests -q --splits {{groups}} --group {{group}}'
    config = (f'version = "{version}"\ntest = {json.dumps(command)}\n'
              f'test_place = "{place}"\nworkers = "claude"\n'
              'groups = 6\nchecks = ["tests", "forge-pr-check"]\n')
    if selection:
        config += f'test_select = "{selection}"\n'
    repo.write("forge.toml", config)


def base_commit(env):
    env.repo.git("add", "-A")
    env.repo.git("commit", "-qm", "Set up the pytest suite")
    env.repo.git("push", "-q", "origin", "main")


def core_change(env, shared=False):
    changes = {"core.py": "VALUE = 2\n"}
    if shared:
        changes["conftest.py"] = (env.repo.path / "conftest.py").read_text("utf-8") + "\n# Shared edit\n"
    item, where = env.start_fix(changes)
    # List the basic file twice across the inputs to prove it still runs only once.
    env.commit(where, "tests/test_added.py", "def test_added():\n    assert True\n",
               "Add a test\n\nProof list:\n- Done when: tests/test_core_1.py (reuse)\n"
               "- Done when: tests/test_core_0.py (reuse)")
    return item, where


def classify(env, where):
    synced = env.repo.forge("sync", cwd=where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    workflow = (where / ".github/workflows/forge.yml").read_text("utf-8")
    assert "needs.docs-check.outputs.one-group == 'true' && '[1]'" in workflow
    excludes = re.search(r"^          DOCS_ONLY_EXCLUDES: '(.*)'$", workflow, re.M)
    assert excludes
    output = env.tmp / "workflow-output"
    checked = subprocess.run([sys.executable, ".forge/review-tests.py"], cwd=where,
                             capture_output=True, text=True, timeout=30, env={
                                 **os.environ, "BASE_SHA": env.repo.git("rev-parse", "main"),
                                 "HEAD_SHA": env.repo.git("rev-parse", "HEAD", cwd=where),
                                 "DOCS_ONLY_EXCLUDES": excludes[1], "GITHUB_OUTPUT": str(output),
                             })
    assert checked.returncode == 0, checked.stdout + checked.stderr
    return dict(line.split("=", 1) for line in output.read_text("utf-8").splitlines())


@pytest.mark.parametrize("place,shared", [("ci", False), ("local", True)])
def test_1_small_runs_only_changed_proof_and_basic_tests(env, suite, place, shared):
    configure(env, place, "small")
    base_commit(env)
    item, where = core_change(env, shared)
    expected = ["tests/test_added.py::test_added", "tests/test_core_0.py::test_value",
                "tests/test_core_1.py::test_value"]
    changed = env.repo.forge("test", "--change", cwd=where)
    assert changed.returncode == 0, changed.stdout + changed.stderr
    assert "Small selection (test_select = small): changed tests, Proof list tests" in changed.stdout
    assert sorted(suite.read_text("utf-8").splitlines()) == expected
    if place == "ci":
        assert classify(env, where)["one-group"] == "true"
    else:
        suite.unlink()
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert sorted(suite.read_text("utf-8").splitlines()) == expected


def test_2_small_keeps_the_full_suite(env, suite):
    configure(env, "ci", "small")
    env.repo.write("tests/test_added.py", "def test_added():\n    assert True\n")
    base_commit(env)
    _, where = env.start_fix({"core.py": "VALUE = 2\n"})
    synced = env.repo.forge("sync", cwd=where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    workflow = (where / ".github/workflows/forge.yml").read_text("utf-8")
    assert "\n  schedule:" in workflow and "\n  workflow_dispatch:" in workflow
    assert "forge test --full" in workflow.split("\n  full-suite:", 1)[1]
    assert "forge test --change" in workflow.split("\n  tests:", 1)[1].split("\n  full-suite:", 1)[0]
    env.gh.respond("api", "--method", "POST", stdout="{}")
    full = env.repo.forge("test", "--full")
    assert full.returncode == 0, full.stdout + full.stderr
    assert sorted(suite.read_text("utf-8").splitlines()) == ALL_TESTS


def test_3_related_stays_the_default_and_doctor_validates_the_setting(env, suite):
    configure(env, "ci", None)
    base_commit(env)
    _, where = core_change(env)
    changed = env.repo.forge("test", "--change", cwd=where)
    assert changed.returncode == 0, changed.stdout + changed.stderr
    assert sorted(suite.read_text("utf-8").splitlines()) == ALL_TESTS
    assert classify(env, where)["one-group"] == "false"
    for selection in ("related", "small", "sometimes"):
        configure(env, "ci", selection)
        doctor = env.repo.forge("doctor")
        if selection == "sometimes":
            assert doctor.returncode != 0
            assert "test_select must be one of related, small" in doctor.stdout + doctor.stderr
        else:
            # The minimal client can have setup issues. Valid settings let doctor reach those checks.
            assert "doctor compared the synced files" in doctor.stdout, doctor.stdout + doctor.stderr
