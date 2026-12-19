"""Pick related tests in Forge; run pytest in the client's own environment."""
import ast
import codecs
import configparser
import io
import json
import os
import re
import shlex
import subprocess
import tempfile
import threading
import time
import tomllib
from pathlib import Path

from forge import docskip, init, machine, proof, quicktest, repo

COMMANDS = [{"words": "test", "run": "test", "changes_state": False,
             "args": [(("--pytest",), {"dest": "base", "metavar": "BASE"}),
                      (("--round",), {"metavar": "BASE"}),
                      (("--handback",), {"action": "store_true"}),
                      (("--full",), {"action": "store_true"}),
                      (("--change",), {"action": "store_true"})], "position": 35,
             "help": "Run tests in the machine test lane; --change selects related tests and checks",
             "listing": "| `forge test` | Run fast_test (else test) in the machine test lane; `--round <base>` checks the committed round for up to 120 seconds; `--handback` checks committed proof, UI rules and standalone lint; `--change` runs the change's related tests and checks; `--pytest <base>` picks related pytest tests. |"}]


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


def pytest_options(arguments: list[str]) -> str:
    options = os.environ.get("PYTEST_ADDOPTS", "")
    names = ["pytest.ini", ".pytest.ini", "tox.ini", "setup.cfg",
             "pyproject.toml", "pytest.toml", ".pytest.toml"]
    names += [arguments[index + 1] for index, value in enumerate(arguments[:-1])
              if value in {"-c", "--config-file"}]
    names += [value.split("=", 1)[1] for value in arguments if value.startswith("--config-file=")]
    for name in names:
        if not Path(name).is_file():
            continue
        if Path(name).suffix == ".toml":
            try:
                config = tomllib.loads(Path(name).read_text("utf-8"))
            except tomllib.TOMLDecodeError:
                continue  # Let pytest report an invalid config if it uses this file.
            section = config.get("tool", {}).get("pytest", {}) if Path(name).name == "pyproject.toml" else config.get("pytest", {})
            value = section.get("ini_options", section).get("addopts", "")
            options += " " + (" ".join(value) if isinstance(value, list) else value)
        else:
            config = configparser.ConfigParser(interpolation=None)
            config.read(name, encoding="utf-8")
            section = "tool:pytest" if Path(name).suffix == ".cfg" else "pytest"
            options += " " + config.get(section, "addopts", fallback="")
    return options


XDIST = re.compile(r'''(?:^|[\s"'=])(?:-n(?:\s|\d|auto|logical)|--numprocesses(?:=|\s))''')


def node_worker_environment(environment: dict[str, str], folder: str) -> None:
    """Enforce the allocation when a Node runner starts, including inside package scripts."""
    # Replacement workers can start after an upgrade removes this installation.
    helper = Path(folder) / "node_workers.cjs"
    helper.write_bytes(Path(__file__).with_name("node_workers.cjs").read_bytes())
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
            reporter.write_bytes(Path(__file__).with_name("node_vitest_reporter.mjs").read_bytes())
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


def narrow_command(command: str, excluded: list[str], workers: str, always: list[str], *,
                   launchers: bool = True) -> str:
    command = node_worker_budget(command, workers)
    # Preserve the shell's setup and quoting; alter only pytest's argument tokens.
    paths = {Path(path).resolve() for path in excluded}
    tokens = list(re.finditer(r'''(?:[^\s"';&|<>]+|"[^"]*"|'[^']*')+|[;&|<>]+''', command))
    pytest_tokens = [index for index, token in enumerate(tokens)
                     if Path(token.group().strip("\"'")).name in {"pytest", "pytest.exe"}]
    if not launchers and not pytest_tokens:
        return command
    replacements = []
    for token in tokens:
        value = token.group().strip("\"'")
        if Path(value.split("::", 1)[0]).resolve() in paths:
            replacements.append((token.start(), token.end(), ""))
    options = ["-p", "_forge_pytest_selection"] if launchers or excluded or always else []
    configured = command + " " + pytest_options([token.group().strip("\"'") for token in tokens])
    if XDIST.search(configured):
        caps = [int(cap) for cap in re.findall(r'''(?:^|[\s"'=])--maxprocesses(?:=|\s+)["']?(\d+)''', configured)
                if int(cap) > 0]
        options.append("--maxprocesses=" + str(min([int(workers), *caps])))
    options += always  # forge.toml's always_test, whatever roots the command names
    # CLI options win over ini and PYTEST_ADDOPTS, including fixed xdist counts.
    additions = (subprocess.list2cmdline(options) if os.name == "nt" else shlex.join(options))
    for index in pytest_tokens:
        end = next((part.start() for part in tokens[index + 1:]
                    if part.group()[0] in ";&|<>"), len(command))
        replacements.append((end, end, " " + additions + " "))
    if not pytest_tokens:
        # A test launcher must forward its arguments to pytest, just as for a full run.
        command += " " + additions
    for start, end, value in sorted(replacements, reverse=True):
        command = command[:start] + value + command[end:]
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


