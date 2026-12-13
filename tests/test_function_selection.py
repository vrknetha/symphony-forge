"""Grouped Forge pull request runs select tests by the functions they changed.

Test audit: each case runs the real `forge test --change` with pytest-split groups and a
release map file; the map is input data, not a stub, and RECORD's test proves how it is made.
Receipts record which tests ran, so a broken filter, shard or fallback changes the result.
"""
import gzip
import json
import sys
from pathlib import Path

from test_groups_pytest import _new_client, _settings

STORY = "FORGE-FUNCSEL-1"
SHOP = "def a():\n    return 1\n\n\ndef b():\n    return 2\n"
TESTS = {"tests/test_shop.py": ["test_a", "test_b", "test_other"],
         "tests/test_required.py": ["test_required", "test_extra"],
         "tests/test_changed.py": ["test_changed"],
         "tests/test_reader.py": ["test_reads"],
         "tests/test_mandatory.py": ["test_m"],
         "tests/test_plain.py": ["test_one", "test_two", "test_three"]}
ALL = {f"{file}::{name}" for file, names in TESTS.items() for name in names}
REQUIRED = {"tests/test_required.py::test_required", "tests/test_mandatory.py::test_m"}
# A shipped starter's test: Forge source that Forge's own tests do not collect.
TEMPLATE = "src/forge/templates/starter-python/apps/api/tests/test_auth.py"


def _tests(log: Path, file: str, names: list[str], comment: str = "") -> str:
    text = comment
    for name in names:
        text += (f"def {name}():\n    with open({json.dumps(log.as_posix())}, 'a') as out:\n"
                 f"        out.write({json.dumps(file + '::' + name)} + '\\n')\n")
    return text


def _write_tests(write, log: Path, extra: dict | None = None) -> None:
    for file, names in {**TESTS, **(extra or {})}.items():
        # The reader names the changed test file, as a shared helper would.
        write(file, _tests(log, file, names, "# uses test_changed\n" if "reader" in file else ""))


def _map(path: Path, commit: str, *, tests=ALL, unsafe=()) -> Path:
    functions = [["src/forge/shop.py", "a", 1, ["tests/test_shop.py::test_a"]],
                 ["src/forge/shop.py", "b", 5, ["tests/test_shop.py::test_b"]]]
    data = dict(schema=1, commit=commit, python="3.11.9", tests=sorted(tests),
                functions=functions, unsafe=[list(key) for key in unsafe],
                mandatory=["tests/test_mandatory.py::test_m"])
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(data, stream)
    return path


def _source_repo(repo, tmp_path, log: Path, *, source: bool = True) -> str:
    version = repo.forge("--version").stdout.split()[-1]
    command = (f'"{Path(sys.executable).as_posix()}" -m pytest tests -q '
               '--splits {groups} --group {group} -m "not forge_companion"')
    repo.write("forge.toml", f'version = "{version}"\n'
               + ('repo = "forge-source"\n' if source else "")
               + 'checks = ["tests"]\nfast_test = "forge test --pytest {base}"\n'
               f"test = {json.dumps(command)}\n"
               'always_test = ["tests/test_required.py::test_required"]\n')
    repo.write(".gitignore", "__pycache__/\n.pytest_cache/\n")
    repo.write("src/forge/shop.py", SHOP)
    repo.write(TEMPLATE, "def test_auth():\n    assert 1\n")
    _write_tests(repo.write, log)
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Release")
    repo.git("push", "-q", "origin", "HEAD:main")
    repo.git("tag", "v9.9.9")
    repo.git("fetch", "-q", "origin")
    return repo.git("rev-parse", "HEAD")


def _run(repo, monkeypatch, log: Path, groups: int, maps: dict, cwd=None):
    """Run each group with its own map setting; return the tests each group ran and the output."""
    ran, output = {}, ""
    for group in range(1, groups + 1):
        log.unlink(missing_ok=True)
        with monkeypatch.context() as env:
            env.delenv("PYTEST_ADDOPTS", raising=False)
            env.setenv("FORGE_GROUP", str(group))
            env.setenv("FORGE_GROUPS", str(groups))
            if maps.get(group):
                env.setenv("FORGE_FUNCTION_MAP_PATH", str(maps[group]))
                env.setenv("FORGE_FUNCTION_MAP_TAG", "v9.9.9")
            result = repo.forge("test", "--change", cwd=cwd, timeout=120)
        assert result.returncode == 0, result.stdout + result.stderr
        ran[group] = set(log.read_text("utf-8").splitlines()) if log.exists() else set()
        output += result.stdout + result.stderr
    return ran, output


