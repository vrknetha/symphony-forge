"""Check CI's selection for one committed builder round."""
import json
import os
import re
import shlex
import subprocess
import tempfile
import time
from pathlib import Path

from forge.workflows import repo_runtime as repo
from forge.adapters import process_control
from forge.workflows import proof, quicktest, selection
from forge.workflows import lane_state as machine

LIMIT_SECONDS = 120
DEFER = "The regular checks will cover these tests."
RUNNERS = {"python", "vitest", "jest"}
SETUP = re.compile(r"(?:cd\s+|(?:export|set)\s+\w+=|(?:uv|poetry) sync\b|"
                   r"(?:npm|pnpm|yarn|bun) (?:ci|install)\b)")


def known_setup(part: str) -> bool:
    if SETUP.match(part):
        return True
    words = shlex.split(part)
    return (len(words) == 3 and words[1] == "-c" and bool(re.fullmatch(
        r"python(?:3(?:\.\d+)?)?(?:\.exe)?", words[0].replace("\\", "/").rsplit("/", 1)[-1])))


class Expired(Exception):
    pass


class Round:
    def __init__(self, entry, files, commits, base, folder, deadline):
        self.entry = entry
        self.files = files
        self.commits = set(commits)
        self.base = base
        self.folder = folder
        self.deadline = deadline
        self.failure = Path(folder) / "pytest-failed"

    def proof_tests(self) -> list[str]:
        names = []
        for sha, message, _ in repo.commit_log(Path.cwd(), self.base):
            if sha in self.commits and (paragraph := re.search(
                    r"^Proof list\b[^\n]*?:.*", message, re.M | re.S)):
                names.extend(name for tests in proof._parsed(paragraph[0]).values()
                             for name in tests if proof.TEST_NAME.fullmatch(name))
        return list(dict.fromkeys(names))

    def pytest_failure_hook(self) -> str:
        return f"""
@pytest.hookimpl(specname="pytest_runtest_logreport")
def pytest_round_failure(report):
    if report.failed:
        pathlib.Path({self.failure.as_posix()!r}).touch()

def pytest_collectreport(report):
    if report.failed:
        pathlib.Path({self.failure.as_posix()!r}).touch()
"""

    def execute(self, command, env, *, discovery=False, javascript=False):
        if self.deadline <= time.monotonic():
            raise Expired(False)
        log = Path(self.entry["output_path"])
        with log.open("ab") as output, tempfile.TemporaryFile() as listing:
            start = output.tell()
            with subprocess.Popen(command, shell=True, env=env, stdin=subprocess.DEVNULL,
                                  stdout=listing if discovery else output, stderr=output,
                                  **process_control.GROUP) as process:
                try:
                    status = process.wait(timeout=max(0, self.deadline - time.monotonic()))
                except BaseException as error:
                    process_control._stop(process_control.identity(process.pid) or {"pid": process.pid}, True)
                    process.wait()
                    if not isinstance(error, subprocess.TimeoutExpired):
                        raise
                    print(output_since(log, start), end="", flush=True)
                    raise Expired(not discovery and (self.failure.exists()
                                  or (javascript and javascript_failed(log, start)))) from None
            print(output_since(log, start), end="", flush=True)
            listing.seek(0)
            return status, listing.read().decode("utf-8", "replace")


def output_since(log: Path, start: int) -> str:
    with log.open("rb") as output:
        output.seek(max(start, log.stat().st_size - selection.TEST_LOG_LIMIT))
        return output.read().decode("utf-8", "replace")


def javascript_failed(log: Path, start: int) -> bool:
    with log.open("rb") as output:
        output.seek(start)
        return any(selection.vitest_failures([line.decode("utf-8", "replace")]) for line in output)


def js_round(check, top, base, setup, kind, part, passthrough):
    commands = quicktest.round_js_commands(top, setup, kind, part, passthrough, base)
    if commands is None:
        print("Cannot list this test command separately. " + DEFER)
        return 0
    discover, execute = commands
    env = dict(os.environ)
    workers = machine.test_cpus(check.entry)
    env["FORGE_TEST_CPUS"] = workers
    selection.node_worker_environment(env, check.folder)
    status, result = check.execute(selection.node_worker_budget(discover, workers),
                                   env, discovery=True)
    try:
        entries = json.loads(result)
        if not isinstance(entries, list):
            raise ValueError
        paths = sorted({entry if isinstance(entry, str) else entry["file"] for entry in entries})
    except (ValueError, TypeError, KeyError):
        paths = None
    if status or paths is None:
        print("Could not list related tests. " + DEFER)
        return 0
    if not paths:
        print("No tests ran: no related tests were selected.")
        return 0
    print("Related tests: " + ", ".join(paths), flush=True)
    command = " && ".join([*setup, selection.node_worker_budget(execute, workers)])
    return check.execute(command, env, javascript=True)[0]


