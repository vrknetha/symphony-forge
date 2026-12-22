"""Full tests for main commits, with GitHub as the result's one home."""
import codecs
import configparser
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from contextlib import contextmanager
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

from forge.workflows import repo_runtime as repo
from forge.workflows import event_log, fullrun_ships, plan_records, proof, resources
from forge.workflows.selection import (
    INVOCATION_HEADER,
    RESULTS,
    RESULTS_HEADER,
    RETRY_HEADER,
    TEST_LOG_LIMIT,
    XDIST,
    node_worker_budget,
    node_worker_environment,
    vitest_failures,
)

STATUS = "forge-full-suite"
COMPANION_STATUS = "forge-companion-suite"
FALLBACK_PATH = resources.FALLBACK_PATH
fallback_eligible = fullrun_ships.fallback_eligible
ships = fullrun_ships.ships


@contextmanager
def release_trace(top: Path, sha: str):
    from forge import __version__

    output = os.environ.get("FORGE_MAP_OUTPUT")
    run_id = os.environ.get("GITHUB_RUN_ID")
    if (not output or not run_id or os.environ.get("GITHUB_SHA") != sha
            or os.environ.get("GITHUB_REF") != f"refs/heads/{repo.default_branch(top)}"
            or repo.config(top)["repo"] != "forge-source"
            or repo.run("git", "show-ref", "--verify", "--quiet", f"refs/tags/v{__version__}",
                        cwd=top).returncode == 0):
        yield None
        return
    group = int(os.environ.get("FORGE_GROUP", "1"))
    folder = Path(output).resolve() / str(group)
    folder.mkdir(parents=True, exist_ok=True)
    sources = {path: sha256((top / path).read_bytes()).hexdigest()
               for path in repo.git("ls-files", "src/forge", cwd=top).splitlines()
               if path.endswith(".py")}
    meta = dict(run=run_id, commit=sha, python=".".join(map(str, sys.version_info[:3])),
                group=group, groups=int(os.environ.get("FORGE_GROUPS", "1")), sources=sources)
    descriptor = folder / "run.json"
    if descriptor.exists() and json.loads(descriptor.read_text("utf-8")) != meta:
        raise repo.Refused("The trace folder contains a different full run.",
                           "Use an empty trace folder and run the full suite again.")
    descriptor.write_text(json.dumps(meta), "utf-8")
    plugins = ",".join(filter(None, [os.environ.get("PYTEST_PLUGINS"), "forge.function_map"]))
    old_plugins = os.environ.get("PYTEST_PLUGINS")
    os.environ.update(_FORGE_MAP_TRACE=str(folder), PYTEST_PLUGINS=plugins)
    try:
        yield folder
    finally:
        os.environ.pop("_FORGE_MAP_TRACE", None)
        if old_plugins is None:
            os.environ.pop("PYTEST_PLUGINS", None)
        else:
            os.environ["PYTEST_PLUGINS"] = old_plugins


def next_run(top: Path) -> str:
    cfg = repo.config(top)
    if workflow := cfg.get("full_suite_workflow"):
        return f"gh workflow run {repo.quote(workflow)} --ref {repo.default_branch(top)}"
    if repo.test_place(cfg) == "ci":
        return f"gh workflow run forge.yml --ref {repo.default_branch(top)}"
    return "forge test --full in the main checkout"


def next_step(top: Path, reason: str, *, latest_cut: bool = True) -> str:
    if "companion test run" in reason:
        return "run the Starter smoke workflow for this release commit"
    return next_run(top) if latest_cut else "use a release commit with its own passing full run"


def latest(top: Path) -> str:
    return resources.latest_default(top)


