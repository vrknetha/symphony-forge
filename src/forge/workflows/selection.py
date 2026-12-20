"""Shared test selection inputs, runner helpers, and result formats."""
import ast
import json
import os
import re
import shlex
import subprocess
import tomllib
from pathlib import Path

from forge import docskip
from forge.workflows import repo_runtime as repo
from forge.workflows import quicktest, resources

WORKFLOW_PATH = ".github/workflows/forge.yml"
REVIEW_WORKFLOW_PATH = ".github/workflows/forge-review.yml"


def git_files(command: str, *args: str) -> list[str]:
    return subprocess.run(["git", command, "-z", *args], check=True, capture_output=True,
                          text=True).stdout.split("\0")[:-1]


def source_root(path: Path) -> Path:
    """The nearest folder above the file that holds a Python project file, else the repo root."""
    return next((folder for folder in path.parents if folder != Path(".") and any(
        (folder / name).is_file() for name in ("pyproject.toml", "setup.py", "setup.cfg"))),
        Path("."))


def module_parts(path: Path) -> list[str]:
    parts = list(path.with_suffix("").parts)
    return parts[1:] if len(parts) > 1 and parts[0] == "src" else parts


def _module_name(path: Path, root: Path = Path(".")) -> str:
    rel = path.relative_to(root) if root != Path(".") else path
    parts = module_parts(rel)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _shim_target(path: Path, root: Path) -> str | None:
    """Return the canonical module a compatibility shim forwards to, if any."""
    try:
        text = path.read_text("utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    has_sys = "sys.modules[__name__]" in text
    if not has_sys and '"""Compatibility' not in text:
        return None
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    prefix = module_parts(path.relative_to(root) if root != Path(".") else path)[:-1]

    def imported_names(node: ast.AST) -> dict[str, str]:
        found: dict[str, str] = {}
        if isinstance(node, ast.ImportFrom):
            base = (prefix[:-node.level + 1] if node.level > 1 else prefix) if node.level else []
            pkg = ".".join(base + ([node.module] if node.module else []))
            for alias in node.names:
                found[alias.asname or alias.name] = f"{pkg}.{alias.name}" if pkg else alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                found[alias.asname or alias.name] = alias.name
        return found

    if has_sys:
        aliases: dict[str, str] = {}
        for node in ast.walk(tree):
            aliases.update(imported_names(node))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name):
                if any(isinstance(t, ast.Subscript)
                       and isinstance(t.value, ast.Attribute)
                       and isinstance(t.value.value, ast.Name)
                       and t.value.value.id == "sys"
                       and t.value.attr == "modules"
                       and isinstance(t.slice, ast.Name)
                       and t.slice.id == "__name__"
                       for t in node.targets):
                    return aliases.get(node.value.id)
    doc = ast.get_docstring(tree) or ""
    if doc.startswith("Compatibility"):
        for node in tree.body:
            for target in imported_names(node).values():
                if target.rsplit(".", 1)[-1] == path.stem:
                    return target
    return None


XDIST = re.compile(r'''(?:^|[\s"'=])(?:-n(?:\s|\d|auto|logical)|--numprocesses(?:=|\s))''')


