"""Hold a branch when the default branch fails all the same tests."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path, PureWindowsPath

from forge import repo, review
from forge.workflows import stops
from forge.workflows import task_records as task
from forge.workflows import lane_state as machine
from forge.state import locks as codex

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
    nodes = {line[2:] for line in block}
    if any(PureWindowsPath(node.partition("::")[0]).suffix.lower() not in {".py", ".pyw"}
           for node in nodes):
        return set()
    return nodes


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


def _case_report(text: str) -> dict | None:
    """Read complete named failures captured by the additive runner reporters."""
    from forge.fasttest import CASE_REPORT

    found = {}
    for line in clean_log(text).splitlines():
        if not line.startswith(CASE_REPORT):
            continue
        if found:
            return None
        try:
            report = json.loads(line[len(CASE_REPORT):])
        except ValueError:
            return None
        if (not isinstance(report, dict) or report.get("complete") is not True
                or not isinstance(report.get("command"), str) or not report["command"]
                or not isinstance(report.get("template"), str) or not report["template"]
                or type(report.get("group")) is not int or report["group"] < 1
                or type(report.get("groups")) is not int or report["groups"] < report["group"]
                or not isinstance(report.get("unsharded"), bool)
                or not isinstance(report.get("failed"), list)):
            return None
        for case in report["failed"]:
            if (not isinstance(case, list) or len(case) != 4
                    or not all(isinstance(case[index], str) and case[index] for index in (0, 2, 3))
                    or not isinstance(case[1], str)
                    or case[0] not in {"pytest", "vitest", "playwright"}):
                return None
        found = report
    return found


def _job_group(name: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"test group (\d+) of (\d+)", name)
    return (int(match[1]), int(match[2])) if match else None


def _case_ids(report: dict) -> set[tuple[str, str, str, str]]:
    return {(runner, project, path.replace("\\", "/"), title)
            for runner, project, path, title in report["failed"]}


def _pytest_cases(ids: set[str]) -> set[tuple[str, str, str, str]]:
    cases = set()
    for node in ids:
        path, separator, title = node.partition("::")
        if separator:
            cases.add(("pytest", "", path.replace("\\", "/"), title))
    return cases


def _pytest_ids(cases: set[tuple[str, str, str, str]]) -> list[str]:
    return sorted(f"{path}::{title}" for runner, _, path, title in cases if runner == "pytest")


def _case_name(case: tuple[str, str, str, str]) -> str:
    runner, project, path, title = case
    return f"{runner} {project} {path}::{title}" if project else f"{runner} {path}::{title}"


def _full_group_count(top: Path, config: dict, test: str) -> int | None:
    fixed = re.search(r"\{group\}/([1-9]\d*)\b", test)
    if fixed:
        return int(fixed[1])
    from forge.workflows import quicktest

    groups = config.get("groups")
    if groups is None:
        groups = 6 if repo.pytest_split(top, test) else 1
    if type(groups) is not int or groups < 1:
        return None
    if quicktest.group_warning(top, {**config, "fast_test": "", "groups": groups}):
        return 1
    return groups


def _same_dynamic_layout(test: str, groups: int, reports: list[dict]) -> bool:
    if "{group}" not in test or "{groups}" not in test or re.search(r"\{group\}/[1-9]\d*\b", test):
        return False
    if not reports:
        return False
    for report in reports:
        if (report["unsharded"] or report["template"] != test or report["groups"] != groups):
            return False
        expected = test.replace("{group}", str(report["group"])).replace("{groups}", str(groups))
        if report["command"] != expected:
            return False
    return True


def _replay_groups(test: str, groups: int, reports: list[dict], jobs: list[str]) -> list[int]:
    if (len(reports) == len(jobs) and all(_job_group(name) for name in jobs)
            and _same_dynamic_layout(test, groups, reports)):
        return sorted({match[0] for name in jobs if (match := _job_group(name))})
    return list(range(1, groups + 1))


def _test_job(name: str) -> bool:
    return name.lower() in {"test", "tests"} or _job_group(name) is not None


def _run_test(top: Path, item: str, command: str, base: str, group: int, groups: int) -> tuple[int, str]:
    previous_group = os.environ.get("FORGE_GROUP")
    previous_groups = os.environ.get("FORGE_GROUPS")
    try:
        os.environ["FORGE_GROUP"] = str(group)
        os.environ["FORGE_GROUPS"] = str(groups)
        from forge.workflows import fasttest
        return fasttest.test_run(top, command, base, always=True, closing=False, case_capture=True,
                               timing_item=item)
    finally:
        if previous_group is None:
            os.environ.pop("FORGE_GROUP", None)
        else:
            os.environ["FORGE_GROUP"] = previous_group
        if previous_groups is None:
            os.environ.pop("FORGE_GROUPS", None)
        else:
            os.environ["FORGE_GROUPS"] = previous_groups


def _replay_failures(top: Path, item: str, command: str, base: str, group: int,
                     groups: int) -> set[tuple[str, str, str, str]] | None:
    code, output = _run_test(top, item, command, base, group, groups)
    if not code:
        return set()
    report = _case_report(output)
    if report is None:
        return None
    cases = _case_ids(report) if report else _pytest_cases(_ids(output))
    return cases or None


def _failure_evidence(failing: list[tuple[str, str]]) -> tuple[
        set[tuple[str, str, str, str]], list[dict], list[str]] | None:
    grouped = any(_job_group(name) for name, _ in failing)
    cases: set[tuple[str, str, str, str]] = set()
    reports: list[dict] = []
    names = []
    for name, log in failing:
        if grouped and name.lower() == "tests":
            continue
        if not _test_job(name):
            return None
        names.append(name)
        report = _case_report(log)
        if report is None:
            return None
        if report:
            group = _job_group(name)
            if group and (report["group"], report["groups"]) != group:
                return None
            failures = _case_ids(report)
            if not failures:
                return None
            reports.append(report)
            cases.update(failures)
        else:
            ids = _ids(log)
            if not ids:
                return None
            cases.update(_pytest_cases(ids))
    return (cases, reports, names) if cases else None


def _find_or_start(main: Path, base: str, ids: list[str]) -> str | None:
    from forge.workflows import runner_env as runner, work_queue

    for item, branch, _, state in work_queue.runner_local_started(main):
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
    evidence = _failure_evidence(failing)
    if not evidence:
        return False
    cases, reports, jobs = evidence
    javascript = any(case[0] in {"vitest", "playwright"} for case in cases)
    ids = sorted(_case_name(case) for case in cases) if javascript else _pytest_ids(cases)
    try:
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
                    config = repo.config(tree)
                    test = config.get("test", "")
                    if javascript:
                        command = test
                        groups = _full_group_count(tree, config, test)
                        if not test or groups is None:
                            return False
                        replay_groups = _replay_groups(test, groups, reports, jobs)
                    else:
                        command = _command(test, ids)
                        if not command:
                            return False
                        groups, replay_groups = 1, [1]
                    # A failed shell command can stop before another runner. Run each group
                    # separately and match only the named cases we actually saw.
                    results = [_replay_failures(tree, item, command, base, group, groups)
                               for group in replay_groups]
                    if None in results or not cases <= set().union(*(result for result in results if result)):
                        return False
                finally:
                    repo.git("worktree", "remove", "--force", str(tree), cwd=main)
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
    previous = state.get(FIELD)
    if previous and previous != RELEASED and previous != fix:
        state.setdefault("steps", []).append({"step": "default branch release", "repair": previous,
                                               "at": repo.now()})
    if fix and fix != RELEASED and fix != previous:
        state.setdefault("steps", []).append({"step": "default branch hold", "repair": fix,
                                               "at": repo.now()})
    if fix is None:
        state.pop(FIELD, None)
    else:
        state[FIELD] = fix
    repo.commit_state(f"Update the default branch repair wait for {item}",
                      repo.write_state(item, state, top), top=top)
