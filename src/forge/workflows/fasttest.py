"""Pick related tests in Forge; run pytest in the client's own environment."""
import json
import os
import re
import shlex
import subprocess
import tempfile
import tomllib
from pathlib import Path

from forge import docskip
from forge.workflows import repo_runtime as repo
from forge.workflows import fullrun, proof, quicktest
from forge.workflows import lane_state as machine
from forge.workflows.fullrun import (
    CASE_REPORT,
    _write_test_tail,
    failure_report,
    narrow_command,
    pytest_options,
    test_output,
    test_process,
    test_run,
)
from forge.workflows.selection import (
    SELECTION,
    XDIST,
    git_files,
    node_worker_budget,
    node_worker_environment,
    related,
)

COMMANDS = [{"words": "test", "run": "test", "changes_state": False,
             "args": [(("--pytest",), {"dest": "base", "metavar": "BASE"}),
                      (("--round",), {"metavar": "BASE"}),
                      (("--handback",), {"action": "store_true"}),
                      (("--full",), {"action": "store_true"}),
                      (("--change",), {"action": "store_true"})], "position": 35,
             "help": "Run tests in the machine test lane; --change selects related tests and checks",
             "listing": "| `forge test` | Run fast_test (else test) in the machine test lane; `--round <base>` checks the committed round for up to 120 seconds; `--handback` checks committed proof, UI rules and standalone lint; `--change` runs the change's related tests and checks; `--pytest <base>` picks related pytest tests. |"}]


def skip_browser(top: Path, command: str) -> str:
    """On Windows a builder's own run leaves out separate browser-test steps and says so once."""
    # FORGE_OS lets a test pick the platform; ponytail: no user-facing setting.
    if (os.environ.get("FORGE_OS", os.name) != "nt" or command == quicktest.NODE_TEST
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
    if command == quicktest.NODE_TEST:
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
        from forge.workflows import roundtest

        if args.full or args.change or args.base is not None or args.round is not None:
            raise repo.Refused("Run forge test --handback on its own.", "")
        return roundtest.handback()
    if args.round is not None:
        from forge.workflows import roundtest

        if args.full or args.change or args.base is not None:
            raise repo.Refused("Run forge test --round BASE on its own.", "")
        return roundtest.run(args.round, run_pytest=pytest_tests)
    if args.full:
        return fullrun.run(repo.root())
    if args.base is None:
        from forge.git.item_records import branch_item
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
            from forge.workflows import prcheck

            base = prcheck.pull_request_test_base(top, base)
        if not queue and repo.run("git", "rev-parse", "--verify", base, cwd=top).returncode:
            raise repo.Refused(f"Fetch {base} first: run git fetch origin, then forge test.", "")
        if worker:
            print("The pull request runs the tests.", flush=True)
            command = quicktest.group_command(cfg)
            kinds = {"python", "vitest", "jest", "browser"}
            parts = quicktest.test_parts(top, command)
            # Leave bundled suites and compound shell steps intact in CI.
            if (not any(kind in kinds for kind, _, _ in parts)
                    or any(match["operator"] != "&&" for match in quicktest._operators(command))
                    or any(next(quicktest._operators(part, include_nested=True), None) or part.startswith("(")
                           for _, part, _ in parts)):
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
            command = proof.close_test(top, base, closing=args.change)
        if cfg.get("repo") == "forge-source":
            # Shared inputs can run the full command directly on a pull request.
            command = command.replace(' -m "not forge_companion"', "")
        if not closing:
            command = skip_browser(top, command)
        # Shared inputs bypass docs skipping and use the workflow's own reuse decision.
        status, report = test_run(top, command, base,
                                        always=queue or shared_inputs or not (
                                            closing and "FORGE_GROUPS" in os.environ),
                                        closing=closing, case_capture=args.change)
        print(report)
        return status
    from forge.git.item_records import branch_item

    top = Path.cwd().resolve()
    command = repo.grouped(top, tomllib.loads(Path("forge.toml").read_text("utf-8"))["test"])
    # The picker can start before its parent records the spawned process.
    parent = os.environ.get("FORGE_TEST_LANE")
    if parent and any(run["id"] == parent and run["kind"] == "test" and machine._admitted(run)
                      and run.get("checkout_root") == top.as_posix() for run in machine.entries()):
        return pytest_tests(args.base, command)
    item = branch_item(repo.current_branch(top), top)
    entry = machine.join("test", top, item[0] if item else None, None, None)
    try:
        return pytest_tests(args.base, command, entry)
    finally:
        machine.leave(entry)


def always_tests(top: Path, cfg: dict) -> list[str]:
    """Include the repo-owned list without putting repo-specific paths in Forge."""
    return list(dict.fromkeys(cfg.get("always_test", []) + docskip.required_tests(top)))


def pytest_proof_tests(top: Path, base: str) -> list[str]:
    from forge.git.item_records import branch_item
    from forge.workflows import proof

    item = branch_item(proof.pull_request_branch(top), top)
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


# The temporary pytest plugin: skip unpicked files, keep picked tests and each always_test entry,
# and fail the run when an entry ran no test. xdist forwards each test's report to the controller.


# Forge's pytest results hook, loaded into every close run: each test's node ID, relative to the
# repo, and outcome (passed, failed, skipped, xfail, xpass, or error for a failed setup or
# teardown). xdist forwards each test's report to the controller, which alone writes the file.


def run_logged(command: str, environment: dict, entry: dict | None) -> int:
    """Run a command. A run in the lane also writes its output to its log, which the pane's Open output reads."""
    if entry is None:
        return subprocess.run(command, shell=True, env=environment).returncode
    from forge.workflows import codex_records as codex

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
    from forge.git.item_records import branch_item
    if round_run:
        named = round_run.proof_tests()
        environment["FORGE_TEST_REPO"] = Path.cwd().as_posix()
    elif not worker:
        named = pytest_proof_tests(Path.cwd(), base)
    print("".join(f"No local test names {source}. The nightly full run covers it.\n" for source in missed),
          end="", flush=True)
    if small:
        print("Small selection (test_select = small): changed tests, "
              + ("the part's named tests" if worker else "Proof list tests")
              + " and the basic tests run. The nightly full run covers the rest.", flush=True)
    if worker and (small or len(picked) * 3 > len(tests)):
        if not small:
            print("Broad selection: only the item's tests run locally. Other tests are skipped. "
                  "The nightly full run covers the rest.", flush=True)
        item = branch_item(repo.current_branch(Path.cwd()), Path.cwd())
        if item and "/" in item[0]:
            notes = proof.task(Path.cwd(), item[0])[2].get("tests", "")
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
        from forge.workflows import function_selection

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