def skip_browser(top: Path, command: str) -> str:
    """On Windows a builder's own run leaves out separate browser-test steps and says so once."""
    # FORGE_OS lets a test pick the platform; ponytail: no user-facing setting.
    if (os.environ.get("FORGE_OS", os.name) != "nt" or command == init.NODE_TEST
            or any(match["operator"] != "&&" for match in quicktest._operators(command))):
        return command
    parts = quicktest.test_parts(top, command)
    skipped = [part for kind, part, _ in parts if kind == "browser"]
    if not skipped:
        return command
    if not os.environ.get("FORGE_BROWSER_SKIPPED"):
        os.environ["FORGE_BROWSER_SKIPPED"] = "1"
        print(f"On Windows this run skips the browser tests ({', '.join(skipped)}). The pull request check, "
              "the final check and the full test run still run them.", flush=True)
    return " && ".join(part for kind, part, _ in parts if kind != "browser") or "exit 0"


def close_tests(base: str) -> int:
    """Use supported runners' selection; leave other commands unchanged."""
    command = repo.grouped(Path.cwd(), repo.config(Path.cwd())["test"])
    if os.environ.get("FORGE_WORKER_TESTS") == "1":
        command = skip_browser(Path.cwd(), command)
    parts = quicktest.test_parts(Path.cwd(), command)
    package = Path("package.json")
    if command == init.NODE_TEST:
        if not package.is_file():
            return 0
        command = " && ".join(part for _, part, _ in parts)
    command = node_worker_budget(command, machine.test_cpus())
    parts = quicktest.test_parts(Path.cwd(), command)
    scripts = json.loads(package.read_text("utf-8")).get("scripts", {}) if package.is_file() else {}
    # Compound scripts forward npm arguments to the last command, not every runner.
    if not parts or re.search(r"[;|]", command) or any(re.search(r"&&|[;|]", scripts[script])
            for kind, part, _ in parts if kind in ("vitest", "jest")
            for script in scripts if re.search(r"\b" + re.escape(script) + r"\b", part)):
        return subprocess.run(command, shell=True).returncode
    if not any(kind in ("vitest", "jest") for kind, _, _ in parts):
        if any(kind == "python" for kind, _, _ in parts):
            return pytest_tests(base, command)
        return subprocess.run(command, shell=True).returncode
    for kind, part, passthrough in parts:
        if kind == "python":
            status = pytest_tests(base, part)
        else:
            if kind == "jest" or (kind == "vitest" and os.environ.get("FORGE_NOTE_PROOF_RESULTS") != "1"):
                words = shlex.split(part)
                if words[:2] == ["npm", "exec"] and "--" not in words:
                    tokens = list(re.finditer(r'''(?:[^\s"']+|"[^"]*"|'[^']*')+''', part))
                    start = tokens[quicktest._npm_runner_index(words)].start()
                    part = part[:start] + "-- " + part[start:]
                changed = "--changed" if kind == "vitest" else "--changedSince"
                argument = subprocess.list2cmdline([base]) if os.name == "nt" else shlex.quote(base)
                part += f"{passthrough} {changed} {argument} --passWithNoTests"
            status = subprocess.run(part, shell=True).returncode
        if status:
            return status
    return 0