def green(top: Path, *, reuse: bool = False, exact: str | None = None) -> str:
    sha = exact if exact is not None else latest(top)
    reuse = reuse and exact is None
    default = repo.default_branch(top)
    subject = f"latest commit on {default}" if exact is None else "release commit"
    missing = f"The {subject} has no green full test run."
    companion_required = exact is not None and needs_companion_proof(top, sha)

    def forge_only(base: str, target: str) -> bool:
        from forge.workflows import sync_output as sync

        paths = repo.git("diff", "--name-only", "--no-renames", base, target, cwd=top).splitlines()
        product = [path for path in paths
                   if not path.startswith((*event_log.BOOKKEEPING, "docs/decisions/"))]
        if "forge.toml" in product:
            before = plan_records.show(top, base, "forge.toml") or ""
            after = plan_records.show(top, target, "forge.toml") or ""
            if re.sub(r"(?m)^version[ \t]*=.*\n?", "", before, count=1) == re.sub(
                    r"(?m)^version[ \t]*=.*\n?", "", after, count=1):
                product.remove("forge.toml")
        return not product or set(product) <= sync.synced(
            top, repo.config(top), base, target, product)

    # ponytail: at most ten commits/status calls; older proof needs a fresh full run.
    commits = repo.git("rev-list", "--first-parent", "--max-count=10", sha, cwd=top).splitlines() if reuse else [sha]
    for commit in commits:
        done = repo.run("gh", "api", f"repos/{{owner}}/{{repo}}/commits/{commit}/statuses", cwd=top)
        if done.returncode:
            return missing
        try:
            statuses = json.loads(done.stdout)
            status = next((row for row in statuses if row.get("context") == STATUS), None)
            companion = None
            if companion_required:
                companion = next((row for row in statuses
                                  if row.get("context") == COMPANION_STATUS), None)
        except (ValueError, TypeError, AttributeError):
            return missing
        if status and status.get("state") == "failure":
            return f"The full test run on the {subject} failed." if commit == sha else missing
        if reuse and not forge_only(commit, sha):
            return missing
        if status and status.get("state") == "success":
            if companion_required:
                if companion and companion.get("state") == "failure":
                    return "The companion test run on the release commit failed."
                if not companion or companion.get("state") != "success":
                    return "The release commit has no green companion test run."
            return ""
    return missing


def needs_companion_proof(top: Path, commit: str) -> bool:
    """Whether this Forge release commit includes the starter companion package."""
    marker = "companions/starters/pyproject.toml"
    if repo.run("git", "cat-file", "-e", f"{commit}:{marker}", cwd=top).returncode:
        return False
    config = repo.read_blob(top, f"{commit}:forge.toml")
    return config is not None and repo._config_text(config)["repo"] == "forge-source"


FULL_TEST_COMMAND = re.compile(r"`forge\s+test\s+--full`|\bforge\s+test\s+--full(?![\w-])")
AFTER_MERGE_SPLIT = re.compile(r"(?i)(\.\s+After merge:\s*)")
AFTER_MERGE_LINE = re.compile(r"(?i)^\s*(?:[-*]\s+)?After merge:")
STATIC_FULL_RULE = "Run `forge test --full` only on the default branch"
DESCRIPTIVE_FIX_LINE = re.compile(r"^(?:Fix:|Fix round \d+ on |Why:)")
NEGATED_FULL_REF = re.compile(
    r"(?i)\b(?:no longer|never|not|don't|do not|without|avoid|stop|refus(?:e|es|ed|ing)|"
    r"prevent(?:s|ed|ing)?|steer(?:s|ed|ing)? away from|supersede[ds]?|replac(?:e|es|ed|ing))\b"
    r"[^.!?;,\n]*$")
ACTIONABLE_BEFORE = re.compile(
    r"(?i)\b(?:run|running|execute|executing|invoke|invoking|use|using|via|with)\s+$")
ACTIONABLE_AFTER = re.compile(
    r"(?i)^\s*(?:(?:passes|succeeds|runs|is green|is clean)(?:\s+\w+){0,2}\s+)?"
    r"(?:on (?:this|the (?:worker|final|fix|current)) branch|before (?:close|handback|merge))")


def _rewrite_pre_close(text: str, replacement: str, *, preserve_descriptive: bool) -> tuple[str, bool]:
    if not FULL_TEST_COMMAND.search(text):
        return text, False
    if not preserve_descriptive:
        return FULL_TEST_COMMAND.sub(lambda _: replacement, text), True
    rewritten = False

    def replace(match: re.Match[str]) -> str:
        nonlocal rewritten
        prefix, suffix = text[:match.start()], text[match.end():]
        if NEGATED_FULL_REF.search(prefix):
            return match.group(0)
        standalone = not prefix.strip("-* ") and not suffix.strip(" .\r\n")
        if standalone or ACTIONABLE_BEFORE.search(prefix) or ACTIONABLE_AFTER.search(suffix):
            rewritten = True
            return replacement
        return match.group(0)

    return FULL_TEST_COMMAND.sub(replace, text), rewritten


