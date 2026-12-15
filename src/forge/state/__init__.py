"""Release function coverage, recorded only by the Forge source full run."""
import atexit
from collections import Counter, defaultdict
from contextlib import contextmanager
from functools import cache
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import threading
from typing import Any, NoReturn
from uuid import uuid4

ARTIFACT = "forge-function-map.json.gz"
MAP_PATH_ENV = "FORGE_FUNCTION_MAP_PATH"
MAP_TAG_ENV = "FORGE_FUNCTION_MAP_TAG"
SCHEMA = 1
_TRACE = "_FORGE_MAP_TRACE"
_NODE = "_FORGE_MAP_NODE"
_SHARED = "_FORGE_MAP_SHARED"


class Refused(Exception):
    """A refusal: the problem in one sentence, then the next command, unless the sentence ends
    with it."""

    def __init__(self, problem: str, next_step: str, code: int = 1,
                 entry: tuple[str, str] | None = None):  # the REFUSALS entry refuse() raised
        super().__init__(f"{problem}\nNext: {next_step}" if next_step else problem)
        self.code, self.entry = code, entry


def refuse(entry: tuple[str, str], code: int = 1, **values: Any) -> NoReturn:
    """Raise one entry of a module's REFUSALS table, filled in with values."""
    problem, next_step = entry
    def fill(text: str) -> str:
        # Findings and engine errors are literal text, not format templates.
        return re.sub(r"(?<!\{)\{(\w+)(![rsa])?(:[^{}]*)?\}(?!\})",
                      lambda m: m[0].format(**values) if m[1] in values else m[0], text)
    raise Refused(fill(problem), fill(next_step), code, entry)


class Recorder:
    def __init__(self, session):
        self.folder = Path(os.environ[_TRACE])
        self.meta = json.loads((self.folder / "run.json").read_text("utf-8"))
        self.file = self.folder / f"{os.getpid()}-{uuid4().hex}.jsonl"
        self.node = os.environ.get(_NODE)
        self.calls = defaultdict(set)
        self.verified = {}
        self.unsafe = set()
        self.mandatory = set()
        self.passed = set()
        self.children = Counter()
        self.shared = _SHARED in os.environ
        self.main = threading.get_ident()
        self.write("start", [session, self.node])
        sys.addaudithook(self.launch)
        sys.setprofile(self.profile)
        threading.setprofile(self.profile)
        atexit.register(self.finish)

    def write(self, kind, value):
        with self.file.open("a", encoding="utf-8") as out:
            out.write(json.dumps([self.meta["run"], self.meta["commit"], self.meta["group"],
                                  kind, value]) + "\n")

    @cache
    def identify(self, filename):
        filename = filename.replace("\\", "/")
        if "/forge/" not in filename or not filename.endswith(".py"):
            return None
        package = filename.rpartition("/forge/")[0] + "/forge/"
        return "src/forge/" + filename[len(package):]

    def matches(self, filename, path):
        try:
            return sha256(Path(filename).read_bytes()).hexdigest() == self.meta["sources"].get(path)
        except OSError:
            return False

    def profile(self, frame, event, arg):
        if event != "call":
            return
        package = frame.f_globals.get("__package__") or ""
        if package != "forge" and not package.startswith("forge."):
            return
        code = frame.f_code
        filename = code.co_filename
        path = self.identify(filename)
        if path is None:
            return
        if code.co_name == "<module>" or filename not in self.verified:
            self.verified[filename] = self.matches(filename, path)
        matches = self.verified[filename]
        key = path, code.co_qualname, code.co_firstlineno
        if not matches:
            if self.node:
                self.mandatory.add(self.node)
        elif self.node:
            self.calls[key].add(self.node)
        if matches and (not self.node or self.shared or threading.get_ident() != self.main):
            self.unsafe.add(key)

    def launch(self, event, args):
        if not self.node:
            return
        if event == "subprocess.Popen":
            executable, argv, _, env = args
            program = Path(os.fsdecode(executable)).stem.lower()
            words = [os.fsdecode(word) for word in argv] if isinstance(argv, (list, tuple)) else [str(argv)]
            direct = program == "forge" or (
                program.startswith("python") and any(Path(word).name == "forge" for word in words[1:2]))
            if direct and (env is None or env.get(_TRACE) == str(self.folder)):
                # A child can exit before importing Forge, including with a clean interpreter.
                self.children[self.node] += 1
            elif program in {"ps", "tasklist", "taskkill", "kill", "which", "uname", "df",
                             "sysctl", "xcrun", "sw_vers", "lsof"}:
                pass  # These tools never run Forge, whatever their environment.
            elif program.startswith("python") and words[1:] == ["-I", "-c", "pass"]:
                pass  # The test fixture's interpreter check runs no code.
            elif (env is not None and env.get(_TRACE) != str(self.folder)
                  or program not in {"git", "gh"}):
                self.mandatory.add(self.node)
        elif event in {"os.system", "os.exec", "os.posix_spawn", "os.fork", "os.forkpty"}:
            self.mandatory.add(self.node)

    def finish(self):
        sys.setprofile(None)
        threading.setprofile(None)
        self.write("finish", {
            "functions": [(*key, sorted(ids)) for key, ids in self.calls.items()],
            "unsafe": sorted(self.unsafe), "mandatory": sorted(self.mandatory),
            "passed": sorted(self.passed),
            "children": self.children,
        })

    @contextmanager
    def shared_fixture(self):
        was_shared = self.shared
        if not was_shared:
            self.shared = True
            os.environ[_SHARED] = "1"
        try:
            yield
        finally:
            if not was_shared:
                self.shared = False
                os.environ.pop(_SHARED, None)


