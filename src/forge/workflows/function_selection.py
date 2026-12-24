"""Select Forge's grouped pull request tests by the functions they change, from the release map."""
import ast
import os
import re
import subprocess
import zlib
from pathlib import Path

from forge import function_map
from forge.workflows import review_records as review
from forge.workflows import selection

# Forge's own tests. A starter's test template under src/forge/ is Forge source with no map entry.
TEST_FILE = re.compile(r"tests/(.*/)?(test_[^/]*|[^/]*_test)\.py")

# Appended to selection.SELECTION. The wrapper sees the full collection before pytest-split and
# filters by test ID after it, so each group keeps the shard it has without the map.
PLUGIN = """
@pytest.hookimpl(hookwrapper=True)
def pytest_collection_modifyitems(config, items):
    # Only core tests enter the release map. Keep companions available for file and proof picks.
    files, ids = PICKED, ()
    if MAP_TESTS is not None and hasattr(config, "_forge_prior_passed") and not config.option.splits:
        # A file retry cannot validate the full inventory. Keep either first-run selection
        # in the retried files, including path picks if the original collection disagreed.
        files, ids = MAP_FILES.union(PICKED), MAP_IDS
    elif MAP_TESTS is not None:
        collected = {name(item.nodeid) for item in items if item.get_closest_marker("forge_companion") is None}
        odd = sorted(node for node in collected ^ MAP_TESTS if node.split("::")[0] not in MAP_CHANGED)
        if odd:
            pathlib.Path(MAP_REASON).write_text(
                "the release map's test list differs at " + odd[0] + ".", "utf-8")
        else:
            files, ids = MAP_FILES, MAP_IDS
    yield
    filter_items(config, items, files, ids)
"""


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8").stdout


def _functions(source: str) -> tuple[str, list[tuple[str, int, str]]]:
    """The module without function bodies, and each module or class function's body."""
    tree = ast.parse(source)
    bodies = []

    def visit(statements, prefix):
        for node in statements:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # A code object's first line is its first decorator's line.
                line = min([node.lineno, *(item.lineno for item in node.decorator_list)])
                bodies.append((prefix + node.name, line, ast.dump(ast.Module(node.body, []))))
                node.body = [ast.Pass()]
            elif isinstance(node, ast.ClassDef):
                visit(node.body, prefix + node.name + ".")

    visit(tree.body, "")
    return ast.dump(tree), bodies


def _changed(cut: str, data: dict) -> tuple[set[str], str]:
    """The recorded tests of the function bodies changed since the cut, or why none can be named."""
    unsafe = {tuple(key) for key in data["unsafe"]}
    recorded = {tuple(row[:3]): row[3] for row in data["functions"]}
    names = _git("diff", "--no-renames", "--name-only", cut).splitlines()
    names += _git("ls-files", "--others", "--exclude-standard").splitlines()
    ids = set()
    for name in dict.fromkeys(names):
        path = Path(name)
        if name.startswith(review.BOOKKEEPING) or path.suffix != ".py" and name != "forge.toml":
            continue  # The file-level picker selects the tests that read other files.
        if TEST_FILE.fullmatch(name):
            continue
        if not name.startswith("src/forge/"):
            return set(), f"{name} changed, and its effect on tests is not recorded."
        old = subprocess.run(["git", "show", f"{cut}:{name}"], capture_output=True, text=True,
                             encoding="utf-8")
        if old.returncode or not path.is_file():
            return set(), f"{name} was added or removed."
        try:
            before, after = _functions(old.stdout), _functions(path.read_text("utf-8"))
        except (SyntaxError, ValueError):
            return set(), f"{name} cannot be parsed."
        if before[0] != after[0]:
            return set(), f"{name} changed outside function bodies."
        for (qualname, line, body), (_, _, now) in zip(before[1], after[1]):
            if body == now:
                continue
            key = (name, qualname, line)
            if key in unsafe:
                return set(), f"shared setup also reaches {name} {qualname}."
            if not recorded.get(key):
                return set(), f"no test is recorded for {name} {qualname}."
            ids.update(recorded[key])
    return ids, ""


def select(base: str) -> str:
    """Filter each shard by the map when valid, or by the pull request's path picks."""
    path, tag = os.environ.get(function_map.MAP_PATH_ENV), os.environ.get(function_map.MAP_TAG_ENV)
    reason = ""
    if not path or not tag:
        reason = "no release test map was downloaded."
    else:
        try:
            data = function_map.read(Path(path))
        except (OSError, ValueError, EOFError, zlib.error):
            data, reason = None, "the release test map cannot be read."
    if not reason:
        cut = data["commit"]
        tagged = _git("rev-parse", "--verify", "-q", f"refs/tags/{tag}^{{commit}}").strip()
        if tagged != cut or subprocess.run(["git", "merge-base", "--is-ancestor", cut, base],
                                           capture_output=True).returncode:
            reason = f"the release test map does not match release {tag} on this branch."
    if not reason:
        ids, reason = _changed(cut, data)
    if not reason:
        picked, _, shared, _ = selection.related(cut)
        reason = "shared test settings changed." if shared else ""
    if reason:
        print("Skipping function selection: " + reason, flush=True)
        return PLUGIN + "MAP_TESTS = None\n"
    changed = [name for name in _git("diff", "--no-renames", "--name-only", cut).splitlines()
               + _git("ls-files", "--others", "--exclude-standard").splitlines()
               if TEST_FILE.fullmatch(name)]
    print(f"Function selection from release {tag}: {len(ids)} recorded tests, "
          f"{len(data['mandatory'])} always-run tests and {len(picked)} test files.", flush=True)
    return PLUGIN + "".join(f"{key} = {value!r}\n" for key, value in dict(
        MAP_TESTS=set(data["tests"]), MAP_CHANGED=set(changed), MAP_FILES=set(picked),
        MAP_IDS=ids | set(data["mandatory"])).items())