def test(args) -> int:
    if args.handback:
        from forge import roundtest

        if args.full or args.change or args.base is not None or args.round is not None:
            raise repo.Refused("Run forge test --handback on its own.", "")
        return roundtest.handback()
    if args.round is not None:
        from forge import roundtest

        if args.full or args.change or args.base is not None:
            raise repo.Refused("Run forge test --round BASE on its own.", "")
        return roundtest.run(args.round)
    if args.full:
        from forge import fullrun

        return fullrun.run(repo.root())
    if args.base is None:
        from forge import review
        top = repo.root()
        cfg = repo.config(top)
        place = repo.test_place(cfg)
        closing = args.change
        worker = False
        if closing and place == "ci" and os.environ.get("GITHUB_ACTIONS") != "true":
            checkout = top.resolve().as_posix()
            worker = os.environ.get("FORGE_WORKER") == "1" or any(
                run["kind"] == "work" and machine._admitted(run)
                and run.get("checkout_root") == checkout for run in machine.entries())
        if not (cfg["fast_test"] or cfg["test"]):
            sample = repo.sample_data(top, cfg)
            if not args.change or sample:
                if sample:
                    print("This is a sample-data prototype, so tests are off until client sign-off.\n"
                          "After sign-off, ask the coordinator to set sample_data = false in forge.toml.")
                else:
                    print("forge.toml names no test command, so forge test ran none.")
                return 0
        queue = closing and os.environ.get("GITHUB_EVENT_NAME") == "merge_group"
        base = (os.environ.get("FORGE_MERGE_GROUP_BASE", "") if queue
                else f"origin/{repo.default_branch(top)}")
        if queue and (not re.fullmatch(r"[0-9a-f]{40}", base)
                      or repo.run("git", "merge-base", "--is-ancestor", base, "HEAD", cwd=top).returncode):
            raise repo.Refused("GitHub's merge queue base is missing or is not part of this checkout. "
                               "Rerun the checks on a fresh queue entry.", "")
        if closing and place == "ci" and os.environ.get("GITHUB_EVENT_NAME") == "pull_request":
            from forge import prcheck

            base = prcheck.pull_request_test_base(top, base)
        if not queue and repo.run("git", "rev-parse", "--verify", base, cwd=top).returncode:
            raise repo.Refused(f"Fetch {base} first: run git fetch origin, then forge test.", "")
        if worker:
            print("The pull request runs the tests.", flush=True)
            command = quicktest.group_command(cfg)
            kinds = {"python", "vitest", "jest", "browser"}
            parts = quicktest.test_parts(top, command)
            # Leave bundled suites and compound shell steps intact in CI.
            if not any(kind in kinds for kind, _, _ in parts) or any(
                    match["operator"] != "&&" for match in quicktest._operators(command)):
                return 0
            checks = " && ".join(part for kind, part, _ in parts if kind not in kinds)
            if not checks:
                return 0
            checks = checks.replace("{base}", repo.git("merge-base", base, "HEAD", cwd=top))
            return subprocess.run(repo.grouped(top, checks), shell=True, cwd=top).returncode
        if closing and place == "local" and not queue:
            # Include incoming changes merged into this PR, even under Actions'
            # synthetic merge. Main's current tip alone hides their test files.
            merges = repo.git("rev-list", "--merges", f"{base}..HEAD", cwd=top).splitlines()
            if merges:
                base = repo.git("merge-base", "--octopus", base,
                                *(f"{commit}^1" for commit in merges), cwd=top)
        shared_inputs = (closing and place == "ci" and os.environ.get("GITHUB_ACTIONS") == "true"
                         and os.environ.get("GITHUB_EVENT_NAME") == "pull_request"
                         and os.environ.get("FORGE_PR_SHARED_INPUTS") == "true")
        if shared_inputs:
            command = (cfg["test"] or cfg["fast_test"]).replace(
                "{base}", repo.git("merge-base", base, "HEAD", cwd=top))
        else:
            command = review.close_test(top, base, closing=args.change)
        if cfg.get("repo") == "forge-source":
            # Shared inputs can run the full command directly on a pull request.
            command = command.replace(' -m "not forge_companion"', "")
        if not closing:
            command = skip_browser(top, command)
        # Shared inputs bypass docs skipping and use the workflow's own reuse decision.
        status, report = review.test_run(top, command, base,
                                        always=queue or shared_inputs or not (
                                            closing and "FORGE_GROUPS" in os.environ),
                                        closing=closing, case_capture=args.change)
        print(report)
        return status
    from forge import review

    top = Path.cwd().resolve()
    command = repo.grouped(top, tomllib.loads(Path("forge.toml").read_text("utf-8"))["test"])
    # The picker can start before its parent records the spawned process.
    parent = os.environ.get("FORGE_TEST_LANE")
    if parent and any(run["id"] == parent and run["kind"] == "test" and machine._admitted(run)
                      and run.get("checkout_root") == top.as_posix() for run in machine.entries()):
        return pytest_tests(args.base, command)
    item = review.branch_item(repo.current_branch(top), top)
    entry = machine.join("test", top, item[0] if item else None, None, None)
    try:
        return pytest_tests(args.base, command, entry)
    finally:
        machine.leave(entry)