_recorder = None


def start(*, session=False):
    global _recorder
    if _recorder is None and os.environ.get(_TRACE):
        # Imported before child CLI modules. A clean exit closes its process shard.
        _recorder = Recorder(session)
    return _recorder


def pytest_configure(config):
    import pytest

    record = start(session=True)

    class Hooks:
        @pytest.hookimpl(hookwrapper=True, tryfirst=True)
        def pytest_sessionstart(self, session):
            yield
            plugins = [name for name in os.environ.get("PYTEST_PLUGINS", "").split(",")
                       if name and name != "forge.function_map"]
            if plugins:
                os.environ["PYTEST_PLUGINS"] = ",".join(plugins)
            else:
                os.environ.pop("PYTEST_PLUGINS", None)

        @pytest.hookimpl(optionalhook=True)
        def pytest_xdist_node_collection_finished(self, node, ids):
            record.write("collection", ids)

        def pytest_collection_finish(self, session):
            record.write("collection", [item.nodeid for item in session.items])

        @pytest.hookimpl(hookwrapper=True, tryfirst=True)
        def pytest_runtest_protocol(self, item):
            record.node = os.environ[_NODE] = item.nodeid
            record.write("test-start", item.nodeid)
            try:
                yield
            finally:
                record.write("test-end", item.nodeid)
                record.node = None
                os.environ.pop(_NODE, None)

        @pytest.hookimpl(hookwrapper=True, tryfirst=True)
        def pytest_fixture_setup(self, fixturedef):
            if fixturedef.scope == "function":
                yield
            else:
                with record.shared_fixture():
                    yield

        @pytest.hookimpl(hookwrapper=True, tryfirst=True)
        def pytest_runtest_teardown(self):
            # A later test can inherit shared fixtures torn down by this test.
            with record.shared_fixture():
                yield

        def pytest_runtest_logreport(self, report):
            if report.when == "call" and report.passed and not hasattr(report, "wasxfail"):
                record.passed.add(report.nodeid)
            elif not report.passed:
                record.mandatory.add(report.nodeid)

    config.pluginmanager.register(Hooks())


