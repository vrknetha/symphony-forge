"""Manifest metadata narrows real pytest; Forge never refreshes a client's uv lock.

Only explicit harmless lines narrow tests; unknown sections fail closed.
These tests use real pytest and uv on a new client.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from test_fix_new_repos_get_claude_as_their_worker_by import _new_repo

from test_testplace_workflow import _jobs

STORY = "FIX-ANY-PYPROJECT-TOML-CHANGE-MAKES-FORGE-TE"
UV = shutil.which("uv")
MANIFEST = '[project]\nname = "shop"\nversion = "2.0"\ndependencies = []\n'


def configure(repo, *, uv=False):
    path = repo.path / "forge.toml"
    settings = path.read_text("utf-8") if path.exists() else ""
    previous = tomllib.loads(settings).get("test")
    command = f'"{Path(sys.executable).as_posix()}" -m pytest tests -q'
    repo.write("pyproject.toml", MANIFEST)
    # Safe manifest edits no longer select their readers; change a Python module too.
    repo.write("src/shop/prices.py", "PRICE = 1\n")
    repo.write("tests/test_manifest.py", "# shop/prices.py\n"
               "def test_manifest():\n    assert True\n")
    repo.write("tests/test_unrelated.py", "def test_unrelated():\n    assert True\n")
    if uv:
        if not UV:
            pytest.skip("The real uv executable is required for lockfile preservation")
        repo.write(".gitignore", ".venv/\n__pycache__/\n.pytest_cache/\n")
        uv_command = f'"{Path(UV).as_posix()}" --offline --no-cache'
        python = f'--python "{Path(sys.executable).as_posix()}"'
        locked = subprocess.run([UV, "lock", "--offline", "--no-cache", "--python", sys.executable],
                                cwd=repo.path, capture_output=True, text=True,
                                env={**os.environ, "UV_FROZEN": "0"}, timeout=30)
        assert locked.returncode == 0, locked.stdout + locked.stderr
        # An older worktree's manifest disagrees with the recorded lock's root version.
        repo.write("pyproject.toml", MANIFEST.replace('version = "2.0"', 'version = "1.0"'))
        repo.write("run_tests.py", "import subprocess, sys\n"
                   f"sys.exit(subprocess.call([{json.dumps(sys.executable)}, '-m', 'pytest', "
                   "'tests', '-q', *sys.argv[1:]]))\n")
        command = f'{uv_command} sync {python} && {uv_command} run {python} python run_tests.py'
    repo.write("forge.toml", settings.replace("test = " + json.dumps(previous),
                                             "test = " + json.dumps(command))
               if previous is not None else settings + "test = " + json.dumps(command) + "\n")
    repo.git("add", "-A")
    repo.git("-c", f"core.hooksPath={repo.path / '.git/no-hooks'}", "commit", "-qm", "Set up client tests")
    return repo.git("rev-parse", "HEAD")


def pick(repo, base, *, launcher=None):
    return subprocess.run([sys.executable, str(launcher or repo.bin / "forge"),
                           "test", "--pytest", base], cwd=repo.path,
                          capture_output=True, text=True, timeout=60)


def commit_manifest(repo, text):
    repo.write("pyproject.toml", text)
    module = repo.path / "src/shop/prices.py"
    repo.write("src/shop/prices.py", module.read_text("utf-8") + "# Changed module\n")
    repo.git("add", "pyproject.toml", "src/shop/prices.py")
    repo.git("-c", f"core.hooksPath={repo.path / '.git/no-hooks'}", "commit", "-qm", "Change manifest")


@pytest.mark.parametrize("change,full", [
    ('version', False),
    ('description = "New description"\n', False),
    ('description = """\nNew multiline\ndescription\n"""\n', False),
    ('[tool.hatch.build]\ninclude = ["src/shop"]\n', False),
    ('[tool.hatch.build]\nexclude = ["docs"]\n', False),
    ('[tool.hatch.build]\nforce-include = {"assets" = "shop/assets"}\n', False),
    ('[tool.hatch.build.force-include]\n"assets" = "shop/assets"\n', False),
    ('[tool.hatch.build.targets.wheel]\ninclude = ["src/shop"]\n', False),
    ('[tool.hatch.build.targets.sdist]\ninclude = ["src/shop"]\n', False),
    ('[tool.hatch.build]\ninclude = [\n  "src/shop",\n  # Packaged files\n  "assets",\n]\n', False),
    ('removed-include', False),
    ('# Comment outside a safe value\n', True),
    ('[tool.forge]\nline_ceiling = 11000\n', True),
    ('[tool.ruff]\nline-length = 100\n', True),
    ('[tool.uv]\ncache-keys = [{file = "version.py"}]\n', True),
    ('[tool.tox.env_run_base]\ndeps = ["pytest"]\n', True),
    ('[tool.tox.env.test]\ndeps = ["pytest"]\n', True),
    ('[tool.flit.metadata]\nrequires = ["pytest"]\n', True),
    ('[tool.rye]\ndev-dependencies = ["pytest"]\n', True),
    ('[tool.unfamiliar]\nunknown = "anything"\n', True),
    ('[tool.hatch.build]\ninclude = ["src/shop"]\ndependencies = ["wheel"]\n', True),
    ('[tool.hatch.build]\ninclude = ["src/shop"]\n'
     '[tool.hatch.build.hooks.custom]\ndependencies = ["wheel"]\n', True),
    ('[tool.hatch.build]\ninclude = ["src/shop"]\n'
     '[tool.pytest.ini_options]\naddopts = "-v"\n', True),
    ('[tool.unfamiliar]\ntext = """\n[project]\nversion = "pretend"\n"""\n', True),
    ('[tool.hatch.build]\ninclude = 42\n', True),
    ('requires-python = ">=3.11"\n', True),
    ('dependencies', True),
    ('moved-section', True),
    ('dotted-version', True),  # Unsupported spellings conservatively run everything.
    ('malformed', True),
    ('added', True),
    ('removed', True),
])
def test_1_only_known_harmless_manifest_lines_keep_tests_related(repo, change, full):
    base = configure(repo)
    if change == "added":
        repo.git("rm", "pyproject.toml")
        repo.git("commit", "-qm", "Start without packaging metadata")
        base = repo.git("rev-parse", "HEAD")
    elif change == "removed-include":
        commit_manifest(repo, MANIFEST + '[tool.hatch.build]\ninclude = ["src/shop"]\n')
        base = repo.git("rev-parse", "HEAD")
    elif change == "moved-section":
        commit_manifest(repo, MANIFEST + '[tool.hatch.build]\ninclude = ["src/shop"]\n')
        base = repo.git("rev-parse", "HEAD")
    text = MANIFEST + change
    if change == "version":
        text = MANIFEST.replace('version = "2.0"', 'version = "3.0"')
    elif change == "dependencies":
        text = MANIFEST.replace("dependencies = []", 'dependencies = ["pytest"]')
    elif change == "added":
        text = MANIFEST
    elif change == "removed-include":
        text = MANIFEST
    elif change == "moved-section":
        # Deleting a safe header reassigns the unchanged include key to project.
        text = MANIFEST + 'include = ["src/shop"]\n'
    elif change == "dotted-version":
        text = "\n".join("project." + line for line in MANIFEST.splitlines()[1:]).replace('"2.0"', '"3.0"') + "\n"
    elif change in ("malformed", "removed"):
        repo.write("pytest.ini", "[pytest]\n")
        text = "[broken" if change == "malformed" else ""
    commit_manifest(repo, text)
    if change == "removed":
        repo.git("rm", "pyproject.toml")
        repo.git("commit", "-qm", "Remove manifest")
    result = pick(repo, base)
    if change == "malformed":
        assert result.returncode == 4, result.stdout + result.stderr
        assert "Shared test inputs changed" in result.stdout
        output = result.stdout + result.stderr
        assert "Expected ']'" in output and "Traceback" not in output
        return
    assert result.returncode == 0, result.stdout + result.stderr
    assert ("2 passed" if full else "1 passed") in result.stdout, result.stdout
    assert ("Shared test inputs changed" in result.stdout) == full

@pytest.mark.platform
@pytest.mark.parametrize("case", ["success", "failed-tests", "missing-lock"])
def test_2_uv_setup_and_test_runs_keep_an_older_worktrees_lock_unchanged(repo, monkeypatch, case):
    monkeypatch.setenv("UV_FROZEN", "0")  # Forge's policy wins over the caller's environment.
    base = configure(repo, uv=True)
    lock = (repo.path / "uv.lock").read_bytes()
    commit_manifest(repo, (repo.path / "pyproject.toml").read_text("utf-8") + 'description = "Updated description"\n')
    if case == "failed-tests":
        repo.write("tests/test_manifest.py", "# pyproject.toml\n"
                   "def test_manifest():\n    assert False, 'Client test failed'\n")
        repo.git("add", "tests/test_manifest.py")
        repo.git("commit", "-qm", "Make client test fail")
    elif case == "missing-lock":
        repo.git("rm", "uv.lock")
        repo.git("commit", "-qm", "Remove lock")
    result = pick(repo, base)
    if case == "missing-lock":
        # uv releases use different failure codes; the contract is frozen refusal without a new lock.
        assert result.returncode != 0, result.stdout + result.stderr
        output = result.stdout + result.stderr
        assert "Unable to find lockfile at `uv.lock`" in output, output
        assert "Traceback" not in output, output
        assert not (repo.path / "uv.lock").exists()
    else:
        assert result.returncode == {"success": 0, "failed-tests": 1}[case], result.stdout + result.stderr
        assert (repo.path / "uv.lock").read_bytes() == lock
        assert ("1 failed" if case == "failed-tests" else "1 passed") in result.stdout
    assert repo.git("status", "--porcelain") == ""


def check_generated_ci(repo, lock, *, launcher=None):
    repo.enable_sdks()
    if repo.git("branch", "--show-current") == "main":
        repo.git("switch", "-qc", "fix/check-client-ci")
    synced = subprocess.run([sys.executable, str(launcher or repo.bin / "forge"), "sync"],
                            cwd=repo.path, capture_output=True, text=True, timeout=60)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    for host in (".codex", ".claude"):
        guide = " ".join((repo.path / host / "skills/forge/close-reference.md").read_text("utf-8").split())
        assert "every change triggers the full command unless all changed lines are known-harmless" in guide
        assert "`include`, `exclude` and `force-include`" in guide
    workflow = (repo.path / ".github/workflows/forge.yml").read_text("utf-8")
    tests_job = _jobs(workflow)["tests"]
    frozen = re.search(r"^      UV_FROZEN: '([^']+)'$", tests_job, re.M)
    assert frozen, tests_job
    command = json.loads(re.search(r'^      - run: (".*")$', tests_job, re.M)[1])
    # Actions executes the generated step detached, without a local Forge item.
    repo.git("checkout", "-q", "--detach", "HEAD")
    result = subprocess.run(command, shell=True, cwd=repo.path, capture_output=True, text=True,
                            env={**os.environ, "UV_FROZEN": frozen[1]}, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 passed" in result.stdout
    assert (repo.path / "uv.lock").read_bytes() == lock


def test_3_new_clients_get_related_manifest_tests_and_frozen_uv(repo, gh, tmp_path):
    client = _new_repo(repo, gh, tmp_path)
    (client / "pyproject.toml").write_text(MANIFEST, "utf-8")
    initialized = repo.forge("init", "--actions", "yes", cwd=client)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    base = configure(repo, uv=True)
    lock = (client / "uv.lock").read_bytes()
    commit_manifest(repo, (client / "pyproject.toml").read_text("utf-8") + 'description = "Updated description"\n')
    result = pick(repo, base)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout
    assert (client / "uv.lock").read_bytes() == lock
    check_generated_ci(repo, lock)
    check_nested_project_inputs(repo)


def check_nested_project_inputs(repo, *, launcher=None):
    # A nested dependency edit must reach its own tests and an outside reader, without
    # expanding to unrelated test roots. The old basename-only shared-input rule runs all four.
    repo.write("tests/nested/pyproject.toml", MANIFEST)
    repo.write("tests/nested/uv.lock", "version = 1\n")
    repo.write("tests/nested/test_dependency.py", "def test_nested():\n    assert True\n")
    repo.write("tests/test_nested_contract.py",
               "# tests/nested/pyproject.toml\n# tests/nested/uv.lock\n"
               "def test_nested_contract():\n    assert True\n")
    repo.write("tests/test_unrelated.py", "def test_unrelated():\n    assert False\n")
    repo.git("add", "-A")
    repo.git("-c", f"core.hooksPath={repo.path / '.git/no-hooks'}", "commit", "-qm",
             "Give the nested project its own dependency checks")
    base = repo.git("rev-parse", "HEAD")
    repo.write("tests/nested/pyproject.toml", MANIFEST.replace(
        "dependencies = []", 'dependencies = ["pytest"]'))
    repo.write("tests/nested/uv.lock", "version = 2\n")
    repo.git("add", "-A")
    repo.git("-c", f"core.hooksPath={repo.path / '.git/no-hooks'}", "commit", "-qm",
             "Change only nested project dependencies")
    result = pick(repo, base, launcher=launcher)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 passed" in result.stdout, result.stdout
    assert "Shared test inputs changed" not in result.stdout