def related(base: str, *, small: bool = False, round_files: list[str] | None = None
            ) -> tuple[list[str], list[str], bool, list[str]]:
    """The selected test files, all test files, whether shared inputs changed (all selected), and
    the changed sources no test file names."""
    from forge.prcheck import REVIEW_WORKFLOW_PATH, WORKFLOW_PATH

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
    if (workflows | {"src/forge/prcheck.py"}).intersection(changed):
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
    for name in changed:
        path = Path(name)
        if path.suffix != ".py" or path in tests or path.name.startswith("test_"):
            continue
        parts = module_parts(path)
        if parts[-1] == "__init__":
            parts.pop()
        if parts:
            modules.append((".".join(parts), path, Path(".")))
            root = source_root(path)
            if root != Path("."):  # Tests in a nested app import modules below its own root.
                below = module_parts(path.relative_to(root))
                if below[-1] == "__init__":
                    below.pop()
                if below:
                    modules.append((".".join(below), path, root))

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

    found = {source for module, source, root in modules
             if any(hits(path, module, source, root) for path in tests)}
    missed = list(dict.fromkeys(source.as_posix() for _, source, _ in modules
                                if source not in found))
    if shared_changed:
        return everything, everything, True, missed
    picked = {path for path in tests
                      if path.as_posix() in changed
                      or any(path.is_relative_to(folder) for folder in fixtures)
                      or any(path.is_relative_to(source.parent) or mentions(path, "", source)
                             for source in shared)
                      or any(hits(path, module, source, root) for module, source, root in modules)}
    picked |= workflow_readers
    inputs = {name for name in changed if Path(name).suffix != ".py"}
    added = set(git_files("diff", "--no-renames", "--name-only", "--diff-filter=A", base)
                + git_files("ls-files", "--others", "--exclude-standard"))
    if round_files is not None:
        added.intersection_update(round_files)
    picked |= {path for path in readers
               if docskip.reads_file_relative(path.read_text("utf-8-sig"), inputs, added)}
    picked = docskip.test_readers(readers, picked, source_root) | guide_readers  # Names match inside one app only.
    return sorted(path.as_posix() for path in picked if path in tests), everything, False, missed


def always_tests(top: Path, cfg: dict) -> list[str]:
    """Include the repo-owned list without putting repo-specific paths in Forge."""
    return list(dict.fromkeys(cfg.get("always_test", []) + docskip.required_tests(top)))


def pytest_proof_tests(top: Path, base: str) -> list[str]:
    from forge import proof, review

    item = review.branch_item(review.pull_request_branch(top), top)
    if not item:
        return []
    return list(dict.fromkeys(name for names in proof.entries(top, item[0], "HEAD", base).values()
                              for name in names if proof.TEST_NAME.fullmatch(name)))


def short_pytest_selection(base: str, cfg: dict) -> bool:
    """Estimate the small selection from recorded seconds without collecting tests."""
    top = Path.cwd()
    base = repo.git("merge-base", base, "HEAD", cwd=top)
    picked, _, _, _ = related(base, small=True)
    selected = {name: (name + "::", name + "[") for name in picked + always_tests(top, cfg)}
    for name in pytest_proof_tests(top, base):
        selected[name] = (name + "::", name + "[", name + "_")
    durations = json.loads((top / ".test_durations").read_text("utf-8"))
    if not isinstance(durations, dict):
        return False
    covered = set()
    total = 0
    limit = 8 * 60
    for node, seconds in durations.items():
        matches = {name for name, prefixes in selected.items()
                   if node == name or node.startswith(prefixes)}
        if not matches:
            continue
        if type(seconds) not in (int, float) or not 0 <= seconds < limit:
            return False
        covered.update(matches)
        total += seconds
    return covered == selected.keys() and total < limit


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

