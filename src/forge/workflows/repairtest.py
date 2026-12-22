"""Repair-round test ordering and skipping for local close runs."""
from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import re
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo, selection as fasttest

RESULT_LINE = re.compile(r"^(passed|failed|error|skipped|xfail|xpass) (.+)$", re.M)

REPAIR_HOOK = """import json, os, pathlib, pytest

PLAN = None
ROOT = []

def _load():
    global PLAN
    if PLAN is not None:
        return PLAN
    path = os.environ.get("FORGE_REPAIR_PLAN")
    if path and pathlib.Path(path).is_file():
        PLAN = json.loads(pathlib.Path(path).read_text("utf-8"))
    else:
        PLAN = {}
    return PLAN

def _rel(path_str):
    root = os.environ.get("FORGE_TEST_REPO", os.curdir)
    return pathlib.Path(os.path.relpath(ROOT[0] / path_str, root)).as_posix()

def _node_rel(nodeid):
    file, _, rest = nodeid.partition("::")
    return _rel(file) + ("::" + rest if rest else "")

@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    ROOT.append(pathlib.Path(str(config.rootdir)))
    plan = _load()
    if not plan:
        return
    prior = set(getattr(config, "_forge_prior_passed", []))
    prior.update(plan.get("prior_passed", []))
    config._forge_prior_passed = sorted(prior)
    skip = set(plan.get("skip_files", []))
    if not skip:
        return
    root = pathlib.Path(os.environ.get("FORGE_TEST_REPO", os.curdir)).resolve()
    ignore = list(config.option.ignore or [])
    for rel in sorted(skip):
        ignore.append(str(root / rel))
    config.option.ignore = ignore
    if config.args:
        kept, skipped_args = [], False
        for arg in config.args:
            file_part = arg.split("::", 1)[0]
            candidate = (ROOT[0] / file_part).resolve()
            try:
                rel = candidate.relative_to(root).as_posix()
            except ValueError:
                rel = ""
            if rel in skip:
                skipped_args = True
            else:
                kept.append(arg)
        if skipped_args and not kept:
            pytest.exit("Unchanged passing tests skipped.", returncode=0)
        if skipped_args:
            config.args = kept
            config.option.file_or_dir = kept

@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_sessionstart(session):
    yield  # xdist starts workers with this plugin before we clear it for child tests.
    os.environ.pop("FORGE_REPAIR_PLAN", None)
    plugins = ",".join(name for name in os.environ.pop("PYTEST_PLUGINS", "").split(",")
                       if name.strip() not in ("", "_forge_repair_tests"))
    os.environ.update({"PYTEST_PLUGINS": plugins} if plugins else {})

@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    plan = _load()
    if not plan:
        return
    skip = set(plan.get("skip_files", []))
    if skip:
        kept, dropped = [], []
        for item in items:
            file_rel = _rel(item.nodeid.split("::", 1)[0])
            (dropped if file_rel in skip else kept).append(item)
        if dropped:
            config.hook.pytest_deselected(items=dropped)
            items[:] = kept
    failed_nodes = set(plan.get("failed_nodes", []))
    failed_files = set(plan.get("failed_files", []))
    if failed_nodes or failed_files:
        def rank(item):
            node = _node_rel(item.nodeid)
            if node in failed_nodes:
                return 0
            if node.split("::", 1)[0] in failed_files:
                return 1
            return 2
        items.sort(key=rank)

@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session):
    plan = _load()
    if (plan and plan.get("skip_files")
            and session.exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED
            and not getattr(session, "testsfailed", 0)):
        session.exitstatus = pytest.ExitCode.OK
"""


@dataclasses.dataclass
class RepairPlan:
    enabled: bool = False
    skip_files: dict[str, dict[str, Any]] = dataclasses.field(default_factory=dict)
    failed_nodes: list[str] = dataclasses.field(default_factory=list)
    failed_files: list[str] = dataclasses.field(default_factory=list)
    cached_lines: list[str] = dataclasses.field(default_factory=list)


def cache_path(top: Path, item: str) -> Path:
    """Where local close remembers per-file test passes and failures across rounds."""
    return repo.forge_dir(top) / f"test-results-{item.replace('/', '-')}-cache.json"


def _read_cache(path: Path, command: str) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    if (data.get("command") != command
            or data.get("group") != os.environ.get("FORGE_GROUP", "1")
            or data.get("groups") != os.environ.get("FORGE_GROUPS", "1")):
        return {}
    return data