def node_worker_environment(environment: dict[str, str], folder: str) -> None:
    """Enforce the allocation when a Node runner starts, including inside package scripts."""
    # Replacement workers can start after an upgrade removes this installation.
    helper = Path(folder) / "node_workers.cjs"
    helper.write_bytes((resources.PACKAGE / "node_workers.cjs").read_bytes())
    reporter = Path(folder) / "node_vitest_reporter.mjs"
    preload = "--require " + json.dumps(helper.as_posix(), ensure_ascii=False)
    if environment.get("FORGE_CASE_CAPTURE") == "1" or environment.get("FORGE_NOTE_PROOF_RESULTS") == "1":
        try:
            supports_import = subprocess.run(
                ["node", "--import=data:text/javascript,", "--version"], env=environment,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            supports_import = False
        if supports_import:
            reporter.write_bytes((resources.PACKAGE / "node_vitest_reporter.mjs").read_bytes())
            preload += " --import " + json.dumps(reporter.resolve().as_uri(), ensure_ascii=False)
    options = environment.get("NODE_OPTIONS", "")
    if preload not in options:
        environment["NODE_OPTIONS"] = f"{options} {preload}".strip()


def node_worker_budget(command: str, workers: str) -> str:
    """Add missing direct runner caps; the Node preload bounds explicit and scripted caps."""
    segment = re.compile(r'''(?:[^;&|<>()"']|"[^"]*"|'[^']*')+''')
    replacements = []
    for part in segment.finditer(command):
        text = part.group().rstrip()
        try:
            words = shlex.split(text)
        except ValueError:
            continue  # Leave shell constructs we cannot identify to their runner.
        index = 0
        if words[:1] == ["npx"]:
            index = 2 if words[1:2] == ["--no-install"] else 1
        elif words[:2] in (["npm", "exec"], ["pnpm", "exec"], ["yarn", "exec"]):
            index = quicktest._npm_runner_index(words) if words[0] == "npm" else 2
        name = words[index].replace("\\", "/").rsplit("/", 1)[-1] if index < len(words) else ""
        name = name.removesuffix(".cmd").removesuffix(".exe")
        if name not in {"vitest", "jest"}:
            continue
        if any(arg.split("=", 1)[0] in {"--maxWorkers", "--runInBand", "-i"}
               for arg in words[index + 1:]):
            continue
        if words[:2] == ["npm", "exec"] and "--" not in words[:index]:
            tokens = list(re.finditer(r'''(?:[^\s"']+|"[^"]*"|'[^']*')+''', text))
            start = tokens[index].start()
            text = text[:start] + "-- " + text[start:]
        text += f" --maxWorkers={workers}"
        replacements.append((part.start(), part.start() + len(part.group().rstrip()), text))
    for start, end, text in reversed(replacements):
        command = command[:start] + text + command[end:]
    return command


def mentions(file: Path, module: str, module_path: Path) -> bool:
    text = file.read_text("utf-8")
    # A bare word is not a module reference; qualified paths and imports are.
    path = module_path.as_posix().removeprefix("src/")
    package = module_path.name == "__init__.py"

    def imports(name: str) -> bool:
        # An import of anything below a package runs its __init__.py.
        return name == module or (package and name.startswith(module + "."))

    if "." in module and re.search(r"(?<![\w.])" + re.escape(module) + r"(?![\w])", text):
        return True
    if re.search(r"(?<![\w/])(?:src/)?" + re.escape(path) + r"(?![\w])", text):
        return True
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return False  # pytest reports syntax errors in selected files.
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(imports(alias.name) for alias in node.names):
            return True
        if isinstance(node, ast.ImportFrom):
            prefix = module_parts(file)[:-node.level] if node.level else []
            imported = ".".join(prefix + ([node.module] if node.module else []))
            if imports(imported) or any(imports(f"{imported}.{alias.name}")
                                        for alias in node.names):
                return True
    return False


def manifest_test_inputs_unchanged(path: Path, base: str) -> bool:
    """Fail closed unless only explicitly harmless TOML statements changed."""
    build = {("tool", "hatch", "build"), ("tool", "hatch", "build", "targets", "wheel"),
             ("tool", "hatch", "build", "targets", "sdist")}
    snapshots = []
    try:
        for ref in (base, None):
            if ref is None:
                text = path.read_text("utf-8") if path.is_file() else ""
            else:
                shown = subprocess.run(["git", "show", f"{ref}:{path.as_posix()}"],
                                       capture_output=True, text=True)
                text = shown.stdout if shown.returncode == 0 else ""
            tomllib.loads(text)
            section, statement, remaining = (), "", []
            for line in text.splitlines(keepends=True):
                statement += line
                try:
                    value = tomllib.loads(statement)
                except tomllib.TOMLDecodeError:
                    continue  # Consume multiline values before recognizing headers or keys.
                if statement.lstrip().startswith("["):
                    header = re.fullmatch(r"\s*\[([\w.-]+)\]\s*(?:#.*)?", statement.strip())
                    section = tuple(header[1].split(".")) if header else ()
                    safe = section == ("project",) or section in build or (
                        section[:-1] in build and section[-1:] == ("force-include",))
                else:
                    key, item = next(iter(value.items())) if len(value) == 1 else ("", None)
                    safe = (section == ("project",) and key in {"version", "description"}
                            and isinstance(item, str))
                    if section in build:
                        safe = (key in {"include", "exclude"} and isinstance(item, list)
                                and all(isinstance(entry, str) for entry in item)) or (
                            key == "force-include" and isinstance(item, dict)
                            and all(isinstance(entry, str) for entry in item.values()))
                    elif section[:-1] in build and section[-1:] == ("force-include",):
                        safe = len(value) == 1 and isinstance(item, str)
                if not safe:
                    # Preserve both text and table context: deleting a safe header may move an unsafe key.
                    remaining.append((section, statement))
                statement = ""
            if statement:
                return False
            snapshots.append(remaining)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    return snapshots[0] == snapshots[1]


def own_version_only(path: Path, base: str) -> bool:
    """Compare the base and current locks, ignoring only an identified root package's version."""
    snapshots = []
    try:
        for ref in (base, None):
            def read(name: str):
                text = (path.with_name(name).read_text("utf-8") if ref is None else
                        subprocess.run(["git", "show", f"{ref}:{path.with_name(name).as_posix()}"],
                                       check=True, capture_output=True, text=True).stdout)
                return json.loads(text) if name.endswith(".json") or name == "Pipfile.lock" else tomllib.loads(text)

            lock = read(path.name)
            if path.name == "package-lock.json":
                name = read("package.json")["name"]
                if lock["name"] != name:
                    return False
                entries = [lock]
                if "packages" in lock:
                    root = lock["packages"][""]
                    if root.get("name", name) != name:
                        return False
                    entries.append(root)
            else:
                manifest = read("pyproject.toml")
                name = (manifest.get("project") or manifest["tool"]["poetry"])["name"]
                normalize = lambda value: re.sub(r"[-_.]+", "-", value).lower()
                if path.name == "Pipfile.lock":
                    entries = [entry for group in ("default", "develop")
                               for key, entry in lock.get(group, {}).items()
                               if normalize(key) == normalize(name)
                               and entry.get("path") == "." and entry.get("editable") is True]
                else:
                    entries = [entry for entry in lock["package"]
                               if normalize(entry["name"]) == normalize(name)
                               and (entry.get("source") in ({"editable": "."}, {"virtual": "."})
                                    if path.name == "uv.lock" else
                                    entry.get("source", {}).get("type") == "directory"
                                    and entry["source"].get("url") == ".")]
            if not entries:
                return False
            for entry in entries:
                if not isinstance(entry.get("version"), str):
                    return False
                entry["version"] = None
            snapshots.append(lock)
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError, AttributeError):
        return False  # Missing or unrecognized inputs must retain the full-suite fallback.
    return snapshots[0] == snapshots[1]


