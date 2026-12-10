import json
import shlex
import subprocess
import sys

import pytest

from test_close import env
from test_doctor_fix import _prs

pytestmark = pytest.mark.platform

STORY = "FIX-TEST-OUTPUT-GROWS-WITHOUT-A-SIZE-LIMIT-A"


def _command(env, script):
    repo = env.repo
    command = subprocess.list2cmdline([sys.executable, "run_tests.py"]) if sys.platform == "win32" else (
        shlex.join([sys.executable, "run_tests.py"])
    )
    repo.write("run_tests.py", script)
    path = repo.path / "forge.toml"
    repo.write("forge.toml", path.read_text("utf-8") + f"\nfast_test = {json.dumps(command)}\n")
    repo.git("add", "forge.toml", "run_tests.py")
    repo.git("commit", "-m", "Set the test command")
    repo.git("push", "origin", "main")


def test_1_noisy_run_keeps_a_bounded_log_tail_while_running(env):
    repo = env.repo
    _command(env, """
import subprocess
import time
from pathlib import Path

folder = Path(subprocess.check_output(["git", "rev-parse", "--git-common-dir"],
                                     text=True).strip()) / "forge"
print("start of noisy run")
for _ in range(8192):
    print("x " * 384)
print("end of noisy run", flush=True)
deadline = time.monotonic() + 30
while time.monotonic() < deadline:
    log = next(folder.glob("test-*.log"))
    with log.open("rb") as stream:
        stream.seek(-64, 2)
        if b"end of noisy run" in stream.read():
            Path("live-log-size").write_text(str(stream.tell()))
            raise SystemExit(1)
raise SystemExit("Forge did not write the tail during the run")
""")
    result = repo.forge("test")
    log, = (repo.path / ".git" / "forge").glob("test-*.log")
    assert result.returncode == 1 and "end of noisy run" in result.stdout
    assert int((repo.path / "live-log-size").read_text()) <= 4 * 1024 * 1024
    assert b"start of noisy run" not in log.read_bytes()


@pytest.mark.parametrize("finish", ["confirmed merge", "removed worktree", "removed cached worktree"])
def test_2_finished_item_loses_its_test_logs_and_results(env, gh, monkeypatch, finish):
    repo = env.repo
    _command(env, 'print("test output")\n')
    folder = repo.path / ".git" / "forge"
    assert repo.forge("test").returncode == 0
    default_log, = folder.glob("test-*.log")
    item, checkout = env.start_fix()
    for _ in range(2):
        result = repo.forge("test", cwd=checkout)
        assert result.returncode == 0, result.stdout + result.stderr
    logs = set(folder.glob("test-*.log")) - {default_log}
    assert len(logs) == 2
    results = folder / f"test-results-{item}.txt"
    assert results.is_file()
    kept_results = None

    if finish == "removed cached worktree":
        monkeypatch.setenv("FORGE_GROUPS", "1")
        passed = repo.forge("test", "--change", cwd=checkout)
        assert passed.returncode == 0, passed.stdout + passed.stderr
        kept_results = results
        logs_before = set(folder.glob("test-*.log"))
        item, checkout = env.start("cached", "fix/cached", ".factory/fixes/cached.json",
                                   {"kind": "fix", "done_when": "The readme opens with a greeting"},
                                   {"app.py": "print('hello')\n"})
        cached = repo.forge("test", "--change", cwd=checkout)
        assert cached.returncode == 0, cached.stdout + cached.stderr
        assert "already passed on this machine" in cached.stdout
        assert set(folder.glob("test-*.log")) == logs_before
        logs = set()
        results = folder / f"test-results-{item}.txt"
        assert results.is_file()

    replay = folder / f"replay-results-{item}.txt"
    if finish != "removed cached worktree":
        # A prior close left this result after replaying the tests on the old code.
        replay.write_text("failed tests/test_greeting.py::test_greeting\n", encoding="utf-8")

    if finish == "confirmed merge":
        (checkout / "notes.md").write_text("Keep these notes\n", encoding="utf-8")
        _prs(gh, (f"fix/{item}", repo.git("rev-parse", "HEAD", cwd=checkout), "MERGED"))
    else:
        repo.git("worktree", "remove", str(checkout))
    result = repo.forge("next")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not results.exists()
    assert not replay.exists()
    assert all(not log.exists() for log in logs)
    assert default_log.exists()
    if kept_results is not None:
        assert kept_results.is_file()
    if finish == "confirmed merge":
        assert (checkout / "notes.md").is_file()