# The temporary pytest plugin: skip unpicked files, keep picked tests and each always_test entry,
# and fail the run when an entry ran no test. xdist forwards each test's report to the controller.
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


# Forge's pytest results hook, loaded into every close run: each test's node ID, relative to the
# repo, and outcome (passed, failed, skipped, xfail, xpass, or error for a failed setup or
# teardown). xdist forwards each test's report to the controller, which alone writes the file.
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


def test_output(process, *, lines=True):
    """Report long silent waits while preserving partial output as activity."""
    last_output = last_notice = time.monotonic()
    stopped = threading.Event()

    def watch():
        nonlocal last_notice
        while not stopped.wait(1):
            now = time.monotonic()
            if now - max(last_output, last_notice) >= 600 and process.poll() is None:
                print(f"Tests have had no output for {int((now - last_output) // 60)} minutes. "
                      "You can stop this run with forge stop.", flush=True)
                last_notice = now

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    pending = ""
    decoder = io.IncrementalNewlineDecoder(
        codecs.getincrementaldecoder("utf-8")("replace"), translate=lines)
    try:
        for chunk in iter(lambda: process.stdout.buffer.read1(65536), b""):
            last_output = time.monotonic()
            text = decoder.decode(chunk)
            if not lines:
                yield text
                continue
            pending += text
            while "\n" in pending:
                line, pending = pending.split("\n", 1)
                yield line + "\n"
            if len(pending) >= 65536:
                yield pending
                pending = ""
        pending += decoder.decode(b"", final=True)
        if pending:
            yield pending
    finally:
        stopped.set()
        watcher.join()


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


CASE_REPORT = "Forge test cases: "


def failure_report(report, out, log, command, returncode, template, case_reports):
    lines = []
    if returncode == 5:
        lines.append("No tests ran. Check the task's Tests column and the test command or filters.")
    failures = set()
    pytest_cases = []
    pytest_complete = True
    for outcome, node in re.findall(r"^(failed|error) (.+)$", report, re.M):
        failures.add(node)
        path, separator, title = node.partition("::")
        if Path(path).suffix.lower() not in {".py", ".pyw"}:
            continue
        if separator and title:
            pytest_cases.append(["pytest", "", path, title])
        else:
            pytest_complete = False
    failures.update(vitest_failures(out))

    runners = [entry for entry in (case_reports or []) if isinstance(entry, dict) and
               entry.get("runner") in ("vitest", "playwright")]
    failed_cases = list(pytest_cases)
    complete = bool(runners) and pytest_complete
    for entry in runners:
        complete = complete and entry.get("attached") is True and entry.get("complete") is True
        runner = entry["runner"]
        cases = entry.get("cases")
        if not isinstance(cases, list):
            complete = False
            continue
        for case in cases:
            if not isinstance(case, dict):
                complete = False
                continue
            path, title = case.get("path"), case.get("title")
            if not isinstance(path, str) or not path or not isinstance(title, str) or not title:
                complete = False
                continue
            project = case.get("project", "")
            if not isinstance(project, str):
                complete = False
                continue
            outcome = case.get("outcome")
            if outcome not in ("passed", "failed", "skipped"):
                complete = False
            elif outcome == "failed":
                failed_cases.append([runner, project, path, title])
                failures.add(f"{path}::{title} ({runner}{f' [{project}]' if project else ''})")

    if runners:
        try:
            group = int(os.environ.get("FORGE_GROUP", "1"))
            groups = int(os.environ.get("FORGE_GROUPS", "1"))
            if group < 1 or groups < 1 or group > groups:
                complete = False
        except ValueError:
            group, groups, complete = 1, 1, False
        case_rows = sorted({tuple(case) for case in failed_cases})
        marker = {"command": command, "template": template, "group": group, "groups": groups,
                  "unsharded": any(entry.get("unsharded") is True for entry in runners),
                  "complete": bool(complete), "failed": [list(case) for case in case_rows]}
        lines.append(CASE_REPORT + json.dumps(marker, separators=(",", ":")))

    lines += ["Failed tests:", *([f"- {node}" for node in sorted(failures)] or
                                 ["Test names are not available from this test command."]),
              f"Full test log: {log.as_posix()}"]
    return lines


