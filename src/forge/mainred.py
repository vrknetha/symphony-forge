"""Hold a branch when the default branch fails all the same tests."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path, PureWindowsPath

from forge import codex, machine, repo, review, stops, task

WHY = "The default branch fails these tests: "
FIELD = "main_red_fix"
RELEASED = "released"


def clean_log(text: str) -> str:
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text).replace("\r", "\n")
    return re.sub(r"(?m)^(?:[^\t\n]*\t[^\t\n]*\t)?\d{4}-\d\d-\d\dT\S+[ \t]?", "", text)


def _ids(text: str) -> set[str]:
    lines = clean_log(text).splitlines()
    start = next((n for n in range(len(lines) - 1, -1, -1) if lines[n] == "Failed tests:"), None)
    if start is None:
        return set()
    end = next((n for n in range(start + 1, len(lines)) if lines[n].startswith("Full test log:")), None)
    if end is None:
        return set()
    block = lines[start + 1:end]
    if any(not line.startswith("- ") or "::" not in line[2:] for line in block):
        return set()
    return {line[2:] for line in block}


def _command(test: str, ids: list[str]) -> str:
    if any(token in test for token in ("&", ";", "|", "\n")):
        return ""
    words = shlex.split(test)
    if "pytest" not in words:
        return ""
    start = words.index("pytest") + 1
    command = words[:start]
    arguments = iter(words[start:])
    for word in arguments:
        if word in {"-o", "-n", "--timeout", "--timeout-method", "-c", "-p", "-k", "-m",
                    "--maxfail", "--tb", "--capture", "--rootdir", "--durations", "--durations-min"}:
            command.extend((word, next(arguments)))
        elif word in {"-q", "-v", "-vv", "-x", "-s", "--disable-warnings", "--strict-markers",
                      "--strict-config", "--lf", "--ff"} or word.startswith(("--timeout=", "--timeout-method=",
                                                                                "--maxfail=", "--tb=")):
            command.append(word)
        elif word.startswith("-"):
            return ""
    for node in ids:
        file = PureWindowsPath(node.partition("::")[0])
        if not file.parts or file.anchor or ".." in file.parts or node.startswith(("-", "@")):
            return ""
    if os.name == "nt":
        if any(re.search(r'[%!&|<>^"()]', node) for node in ids):
            return ""
        return subprocess.list2cmdline(command + ids)
    return shlex.join(command + ids)


def _find_or_start(main: Path, base: str, ids: list[str]) -> str | None:
    from forge import runner

    for item, branch, _, state in runner._local_started(main):
        why = state.get("why", "")
        if (branch.startswith("fix/") and why.startswith(WHY) and not task._merged(base, item, main)
                and all(re.search(r"(?:^|, )" + re.escape(node) + r"(?=, |$)", why[len(WHY):])
                        for node in ids)):
            return item
    joined = ", ".join(ids)
    env = runner._runner_env()
    env.pop("FORGE_RUNNER", None)
    started = subprocess.run(
        runner._child_cmd(["fix", "start", WHY + joined, "--done",
                           f"These tests pass on the default branch: {joined}", "--kind", "backend"]),
        cwd=main, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if not started.returncode:
        match = re.search(r"(?m)^Started fix ([a-z0-9-]+) on fix/", started.stdout)
        if match:
            fix = match[1]
            stops.failure(main, f"The default branch fails {joined}. Forge is waiting for {fix}.")
            return fix
    return None


def hold(top: Path, item: str, failing: list[tuple[str, str]]) -> bool:
    state = repo.read_state(item, top) or {}
    if state.get(FIELD) == RELEASED or state.get("why", "").startswith(WHY):
        return False
    grouped = any(re.fullmatch(r"test group \d+ of \d+", name) for name, _ in failing)
    reports = [_ids(log) for name, log in failing if not (grouped and name == "tests")]
    if not reports or not all(reports):
        return False
    ids = sorted(set().union(*reports))
    try:
        command = _command(repo.config(top).get("test", ""), ids)
        if not command:
            return False
        main = machine.main_checkout(top)
        default = repo.default_branch(main)
        base = f"origin/{default}"
        folder = repo.forge_dir(main)
        with codex._one_at_a_time(folder / "main-red.lock"):
            repo.git("fetch", "-q", "origin", default, cwd=main)
            with tempfile.TemporaryDirectory(dir=folder, prefix="main-red-") as temp:
                tree = Path(temp) / "default"
                repo.git("worktree", "add", "-q", "--detach", str(tree), base, cwd=main)
                try:
                    code, output = review.test_run(tree, command, base, always=True, closing=False)
                finally:
                    repo.git("worktree", "remove", "--force", str(tree), cwd=main)
            if not code or not set(ids) <= _ids(output):
                return False
            fix = _find_or_start(main, base, ids)
    except (OSError, ValueError, StopIteration, subprocess.SubprocessError, repo.Refused):
        return False
    if not fix:
        return False
    save(top, item, state, fix)
    print(f"{item} waits for {fix}: the default branch fails {', '.join(ids)}.", flush=True)
    if not os.environ.get("FORGE_RUNNER"):
        print(f"Next: forge land {fix}", flush=True)
    return True


def ended(top: Path, base: str, fix: str) -> bool:
    if stops.stopped(top, fix) or stops.parked(top, fix) or task._merged(base, fix, top):
        return True
    for ref in (f"fix/{fix}", f"origin/fix/{fix}"):
        text = task.show(ref, repo.state_path(fix), top)
        if text and json.loads(text).get("status") == "dropped":
            return True
    return False


def save(top: Path, item: str, state: dict, fix: str | None) -> None:
    if fix is None:
        state.pop(FIELD, None)
    else:
        state[FIELD] = fix
    repo.commit_state(f"Update the default branch repair wait for {item}",
                      repo.write_state(item, state, top), top=top)
