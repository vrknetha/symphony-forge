"""Pick related tests in Forge; run pytest in the client's own environment."""
import ast
import codecs
import configparser
import contextlib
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

from forge import docskip, repo
from forge.workflows import init, machine, proof, quicktest
from forge.workflows.selection import (
    INVOCATION_HEADER,
    RESULTS,
    RESULTS_HEADER,
    RETRY_HEADER,
    RETRY_STEP,
    SELECTION,
    TEST_LOG_LIMIT,
    WORKER_REPORT,
    XDIST,
    git_files,
    manifest_test_inputs_unchanged,
    mentions,
    module_parts,
    node_worker_budget,
    node_worker_environment,
    own_version_only,
    related,
    source_root,
    vitest_failures,
)

COMMANDS = [{"words": "test", "run": "test", "changes_state": False,
             "args": [(("--pytest",), {"dest": "base", "metavar": "BASE"}),
                      (("--round",), {"metavar": "BASE"}),
                      (("--handback",), {"action": "store_true"}),
                      (("--full",), {"action": "store_true"}),
                      (("--change",), {"action": "store_true"})], "position": 35,
             "help": "Run tests in the machine test lane; --change selects related tests and checks",
             "listing": "| `forge test` | Run fast_test (else test) in the machine test lane; `--round <base>` checks the committed round for up to 120 seconds; `--handback` checks committed proof, UI rules and standalone lint; `--change` runs the change's related tests and checks; `--pytest <base>` picks related pytest tests. |"}]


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
        from forge.workflows import fullrun

        return fullrun.run(repo.root(), run_test=test_run)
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
    from forge.workflows import codex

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