def related(base: str, *, small: bool = False, round_files: list[str] | None = None
            ) -> tuple[list[str], list[str], bool, list[str]]:
    """The selected test files, all test files, whether shared inputs changed (all selected), and
    the changed sources no test file names."""
    changed = round_files
    if changed is None:
        changed = (git_files("diff", "--no-renames", "--name-only", base)
                   + git_files("ls-files", "--others", "--exclude-standard"))
    files = git_files("ls-files", "--cached", "--others", "--exclude-standard")
    tests = [Path(name) for name in files
             if (Path(name).name.startswith("test_") or Path(name).name.endswith("_test.py"))
             and name.endswith(".py") and Path(name).is_file()]
    if (round_files is None and os.environ.get("GITHUB_EVENT_NAME") != "merge_group"
            and repo.test_place(tomllib.loads(Path("forge.toml").read_text("utf-8"))) == "ci"):
        # Main's tests can reach PR sources through unchanged adapters. Keep those
        # tests without treating main's source changes as part of this PR.
        for merge in repo.git("rev-list", "--merges", f"{base}..HEAD").splitlines():
            changed += [name for name in git_files("diff", "--no-renames", "--name-only",
                                                   f"{merge}^1", "HEAD")
                        if Path(name) in tests or Path(name).name == "conftest.py"
                        or any(part in {"tests", "test", "__tests__", "spec"}
                               for part in Path(name).parts)]
    readers = tests + [Path(name) for name in files
                       if Path(name).name == "conftest.py" and Path(name).is_file()]
    workflows = {WORKFLOW_PATH, REVIEW_WORKFLOW_PATH}
    workflow_readers = set()
    if (workflows | {"src/forge/prcheck.py", "src/forge/workflows/prcheck.py"}).intersection(changed):
        # A job can move between the two workflows that the generator writes together.
        for path in readers:
            source = path.read_text("utf-8-sig")
            # GitHub API fixtures also name workflows. Require a file path or directory read.
            if (docskip.reads_file_relative(source, workflows)
                    or re.search(r'''\b(?:Path|open)\(\s*f?["']\.github/workflows(?=[/"'])''', source)
                    or re.search(r'''["']\.github["']\s*\)?\s*/\s*["']workflows["']''', source)):
                workflow_readers.add(path)
    guide_readers = quicktest.guide_readers(files, tests, changed, source_root)
    everything = [path.as_posix() for path in tests]
    if small:
        workflow_readers = docskip.test_readers(readers, workflow_readers, source_root) if workflow_readers else set()
        return [path.as_posix() for path in tests
                if path.as_posix() in changed or path in workflow_readers or path in guide_readers], everything, False, []
    fixtures = [Path(name).parent for name in changed if Path(name).name == "conftest.py"]
    shared_names = [name for name in changed
              if name == "conftest.py"
              or Path(name).name in {"pyproject.toml", "Pipfile", "package-lock.json"}
              or Path(name).name.endswith(".lock")
              or re.fullmatch(r"requirements.*\.txt|pylock.*\.toml", Path(name).name)]
    shared = [Path(name) for name in shared_names if (
           not manifest_test_inputs_unchanged(Path(name), base)
           if Path(name).name == "pyproject.toml" else
           Path(name).name not in {"uv.lock", "poetry.lock", "Pipfile.lock", "package-lock.json"}
           or not own_version_only(Path(name), base))]
    shared_changed = any(path.parent == Path(".") for path in shared)
    modules = []
    shim_cache: dict[tuple[Path, Path], dict[str, list[tuple[str, Path]]]] = {}
    for name in changed:
        path = Path(name)
        if path.suffix != ".py" or path in tests or path.name.startswith("test_"):
            continue
        root = source_root(path)
        for base_root in (Path("."), *([root] if root != Path(".") else [])):
            # Tests in a nested app import modules below its own root.
            module = _module_name(path, base_root)
            if not module:
                continue
            modules.append((module, path, base_root, path))
            parent_pkg = path.parent.parent
            if parent_pkg != path.parent and parent_pkg.is_relative_to(base_root):
                key = (parent_pkg, base_root)
                if key not in shim_cache:
                    mapping: dict[str, list[tuple[str, Path]]] = {}
                    if parent_pkg.is_dir():
                        for candidate in sorted(parent_pkg.glob("*.py")):
                            if candidate.name == "__init__.py" or not candidate.is_file():
                                continue
                            target = _shim_target(candidate, base_root)
                            alias_module = _module_name(candidate, base_root) if target else ""
                            if target and alias_module:
                                mapping.setdefault(target, []).append((alias_module, candidate))
                    shim_cache[key] = mapping
                for alias_module, alias_path in shim_cache[key].get(module, ()):
                    modules.append((alias_module, alias_path, base_root, path))

    def hits(test: Path, module: str, source: Path, root: Path) -> bool:
        if not test.is_relative_to(root):
            return False
        if mentions(test, module, source):
            return True
        # pytest also exposes the test's folder and test roots for bare imports.
        folders = [test.parent, *(folder for folder in source.parents
                                  if folder != test.parent and
                                  any(part in {"tests", "test"} for part in folder.parts))]
        for folder in folders:
            if source.is_relative_to(folder):
                parts = list(source.relative_to(folder).with_suffix("").parts)
                if parts[-1] == "__init__":
                    parts.pop()
                if parts and mentions(test, ".".join(parts), source):
                    return True
        return False

    found = {owner for module, match_path, root, owner in modules
             if any(hits(path, module, match_path, root) for path in tests)}
    missed = list(dict.fromkeys(owner.as_posix() for _, _, _, owner in modules
                                if owner not in found))
    if shared_changed:
        return everything, everything, True, missed
    picked = {path for path in tests
                      if path.as_posix() in changed
                      or any(path.is_relative_to(folder) for folder in fixtures)
                      or any(path.is_relative_to(source.parent) or mentions(path, "", source)
                             for source in shared)
                      or any(hits(path, module, match_path, root) for module, match_path, root, _ in modules)}
    picked |= workflow_readers
    inputs = {name for name in changed if Path(name).suffix != ".py"}
    added = set(git_files("diff", "--no-renames", "--name-only", "--diff-filter=A", base)
                + git_files("ls-files", "--others", "--exclude-standard"))
    if round_files is not None:
        added.intersection_update(round_files)
    input_readers = {path for path in readers
                     if docskip.reads_file_relative(path.read_text("utf-8-sig"), inputs, added)}
    input_conftests = {path for path in input_readers if path.name == "conftest.py"}
    picked = docskip.test_readers(readers, picked | input_conftests, source_root) | guide_readers  # Names match inside one app only.
    if input_readers:
        # Unchanged readers of non-Python inputs expand one hop so shared test servers
        # pull in their callers without walking unrelated helper imports across the suite.
        names = [(path.stem, source_root(path)) for path in input_readers]
        picked |= input_readers
        for path in readers:
            if path in picked:
                continue
            targets = [name for name, folder in names if path.is_relative_to(folder)]
            if targets:
                text = path.read_text("utf-8-sig")
                if any(name in text for name in targets):
                    picked.add(path)
                    if path.name == "conftest.py":
                        picked.update(test for test in tests if test.is_relative_to(path.parent))
    return sorted(path.as_posix() for path in picked if path in tests), everything, False, missed


