"""The Forge tool selects tests while the client's Python runs pytest without Forge."""
import json
import os
import subprocess
import shutil
import venv
import sys
import tomllib
from pathlib import Path

import pytest

from conftest import FORGE_SHIM, ROOT, _install
from test_close import GREEN, env  # noqa: F401
from test_fix_new_repos_get_claude_as_their_worker_by import _new_repo
from test_upgrade_command import NAME, RELEASE, unsynced_up  # noqa: F401

pytestmark = pytest.mark.platform

STORY = "FIX-THE-SHIPPED-PYTHON-TEST-PICKER-UV-RUN-PY"


def _pytest_environment(repo):
    # Give the client pytest's pure-Python dependencies, with no Forge package.
    client = repo.path / ".venv"
    venv.EnvBuilder(with_pip=False, symlinks=os.name != "nt").create(client)
    python = client / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    dependencies = repo.path / "pytest-dependencies"
    dependencies.mkdir()
    repo.write(".gitignore", ".venv/\npytest-dependencies/\n__pycache__/\n")
    installed = Path(pytest.__file__).parents[1]
    shutil.copy2(installed / "py.py", dependencies / "py.py")
    for name in ("pytest", "_pytest", "xdist", "execnet", "iniconfig", "packaging", "pluggy", "pygments"):
        shutil.copytree(installed / name, dependencies / name,
                        ignore=shutil.ignore_patterns("__pycache__"))
        for metadata in installed.glob(name.replace("xdist", "pytest_xdist") + "-*.dist-info"):
            shutil.copytree(metadata, dependencies / metadata.name)
    return python, dependencies


def test_1_pytest_picker_runs_related_tests_and_shared_inputs_in_a_plain_pytest_environment(repo, monkeypatch):
    python, dependencies = _pytest_environment(repo)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([
        str(dependencies), str(repo.path / "src")]))
    repo.write("src/sitecustomize.py", "import os\nos.cpu_count = lambda: 2\n")
    probe = subprocess.run([str(python), "-c", "import importlib.util; assert importlib.util.find_spec('forge') is None"],
                           capture_output=True, text=True, timeout=30)
    assert probe.returncode == 0, probe.stderr
    repo.write("pytest.ini", "[pytest]\naddopts = -n 2\n")
    repo.write("src/shop/__init__.py", "")
    repo.write("src/shop/prices.py", "PRICE = 1\n")
    # Environment checks need a module reference now; filenames alone do not select tests.
    for name, reference in {"prices": "# shop/prices.py", "import": "from shop.prices import PRICE",
                            "mention": "# src/shop/prices.py", "changed": "", "unrelated": ""}.items():
        repo.write(f"checks with spaces/test_{name}.py", reference + "\nimport os, importlib.util\n"
                   "def test_client(request):\n"
                   "    assert importlib.util.find_spec('forge') is None\n"
                   "    assert request.config.workerinput['workercount'] == 1\n"
                   + ("    assert os.environ.get('FULL_SUITE') == '1'\n" if name == "unrelated" else ""))
    setup = f'"{python.as_posix()}" -c "from pathlib import Path; Path(\'setup-ran\').touch()"'
    test = f'{setup} && "{python.as_posix()}" -m pytest "checks with spaces" "checks with spaces/test_unrelated.py::test_client" -q'
    repo.write("forge.toml", "test = " + json.dumps(test) + "\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Set up plain pytest client")
    base = repo.git("rev-parse", "HEAD")
    repo.write("src/shop/prices.py", "PRICE = 2\n")
    changed = repo.path / "checks with spaces/test_changed.py"
    changed.write_text(changed.read_text("utf-8") + "\n# Changed test\n", "utf-8")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Change module and test")
    result = repo.forge("test", "--pytest", base)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "4 passed" in result.stdout
    assert (repo.path / "setup-ran").exists()
    monkeypatch.setenv("FULL_SUITE", "1")
    for shared in ("conftest.py", "pyproject.toml", "uv.lock"):
        # A manifest comment now selects related files; actual pytest settings stay shared.
        repo.write(shared, '[tool.pytest.ini_options]\naddopts = "-q"\n'
                   if shared == "pyproject.toml" else "# shared input\n")
        repo.git("add", "-A")
        repo.git("commit", "-qm", "Change shared input")
        result = repo.forge("test", "--pytest", base)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "5 passed" in result.stdout
        assert "Shared test inputs changed" in result.stdout
        repo.git("revert", "--no-edit", "HEAD")