def test_process(top, item, command, env, entry, ran, log):
    """Capture supported runner outcomes for proof and automatic repair checks."""
    if env.get("FORGE_CASE_CAPTURE") != "1" and env.get("FORGE_NOTE_PROOF_RESULTS") != "1":
        return _run_test_process(top, item, command, env, entry, ran, log), []
    previous = env.get("FORGE_CASE_REPORT_DIR")
    with tempfile.TemporaryDirectory(prefix="forge-case-report-") as folder:
        env["FORGE_CASE_REPORT_DIR"] = folder
        try:
            done = _run_test_process(top, item, command, env, entry, ran, log)
            reports = []
            for report_path in sorted(Path(folder).glob("*.json")):
                runner = report_path.name.split("-", 1)[0]
                try:
                    parsed = json.loads(report_path.read_text("utf-8"))
                    reports.append(parsed if isinstance(parsed, dict) else {
                        "runner": runner, "attached": False, "complete": False, "cases": []})
                except (OSError, ValueError):
                    reports.append({"runner": runner, "attached": False,
                                    "complete": False, "cases": []})
            if env.get("FORGE_NOTE_PROOF_RESULTS") == "1" and env.get("FORGE_TEST_RESULTS"):
                result_path = Path(env["FORGE_TEST_RESULTS"])
                result_path.parent.mkdir(parents=True, exist_ok=True)
                with result_path.open("a", encoding="utf-8") as results:
                    if not result_path.stat().st_size or "# forge junit results" not in result_path.read_text("utf-8"):
                        results.write("# forge junit results\n")
                    for runner_report in reports:
                        for case in runner_report.get("cases", []):
                            if not isinstance(case, dict):
                                continue
                            status = case.get("outcome")
                            if status not in ("passed", "failed", "skipped"):
                                continue
                            path, title = case.get("path"), case.get("title")
                            if not path or not title:
                                continue
                            project = case.get("project", "")
                            selectors = " > ".join(filter(None, [project, title]))
                            results.write(f"{status} {path}::{selectors}\n")
                    for report in Path(folder).glob("*.xml"):
                        results.write(proof.junit_results(top, report))
            return done, reports
        finally:
            if previous is None:
                env.pop("FORGE_CASE_REPORT_DIR", None)
            else:
                env["FORGE_CASE_REPORT_DIR"] = previous


TEST_LOG_LIMIT = 4 * 1024 * 1024