WORKER_REPORT = """
def report_workers(config):
    import subprocess, sys
    if hasattr(config, "workerinput"):
        return
    # xdist has resolved auto, fixed counts and maxprocesses into its worker list.
    workers = len(getattr(config.option, "tx", []) or []) if getattr(config.option, "dist", "no") != "no" else 1
    print("Test selection: %s workers." % (workers or 1), flush=True)
    if os.environ.get("GITHUB_ACTIONS") == "true" and sys.platform == "linux":
        print("Runner cores (nproc): " + subprocess.check_output(["nproc"], text=True).strip(), flush=True)
"""


SELECTION = """import os, pathlib, pytest, re
""" + WORKER_REPORT + """
IGNORE, PICKED, ALWAYS, REQUIRED, TASKS, FILES = {}, {}, {}, {}, {}, {}
RAN, ROOT = set(), []
def pytest_sessionstart(session):
    if not session.config.pluginmanager.hasplugin("_forge_test_results"):
        report_workers(session.config)
def pytest_configure(config):
    config.option.ignore = (config.option.ignore or []) + IGNORE
    ROOT.append(pathlib.Path(str(config.rootdir)))
    config.args = [*config.args, *FILES]  # beside the command's own test paths, never instead of them
def name(nodeid):  # relative to the repo, as forge.toml names it, whatever pytest's rootdir
    file, _, rest = nodeid.partition("::")
    root = os.environ.get("FORGE_TEST_REPO", os.curdir)
    return pathlib.Path(os.path.relpath(ROOT[0] / file, root)).as_posix() + ("::" + rest if rest else "")
def runs(nodeid, entry):
    return nodeid == entry or nodeid.startswith((entry + "::", entry + "["))
def task_runs(nodeid, entry):
    return re.match(re.escape(entry) + r"(?=$|_|::|\\[)", nodeid) is not None
def pytest_collection_modifyitems(config, items):
    if PICKED is None or not (ALWAYS or TASKS):
        return
    filter_items(config, items, PICKED, ())
def filter_items(config, items, files, ids):
    def kept(item):
        nodeid = name(item.nodeid)
        return (nodeid in ids or nodeid.split("::")[0] in files
                or any(runs(nodeid, entry) for entry in ALWAYS)
                or any(task_runs(nodeid, entry) for entry in TASKS))
    dropped = [item for item in items if not kept(item)]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = [item for item in items if kept(item)]
def pytest_runtest_logreport(report):
    if report.when == "call":
        RAN.add(name(report.nodeid))
def pytest_sessionfinish(session):
    if hasattr(session.config, "workerinput"):
        return  # the controller sees every worker's reports
    # ponytail: grouped runs cannot report entries removed by marks or -k; pytest still
    # rejects missing files and nodes. One-group runs retain the ran-no-test check.
    if int(os.environ.get("FORGE_GROUPS", "1")) > 1:
        return
    for entry in REQUIRED:
        if not any(runs(nodeid, entry) for nodeid in
                   RAN | set(getattr(session.config, "_forge_prior_passed", []))):
            print("\\nforge.toml's always_test names " + entry
                  + ", which ran no test; fix or remove it in forge.toml.", flush=True)
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
"""