@pytest.mark.parametrize("location", ["tests/local", "templates/app/tests"],
                         ids=["nested-fixture", "embedded-app"])
def test_7_a_nested_fixture_selects_its_tests_and_consumers_without_the_whole_suite(
        repo, monkeypatch, location):
    # Audit: a fixture belongs to its subtree, including an embedded app's copied tests;
    # its Forge consumer must still run. A basename-only global invalidation runs unrelated
    # tests, while ignoring nested fixtures loses their descendants. The root fixture case
    # belongs to test_1 above. This uses the real picker and pytest with no production seam.
    version = repo.forge("--version").stdout.split()[-1]
    python, dependencies = _pytest_environment(repo)
    monkeypatch.setenv("PYTHONPATH", str(dependencies))
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    repo.write("forge.toml", f'version = "{version}"\ntest = ' + json.dumps(
        f'"{python.as_posix()}" -m pytest tests -q -n 0') + "\n")
    fixture = f"{location}/conftest.py"
    before = "import pytest\n@pytest.fixture\ndef value():\n    return 'old'\n"
    repo.write(fixture, before)
    repo.write(f"{location}/test_local.py",
               "def test_local(value):\n    assert value == 'new'\n")
    repo.write("tests/test_consumer.py", "from pathlib import Path\n"
               f"def test_consumer():\n    assert \"return 'new'\" in Path({fixture!r}).read_text()\n")
    repo.write("tests/test_unrelated.py",
               "def test_unrelated():\n    assert False, 'This fixture cannot affect this test'\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Keep local and embedded fixtures")
    base = repo.git("rev-parse", "HEAD")
    repo.write(fixture, before.replace("'old'", "'new'"))
    result = repo.forge("test", "--pytest", base)
    assert result.returncode == 0, result.stdout + result.stderr
    assert ("2 passed" if location.startswith("tests/") else "1 passed") in result.stdout
    assert "Shared test inputs changed" not in result.stdout


def test_2_doctor_names_the_replacement_for_the_old_module_command(repo):
    repo.write("forge.toml", 'version = "v1.2.6"\nfast_test = "uv run python -m forge.fasttest {base}"\n')
    result = repo.forge("doctor")
    assert 'fast_test = "forge test --pytest {base}"' in result.stdout
    assert "python -m forge.fasttest" in result.stdout


