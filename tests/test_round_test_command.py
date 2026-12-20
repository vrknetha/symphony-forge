"""The bounded round check selects and runs tests through Forge's command.

Test-audit gate:
1. These cases protect the committed round boundary, CI's existing pytest and JavaScript
   selectors, configured setup, empty selection, failures and bounded process cleanup.
2. Credible regressions include selecting from the wrong base, dropping setup, starting a test
   command for an empty selection, swallowing a test failure, or leaving a child and lane alive
   after the deadline.
3. New; closest tests/test_small_pull_request_tests.py::test_1_small_runs_only_changed_proof_and_basic_tests
   and tests/test_fast_test_honors_pytest_inputs.py::test_1_caps_worker_counts_supplied_through_pytest_configuration.
   They do not exercise --round, JavaScript discovery, or timeout cleanup.
4. The tests use the real Forge command and need no production-only seam.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import conftest


STORY = "FORGE-ROUNDTEST-1"
TASK_BRANCH = "task/FORGE-ROUNDTEST-1-CHECK"
PYTHON_SHIM = """#!{python}
import os, sys
os.execv(sys.executable, [sys.executable, *sys.argv[1:]])
"""


def _python(repo) -> None:
    conftest._install(repo.bin, "python", PYTHON_SHIM.format(python=sys.executable))


def _configure(repo, command: str, *, selection: str = "related", always: list[str] | None = None,
               place: str = "ci") -> None:
    version = repo.forge("--version").stdout.split()[-1]
    settings = (f"version = {json.dumps(version)}\n"
                f"test = {json.dumps(command)}\n"
                'fast_test = "forge test --pytest {base}"\n'
                f"test_place = {json.dumps(place)}\n"
                f"test_select = {json.dumps(selection)}\n")
    if always:
        settings += f"always_test = {json.dumps(always)}\n"
    repo.write("forge.toml", settings)


def _commit(repo, message: str) -> str:
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", message)
    return repo.git("rev-parse", "HEAD")


def _setup_command(receipt: Path) -> str:
    return (f'python -c "from pathlib import Path; '
            f'Path({receipt.as_posix()!r}).write_text(\'ran\')"')


def _receipt_test(receipt: Path, label: str) -> str:
    return ("from pathlib import Path\n"
            f"RECEIPT = Path({json.dumps(receipt.as_posix())})\n"
            "def test_value():\n"
            f"    with RECEIPT.open('a', encoding='utf-8') as output: output.write({label!r} + '\\n')\n"
            f"    assert RECEIPT.read_text('utf-8').splitlines()[-1] == {label!r}\n")


def _selection_line(output: str) -> str:
    return next(line for line in output.splitlines() if line.startswith("Related tests: "))


def _process_running(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        if not handle:
            error = ctypes.get_last_error()
            if error == 87:  # ERROR_INVALID_PARAMETER: no process has this PID
                return False
            raise ctypes.WinError(error)
        try:
            result = kernel.WaitForSingleObject(handle, 0)
            if result == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
            return result == 0x102  # WAIT_TIMEOUT: still running
        finally:
            kernel.CloseHandle(handle)
    checked = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=10)
    state = checked.stdout.strip()
    return checked.returncode == 0 and bool(state) and not state.startswith("Z")


def assert_pytest_selection(repo, tmp_path) -> None:
    setup_receipt = tmp_path / "setup-ran"
    test_receipt = tmp_path / "pytest-ran"
    command = f"{_setup_command(setup_receipt)} && python -m pytest app/tests -q"
    _configure(repo, command, always=["app/tests/test_basic.py"])
    repo.git("checkout", "-q", "-b", TASK_BRANCH)
    repo.write(".factory/stories/FORGE-ROUNDTEST-1/tasks/CHECK.json",
               json.dumps({"branch": TASK_BRANCH}) + "\n")
    repo.write("app/pyproject.toml", '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n')
    repo.write("app/shop.py", "VALUE = 1\n")
    repo.write("app/legacy.py", "VALUE = 2\n")
    repo.write("app/tests/test_shop.py", "from pathlib import Path\nfrom shop import VALUE\n"
               f"def test_shop_value():\n    Path({json.dumps(test_receipt.as_posix())}).open('a').write('shop\\n')\n"
               "    assert VALUE == 1\n")
    repo.write("app/tests/test_legacy.py", "from pathlib import Path\nfrom legacy import VALUE\n"
               f"def test_legacy_value():\n    Path({json.dumps(test_receipt.as_posix())}).open('a').write('legacy\\n')\n"
               "    assert VALUE == 2\n")
    repo.write("app/tests/test_basic.py", _receipt_test(test_receipt, "basic"))
    repo.write("app/tests/test_proof.py", _receipt_test(test_receipt, "proof"))
    repo.write("app/tests/test_unrelated.py", _receipt_test(test_receipt, "unrelated"))
    _commit(repo, "Set up the client test suite")
    repo.git("push", "-q", "origin", f"{TASK_BRANCH}:main")

    # This earlier commit is outside the round base but remains in --change's range.
    repo.write("app/legacy.py", "VALUE = 2  # earlier work\n")
    _commit(repo, "Complete earlier work")
    round_base = repo.git("rev-parse", "HEAD")

    repo.write("app/shop.py", "VALUE = 2\n")
    _commit(repo, "Round work\n\nProof list:\n- 1: app/tests/test_proof.py (reuse)")

    # CI's picker and --round receive the same changed files and proof input here.
    ci_selection = repo.forge("test", "--pytest", round_base)
    assert ci_selection.returncode != 0, ci_selection.stdout + ci_selection.stderr
    assert "app/tests/test_shop.py" in _selection_line(ci_selection.stdout)
    assert "app/tests/test_proof.py" in _selection_line(ci_selection.stdout)
    assert "app/tests/test_basic.py" in _selection_line(ci_selection.stdout)
    assert "app/tests/test_legacy.py" not in _selection_line(ci_selection.stdout)
    assert "app/tests/test_unrelated.py" not in _selection_line(ci_selection.stdout)
    test_receipt.unlink()
    setup_receipt.unlink()

    # The unchanged test is selected through its import and reports a real failure.
    failed = repo.forge("test", "--round", round_base)
    assert failed.returncode != 0, failed.stdout + failed.stderr
    assert _selection_line(failed.stdout) == _selection_line(ci_selection.stdout)
    assert "1 failed" in failed.stdout
    assert "shop" in test_receipt.read_text("utf-8").splitlines()
    assert "proof" in test_receipt.read_text("utf-8").splitlines()
    assert "basic" in test_receipt.read_text("utf-8").splitlines()
    assert "legacy" not in test_receipt.read_text("utf-8").splitlines()
    assert "unrelated" not in test_receipt.read_text("utf-8").splitlines()
    assert setup_receipt.read_text("utf-8") == "ran"

    # A merge from the base branch adds a test that belongs to incoming work.
    repo.git("checkout", "-q", "-b", "incoming", round_base)
    repo.write("app/tests/test_incoming.py", _receipt_test(test_receipt, "incoming"))
    _commit(repo, "Add an incoming test")
    repo.git("checkout", "-q", TASK_BRANCH)
    repo.git("merge", "--no-ff", "-q", "incoming")
    test_receipt.unlink()
    setup_receipt.unlink()
    merged = repo.forge("test", "--round", round_base)
    assert merged.returncode != 0, merged.stdout + merged.stderr
    assert _selection_line(merged.stdout) == _selection_line(failed.stdout)
    assert "incoming" not in test_receipt.read_text("utf-8").splitlines()
    assert "app/tests/test_incoming.py" not in _selection_line(merged.stdout)
    assert "legacy" not in test_receipt.read_text("utf-8").splitlines()

    # Repair the related test and rerun from the same base.
    repo.write("app/tests/test_shop.py", "from pathlib import Path\nfrom shop import VALUE\n"
               f"def test_shop_value():\n    Path({json.dumps(test_receipt.as_posix())}).open('a').write('shop\\n')\n"
               "    assert VALUE == 2\n")
    _commit(repo, "Fix the related test\n\nProof list:\n- 1: app/tests/test_shop.py (extend test_shop_value)")
    test_receipt.unlink()
    setup_receipt.unlink()
    passed = repo.forge("test", "--round", round_base)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert set(_selection_line(passed.stdout).removeprefix("Related tests: ").split(", ")) == {
        "app/tests/test_basic.py", "app/tests/test_proof.py", "app/tests/test_shop.py",
    }
    assert "3 passed" in passed.stdout
    assert sorted(test_receipt.read_text("utf-8").splitlines()) == ["basic", "proof", "shop"]
    assert "incoming" not in test_receipt.read_text("utf-8").splitlines()
    assert setup_receipt.read_text("utf-8") == "ran"

    # --change still spans earlier work; --full still reaches unrelated tests.
    repo.git("checkout", "-q", "-b", "legacy-selection")
    settings = (repo.path / "forge.toml").read_text("utf-8").replace(
        'test_place = "ci"', 'test_place = "local"')
    repo.write("forge.toml", settings)
    _commit(repo, "Use local tests for the legacy selection proof")
    test_receipt.unlink()
    changed = repo.forge("test", "--change")
    assert changed.returncode == 0, changed.stdout + changed.stderr
    assert "legacy" in test_receipt.read_text("utf-8").splitlines()
    assert "incoming" in test_receipt.read_text("utf-8").splitlines()
    assert "basic" in test_receipt.read_text("utf-8").splitlines()

    test_receipt.unlink()
    repo.git("checkout", "-q", "main")
    repo.git("merge", "--ff-only", "-q", "legacy-selection")
    repo.git("push", "-q", "origin", "main")
    full = repo.forge("test", "--full")
    assert full.returncode == 0, full.stdout + full.stderr
    assert "unrelated" in test_receipt.read_text("utf-8").splitlines()
    repo.git("checkout", "-q", TASK_BRANCH)

    # Small selection uses changed test files, the proof list and basic tests.
    _configure(repo, command, selection="small", always=["app/tests/test_basic.py"])
    small_base = _commit(repo, "Use small selection for its rule proof")
    repo.write("app/shop.py", "VALUE = 3\n")
    repo.write("app/tests/test_small.py", _receipt_test(test_receipt, "small"))
    _commit(repo, "Small round source and test\n\nProof list:\n- 1: app/tests/test_proof.py (reuse)")

    ci_small = repo.forge("test", "--pytest", small_base)
    assert ci_small.returncode == 0, ci_small.stdout + ci_small.stderr
    assert "app/tests/test_small.py" in _selection_line(ci_small.stdout)
    assert "app/tests/test_proof.py" in _selection_line(ci_small.stdout)
    assert "app/tests/test_basic.py" in _selection_line(ci_small.stdout)
    assert "app/tests/test_shop.py" not in _selection_line(ci_small.stdout)
    test_receipt.unlink()
    small = repo.forge("test", "--round", small_base)
    assert small.returncode == 0, small.stdout + small.stderr
    assert _selection_line(small.stdout) == _selection_line(ci_small.stdout)
    assert sorted(test_receipt.read_text("utf-8").splitlines()) == ["basic", "proof", "small"]


def _exercise_round_preconditions(repo) -> None:
    repo.write("app/precondition.py", "VALUE = 1\n")
    base = _commit(repo, "Add a precondition test input")
    repo.write("app/precondition.py", "VALUE = 2\n")
    _commit(repo, "Commit a round change")
    repo.write("uncommitted.txt", "not committed\n")
    dirty = repo.forge("test", "--round", base)
    assert dirty.returncode != 0
    assert "Commit your changes, then rerun forge test --round." in dirty.stdout + dirty.stderr
    (repo.path / "uncommitted.txt").unlink()

    repo.git("checkout", "-q", "-b", "other-history", base)
    repo.write("other.txt", "another history\n")
    other = _commit(repo, "Make a non-ancestor base")
    repo.git("checkout", "-q", "main")
    unrelated = repo.forge("test", "--round", other)
    assert unrelated.returncode != 0
    assert "Use a round base that is an ancestor of HEAD" in unrelated.stdout + unrelated.stderr


def _exercise_javascript_selection(repo, tmp_path) -> None:
    setup_receipt = tmp_path / "js-setup-ran"
    execution = tmp_path / "vitest-execution.json"
    events = tmp_path / "vitest-events.jsonl"
    command = f"{_setup_command(setup_receipt)} && cd app && vitest run --reporter=dot"
    _configure(repo, command)
    repo.write("app/package.json", '{"scripts": {"test": "vitest run"}}\n')
    repo.write("app/tests/related.test.ts", "test('related', () => expect(true).toBe(true))\n")
    repo.write("app/tests/unrelated.test.ts", "test('unrelated', () => expect(true).toBe(true))\n")
    _commit(repo, "Set up the JavaScript suite")
    repo.git("push", "-q", "origin", "main")
    base = repo.git("rev-parse", "HEAD")
    repo.write("app/src/changed.ts", "export const value = 2\n")
    _commit(repo, "Change a JavaScript source file")

    runner = f"""#!{sys.executable}