def _branch(repo, name: str, start: str, files: dict, *, marker: bool = True) -> None:
    repo.git("switch", "-qC", name, start)
    # Distinct files per case: a run that passed on the same files is not repeated.
    for path, text in {**files, **({f"cases/{name}.txt": name} if marker else {})}.items():
        repo.write(path, text)
    repo.git("add", "-A")
    repo.git("commit", "-qm", name)


def _plumb(repo, client: Path, message: str) -> str:
    """Commit with Git plumbing: the client's hooks refuse commits outside a Forge item."""
    repo.git("add", "-A", cwd=client)
    commit = repo.git("commit-tree", repo.git("write-tree", cwd=client), "-p", "HEAD",
                      "-m", message, cwd=client)
    repo.git("update-ref", "HEAD", commit, cwd=client)
    return commit


def test_2_pull_request_runs_tests_for_the_changed_function(repo, tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    # The nightly map contains only core tests. The PR can still name an unchanged companion.
    companion = "tests/test_companion.py"
    marked = "import pytest\npytestmark = pytest.mark.forge_companion\n"
    repo.write(companion, _tests(log, companion, ["test_proof", "test_unrelated"], marked))
    cut = _source_repo(repo, tmp_path, log)
    release_map = _map(tmp_path / "map.json.gz", cut)
    both = {1: release_map, 2: release_map}
    changed = {"tests/test_changed.py": _tests(log, "tests/test_changed.py", ["test_changed"])
               + _tests(log, "tests/test_changed.py", ["test_new"], "import pytest\n@pytest.mark.forge_companion\n")}

    _branch(repo, "fix/change-a", cut, {"src/forge/shop.py": SHOP.replace("return 1", "return 10"),
                                        ".factory/fixes/change-a.json": '{"branch":"fix/change-a"}', **changed})
    repo.git("commit", "--allow-empty", "-qm",
             f"Check the companion\n\nProof list:\n- Done when: {companion}::test_proof (reuse)")
    ran, output = _run(repo, monkeypatch, log, 2, both)
    assert "Running the full test suite" not in output, output
    assert ran[1] | ran[2] == {"tests/test_shop.py::test_a", "tests/test_changed.py::test_changed",
                               "tests/test_changed.py::test_new", "tests/test_reader.py::test_reads",
                               f"{companion}::test_proof", *REQUIRED}, output
    assert not ran[1] & ran[2]

    # Main changes b after the release; a later pull request still runs b's tests, not a's.
    repo.git("switch", "-q", "main")
    repo.write("src/forge/shop.py", SHOP.replace("return 2", "return 20"))
    repo.git("commit", "-qam", "Change b after the release")
    repo.git("push", "-q", "origin", "main")
    repo.git("fetch", "-q", "origin")
    _branch(repo, "tests-only", "main", changed)
    ran, output = _run(repo, monkeypatch, log, 2, both)
    assert ran[1] | ran[2] == {"tests/test_shop.py::test_b", "tests/test_changed.py::test_changed",
                               "tests/test_changed.py::test_new", "tests/test_reader.py::test_reads",
                               *REQUIRED}, output


def test_3_pull_request_widens_when_the_map_is_unsafe(repo, tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    cut = _source_repo(repo, tmp_path, log)
    release_map = _map(tmp_path / "map.json.gz", cut)

    # A new function has no recorded tests: every group runs its full shard.
    _branch(repo, "new-function", cut, {"src/forge/shop.py": SHOP + "\n\ndef c():\n    return 3\n"})
    full, output = _run(repo, monkeypatch, log, 2, {1: release_map, 2: release_map})
    assert "Running the full test suite: src/forge/shop.py changed outside function bodies" in output
    assert full[1] | full[2] == ALL

    # Only group 2 has the map: group 1 runs the same full shard, group 2 its mapped part.
    _branch(repo, "change-a", cut, {"src/forge/shop.py": SHOP.replace("return 1", "return 10")})
    ran, output = _run(repo, monkeypatch, log, 2, {2: release_map})
    assert "Running the full test suite: no release test map was downloaded." in output
    assert ran[1] == full[1]
    assert ran[2] == full[2] & {"tests/test_shop.py::test_a", *REQUIRED}
    assert ran[1] | ran[2] >= {"tests/test_shop.py::test_a", *REQUIRED}

    # Uncertain shared coverage and a test missing from the release list also widen.
    _branch(repo, "unsafe", cut, {"src/forge/shop.py": SHOP.replace("return 1", "return 10")})
    unsafe = _map(tmp_path / "unsafe.json.gz", cut, unsafe=[("src/forge/shop.py", "a", 1)])
    ran, output = _run(repo, monkeypatch, log, 2, {1: unsafe, 2: unsafe})
    assert "shared setup also reaches src/forge/shop.py a" in output and ran[1] | ran[2] == ALL
    _branch(repo, "stale", cut, {"src/forge/shop.py": SHOP.replace("return 1", "return 10")})
    stale = _map(tmp_path / "stale.json.gz", cut, tests=ALL - {"tests/test_plain.py::test_one"})
    ran, output = _run(repo, monkeypatch, log, 2, {1: stale, 2: stale})
    assert "tests/test_plain.py::test_one" in output and ran[1] | ran[2] == ALL

    # A changed starter test template has no recorded tests, so it widens too.
    _branch(repo, "template", cut, {TEMPLATE: "def test_auth():\n    assert 2\n"})
    ran, output = _run(repo, monkeypatch, log, 2, {1: release_map, 2: release_map})
    assert f"Running the full test suite: no test is recorded for {TEMPLATE} test_auth" in output
    assert ran[1] | ran[2] == ALL

    # One group keeps the file-level selection, with or without a map.
    one_map, _ = _run(repo, monkeypatch, log, 1, {1: release_map})
    _branch(repo, "one-plain", cut, {"src/forge/shop.py": SHOP.replace("return 1", "return 10")})
    one_plain, _ = _run(repo, monkeypatch, log, 1, {})
    assert one_map == one_plain and "tests/test_shop.py::test_a" not in one_map[1]

    # A changed record file does not widen.
    _branch(repo, "records", cut, {"src/forge/shop.py": SHOP.replace("return 1", "return 10"),
                                   ".factory/notes.md": "Notes\n"}, marker=False)
    ran, output = _run(repo, monkeypatch, log, 2, {1: release_map, 2: release_map})
    assert "Running the full test suite" not in output, output
    assert ran[1] | ran[2] == {"tests/test_shop.py::test_a", *REQUIRED}


def test_4_client_keeps_file_selection(repo, gh, tmp_path, monkeypatch):
    client = _new_client(repo, gh, tmp_path, "client")
    workflow = (client / ".github/workflows/forge.yml").read_text("utf-8")
    assert "function map" not in workflow and "FORGE_FUNCTION_MAP" not in workflow
    log = tmp_path / "ran.log"
    _settings(client, test="pytest tests -q", groups=2,
              always_test=["tests/test_required.py::test_required"])
    (client / "src/forge").mkdir(parents=True)
    (client / "src/forge/shop.py").write_text(SHOP, "utf-8")

    def write(path, text):
        (client / path).parent.mkdir(parents=True, exist_ok=True)
        (client / path).write_text(text, "utf-8")

    _write_tests(write, log)
    cut = _plumb(repo, client, "Release")
    repo.git("update-ref", "refs/remotes/origin/main", cut, cwd=client)
    repo.git("tag", "v9.9.9", cwd=client)
    write("src/forge/shop.py", SHOP.replace("return 1", "return 10"))
    _plumb(repo, client, "Change a")
    release_map = _map(tmp_path / "map.json.gz", cut)

    mapped, output = _run(repo, monkeypatch, log, 2, {1: release_map, 2: release_map}, cwd=client)
    write("cases/plain.txt", "A new commit: a passed run is not repeated.\n")
    _plumb(repo, client, "Run again without the map")
    plain, _ = _run(repo, monkeypatch, log, 2, {}, cwd=client)
    assert mapped == plain and "Running the full test suite" not in output
    assert "tests/test_shop.py::test_a" not in mapped[1] | mapped[2]
