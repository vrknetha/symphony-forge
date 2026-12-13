"""Grouped Forge pull request runs select tests by the functions they changed.

Test audit: each case runs the real `forge test --change` with pytest-split groups and a
release map file; the map is input data, not a stub, and RECORD's test proves how it is made.
Receipts record which tests ran, so a broken filter, shard or fallback changes the result.
Extend the unsafe-map case because full-suite receipts cannot prove that unrelated tests
stay out or that both kinds of selection keep the same groups. No production seam is needed.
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


def _source_repo(repo, tmp_path, log: Path, *, source: bool = True, shop_tests: str = "") -> str:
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
    if shop_tests:
        repo.write("tests/test_shop.py", shop_tests)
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
            env.delenv("FORGE_FUNCTION_MAP_PATH", raising=False)
            env.delenv("FORGE_FUNCTION_MAP_TAG", raising=False)
            env.setenv("FORGE_GROUP", str(group))
            env.setenv("FORGE_GROUPS", str(groups))
            if maps.get(group):
                env.setenv("FORGE_FUNCTION_MAP_PATH", str(maps[group]))
                env.setenv("FORGE_FUNCTION_MAP_TAG", "v9.9.9")
            result = repo.forge("test", "--change", cwd=cwd, timeout=120)
        assert result.returncode == 0, result.stdout + result.stderr
        receipts = log.read_text("utf-8").splitlines() if log.exists() else []
        ran[group] = set(receipts)
        assert len(receipts) == len(ran[group]), receipts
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


def test_3_pull_request_selects_related_tests_when_the_map_is_unusable(repo, tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    workflow = ".github/workflows/forge.yml"
    repo.write(workflow, "name: Checks\n")
    repo.write(".forge/always-tests.txt", "tests/test_mandatory.py::test_m\n")
    extra = {
        "related": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from forge import shop\n",
        "added": "from pathlib import Path\nsource = Path('src/forge/added.py')\n",
        "workflow": f"from pathlib import Path\nconfig = Path('{workflow}').read_text()\n",
    }
    for name, setup in extra.items():
        file = f"tests/test_{name}.py"
        repo.write(file, _tests(log, file, [f"test_{name}"], setup))
    cut = _source_repo(repo, tmp_path, log)
    nodes = ALL | {f"tests/test_{name}.py::test_{name}" for name in extra}
    release_map = _map(tmp_path / "map.json.gz", cut, tests=nodes)
    unsafe = _map(tmp_path / "unsafe.gz", cut, tests=nodes, unsafe=[("src/forge/shop.py", "a", 1)])
    stale = _map(tmp_path / "stale.gz", cut, tests=nodes - {"tests/test_plain.py::test_one"})
    wrong = _map(tmp_path / "wrong.gz", "f" * 40, tests=nodes)
    broken = tmp_path / "broken.gz"
    broken.write_text("not gzip", "utf-8")
    proof = "tests/test_plain.py::test_two"
    basic = {*REQUIRED, proof}
    shop = {"src/forge/shop.py": SHOP.replace("return 1", "return 10")}
    related = {"tests/test_related.py::test_related"}
    changes = {**shop, workflow: "name: Updated\n",
               "tests/test_changed.py": _tests(log, "tests/test_changed.py", ["test_new"])}
    small = {"tests/test_changed.py::test_new", "tests/test_workflow.py::test_workflow"}

    def run(name, files, maps):
        _branch(repo, f"fix/{name}", cut, {
            **files, f".factory/fixes/{name}.json": json.dumps({"branch": f"fix/{name}"})})
        repo.git("commit", "--allow-empty", "-qm",
                 f"Check the proof\n\nProof list:\n- Done when: {proof} (reuse)")
        ran, output = _run(repo, monkeypatch, log, 2, maps)
        assert not ran[1] & ran[2], output
        return ran, output

    # An unusable map used to run the whole collection. Only path picks and required tests run now.
    missing = "no release test map was downloaded."
    for name, path, files, reason, expected in [
        ("missing", None, changes, missing, small | related | {"tests/test_reader.py::test_reads"}),
        ("broken", broken, shop, "the release test map cannot be read", related),
        ("wrong", wrong, shop, "the release test map does not match release", related),
        ("stale", stale, shop, "the release map's test list differs at tests/test_plain.py::test_one", related),
        ("unsafe", unsafe, shop, "shared setup also reaches src/forge/shop.py a", related),
        ("new", release_map, {"src/forge/added.py": "VALUE = 1\n"},
         "src/forge/added.py was added or removed", {"tests/test_added.py::test_added"}),
        ("function", release_map, {"src/forge/shop.py": SHOP + "\n\ndef c():\n    return 3\n"},
         "src/forge/shop.py changed outside function bodies", related),
        ("template", release_map, {TEMPLATE: "def test_auth():\n    assert 2\n"},
         f"no test is recorded for {TEMPLATE} test_auth", set()),
    ]:
        ran, output = run(name, files, {1: path, 2: path})
        assert "Skipping function selection: " + reason in output, output
        assert ran[1] | ran[2] == basic | expected, output

    # With the same collection, switching either group to fallback must keep its assigned tests.
    both = {1: release_map, 2: release_map}
    mapped, output = run("mapped", shop, both)
    assert mapped[1] | mapped[2] == basic | related | {"tests/test_shop.py::test_a"}, output
    for group in (1, 2):
        mixed, output = run(f"mixed-{group}", shop, {group: release_map})
        assert missing in output, output
        assert mixed[group] == mapped[group]
        assert mixed[3 - group] == mapped[3 - group] & (basic | related)

    config = (repo.path / "forge.toml").read_text("utf-8")
    ran, output = run("small", {**changes, "forge.toml": config + 'test_select = "small"\n'}, {})
    assert missing in output, output
    assert ran[1] | ran[2] == basic | small, output

    # One group keeps the file-level selection, with or without a map.
    _branch(repo, "one-map", cut, shop)
    one_map, _ = _run(repo, monkeypatch, log, 1, {1: release_map})
    _branch(repo, "one-plain", cut, {"src/forge/shop.py": SHOP.replace("return 1", "return 10")})
    one_plain, _ = _run(repo, monkeypatch, log, 1, {})
    assert one_map == one_plain and one_map[1] == related | REQUIRED

    # A changed record file does not widen.
    _branch(repo, "records", cut, {"src/forge/shop.py": SHOP.replace("return 1", "return 10"),
                                   ".factory/notes.md": "Notes\n"}, marker=False)
    ran, output = _run(repo, monkeypatch, log, 2, {1: release_map, 2: release_map})
    assert "Running the full test suite" not in output, output
    assert ran[1] | ran[2] == {"tests/test_shop.py::test_a", *REQUIRED, *related}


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