import json, pathlib, sys
args = sys.argv[1:]
with pathlib.Path({events.as_posix()!r}).open("a", encoding="utf-8") as output:
    output.write(json.dumps({{"args": args, "cwd": pathlib.Path.cwd().as_posix()}}) + "\\n")
if "list" in args:
    print(json.dumps(["tests/related.test.ts"]))
elif "run" in args:
    pathlib.Path({execution.as_posix()!r}).write_text(
        json.dumps({{"args": args, "cwd": pathlib.Path.cwd().as_posix()}}), encoding="utf-8")
    print("RUN complete")
else:
    raise SystemExit("unexpected Vitest command")
"""
    conftest._install(repo.bin, "vitest", runner)

    result = repo.forge("test", "--round", base)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Related tests: tests/related.test.ts" in result.stdout
    assert result.stdout.index("Related tests:") < result.stdout.index("RUN complete")
    assert setup_receipt.read_text("utf-8") == "ran"
    calls = [json.loads(line) for line in events.read_text("utf-8").splitlines()]
    assert len(calls) == 2
    discovery, execute = calls
    assert "--changed" in discovery["args"] and base in discovery["args"]
    assert "--filesOnly" in discovery["args"] and "--json" in discovery["args"]
    assert "--reporter=dot" in execute["args"]
    assert "--changed" in execute["args"] and base in execute["args"]
    assert "--passWithNoTests" in execute["args"]
    assert execute["cwd"].endswith("/app")


@pytest.mark.platform
def test_1_round_selects_committed_pytest_and_javascript_work(repo, tmp_path, monkeypatch):
    """The round uses current committed paths, normal selectors and configured setup."""
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.delenv("FORGE_GROUPS", raising=False)
    _python(repo)
    assert_pytest_selection(repo, tmp_path)
    _exercise_round_preconditions(repo)
    _exercise_javascript_selection(repo, tmp_path)


def assert_empty_round(repo, tmp_path) -> None:
    setup_receipt = tmp_path / "empty-setup-ran"
    runner_receipt = tmp_path / "empty-pytest-ran"
    command = f"{_setup_command(setup_receipt)} && python -m pytest app/tests -q"
    _configure(repo, command)
    repo.write("app/tests/test_unrelated.py", "from pathlib import Path\n"
               f"def test_unrelated(): Path({json.dumps(runner_receipt.as_posix())}).touch()\n")
    _commit(repo, "Set up an unrelated test")
    repo.git("push", "-q", "origin", "main")
    base = repo.git("rev-parse", "HEAD")
    repo.write("notes/unrelated.txt", "No test reads this file.\n")
    _commit(repo, "Change an unrelated note")

    result = repo.forge("test", "--round", base)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "No tests ran" in result.stdout
    assert not setup_receipt.exists()
    assert not runner_receipt.exists()


def _exercise_timeout_and_lane_retry(repo, tmp_path) -> None:
    pid_file = tmp_path / "slow-child-pid"
    setup_receipt = tmp_path / "timeout-setup-ran"
    command = f"{_setup_command(setup_receipt)} && python -m pytest app/tests -v"
    _configure(repo, command)
    repo.write("app/trigger.py", "VALUE = 1\n")
    repo.write("app/tests/test_trigger.py", "import subprocess, sys, threading\n"
               "from pathlib import Path\nfrom app.trigger import VALUE\n"
               "def test_failure_is_reported_before_timeout():\n"
               "    assert VALUE == 1\n"
               "def test_slow_child():\n"
               f"    child = subprocess.Popen([sys.executable, '-c', 'import threading; threading.Event().wait()'])\n"
               f"    Path({json.dumps(pid_file.as_posix())}).write_text(str(child.pid), encoding='utf-8')\n"
               "    threading.Event().wait()\n")
    _commit(repo, "Set up the slow test")
    repo.git("push", "-q", "origin", "main")
    base = repo.git("rev-parse", "HEAD")
    repo.write("app/trigger.py", "VALUE = 2\n")
    _commit(repo, "Change the selected test input\n\nProof list:\n- 1: app/tests/test_trigger.py (reuse)")

    timed_out = repo.forge("test", "--round", base, timeout=155)
    assert timed_out.returncode != 0, timed_out.stdout + timed_out.stderr
    assert "test_failure_is_reported_before_timeout FAILED" in timed_out.stdout
    assert "The round check reached its 120-second limit" in timed_out.stdout
    assert "The regular checks will cover these tests." in timed_out.stdout
    assert setup_receipt.read_text("utf-8") == "ran"
    pid = int(pid_file.read_text("utf-8"))
    assert not _process_running(pid)

    # The retry must enter the same test lane after Forge stops the timed-out process tree.
    repo.write("app/tests/test_trigger.py", "from app.trigger import VALUE\n"
               "def test_failure_is_reported_before_timeout(): assert VALUE == 2\n"
               "def test_slow_child(): assert VALUE == 2\n")
    _commit(repo, "Repair the slow round tests\n\nProof list:\n- 1: app/tests/test_trigger.py (extend test_failure_is_reported_before_timeout)")
    setup_receipt.unlink()
    retry = repo.forge("test", "--round", base, timeout=30)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert "2 passed" in retry.stdout
    assert setup_receipt.read_text("utf-8") == "ran"


@pytest.mark.platform
def test_2_round_empty_selection_and_timeout_cleanup(repo, tmp_path):
    """Empty rounds start no commands; timed-out rounds stop children and release the lane."""
    _python(repo)
    assert_empty_round(repo, tmp_path)
    _exercise_timeout_and_lane_retry(repo, tmp_path)
