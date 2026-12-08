"""Release evidence distinguishes child CLI calls and rejects incomplete groups."""
import json
import shutil
import subprocess
import sys

from conftest import ROOT

STORY = "FORGE-FUNCSEL-1"


def test_1_full_run_records_a_release_map(repo, gh, sdk_data, tmp_path, monkeypatch):
    package = repo.path / "src" / "forge"
    shutil.copytree(ROOT / "src" / "forge", package, ignore=shutil.ignore_patterns("__pycache__"))
    repo.write(".gitignore", "__pycache__/\n.pytest_cache/\n")
    version = repo.forge("--version").stdout.split()[-1]
    command = f'"{sys.executable}" -m pytest tests -q -n 2'
    repo.write("forge.toml", f'repo = "forge-source"\nversion = "{version}"\ntest = {json.dumps(command)}\n')
    for name, args in (("version", ["--version"]), ("help", ["task", "--help"])):
        repo.write(f"tests/test_{name}.py",
                   f"def test_{name}(repo):\n"
                   f"    assert repo.forge(*{args!r}).returncode == 0\n")
    repo.write("tests/test_setup.py", "".join(f"def test_{n}(repo):\n    pass\n\n" for n in range(4)))
    # Forge's own shared fixtures: their setup and process checks run clean-environment programs.
    shutil.copyfile(ROOT / "tests" / "conftest.py", repo.path / "tests" / "conftest.py")
    shutil.copytree(ROOT / "tests" / "stubs", repo.path / "tests" / "stubs")
    shutil.copytree(sdk_data, repo.path / ".pytest_cache" / "d" / sdk_data.name, symlinks=True)
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Set up the release test run")
    repo.git("push", "-q", "origin", "HEAD:main")
    sha = repo.git("rev-parse", "HEAD")
    shards = tmp_path / "traces"
    for key, value in dict(GITHUB_RUN_ID="123", GITHUB_EVENT_NAME="schedule",
                           GITHUB_SHA=sha, GITHUB_REF="refs/heads/main",
                           FORGE_GROUP="1", FORGE_GROUPS="1", FORGE_MAP_OUTPUT=str(shards)).items():
        monkeypatch.setenv(key, value)

    ran = repo.forge("test", "--full")
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert shards.is_dir(), "The full run did not record release traces"

    artifact = tmp_path / "forge-function-map.json.gz"
    combine = [sys.executable, "-m", "forge.function_map", sha, "1", str(shards), str(artifact)]

    def run(*args):
        return subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, timeout=30)

    made = run(*combine)
    assert made.returncode == 0, made.stdout + made.stderr
    read = run(sys.executable, "-c",
               "import json, sys; from pathlib import Path; from forge.function_map import read; "
               "print(json.dumps(read(Path(sys.argv[1]))))", str(artifact))
    assert read.returncode == 0, read.stderr
    data = json.loads(read.stdout)
    version_id = "tests/test_version.py::test_version"
    help_id = "tests/test_help.py::test_help"
    assert set(data["tests"]) == {version_id, help_id, *(f"tests/test_setup.py::test_{n}" for n in range(4))}
    # Only each worker's first test builds the session's SDK environment.
    assert len(data["mandatory"]) <= 2, data["mandatory"]
    assert any(ids == [help_id] for path, name, line, ids in data["functions"]
               if path == "src/forge/cli.py" and line > 0)
    assert any(ids == sorted([version_id, help_id]) for _, _, _, ids in data["functions"])
    assert run(*combine[:3], "0" * 40, *combine[4:]).returncode != 0
    assert run(*combine[:4], "2", *combine[5:]).returncode != 0
    next(shards.rglob("*.jsonl")).unlink()
    missing = run(*combine)
    assert missing.returncode != 0 and "missing process traces" in missing.stderr