def test_run(top: Path, command: str, base: str, *, always: bool = False,
             closing: bool = True, case_capture: bool = False, timing_item: str | None = None) -> tuple[int, str]:
    """Run or skip tests; report a bounded tail, failed tests and the log path."""
    from contextlib import ExitStack
    from forge.git.item_records import branch_item as _branch_item
    from forge.workflows import review_retry
    _DOCS_ONLY = ("This change touches only forge.toml, docs, assets, plans, Markdown or Forge's records, so close "
                  "did not run `{command}` (docs only: tests skipped).")
    _SKIPPED = ("`{command}` already passed on this machine on these same committed files, so close did "
                "not run it again.")
    GAP = "No local test names "
    RENDERED = ("Rendered problem: ", "Rendered check: ", "Done-when proof:")
    template, command = command, repo.grouped(top, command)
    branch = proof.pull_request_branch(top) or "HEAD"
    tracked = _branch_item(branch, top)
    item = tracked[0] if tracked else branch
    timing_item = timing_item or item
    note_head = "HEAD" if os.environ.get("GITHUB_ACTIONS") == "true" else None
    js_note_proof = closing and proof.js_note_tests(top, item, note_head)
    proof_base = base
    if closing:
        _, recorded_base = proof._proof(top, item, "HEAD")
        proof_base = recorded_base or base
    start, clock = repo.now(), time.monotonic()
    outcome = "skipped"
    results = proof.results_path(top)
    receipt = {}
    if results.is_file():
        with contextlib.suppress(ValueError):
            receipt = json.loads(results.read_text("utf-8").partition("\n")[0].removeprefix("# "))
    # Close empties the results once, before the command; each pytest in it only appends.
    results.unlink(missing_ok=True)
    try:
        if closing and repo.test_place(repo.config(top)) == "local":
            passed, lines = proof.check(top, item, proof_base, "", ran=False, head=note_head, include_notes=False)
            if not passed:
                return 1, "\n".join(lines)
            if lines:
                print("\n".join(lines), flush=True)
        if not command:
            valid, lines = proof.check(top, item, proof_base, "", head=note_head) if closing else (True, [])
            return int(not valid), "\n".join([
                "Sample-data mode skips tests and CI." if repo.sample_data(top)
                else "forge.toml names no test command, so close ran none.", *lines])
        # Worker tests always run. Close skips untested documentation before entering the test lane.
        if not always and proof.docs_only(top, base, proof_base=proof_base):
            said = _DOCS_ONLY.format(command=command)
            valid, lines = (proof.check(top, item, proof_base, "", head=note_head)
                            if closing and repo.test_place(repo.config(top)) == "local" else (True, []))
            return int(not valid), "\n".join([said, *lines])

        dirty = (proof.uncommitted(top) if closing and _branch_item(branch, top) and not repo.sample_data(top)
                 and repo.test_place(repo.config(top)) == "local" else [])
        if dirty:
            return 1, "\n".join([
                "Done-when proof: The checkout has uncommitted changes, so this run did not test the "
                "committed code.", *(f"Done-when proof: {path} is not committed." for path in dirty),
                "Done-when proof: Commit it, delete it, or add it to .gitignore if it is test output, "
                "then close again."])
        passed = None if always else proof.passed_record(top, command, base=proof_base)
        skipped = _SKIPPED.format(command=command)
        if (passed and passed.exists()
                and (not js_note_proof or "# forge junit results" in passed.read_text("utf-8"))):
            results.write_text(passed.read_text("utf-8"), "utf-8")
            if closing:
                valid, lines = proof.check(top, item, proof_base, results.read_text("utf-8"),
                                           head=note_head)
                if valid:
                    valid, lines = proof.replay(top, item, proof_base)
                if not valid:
                    return 1, "\n".join(lines)
                skipped = "\n".join([skipped, *lines])
            return 0, skipped
        entry = machine.join("test", top, timing_item, None, None)
        preload_folder = tempfile.TemporaryDirectory(prefix="forge-node-")
        try:
            if (passed and passed.exists()  # the close this one waited for passed the same files
                    and (not js_note_proof or "# forge junit results" in passed.read_text("utf-8"))):
                results.write_text(passed.read_text("utf-8"), "utf-8")
                if closing:
                    valid, lines = proof.check(top, item, proof_base, results.read_text("utf-8"),
                                               head=note_head)
                    if valid:
                        machine.leave(entry)  # the old-code run asks for a place of its own
                        valid, lines = proof.replay(top, item, proof_base)
                    if not valid:
                        return 1, "\n".join(lines)
                    skipped = "\n".join([skipped, *lines])
                return 0, skipped
            
            env = {**os.environ, "FORGE_WORKER": "1"}
            if js_note_proof:
                env["FORGE_NOTE_PROOF_RESULTS"] = "1"
            if case_capture:
                env["FORGE_CASE_CAPTURE"] = "1"
            node_worker_environment(env, preload_folder.name)
            # Every pytest the command starts, the client's own or Forge's picker, loads Forge's
            # results hook, which no command option can turn off.
            hook = repo.forge_dir(top) / "pytest"
            hook.mkdir(exist_ok=True)
            (hook / "_forge_test_results.py").write_text(RESULTS, "utf-8")
            env.update(FORGE_TEST_RESULTS=str(results),
                       FORGE_TEST_REPO=str(top),
                       PYTHONDONTWRITEBYTECODE="1",
                       PYTHONPATH=os.pathsep.join([str(hook), os.environ.get("PYTHONPATH", "")]),
                       PYTEST_PLUGINS=",".join(filter(None, [os.environ.get("PYTEST_PLUGINS"),
                                                             "_forge_test_results"])))
            env.pop("FORGE_WORKER_TESTS", None)
            if not closing:
                env["FORGE_WORKER_TESTS"] = "1"
            start, clock = repo.now(), time.monotonic()
            with repo.record_run(top, timing_item, "test", lane_id=entry["id"],
                                 test_branch=branch if tracked else "") as ran:
                # Worker tests establish the product; close keeps that binding if it still fits.
                product = (proof.tested_product(top, clean=True) if not closing else
                           receipt.get("product", "") if isinstance(receipt, dict) else "")
                log = repo.forge_dir(top) / f"test-{ran['run_id']}.log"
                flaky = []
                grouped = int(os.environ.get("FORGE_GROUPS", "1")) > 1
                for attempt in range(2):
                    entry.update(output_path=log.as_posix(), run_id=ran["run_id"])
                    workers = machine.test_cpus(entry)
                    cap = f" --maxprocesses={workers}" if XDIST.search(command) else ""
                    env.update(FORGE_TEST_LANE=entry["id"], FORGE_TEST_CPUS=workers,
                               PYTEST_XDIST_AUTO_NUM_WORKERS=workers,
                               PYTEST_ADDOPTS=f"{os.environ.get('PYTEST_ADDOPTS', '')} -rs{cap}".strip())
                    with contextlib.chdir(top):
                        capped = narrow_command(command, [], workers, [], launchers=False)
                    done, case_reports = test_process(top, timing_item, capped, env, entry, ran, log)
                    entry["ended_at"] = repo.now()
                    evidence = results.read_text("utf-8") if results.is_file() else ""
                    invocations = [json.loads(line[len(INVOCATION_HEADER):])
                                   for line in evidence.splitlines()
                                   if line.startswith(INVOCATION_HEADER)]
                    if (not attempt and done.returncode == 5 and grouped
                            and any(run["exit"] == 5 and run.get("splits", 1) > 1 for run in invocations)):
                        done = subprocess.CompletedProcess(command, 0, done.stdout +
                                                           "\nThis group got no tests to run.\n")
                    if not closing or attempt or done.returncode == 0:
                        break
                    if any(run.get("product_failure") for run in invocations):
                        break  # A failed assertion, setup or collection needs a repair, not a retry.
                    failed = sorted({node.split("::", 1)[0] for status, node in
                                     re.findall(r"^(failed|error) (.+)$", evidence, re.M)})
                    if not failed or INVOCATION_HEADER not in evidence:
                        break  # A command failure without named tests cannot be retried by file.
                    # A test lane belongs to its command, which has now exited.
                    machine.leave(entry)
                    entry = machine.join("test", top, timing_item, None, None)
                    with results.open("a", encoding="utf-8") as sink:
                        sink.write(RETRY_HEADER)
                    env["FORGE_RETRY_FILES"] = str(results)
                    flaky = failed
                if flaky and done.returncode == 0:
                    done.stdout += "Flaky test files: " + ", ".join(flaky) + ". They passed on the one retry.\n"
                if closing:
                    valid, lines = proof.check(top, item, proof_base,
                                              results.read_text("utf-8") if results.is_file() else "",
                                              head=note_head)
                    done = subprocess.CompletedProcess(command, done.returncode or int(not valid),
                                                       done.stdout + "\n" + "\n".join(lines))
                outcome = ran["outcome"] = "passed" if done.returncode == 0 else "failed"
            if product and product == proof.tested_product(top):
                evidence = results.read_text("utf-8") if results.is_file() else done.stdout
                results.write_text("# " + json.dumps({"product": product, "exit": done.returncode})
                                   + "\n" + evidence, "utf-8")
            if done.returncode == 0 and passed:
                passed.parent.mkdir(exist_ok=True)
                # The run's per-test results, so a close that skips this run still lists them.
                passed.write_text(results.read_text("utf-8") if results.is_file() else "", "utf-8")
        finally:
            preload_folder.cleanup()
            machine.leave(entry)
        if closing and done.returncode == 0 and os.environ.get("FORGE_GROUP", "1") == "1":
            valid, lines = proof.replay(top, item, proof_base)  # after this run's place is free
            done = subprocess.CompletedProcess(command, int(not valid), done.stdout + "\n" + "\n".join(lines))
        out = [line.rstrip() for line in done.stdout.splitlines()]
        shown = {n for n, line in enumerate(out) if any(mark in line for mark in RENDERED)}
        picked = sorted(({i for n, line in enumerate(out) if "skip" in line.lower()
                          for i in (n - 1, n) if i >= 0} | set(range(max(0, len(out) - 30), len(out)))
                         | {n for n, line in enumerate(out) if line.startswith((GAP, "Done-when proof:"))}) - shown)
        lines = [out[i] for i in picked]
        if len(lines) > 80:  # the tail is the last 30 picked; the earliest skip lines fill the rest
            lines = [*lines[:50], f"({len(lines) - 80} skip lines cut here)", *lines[-30:]]
        lines = [*(out[i] for i in sorted(shown)), *lines]
        if done.returncode:
            report = results.read_text("utf-8") if results.is_file() else ""
            lines += failure_report(report, out, log, command, done.returncode,
                                             template, case_reports)
        return done.returncode, "\n".join([f"`{command}` exited with status {done.returncode} on this machine.", *lines])
    except BaseException:
        outcome = "interrupted"
        raise
    finally:
        repo.record_timing(top, timing_item, "test run", start, clock, outcome)