def test_4_forges_own_fast_command_works_with_an_older_release_on_path(repo, tmp_path, monkeypatch):
    # Reproduce close's cold PATH with the real earlier release, not a fake refusal.
    # Keep Forge's real commands and install inputs in a clean checkout, but give the nested
    # pytest run one always-run test instead of collecting this suite inside itself in CI.
    source = tmp_path / "source"
    repo.git("clone", "-q", "--no-hardlinks", "--no-checkout", str(ROOT), str(source))
    witness = "tests/test_picker_witness.py"
    repo.git("sparse-checkout", "set", "--no-cone", "/*", "!/tests/*", f"/{witness}", cwd=source)
    repo.git("checkout", "-q", "--detach", "HEAD", cwd=source)
    (source / "tests").mkdir(exist_ok=True)
    (source / witness).write_text(
        "from pathlib import Path\nimport pytest\n\n"
        "def test_always():\n"
        "    Path('.git/always-witness').touch()\n\n"
        "@pytest.mark.forge_companion\n"
        "def test_proof():\n"
        "    Path('.git/picker-witness').touch()\n\n"
        "def test_unselected():\n"
        "    Path('.git/core-witness').touch()\n",
        encoding="utf-8",
    )
    repo.git("add", witness, cwd=source)
    repo.git("commit", "-qm", "Set up an isolated picker witness", cwd=source)
    base = repo.git("rev-parse", "HEAD", cwd=source)
    repo.git("switch", "-qc", "fix/picker-proof", cwd=source)
    record = ".factory/fixes/picker-proof.json"
    (source / record).parent.mkdir(parents=True, exist_ok=True)
    (source / record).write_text('{"branch":"fix/picker-proof"}', "utf-8")
    # Forge ignores proof on record-only commits. Change the basic selection in this fix.
    always = ".forge/always-tests.txt"
    (source / always).write_text(f"{witness}::test_always\n", encoding="utf-8")
    repo.git("add", record, always, cwd=source)
    repo.git("commit", "-qm", f"Check proof\n\nProof list:\n- Done when: {witness}::test_proof (reuse)",
             cwd=source)
    old = tmp_path / "release"
    shutil.copytree(ROOT / "tests/fixtures/forge-v1.2.2/src/forge", old / "forge")
    (old / "forge/cli-py.txt").rename(old / "forge/cli.py")
    metadata = old / "symphony_forge-1.2.2.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: symphony-forge\nVersion: 1.2.2\n", "utf-8")
    (metadata / "direct_url.json").write_text(json.dumps({
        "url": "https://github.com/knacklabs/symphony-forge",
        "vcs_info": {"vcs": "git"}}), "utf-8")
    cold = tmp_path / "cold-tool"
    cold.mkdir()
    # The real uv interpreter must not wait on unrelated host load in this fixture.
    (cold / "sitecustomize.py").write_text(
        "import os\nif hasattr(os, 'getloadavg'): os.getloadavg = lambda: (0., 0., 0.)\n", "utf-8")
    monkeypatch.setenv("PYTHONPATH", str(cold) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    _install(cold, "forge", FORGE_SHIM.format(python=sys.executable, src=str(old)))
    monkeypatch.setenv("PATH", str(cold) + os.pathsep + os.environ["PATH"])
    settings = tomllib.loads((source / "forge.toml").read_text("utf-8"))
    # The nightly command excludes companions. A picked node must run even with that filter.
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "1")
    full = subprocess.run(settings["test"], shell=True, cwd=source, capture_output=True,
                          text=True, timeout=90)
    assert full.returncode == 0, full.stdout + full.stderr
    assert (source / ".git/always-witness").is_file()
    assert (source / ".git/core-witness").is_file()
    assert not (source / ".git/picker-witness").exists()
    (source / ".git/core-witness").unlink()
    (source / ".git/always-witness").unlink()
    command = settings["fast_test"].replace("{base}", base)
    result = subprocess.run(command, shell=True, cwd=source, capture_output=True,
                            text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (source / ".git/picker-witness").is_file(), result.stdout
    assert (source / ".git/always-witness").is_file(), result.stdout
    assert not (source / ".git/core-witness").exists()


def _client_tests(client, python):
    (client / "tests").mkdir(exist_ok=True)
    (client / "prices.py").write_text("PRICE = 1\n", "utf-8")
    for name, reference in (("prices", "# prices.py\n"), ("import", "from prices import PRICE\n")):
        (client / "tests" / f"test_{name}.py").write_text(
            reference + "import importlib.util, os\nfrom pathlib import Path\n"
            "def test_client():\n"
            "    assert importlib.util.find_spec('forge') is None\n"
            f"    with Path(os.environ['CLIENT_RECEIPT']).open('a') as output: output.write({name!r} + '\\n')\n",
            "utf-8")
    (client / "tests/test_unrelated.py").write_text(
        "def test_unrelated():\n    assert False, 'The picker must exclude this test'\n", "utf-8")
    # Keep the two selected files at a third so close still proves client execution;
    # larger selections now intentionally run only in required CI.
    for number in range(3):
        (client / "tests" / f"test_other_{number}.py").write_text(
            "def test_other():\n    assert False, 'The picker must exclude this test'\n", "utf-8")
    return f'"{python.as_posix()}" -m pytest tests -q'


def test_5_new_pytest_client_runs_the_proposed_picker_through_close(env, tmp_path, monkeypatch):
    # Lifecycle risk: setup guidance can advertise a picker that close cannot run in clients.
    repo = env.repo
    python, dependencies = _pytest_environment(repo)
    monkeypatch.setenv("PYTHONPATH", str(dependencies))
    receipt = tmp_path / "client-tests-ran"
    monkeypatch.setenv("CLIENT_RECEIPT", str(receipt))
    client = _new_repo(repo, env.gh, tmp_path)
    command = _client_tests(client, python)
    initialized = repo.forge("init", "--actions", "yes", cwd=client)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    env.checks(GREEN)
    skill = (client / ".codex/skills/forge/close-reference.md").read_text("utf-8")
    recipes = (client / ".codex/skills/forge/settings-reference.md").read_text("utf-8")
    assert "forge test --pytest {base}" in skill and "Propose a `fast_test`" in recipes
    config = client / "forge.toml"
    assert "fast_test" not in tomllib.loads(config.read_text("utf-8"))
    settings = config.read_text("utf-8")
    old_test = tomllib.loads(settings)["test"]
    settings = settings.replace('test_place = "ci"', 'test_place = "local"')
    config.write_text('fast_test = "forge test --pytest {base}"\n'
                      + settings.replace("test = " + json.dumps(old_test),
                                         "test = " + json.dumps(command)), "utf-8")
    # Land setup before the first fix, as init's owner does.
    repo.git("add", "-A", cwd=client)
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "commit", "-qm", "Configure pytest", cwd=client)
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "push", "-q", "origin", "main", cwd=client)
    started = repo.forge("fix", "start", "Change prices", "--done", "Related tests pass",
                         "--kind", "mechanical", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    folder = client.parent / "client-fix-change-prices"
    env.commit(folder, "prices.py", "PRICE = 2\n",
               "Work\n\nProof list:\n- Done when: tests/test_prices.py::test_client "
               "(reuse; closest tests/test_prices.py::test_client; proves client tests run "
               "without the Forge package)")
    closed = repo.forge("close", "change-prices", cwd=client)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Ready:" in closed.stdout
    assert sorted(receipt.read_text("utf-8").splitlines()) == ["import", "prices"]


def test_8_large_pytest_repos_keep_the_shell_command_below_windows_limit(repo):
    # cmd.exe refuses commands over 8191 characters before pytest can even start.
    repo.write("forge.toml", "test = " + json.dumps(
        f'"{Path(sys.executable).as_posix()}" -m pytest tests -q') + "\n")
    for index in range(200):
        repo.write(f"tests/test_unrelated_{index:03}_with_a_long_descriptive_filename.py",
                   "def test_unrelated():\n    assert False\n")
    repo.write("tests/test_changed.py", "import sys\ndef test_shell_limit():\n"
               "    assert len(' '.join(sys.orig_argv)) < 8191\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Set up large pytest repo")
    base = repo.git("rev-parse", "HEAD")
    repo.write("tests/test_changed.py", "import sys\ndef test_shell_limit():\n"
               "    assert len(' '.join(sys.orig_argv)) < 8191\n# Changed test\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Change selected test")
    result = repo.forge("test", "--pytest", base)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


@pytest.mark.parametrize("line_ending", ["\n", "\r\n"], ids=["LF", "CRLF"])
def test_6_previously_adopted_client_preserves_legacy_setting_until_owner_replaces_it_and_closes(
        unsynced_up, tmp_path, monkeypatch, line_ending):
    up, repo = unsynced_up, unsynced_up.repo
    python, dependencies = _pytest_environment(repo)
    monkeypatch.setenv("PYTHONPATH", str(dependencies))
    receipt = tmp_path / "client-tests-ran"
    monkeypatch.setenv("CLIENT_RECEIPT", str(receipt))
    shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", repo.path, dirs_exist_ok=True)
    command = _client_tests(repo.path, python)
    config = repo.path / "forge.toml"
    settings = config.read_text("utf-8").replace('test = "python -c \\"print(123)\\""',
                                                 "test = " + json.dumps(command))
    settings = 'test_place = "local"\n' + settings
    legacy = "python -m forge.fasttest {base}"
    monkeypatch.setenv("PATH", str(python.parent) + os.pathsep + os.environ["PATH"])
    settings = "fast_test = " + json.dumps(legacy) + "\n" + settings
    config.write_bytes(settings.replace("\n", line_ending).encode("utf-8"))
    repo.git("switch", "-qc", "adoption")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Adopt earlier Forge with legacy picker")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "adoption")
    repo.git("push", "-q", "origin", "main")
    broken = subprocess.run([str(python), "-m", "forge.fasttest", "HEAD"], cwd=repo.path,
                            capture_output=True, text=True, timeout=30)
    assert broken.returncode != 0 and "No module named 'forge'" in broken.stderr
    upgraded = up.run(RELEASE)
    assert upgraded.returncode == 1, upgraded.stdout + upgraded.stderr
    assert "failed on this machine; the next worker round gets its output." in upgraded.stderr
    assert not receipt.exists()
    assert config.read_text("utf-8") == settings
    upgraded_config = up.folder / "forge.toml"
    expected = settings.replace('"v1.2.2"', f'"{RELEASE}"')
    assert upgraded_config.read_text("utf-8") == expected
    installed = tmp_path / "uvbin" / ("forge.cmd" if os.name == "nt" else "forge")
    doctor = subprocess.run([str(installed), "doctor"], cwd=up.folder,
                            capture_output=True, text=True, timeout=60)
    assert 'fast_test = "forge test --pytest {base}"' in doctor.stdout
    assert upgraded_config.read_text("utf-8") == expected
    # The owner's sole configuration edit replaces the broken command; upgrade never does it.
    # Keep the source file's line endings: changing them too creates a different merge case.
    replacement = config.read_bytes().decode("utf-8").replace(
        json.dumps(legacy), '"forge test --pytest {base}"')
    env = up.env
    up.on_main("forge.toml", replacement, "Use the proposed picker")
    env.commit(up.folder, "prices.py", "PRICE = 2\n",
               "Work\n\nProof list:\n- Done when: check: the upgrade pins this Forge and uses the client's test command")
    closed = subprocess.run([str(installed), "close", NAME], cwd=up.folder,
                            capture_output=True, text=True, timeout=60)
    # Close now refuses the stale merge settings instead of restoring main's copy.
    assert closed.returncode == 1, closed.stdout + closed.stderr
    assert "This item's Done-when must name forge.toml" in closed.stderr
    assert f'forge fix amend {NAME} --done "<done when naming forge.toml>"' in closed.stderr
    assert tomllib.loads(upgraded_config.read_text("utf-8"))["fast_test"] == legacy
    assert not receipt.exists()
    # The coordinator reconciles the incoming picker with this branch's version pin.
    upgraded_config.write_bytes(replacement.replace('"v1.2.2"', f'"{RELEASE}"').encode("utf-8"))
    repo.git("add", "forge.toml", cwd=up.folder)
    repo.git("commit", "-qm", "Keep the owner picker and upgraded version", cwd=up.folder)
    closed = subprocess.run([str(installed), "close", NAME], cwd=up.folder,
                            capture_output=True, text=True, timeout=60)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Ready:" in closed.stdout
    assert sorted(receipt.read_text("utf-8").splitlines()) == ["import", "prices"]