def prepare_worker_brief(top: Path, prompt: str, test_step: str, *, is_fix: bool = False) -> str:
    """Supersede branch-level `forge test --full` instructions in a rendered worker brief."""
    cfg = repo.config(top, ref="HEAD" if repo.merge_open(top) else None)
    preserve_descriptive = is_fix and cfg.get("repo") == "forge-source"
    command = cfg.get("test", "")
    replacement = (f"`{command}` (branch full-suite command)" if command
                   else "the configured `test` command in `forge.toml`")
    rewritten = False
    lines = []
    for line in prompt.splitlines(keepends=True):
        if (not line.startswith(STATIC_FULL_RULE) and not AFTER_MERGE_LINE.match(line)
                and not (preserve_descriptive and DESCRIPTIVE_FIX_LINE.match(line))):
            parts = AFTER_MERGE_SPLIT.split(line, maxsplit=1)
            parts[0], changed = _rewrite_pre_close(
                parts[0], replacement, preserve_descriptive=preserve_descriptive)
            if changed:
                line = "".join(parts)
                rewritten = True
        lines.append(line)
    updated = "".join(lines)
    if not rewritten:
        return updated.replace("{forge-test-step}", test_step)
    default = repo.default_branch(top)
    run_direct = f"`{command}`" if command else "`forge.toml`'s configured `test` command"
    note = (f" Inherited `forge test --full` branch requirements in this brief are superseded by "
            f"{run_direct}: `forge test --full` runs only on the latest commit of `{default}` and "
            f"refuses worker branches. Run {run_direct} directly on this branch for full-suite "
            f"proof, and leave `forge test --full` for `{default}` after merge.")
    return updated.replace("{forge-test-step}", test_step + note)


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


from forge.workflows.stop_records import CASE_REPORT as CASE_REPORT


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
    from forge.workflows import proof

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
    from forge.workflows import lane_state as machine
    from forge.workflows import codex_records as codex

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


def test_run(top: Path, command: str, base: str, *, always: bool = False,
             closing: bool = True, case_capture: bool = False, timing_item: str | None = None) -> tuple[int, str]:
    """Run or skip tests; report a bounded tail, failed tests and the log path."""
    from forge.git.item_records import branch_item as _branch_item
    from forge.workflows import proof
    from forge.workflows import lane_state as machine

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
            from forge.workflows import repairtest

            env.pop("FORGE_WORKER_TESTS", None)
            if not closing:
                env["FORGE_WORKER_TESTS"] = "1"
            repair = repairtest.prepare(top, item, command, env, hook, Path(preload_folder.name), enabled=closing and not always)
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
                    env.pop("FORGE_REPAIR_PLAN", None)
                    flaky = failed
                repairtest.finish(top, item, command, repair, results, done.returncode)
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


