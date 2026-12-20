"""Forge's own pull requests run related tests once."""
import json
import sys
import tomllib
from pathlib import Path

import pytest

from conftest import machine_runners
from test_close import env, run  # noqa: F401 (pytest fixture)

STORY = "FORGE-AFFECTED-1"
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.platform
def test_4_own_repo_runs_related_tests_once(env, monkeypatch):
    repo = env.repo
    # Copy Forge's real settings so the receipt proves the route in use.
    machine_runners(repo)
    for rel in ("forge.toml", "pyproject.toml", "uv.lock"):
        repo.write(rel, (ROOT / rel).read_text("utf-8"))
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", sys.prefix)
    monkeypatch.setenv("UV_NO_SYNC", "1")
    log = env.tmp / "pytest-ran"
    repo.write("conftest.py", f'''import pathlib
import pytest
@pytest.fixture(autouse=True)
def record_run(request):
    with pathlib.Path({json.dumps(str(log))}).open("a", encoding="utf-8") as stream:
        stream.write(request.node.name + "\\n")
''')
    repo.write("tests/test_probe.py", "def test_related():\n    assert 1 + 1 == 2\n")
    for number in range(5):
        repo.write(f"tests/test_other_{number}.py", f"def test_other_{number}():\n    assert True\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Use Forge settings")
    repo.git("push", "-q", "origin", "main")
    item, where = env.start_fix({"tests/test_probe.py":
                                "def test_related():\n    assert 2 + 2 == 4\n"})
    settings = tomllib.loads((ROOT / "forge.toml").read_text("utf-8"))
    test_place = settings.get("test_place", "ci" if any(
        name != "forge-pr-check" for name in settings["checks"]) else "local")
    local_tests = test_place == "local"
    ci_tests = not local_tests and "tests" in settings["checks"]
    if ci_tests:
        env.checks([run(name, None, "queued") if name == "tests" else run(name)
                    for name in settings["checks"]])
        waiting = env.close(item)
        assert waiting.returncode != 0, waiting.stdout + waiting.stderr
        assert "tests is still queued" in waiting.stderr, waiting.stdout + waiting.stderr
        assert not log.exists()
    if not local_tests:
        monkeypatch.setenv("FORGE_GROUP", "1")
        monkeypatch.setenv("FORGE_GROUPS", "1")
        ci = repo.forge("test", "--change", cwd=where, timeout=120)
        assert ci.returncode == 0, ci.stdout + ci.stderr
        assert log.read_text("utf-8").splitlines() == ["test_related"]
    env.checks([run(name) for name in settings["checks"]])
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert log.read_text("utf-8").splitlines() == ["test_related"]