def _write_test_tail(sink, text):
    chunk = text.encode("utf-8")
    if sink.tell() + len(chunk) > TEST_LOG_LIMIT:
        # Leave room for more output so a noisy run does not copy the tail on every write.
        sink.seek(max(0, sink.tell() - TEST_LOG_LIMIT // 2))
        tail = sink.read()
        sink.seek(0)
        sink.write(tail)
        sink.truncate()
    sink.write(chunk)
    sink.flush()


def _run_test_process(top, item, command, env, entry, ran, log):
    """Stream one attempt's progress and stop its process group on interruption."""
    from forge import codex

    with log.open("r+b" if log.exists() else "w+b") as sink, subprocess.Popen(
            command, shell=True, cwd=top, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", **codex.GROUP) as process:
        try:
            machine.started(entry, process.pid)
            sink.seek(0, os.SEEK_END)
            total, completed, finished = None, 0, set()
            for line in test_output(process):
                if os.environ.get("GITHUB_ACTIONS") == "true" or line.startswith(("Test selection:", "Runner cores (nproc):")):
                    print(line, end="", flush=True)
                _write_test_tail(sink, line)
                found = re.search(r"collected (\d+) items?(.*)|\[(\d+) items?\]", line)
                if found:
                    selected = re.search(r" / (\d+) selected", found[2] or "")
                    total = int(selected[1] if selected else found[1] or found[3])
                    completed = 0
                    finished.clear()
                marks = re.search(r"(?:^|\s)([.FsxXE]+)\s+\[\s*\d+%\]", line)
                result = re.search(r"(\S+::.*?)\s+(?:PASSED|FAILED|SKIPPED|XFAIL|XPASS|ERROR)\b.*\[\s*\d+%\]", line)
                if not result and re.search(r"\[\s*\d+%\]", line):
                    result = re.search(r"\b(?:PASSED|FAILED|SKIPPED|XFAIL|XPASS|ERROR)\s+(\S+::.*?)\s*$", line)
                tap = re.match(r"(?:ok|not ok) (\d+)\b|1\.\.(\d+)", line)
                if tap and tap[2]:
                    total = int(tap[2])
                if result:
                    finished.add(result[1])  # teardown errors repeat the same test's id
                    completed = len(finished)
                elif tap and tap[1]:
                    completed = int(tap[1])
                elif marks:
                    # A quiet error can be setup or a second report for teardown.
                    # Keep done unknown until a percentage gives an exact count.
                    completed = completed + len(marks[1]) if completed is not None and "E" not in marks[1] else None
                    if completed is None and total is not None:
                        percent = int(re.search(r"(\d+)%", line)[1])
                        lower, upper = (percent * total + 99) // 100, min(total, ((percent + 1) * total + 99) // 100 - 1)
                        completed = lower if lower == upper else None
                if found or marks or result or tap:
                    repo.record_progress(top, item, ran["run_id"], done=completed, total=total)
                    with machine._queue() as runs:
                        for run in runs:
                            if run["id"] == entry["id"]:
                                run["progress"] = {"done": completed, "total": total}
            code = process.wait()
            sink.seek(0)
            done = subprocess.CompletedProcess(command, code, sink.read().decode("utf-8", "replace"))
        except BaseException:
            if process.poll() is None:
                codex._stop(codex.identity(process.pid) or {"pid": process.pid}, True)
                process.wait()
            raise
    return done


def run_logged(command: str, environment: dict, entry: dict | None) -> int:
    """Run a command. A run in the lane also writes its output to its log, which the pane's Open output reads."""
    if entry is None:
        return subprocess.run(command, shell=True, env=environment).returncode
    from forge import codex

    with Path(entry["output_path"]).open("w+b") as sink, subprocess.Popen(
            command, shell=True, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", **codex.GROUP) as process:
        try:
            machine.started(entry, process.pid)
            for chunk in test_output(process, lines=False):
                print(chunk, end="", flush=True)
                _write_test_tail(sink, chunk)
            return process.wait()
        except BaseException:
            codex._stop(codex.identity(process.pid) or {"pid": process.pid}, True)
            process.wait()
            raise


def pytest_tests(base: str, command: str, entry: dict | None = None, *, round_run=None) -> int:
    if os.environ.get("FORGE_WORKER_TESTS") == "1":
        command = skip_browser(Path.cwd(), command)
    # The picker still drops npm checks in mixed commands and retains direct browser steps.
    parts = quicktest.test_parts(Path.cwd(), command, classify_browser=False)
    mixed = any(kind in ("vitest", "jest") for kind, _, _ in parts)
    if mixed:
        command = " && ".join(part for kind, part, _ in parts
                              if kind not in ("vitest", "jest", "node-install", "node-check"))
        parts = quicktest.test_parts(Path.cwd(), command, classify_browser=False)
    environment = dict(os.environ)
    worker = environment.pop("FORGE_WORKER_TESTS", None) == "1" and round_run is None
    allocation = entry
    if allocation is None and (parent := environment.get("FORGE_TEST_LANE")):
        allocation = next((run for run in machine.entries() if run["id"] == parent
                           and run["kind"] == "test"), None)
    workers = machine.test_cpus(allocation)
    environment["PYTEST_XDIST_AUTO_NUM_WORKERS"] = workers
    environment["FORGE_TEST_CPUS"] = workers
    if entry is not None:
        environment["FORGE_TEST_LANE"] = entry["id"]
    excluded = []
    # Read as forge test --pytest reads test: close has already checked forge.toml.
    cfg = tomllib.loads(Path("forge.toml").read_text("utf-8"))
    if cfg.get("repo") == "forge-source":
        # Only the nightly core run excludes companions. Picks include Proof list nodes.
        command = command.replace(' -m "not forge_companion"', "")
    small = cfg.get("test_select") == "small"
    always = always_tests(Path.cwd(), cfg)
    required = always[:]
    named = []
    picked, tests, shared_changed, missed = related(
        base, small=small, round_files=round_run.files if round_run else None)
    # Tests that run the program from outside never name its files, so say what local runs miss.
    from forge import review  # imported late: review's imports lead back here
    if round_run:
        named = round_run.proof_tests()
        environment["FORGE_TEST_REPO"] = Path.cwd().as_posix()
    elif not worker:
        named = pytest_proof_tests(Path.cwd(), base)
    print("".join(f"{review.GAP}{source}. The nightly full run covers it.\n" for source in missed),
          end="", flush=True)
    if small:
        print("Small selection (test_select = small): changed tests, "
              + ("the part's named tests" if worker else "Proof list tests")
              + " and the basic tests run. The nightly full run covers the rest.", flush=True)
    if worker and (small or len(picked) * 3 > len(tests)):
        if not small:
            print("Broad selection: only the item's tests run locally. Other tests are skipped. "
                  "The nightly full run covers the rest.", flush=True)
        item = review.branch_item(repo.current_branch(Path.cwd()), Path.cwd())
        if item and "/" in item[0]:
            notes = review.task(Path.cwd(), item[0])[2].get("tests", "")
            named, file = [], ""
            # Task cells contain Markdown and prose, not a comma-separated path list.
            for match in re.finditer(
                    r"(?<![\w/.-])(?:[\w./-]+\.py\b(?:::[\w.-]+(?:\[[^\]\n]*\])?)*"
                    r"|::[\w.-]+(?:\[[^\]\n]*\])?(?:::[\w.-]+)*)", notes):
                name = match.group()
                if name.startswith("::"):
                    if not file:
                        continue
                    name = file + name
                file = name.split("::", 1)[0]
                named.append(name)
            if not small:
                picked = []
        elif not small:
            changed = git_files("diff", "--no-renames", "--name-only", base)
            changed += git_files("ls-files", "--others", "--exclude-standard")
            picked = [path for path in tests if path in changed]
        shared_changed = False
    mapped = None
    if round_run and not picked and not always and not named:
        print("No tests ran: no changed or module-related test files were selected.")
        return 0
    if (round_run is None and not worker and cfg.get("repo") == "forge-source"
            and int(os.environ.get("FORGE_GROUPS", "1")) > 1):
        from forge import function_selection

        mapped = function_selection.select(base)
    if mapped is None and not shared_changed:
        if not picked and not always and not named:
            print("No tests ran: no changed or module-related test files were selected.")
            checks = " && ".join(part for kind, part, _ in parts if kind != "python")
            return run_logged(checks, environment, entry) if checks else 0
        # Keep shell setup, test roots and pytest settings in the repo's full command.
        listed = {entry.split("::")[0] for entry in always + named}
        excluded = [path for path in tests if path not in picked and path not in listed]
    if mapped is None and shared_changed:
        print("Shared test inputs changed; running " +
              ("all Python tests." if mixed else "the full test command."), flush=True)
    elif mapped is None:
        print("Related tests: " + ", ".join(picked + always + named), flush=True)
    # A temporary pytest hook supports pre-8.2 clients without filling cmd.exe's command line.
    with tempfile.TemporaryDirectory(prefix="forge-pytest-") as folder:
        node_worker_environment(environment, folder)
        selection = Path(folder) / "_forge_pytest_selection.py"
        files = list(dict.fromkeys((Path.cwd() / name.split("::", 1)[0]).as_posix() for name in named))
        ignored = [(Path.cwd() / path).as_posix() for path in excluded] if round_run else excluded
        selection.write_text(SELECTION.format(repr(ignored), repr(picked if mapped or not shared_changed else None),
                                              repr(always), repr(required), repr(named), repr(files))
                             + (mapped + f"MAP_REASON = {(Path(folder) / 'map.txt').as_posix()!r}\n"
                                if mapped else "")
                             + (round_run.pytest_failure_hook() if round_run else ""),
                             "utf-8")
        environment["PYTHONPATH"] = os.pathsep.join(
            [folder, environment.get("PYTHONPATH", "")])
        always_args = [(Path.cwd() / path).as_posix() for path in always] if round_run else always
        command = narrow_command(command, excluded, workers, always_args)
        if round_run:
            return round_run.execute(command, environment)[0]
        status = run_logged(command, environment, entry)
        if (Path(folder) / "map.txt").is_file():
            print("Skipping function selection: " + (Path(folder) / "map.txt").read_text("utf-8"))
        return status
