"""Close repair rounds run failed tests first and skip unchanged passing test files.

Audit:
1. Protects local close's repair-round contract: after a failed test or check, the next close
   round runs failed tests first, skips passing test files whose inputs are unchanged since their
   last pass, invalidates on shared test input changes (conftest.py), keeps full PR CI runs, and
   delivers the behavior and synced guide to both new (init) and existing (upgrade + sync) clients.
2. Credible regressions: rerunning unchanged passing files, running changed tests before failed
   tests, falsely skipping after conftest.py changes, skipping in CI, or omitting synced guidance.
3. Closest existing tests: test_close_retries_failed_files.py (within-round flaky timeout retry)
   and test_fix_close_reruns_the_full_test_command_even.py (identical-tree whole-command skip).
   Neither proves across-round failed-first ordering or per-file unchanged pass skipping.
4. No production seam needed: exercises real forge close, forge test --change, forge init,
   forge upgrade, forge sync, and pytest subprocesses; only GitHub and model reviews are fake.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from conftest import ROOT, patient
from test_close import CLEAN, GREEN, blocked, env, finding  # noqa: F401 -- pytest fixture import
from test_setup import _fresh_client
from test_upgrade_command import RELEASE, unsynced_up  # noqa: F401 -- pytest fixture import

STORY = "repairs-rerun-failures"
pytestmark = pytest.mark.platform


def _pytest_command() -> str:
    return f'"{Path(sys.executable).as_posix()}" -m pytest -q -p no:cacheprovider tests'


def _configure_local_pytest(env, command: str) -> None:
    toml = env.repo.path / "forge.toml"
    lines = [line for line in toml.read_text("utf-8").splitlines()
             if line.partition("=")[0].strip() not in ("test", "fast_test", "checks", "test_place")]
    env.commit(env.repo.path, "forge.toml", "\n".join([
        'test_place = "local"',
        f"test = {json.dumps(command)}",
        f"fast_test = {json.dumps(command)}",
        'checks = ["forge-pr-check"]',
        *lines,
    ]) + "\n")


def _seed_three_modules(log: Path, *, c_ok: bool) -> dict[str, str]:
    record = f"    with open({json.dumps(log.as_posix())}, 'a', encoding='utf-8') as f:\n"
    return {
        ".gitignore": "__pycache__/\n",
        "a.py": "VALUE = 1\n",
        "b.py": "VALUE = 1\n",
        "c.py": f"VALUE = {1 if c_ok else 0}\n",
        "tests/conftest.py": "SHARED = 1\n",
        "tests/test_a.py": "import a\n\ndef test_a():\n" + record + "        f.write('a\\n')\n    assert a.VALUE == 1\n",
        "tests/test_b.py": "import b\n\ndef test_b():\n" + record + "        f.write('b\\n')\n    assert b.VALUE >= 1\n",
        "tests/test_c.py": "import c\n\ndef test_c():\n" + record + "        f.write('c\\n')\n    assert c.VALUE == 1\n",
    }


def _read_log(log: Path) -> list[str]:
    return log.read_text("utf-8").splitlines() if log.exists() else []


def test_1_close_repair_round_runs_failed_tests_first_and_skips_unchanged_passes(env, monkeypatch):
    command = _pytest_command()
    _configure_local_pytest(env, command)
    log = env.tmp / "executed.txt"
    for path, text in _seed_three_modules(log, c_ok=True).items():
        env.repo.write(path, text)
    env.repo.git("add", "-A")
    env.repo.git("commit", "-q", "-m", "Add client modules and tests")
    env.repo.git("push", "-q", "origin", "main")

    # Round 1: c.py breaks test_c while test_a and test_b pass.
    item, where = env.start_fix({"c.py": "VALUE = 0\n"})
    first = env.close(item)
    assert first.returncode == 1, first.stdout + first.stderr
    assert _read_log(log) == ["a", "b", "c"]

    # Round 2: repair c.py and also touch b.py; a.py and test_a.py stay unchanged.
    log.unlink()
    (where / "c.py").write_text("VALUE = 1\n", encoding="utf-8")
    (where / "b.py").write_text("VALUE = 2\n", encoding="utf-8")
    env.repo.git("add", "b.py", "c.py", cwd=where)
    env.repo.git("commit", "-q", "-m",
                 "Fix c and update b\n\nProof list:\n- Done when: tests/test_a.py::test_a, "
                 "tests/test_b.py::test_b, tests/test_c.py::test_c (reuse)\n",
                 cwd=where)
    second = env.close(item)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "Ready:" in second.stdout
    # Failed test_c runs first, changed test_b runs second, unchanged test_a does not rerun.
    assert _read_log(log) == ["c", "b"]

    # Pull request CI ignores local repair cache and still runs the full suite.
    log.unlink()
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    ci_run = env.repo.forge("test", "--change", cwd=where)
    assert ci_run.returncode == 0, ci_run.stdout + ci_run.stderr
    assert _read_log(log) == ["a", "b", "c"]


def test_2_close_after_failed_review_skips_unchanged_passes_and_invalidates_on_conftest(env):
    command = _pytest_command()
    _configure_local_pytest(env, command)
    log = env.tmp / "executed.txt"
    for path, text in _seed_three_modules(log, c_ok=True).items():
        env.repo.write(path, text)
    env.repo.git("add", "-A")
    env.repo.git("commit", "-q", "-m", "Add client modules and tests")
    env.repo.git("push", "-q", "origin", "main")

    # Round 1: all tests pass, but review blocks on b.py.
    env.reviews(blocked(finding("P0", "Fix b", "b.py", 1)), CLEAN, CLEAN)
    item, where = env.start_fix({"b.py": "VALUE = 2\n"})
    first = env.close(item)
    assert first.returncode == 1, first.stdout + first.stderr
    assert _read_log(log) == ["a", "b", "c"]

    # Round 2: worker fixes b.py; only test_b runs, while unchanged test_a and test_c are skipped.
    log.unlink()
    env.commit(where, "b.py", "VALUE = 3\n", "Fix b review finding")
    second = env.close(item)
    assert second.returncode == 0, second.stdout + second.stderr
    assert _read_log(log) == ["b"]

    # Shared test input change (conftest.py) invalidates cached passes so all tests rerun.
    log.unlink()
    env.commit(where, "tests/conftest.py", "SHARED = 2\n", "Update shared test fixture")
    third = env.close(item)
    assert third.returncode == 0, third.stdout + third.stderr
    assert _read_log(log) == ["a", "b", "c"]


@pytest.mark.parametrize("previous", [False, True], ids=["init", "upgrade-sync"])
def test_3_new_and_upgraded_clients_get_repair_round_test_behavior(unsynced_up, tmp_path, previous):
    up, repo = unsynced_up, unsynced_up.repo
    if previous:
        patient(lambda: shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client",
                                        repo.path, dirs_exist_ok=True))
        repo.git("add", "-A")
        repo.git("commit", "-q", "-m", "Client adopted on an earlier release")
        repo.git("push", "-q", "origin", "main")
        upgraded = up.run(RELEASE)
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        client = up.folder
        synced = repo.forge("sync", cwd=client)
        assert synced.returncode == 0, synced.stdout + synced.stderr
    else:
        client, initialized = _fresh_client(repo, up.env.gh, tmp_path)
        assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    for host in (".claude", ".codex"):
        guide = " ".join((client / host / "skills/forge/close-reference.md").read_text("utf-8").split())
        assert "runs the failed pytest tests first and skips passing test files" in guide
        assert "pull request CI still runs the full suite" in guide

    workflow = (client / ".github/workflows/forge.yml").read_text("utf-8")
    assert "FORGE_REPAIR_PLAN" not in workflow

    repo.path = client
    command = _pytest_command()
    lines = [line for line in (client / "forge.toml").read_text("utf-8").splitlines()
             if line.partition("=")[0].strip() not in ("test", "fast_test", "checks", "test_place")]
    repo.write("forge.toml", "\n".join([
        'test_place = "local"',
        f"test = {json.dumps(command)}",
        f"fast_test = {json.dumps(command)}",
        'checks = ["forge-pr-check"]',
        *lines,
    ]) + "\n")
    log = tmp_path / f"client-executed-{previous}.txt"
    for path, text in _seed_three_modules(log, c_ok=True).items():
        repo.write(path, text)
    repo.git("add", "-A")
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "commit", "-q", "-m", "Add client tests")
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "push", "-q", "origin", "HEAD:main")

    item, where = up.env.start_fix({"c.py": "VALUE = 0\n"})
    up.env.checks(GREEN)
    first = up.env.repo.forge("close", item)
    assert first.returncode == 1, first.stdout + first.stderr
    assert _read_log(log) == ["a", "b", "c"]

    log.unlink()
    (where / "c.py").write_text("VALUE = 1\n", encoding="utf-8")
    (where / "b.py").write_text("VALUE = 2\n", encoding="utf-8")
    repo.git("add", "b.py", "c.py", cwd=where)
    repo.git("commit", "-q", "-m", "Repair c and update b", cwd=where)
    second = up.env.repo.forge("close", item)
    assert second.returncode == 0, second.stdout + second.stderr
    assert _read_log(log) == ["c", "b"]