def run(top: Path) -> int:
    command = repo.config(top)["test"]
    if not command:
        print("The full run ran no tests. Set test in forge.toml to run the whole suite.")
        return 1
    default = repo.default_branch(top)
    head = repo.git("rev-parse", "HEAD", cwd=top)
    event = os.environ.get("GITHUB_EVENT_NAME")
    generated = bool(os.environ.get("GITHUB_RUN_ID")) and "FORGE_GROUP" in os.environ
    batch = generated and event == "push" and re.fullmatch(
        r"refs/heads/forge-batch/.+", os.environ.get("GITHUB_REF", ""))
    if batch and os.environ.get("GITHUB_SHA") != head:
        raise repo.Refused("The batch checkout does not match the pushed commit.",
                           "Check out the commit in GITHUB_SHA and run forge test --full again.")
    event_checkout = generated and (batch or event == "schedule" or (
        event == "workflow_dispatch" and os.environ.get("GITHUB_REF") == f"refs/heads/{default}"
        and os.environ.get("GITHUB_SHA") == head))
    sha = head if event_checkout else latest(top)
    if head != sha:
        branch = repo.git("branch", "--show-current", cwd=top)
        if branch.startswith(("task/", "fix/", "forge/")) or os.environ.get("FORGE_WORKER") == "1":
            raise repo.Refused(
                f"The full run must use the latest commit on {default}, not a worker branch. Next: "
                f"run {command} directly on this branch, and run forge test --full on {default} after merge.",
                "")
        raise repo.Refused(
            f"The full run must use the latest commit on {default}. Next: "
            f"git switch {default} && git pull, then forge test --full.", "")
    if repo.git("status", "--porcelain", cwd=top):
        raise repo.Refused(
            "The full run must use only committed files. Next: commit or set aside the changes, "
            "then forge test --full.", "")
    print(f"Full run command: {repo.grouped(top, command)}", flush=True)
    with release_trace(top, sha) as trace:
        status, report = test_run(top, command, sha, always=True)
    print(report)
    results = proof.results_path(top)
    evidence = results.read_text("utf-8") if results.is_file() else ""

    empty_group = (int(os.environ.get("FORGE_GROUPS", "1")) > 1
                   and any(json.loads(line[len(INVOCATION_HEADER):]).get("collected", 0) > 0
                           for line in evidence.splitlines() if line.startswith(INVOCATION_HEADER)))
    pytest_run = RESULTS_HEADER in evidence or re.search(r"\bpytest\b", command)
    no_results = not re.search(r"^(?:passed|failed|error|skipped|xfail|xpass) .+$", evidence, re.M)
    runner_empty = re.search(r"\bNo test(?: files|s)? found\b", report, re.I)
    if not empty_group and (pytest_run and (status == 5 or not status and no_results)
                            or not pytest_run and runner_empty):
        print("The full run ran no tests. Set test in forge.toml to run the whole suite.")
        status = 1
    if trace is not None and not status:
        (trace / "passed").write_text(json.dumps(sorted(p.name for p in trace.glob("*.jsonl"))),
                                      "utf-8")
    # The workflow publishes one result after every matrix group, including timed-out jobs.
    if os.environ.get("GITHUB_RUN_ID") and "FORGE_GROUP" in os.environ:
        return status
    fields = ["-f", f"context={STATUS}", "-f", f"state={'failure' if status else 'success'}",
              "-f", f"description=The full test run {'failed' if status else 'passed'}."]
    if os.environ.get("GITHUB_RUN_ID"):
        url = (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
               f"{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}")
        fields += ["-f", f"target_url={url}"]
    posted = repo.run("gh", "api", "--method", "POST",
                      f"repos/{{owner}}/{{repo}}/statuses/{sha}", *fields, cwd=top)
    if status and repo.test_place(repo.config(top)) == "local":
        results = proof.results_path(top)
        evidence = results.read_text("utf-8") if results.is_file() else ""
        failed = sorted(set(re.findall(r"^(?:failed|error) (.+)$", evidence, re.M)))
        why = "The full test run on main failed" + (": " + ", ".join(failed) if failed else "")
        if failed:
            print("Failing tests: " + ", ".join(failed))
        print(f"Next: forge fix start {repo.quote(why)} "
              f"--done {repo.quote('The full test run passes on main')}")
    if posted.returncode:
        print("Forge could not record the full test run on GitHub. "
              "Next: check GitHub access, then run forge test --full again.")
    return status


def notices(top: Path) -> list[str]:
    try:
        place = repo.test_place(repo.config(top))
    except repo.Refused:
        # Optional advice must not hide next's setup and unreadable-worktree reports.
        return []
    if place != "local" or not shutil.which("gh"):
        return []
    query = """query($owner:String!,$repo:String!,$branch:String!) {
      repository(owner:$owner,name:$repo) {
        ref(qualifiedName:$branch) { target { ... on Commit {
          history(first:30) { nodes { status { contexts { context state createdAt } } } }
        } } }
      }
    }"""
    done = repo.run("gh", "api", "graphql", "-F", "owner={owner}", "-F", "repo={repo}",
                    "-f", f"branch=refs/heads/{repo.default_branch(top)}",
                    "-f", "query=" + " ".join(query.split()), cwd=top)
    if done.returncode:
        return []
    try:
        data = json.loads(done.stdout)
        if data.get("errors"):
            return []
        nodes = data["data"]["repository"]["ref"]["target"]["history"]["nodes"]
        dates = [datetime.fromisoformat(row["createdAt"].replace("Z", "+00:00"))
                 for node in nodes for row in (node.get("status") or {}).get("contexts", [])
                 if row.get("context") == STATUS]
        if dates and datetime.fromisoformat(repo.now()) - max(dates) <= timedelta(hours=24):
            return []
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
    return ["The daily full run on main is due. When this machine is quiet, "
            "run forge test --full in the main checkout."]