def combine(commit: str, groups: int, folder: Path, output: Path):
    shards = sorted(folder.rglob("run.json"))
    tests, passed, mandatory, unsafe, reached = (set() for _ in range(5))
    expected, children = Counter(), Counter()
    functions = defaultdict(set)
    group_ids = set()
    identity = None
    for shard in shards:
        meta = json.loads(shard.read_text("utf-8"))
        group = meta["group"]
        current = (meta["run"], meta["commit"], meta["python"], meta["sources"])
        if (meta["commit"] != commit or meta["groups"] != groups or group in group_ids
                or identity is not None and identity != current
                or not (shard.parent / "passed").is_file()):
            raise ValueError("The full-run shards do not match the successful release run.")
        identity = current
        group_ids.add(group)
        has_session = False
        group_tests = set()
        incomplete_session = False
        paths = sorted(shard.parent.glob("*.jsonl"))
        if json.loads((shard.parent / "passed").read_text("utf-8")) != [p.name for p in paths]:
            raise ValueError(f"Group {group} is missing process traces.")
        for path in paths:
            node = None
            session = False
            finished = False
            running = set()
            # A timed-out process may leave a partial final line. Its start still owns a test.
            for raw in path.read_bytes().splitlines(keepends=True):
                if not raw.endswith(b"\n"):
                    break
                run, sha, owner, kind, row = json.loads(raw)
                if (run, sha, owner) != (meta["run"], commit, group):
                    raise ValueError("A process trace is from another release run.")
                if kind == "start":
                    session, node = row
                    continue
                if kind == "collection":
                    group_tests.update(row)
                    continue
                if kind == "test-start":
                    running.add(row)
                    continue
                if kind == "test-end":
                    running.discard(row)
                    continue
                finished = True
                has_session |= session
                if node:
                    children[node] += 1
                passed.update(row["passed"])
                mandatory.update(row["mandatory"])
                expected.update(row["children"])
                unsafe.update(tuple(key) for key in row["unsafe"])
                for source, name, line, ids in row["functions"]:
                    functions[source, name, line].update(ids)
                    reached.update(ids)
            if node and not finished:
                mandatory.add(node)
            if not finished and node is None:
                incomplete_session = True
            mandatory.update(running)
        if not has_session:
            raise ValueError(f"Group {group} has no completed pytest session.")
        if incomplete_session:
            mandatory.update(group_tests)
        tests.update(group_tests)
    if group_ids != set(range(1, groups + 1)) or not tests or identity is None:
        raise ValueError("The successful full run is missing shards or test inventory.")
    mandatory = tests & (mandatory | (tests - passed) | (tests - reached) | set(expected - children))
    data = dict(schema=SCHEMA, commit=commit, python=identity[2], tests=sorted(tests),
                functions=[(*key, sorted(ids & tests)) for key, ids in sorted(functions.items())],
                unsafe=sorted(unsafe), mandatory=sorted(mandatory))
    with gzip.open(output, "wt", encoding="utf-8") as stream:
        json.dump(data, stream, separators=(",", ":"))
    print(f"Recorded {len(tests)} tests, including {len(mandatory)} required in every selection.")


def read(path: Path) -> dict:
    """Read schema 1 or raise ValueError/OSError. Function keys match Python code objects."""
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        data = json.load(stream)

    def key(row):
        return (isinstance(row, list) and len(row) == 3
                and isinstance(row[0], str) and row[0].startswith("src/forge/")
                and isinstance(row[1], str) and type(row[2]) is int and row[2] > 0)

    def strings(rows):
        return isinstance(rows, list) and all(isinstance(value, str) for value in rows)

    if (not isinstance(data, dict) or data.get("schema") != SCHEMA
            or not re.fullmatch(r"[0-9a-f]{40}", str(data.get("commit")))
            or not re.fullmatch(r"\d+\.\d+\.\d+", str(data.get("python")))
            or not strings(data.get("tests")) or not data["tests"]
            or not strings(data.get("mandatory"))
            or not isinstance(data.get("unsafe"), list) or not all(map(key, data["unsafe"]))
            or not isinstance(data.get("functions"), list)):
        raise ValueError("Invalid Forge function map.")
    inventory = set(data["tests"])
    if not inventory.issuperset(data["mandatory"]) or any(
            not isinstance(row, list) or len(row) != 4 or not key(row[:3])
            or not strings(row[3]) or not inventory.issuperset(row[3]) for row in data["functions"]):
        raise ValueError("Invalid Forge function map records.")
    return data