def _unchanged_files(top: Path, passed_files: dict[str, Any], failed_set: set[str]) -> dict[str, dict[str, Any]]:
    by_commit: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for rel_file, info in passed_files.items():
        if (not isinstance(rel_file, str) or rel_file in failed_set
                or not isinstance(info, dict) or not isinstance(info.get("commit"), str)
                or not isinstance(info.get("lines"), list)
                or not (top / rel_file).is_file()):
            continue
        by_commit.setdefault(info["commit"], []).append((rel_file, info))
    skip_files: dict[str, dict[str, Any]] = {}
    for commit, entries in by_commit.items():
        if repo.run("git", "merge-base", "--is-ancestor", commit, "HEAD", cwd=top).returncode != 0:
            continue
        changed = [name for name in repo.git("diff", "--no-renames", "--name-only", commit, "HEAD",
                                             cwd=top).splitlines()
                   if name and not name.startswith(".factory/")]
        if not changed:
            for rel_file, info in entries:
                skip_files[rel_file] = info
            continue
        with contextlib.chdir(top):
            picked, _, shared_changed, _ = fasttest.related(commit, round_files=changed)
        if shared_changed:
            continue
        affected = set(picked)
        for rel_file, info in entries:
            if rel_file not in affected:
                skip_files[rel_file] = info
    return skip_files


def prepare(top: Path, item: str, command: str, env: dict[str, str],
            hook: Path, temp_dir: Path, *, enabled: bool) -> RepairPlan:
    """Order prior failures first and skip unchanged passing test files on local close rounds."""
    if (not enabled or os.environ.get("GITHUB_ACTIONS") == "true"
            or repo.test_place(repo.config(top)) != "local"):
        return RepairPlan(enabled=False)
    data = _read_cache(cache_path(top, item), command)
    failed_files = [name for name in data.get("failed_files", [])
                    if isinstance(name, str) and (top / name).is_file()]
    failed_set = set(failed_files)
    failed_nodes = [node for node in data.get("failed_nodes", [])
                    if isinstance(node, str) and (top / node.split("::", 1)[0]).is_file()]
    skip_files = _unchanged_files(top, data.get("passed_files") or {}, failed_set)
    cached_lines = [line for info in skip_files.values() for line in info["lines"]]
    prior_passed = [line[len("passed "):] for line in cached_lines if line.startswith("passed ")]
    if skip_files or failed_nodes or failed_files:
        (hook / "_forge_repair_tests.py").write_text(REPAIR_HOOK, "utf-8")
        plan_file = temp_dir / "repair-plan.json"
        plan_file.write_text(json.dumps({
            "skip_files": sorted(skip_files),
            "failed_nodes": failed_nodes,
            "failed_files": failed_files,
            "prior_passed": prior_passed,
        }), "utf-8")
        env["FORGE_REPAIR_PLAN"] = str(plan_file)
        env["PYTEST_PLUGINS"] = ",".join(filter(None, [env.get("PYTEST_PLUGINS"),
                                                       "_forge_repair_tests"]))
    return RepairPlan(enabled=True, skip_files=skip_files, failed_nodes=failed_nodes,
                      failed_files=failed_files, cached_lines=cached_lines)


def _parse_outcomes(evidence: str) -> dict[str, list[tuple[str, str]]]:
    before, sep, after = evidence.partition(fasttest.RETRY_HEADER)
    by_file: dict[str, list[tuple[str, str]]] = {}
    for status, node in RESULT_LINE.findall(before):
        by_file.setdefault(node.split("::", 1)[0], []).append((status, node))
    if sep:
        retried: dict[str, list[tuple[str, str]]] = {}
        for status, node in RESULT_LINE.findall(after):
            retried.setdefault(node.split("::", 1)[0], []).append((status, node))
        by_file.update(retried)
    return by_file


def finish(top: Path, item: str, command: str, plan: RepairPlan,
           results: Path, returncode: int) -> None:
    """Save per-file test outcomes for the next round and restore skipped passing lines."""
    if not plan.enabled:
        return
    evidence = results.read_text("utf-8") if results.is_file() else ""
    ran_pytest = fasttest.INVOCATION_HEADER in evidence
    all_skipped = not ran_pytest and returncode == 0 and bool(plan.skip_files)
    if not ran_pytest and not all_skipped:
        return
    head = repo.resolve_commit(top, "HEAD")
    passed_files: dict[str, dict[str, Any]] = dict(plan.skip_files)
    failed_files: list[str] = []
    failed_nodes: list[str] = []
    for rel_file, outcomes in _parse_outcomes(evidence).items():
        if any(status in ("failed", "error") for status, _ in outcomes):
            passed_files.pop(rel_file, None)
            failed_files.append(rel_file)
            failed_nodes.extend(node for status, node in outcomes if status in ("failed", "error"))
        elif outcomes:
            passed_files[rel_file] = {
                "commit": head,
                "lines": [f"{status} {node}" for status, node in outcomes],
            }
    payload = {
        "command": command,
        "group": os.environ.get("FORGE_GROUP", "1"),
        "groups": os.environ.get("FORGE_GROUPS", "1"),
        "failed_nodes": sorted(dict.fromkeys(failed_nodes)),
        "failed_files": sorted(dict.fromkeys(failed_files)),
        "passed_files": passed_files,
    }
    cache_path(top, item).write_text(json.dumps(payload, sort_keys=True), "utf-8")
    if plan.cached_lines:
        results.parent.mkdir(exist_ok=True)
        prefix = "" if results.is_file() else fasttest.RESULTS_HEADER
        with results.open("a", encoding="utf-8") as sink:
            sink.write(prefix + "\n".join(plan.cached_lines) + "\n")