RESULTS_HEADER = "# forge test results\n"
INVOCATION_HEADER = "# forge pytest invocation "
RETRY_HEADER = "# forge pytest retry\n"
RETRY_STEP = "# forge pytest retry invocation\n"
RESULTS = """import json, os, pathlib, pytest, re
""" + WORKER_REPORT + """
FILE, ROOT = [], []
COLLECTED = []
FAILED, PASSED = set(), set()
PRODUCT_FAILURES = set()
CRASHED, CRASH_ITEMS, FINISHED = set(), set(), set()
INVOCATION_HEADER = """ + repr(INVOCATION_HEADER) + """
RETRY_HEADER = """ + repr(RETRY_HEADER) + """
RETRY_STEP = """ + repr(RETRY_STEP) + """
@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    retry = os.environ.pop("FORGE_RETRY_FILES", None)
    if retry:
        before, _, after = pathlib.Path(retry).read_text("utf-8").partition(RETRY_HEADER)
        previous = [json.loads(line[len(INVOCATION_HEADER):]) for line in before.splitlines()
                    if line.startswith(INVOCATION_HEADER)]
        index = after.count(RETRY_STEP)
        with pathlib.Path(retry).open("a", encoding="utf-8") as results:
            results.write(RETRY_STEP)
        # Replay the executed prefix in order. Later commands retain their original scope.
        if index < len(previous):
            previous = previous[index]
            if not previous["files"]:
                pytest.exit("Close keeps this pytest command's earlier result.", returncode=previous["exit"])
            config.args = previous["files"]
            config.option.file_or_dir = config.args
            if not previous.get("interrupted"):
                config.option.splits = config.option.group = None
                # Xdist workers reconstruct the original CLI args, losing this file selection.
                # A lost worker instead replays the original invocation in workers.
                config.option.dist = "no"
            config._forge_prior_passed = previous["passed"]
    path = os.environ.pop("FORGE_TEST_RESULTS", None)
    if path and not hasattr(config, "workerinput"):
        FILE.append(pathlib.Path(path))
        with FILE[0].open("a", encoding="utf-8") as results:  # close emptied it before the command
            results.write(""" + repr(RESULTS_HEADER) + """)
    ROOT.append(pathlib.Path(str(config.rootdir)))
@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_sessionstart(session):
    report_workers(session.config)
    yield  # xdist starts workers with this plugin before we clear it for child tests.
    plugins = ",".join(name for name in os.environ.pop("PYTEST_PLUGINS", "").split(",")
                       if name.strip() not in ("", "_forge_test_results"))
    os.environ.update({"PYTEST_PLUGINS": plugins} if plugins else {})
@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(items):
    # This hook registers before split's configure-time hook. Among trylast
    # hooks, earlier registration runs first, after normal -k/-m deselection.
    COLLECTED.append(len(items))
@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node):
    if not hasattr(node, "workeroutput"):
        CRASHED.add(node)
    COLLECTED.append(getattr(node, "workeroutput", {}).get("forge_collected", 0))
def pytest_runtest_logreport(report):
    if report.when == "???":
        CRASH_ITEMS.add(report.nodeid)
    if not FILE or report.outcome == "rerun" or report.when != "call" and report.passed:
        return
    slow = False
    FINISHED.add(report.nodeid)
    if report.failed and report.when != "???":
        message = getattr(getattr(report.longrepr, "reprcrash", None), "message", "")
        slow = report.when == "call" and bool(re.fullmatch(
                r"Failed: Timeout (?:>[^\\s]+s|\\(>[^\\s]+s\\) from pytest-timeout\\.)", message))
        if not slow:
            PRODUCT_FAILURES.add(report.nodeid)
    if report.when == "call":
        outcome = (("xfail" if report.skipped else "xpass") if hasattr(report, "wasxfail")
                   else report.outcome)
    else:
        outcome = "skipped" if report.skipped else "error"
    _write_result(outcome, report.nodeid, slow)
def pytest_collectreport(report):
    if FILE and report.failed:
        PRODUCT_FAILURES.add(report.nodeid)
        _write_result("error", report.nodeid)
def _write_result(outcome, nodeid, slow=False):
    file, _, rest = nodeid.partition("::")
    if outcome in ("failed", "error"):
        FAILED.add((ROOT[0] / file).resolve().as_posix())
    root = os.environ.get("FORGE_TEST_REPO", os.curdir)
    nodeid = pathlib.Path(os.path.relpath(ROOT[0] / file, root)).as_posix() + ("::" + rest if rest else "")
    if outcome == "passed":
        PASSED.add(nodeid)
    with FILE[0].open("a", encoding="utf-8") as results:
        results.write(outcome + " " + nodeid + "\\n")
        if slow:
            results.write("# timeout " + nodeid + "\\n")
@pytest.hookimpl(hookwrapper=True)
def pytest_sessionfinish(session):
    yield  # Capture the final status, including always_test validation.
    if CRASHED and (not FINISHED or len(FINISHED) < session.testscollected) and not session.exitstatus:
        print("A parallel test process died before all tests reported a result.", flush=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    if hasattr(session.config, "workeroutput"):
        session.config.workeroutput["forge_collected"] = sum(COLLECTED)
    if FILE:
        for nodeid in CRASH_ITEMS - FINISHED:
            _write_result("error", nodeid)
        invocation = dict(files=list(session.config.args) if CRASHED else sorted(FAILED),
                          passed=sorted(PASSED), exit=int(session.exitstatus),
                          splits=session.config.getoption("splits", 1) or 1,
                          collected=sum(COLLECTED), interrupted=bool(CRASHED),
                          product_failure=bool(PRODUCT_FAILURES))
        with FILE[0].open("a", encoding="utf-8") as results:
            results.write(INVOCATION_HEADER + json.dumps(invocation) + "\\n")
"""


def vitest_failures(lines):
    """Read Vitest's failure groups, including pnpm's streamed package prefixes."""
    cases, pending = {}, []
    for line in lines:
        line = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
        # A bare multi-word error (Unknown Error) is not a package/script prefix.
        if not re.match(r"(?:\w+ )*\w*Error:", line):
            line = re.sub(r"^\S+\s+\S+:\s*", "", line)
        header = re.match(r"(?:FAIL\s+|×\s+)(.+)", line)
        if header:
            pending.append(header[1])
            cases.setdefault(header[1], "")
        elif pending:
            error = re.match(r"(?:(?:\w+ )*\w*Error:.*|→\s*(.+))", line)
            if error:
                for name in pending:
                    if not cases[name]:
                        cases[name] = error[1] or error[0]
                pending.clear()
    return {name + (f" - {error}" if error else "") for name, error in cases.items()}


TEST_LOG_LIMIT = 4 * 1024 * 1024