def handback() -> int:
    """Check committed proof and UI as close does, without recording a test run."""
    from forge.workflows import app_baseline, githooks
    from forge.git import item_records as task
    from forge.workflows import plan_records as story

    top = repo.root()
    if repo.git("status", "--porcelain", cwd=top):
        raise repo.Refused("Commit your changes, then rerun forge test --handback.", "")
    cfg = repo.config(top)
    item, state = task.branch_item(repo.current_branch(top), top) or (None, {})
    base = githooks.fix_base(top, state, story.landed_ref(top), "HEAD")
    failed = False
    if item:
        passed, lines = proof.check(top, item, base, "", ran=False, head="HEAD")
        for line in lines:
            print(line, flush=True)
        failed = not passed

    files = repo.git("diff", "--name-only", "-z", "--no-renames", base, "HEAD", cwd=top).split("\0")
    try:
        app_baseline.check(top, cfg, base, files)
    except repo.Refused as error:
        print(str(error).partition("\nNext:")[0], flush=True)
        failed = True

    steps = quicktest.lint_steps(top, cfg, base)
    if steps:
        entry = machine.join("test", top, item, None, None)
        try:
            machine.started(entry, os.getpid())
            for command in steps:
                if subprocess.run(command, cwd=top, shell=True).returncode:
                    print(f"Lint failed: {command}", flush=True)
                    failed = True
        finally:
            machine.leave(entry)
    if failed:
        print("Fix the reported problems, commit the repairs and rerun forge test --handback.")
    return int(failed)


def run(raw_base: str, *, run_pytest) -> int:
    top = repo.root()
    if repo.git("status", "--porcelain", cwd=top):
        raise repo.Refused("Commit your changes, then rerun forge test --round.", "")
    resolved = repo.run("git", "rev-parse", "--verify", "--end-of-options",
                        raw_base + "^{commit}", cwd=top)
    base = resolved.stdout.strip()
    if resolved.returncode or repo.run("git", "merge-base", "--is-ancestor", base, "HEAD", cwd=top).returncode:
        raise repo.Refused("Use a round base that is an ancestor of HEAD, then rerun forge test --round.", "")
    original = Path.cwd()
    os.chdir(top)
    try:
        return _run(top, base, run_pytest=run_pytest)
    finally:
        os.chdir(original)


def _run(top: Path, base: str, *, run_pytest) -> int:
    from forge.workflows import review_records as review

    direct = selection.git_files("diff", "--no-renames", "--name-only", base, "HEAD")
    commits = repo.git("rev-list", "--first-parent", "--no-merges", f"{base}..HEAD").splitlines()
    files = direct
    if repo.git("rev-list", "--first-parent", "--merges", f"{base}..HEAD"):
        touched = {path for sha in commits for path in selection.git_files(
            "diff-tree", "--no-commit-id", "--no-renames", "-r", "--name-only", sha)}
        files = [path for path in direct if path in touched]
    if not files:
        print("No tests ran: there are no committed changes in this round.")
        return 0

    cfg = repo.config(top)
    command = repo.grouped(top, quicktest.group_command(cfg)).replace("{base}", base)
    parts = quicktest.test_parts(top, command, follow_directories=True)
    runners = [(index, kind) for index, (kind, _, _) in enumerate(parts) if kind in RUNNERS]
    if (len(runners) != 1 or runners[0][0] != len(parts) - 1
            or any(match["operator"] != "&&" for match in quicktest._operators(command))
            or any(not known_setup(part) for kind, part, _ in parts if kind not in RUNNERS)):
        print("Cannot select tests safely from this test command. " + DEFER)
        return 0
    index, kind = runners[0]
    if kind != "python" and files != direct:
        print("Cannot isolate incoming changes in this test command. " + DEFER)
        return 0
    item = review.branch_item(repo.current_branch(top), top)
    entry = machine.join("test", top, item[0] if item else None, None, None)
    deadline = time.monotonic() + LIMIT_SECONDS
    try:
        # Discovery and execution can be separate processes, but share one admission.
        machine.started(entry, os.getpid())
        with tempfile.TemporaryDirectory(prefix="forge-round-") as folder:
            check = Round(entry, files, commits, base, folder, deadline)
            if kind == "python":
                return run_pytest(base, command, entry, round_run=check)
            _, part, passthrough = parts[index]
            return js_round(check, top, base, [step for _, step, _ in parts[:index]], kind,
                            part, passthrough)
    except Expired as error:
        print(f"The round check reached its {LIMIT_SECONDS}-second limit. " + DEFER)
        return int(error.args[0])
    finally:
        machine.leave(entry)
