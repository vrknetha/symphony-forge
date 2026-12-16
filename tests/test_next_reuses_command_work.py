"""Bound subprocesses, elapsed time and repeated work in src/forge/cli.py,
src/forge/time_records.py and src/forge/board_facts.py at the command boundary.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import _install
from test_close import env  # noqa: F401 -- pytest fixture
from test_land import _agent, land  # noqa: F401 -- pytest fixture
from test_machine_views_recent_finished_items import NOW, client, finished_fix, landed
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _wait_for,
    runner_cleanup,  # noqa: F401 -- pytest fixture
)
from test_story import DOC

STORY = "cheaper-next"


@pytest.mark.platform
@pytest.mark.parametrize("history", ["new"])
@pytest.mark.parametrize("command", ["board", "next"])
def test_1_next_reuses_work_within_a_command(repo, gh, monkeypatch, history, command):
    # One boundary test owns the speed contract: real git, real plans and time
    # records, only GitHub faked. Repeating stack lookups exceeds the call cap.
    client(repo, gh, history)
    monkeypatch.setenv("FORGE_NOW", NOW)
    files = {}
    digest = hashlib.sha1(b"blob %d\0" % len(DOC.encode()) + DOC.encode()).hexdigest()
    for n in range(12):
        key = f"ACTIVE-{n}"
        files[f".factory/stories/{key}/story.json"] = {"status": "approved", "title": key}
        files[f"plans/{key}.md"] = DOC
        files[f"plans/{key}.read.md"] = f"---\nround: 1\nread_hash: {digest}\n---\n\n## Round 1\n\nNo findings.\n"
    prs = []
    for n in range(120):
        name = f"done-{n}"
        state = finished_fix(name)
        files[f".factory/fixes/{name}.json"] = state
        record = {"state": {"status": "merged"}, "timings": [], "events": [
            {"id": f"{n}-{event}", "event": "progress", "item": name,
             "at": "2026-11-15T12:00:00+00:00", "text": "Saved work " * 20}
            for event in range(100)]}
        body = ("<!-- forge:begin -->\n<!-- forge:time-record " + json.dumps(record)
                + " -->\n<!-- forge:end -->")
        prs.append({"number": n + 1, "headRefName": f"fix/{name}", "state": "MERGED",
                    "title": state["why"], "body": body, "files": [],
                    "mergedAt": "2026-11-15T12:00:00+00:00"})
    landed(repo, monkeypatch, "2026-11-15T12:00:00+00:00", files)
    gh.respond("pr", "list", "--state", "merged", stdout=json.dumps(prs))

    # Observe real calls in the command process, without replacing any Forge
    # function or adding a production diagnostic just for this test.
    measurements = repo.bin / "next-work.json"
    shim = repo.bin / "forge"
    shim.write_text(shim.read_text("utf-8").replace("sys.exit(main())", f'''
import json, pathlib
counts = {{"parser_builds": 0, "record_copies": 0, "_combined": 0, "through_forge": 0}}
def observe(frame, event, arg):
    if event != "call":
        return
    code = frame.f_code
    if code.co_name == "_parser" and code.co_filename.endswith("cli.py"):
        counts["parser_builds"] += 1
    elif code.co_name in ("_combined", "through_forge"):
        counts[code.co_name] += 1
    elif code.co_name == "deepcopy":
        caller = frame.f_back
        while caller and caller.f_code.co_filename.endswith(("time_records.py", "board_facts.py")):
            if caller.f_code.co_name in ("_combined", "through_forge"):
                counts["record_copies"] += 1
                break
            caller = caller.f_back
sys.setprofile(observe)
try:
    status = main()
finally:
    sys.setprofile(None)
    pathlib.Path({json.dumps(measurements.as_posix())}).write_text(json.dumps(counts), encoding="utf-8")
sys.exit(status)
'''), encoding="utf-8")
    real_git = shutil.which("git")
    log = repo.bin / "git-calls.jsonl"
    _install(repo.bin, "git", f'''#!{sys.executable}
import pathlib, subprocess, sys
from json_log import append_json
append_json(pathlib.Path({json.dumps(log.as_posix())}), sys.argv[1:])
sys.exit(subprocess.run([{json.dumps(real_git)}, *sys.argv[1:]]).returncode)
''')
    before = len(gh.calls())
    started = time.monotonic()
    result = repo.forge(command, *(["--json"] if command == "board" else []), timeout=120)
    elapsed = time.monotonic() - started
    assert result.returncode == 0, result.stderr
    if command == "board":
        rows = {row["id"]: row for row in json.loads(result.stdout)["items"]}
        assert {f"done-{n}" for n in range(120)} <= rows.keys()
        for n in range(12):
            assert rows[f"ACTIVE-{n}"]["next"]["command"] == f"forge task start ACTIVE-{n}/SAVE"
    work = json.loads(measurements.read_text("utf-8"))
    assert work["parser_builds"] == 1, work
    if command == "board":  # plain next does not read finished work
        assert work["_combined"] >= 120 and work["through_forge"] >= 120, work
    assert work["record_copies"] == 0, work
    calls = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
    base_reads = [call for call in calls if call[:1] == ["show"]
                  and any("task/ACTIVE-" in arg and arg.endswith("/tasks/SAVE.json") for arg in call)]
    assert len(base_reads) <= 24, f"stack checks repeated: {len(base_reads)} base reads"
    assert len(calls) <= 250, f"next made {len(calls)} git calls"
    # Eight PR lists plus release, schedules, machine PRs, history and login. This GitHub answers nothing,
    # so nothing is cached: the board's failed full run reads the schedule lists once more.
    # The board also reads the current night's two run lists, the fallback history and the Actions link.
    network = gh.calls()[before:]
    nightly = []
    if command == "board":
        workflows = {f"repos/{{owner}}/{{repo}}/actions/workflows/{name}/runs"
                     for name in ("forge.yml", "forge-nightly-fallback.yml")}
        nightly = [call for call in network if call == ["repo", "view", "--json", "url", "--jq", ".url"]
                   or (call[0] == "api" and call[1] in workflows
                       and any(arg.startswith("created=") for arg in call))]
    assert len(nightly) == len({tuple(call) for call in nightly}) <= 4, nightly
    assert len(network) - len(nightly) <= (17 if command == "board" else 22), "next repeated network reads"
    budget = 90 if os.name == "nt" else 30
    assert elapsed < budget, f"next took {elapsed:.2f}s (budget {budget}s)"


def _plan_doc(title: str, rows: list[tuple[str, str, str, str, str]]) -> str:
    table = "\n".join(
        f"| {tid} | {name} | Delivers {tid} | 1 | `{scope}` | none | {after} | no | {dev} |"
        for tid, name, scope, after, dev in rows
    )
    return (
        f"# {title}\n\n## What changes for you\n\n- {title}.\n\n## Why\n\nKeep queue reads fast.\n\n"
        f"## Done when\n\n1. **{title} works.**\n\n## Risks\n\nRisks: none\n\n## For the builders\n\n"
        f"## Tasks\n\n| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |\n"
        f"|---|---|---|---|---|---|---|---|---|\n{table}\n\nNew moving parts: none\n"
    )


def _story_files(key: str, plan: str, login: str = "alice") -> dict[str, str | dict]:
    data = plan.encode("utf-8")
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    what = plan.split("## What changes for you\n", 1)[1].split("\n## Why", 1)[0].strip()
    done = plan.split("## Done when\n", 1)[1].split("\n## Risks", 1)[0].strip()
    digest = hashlib.sha256(f"{what}\n{done}".encode("utf-8")).hexdigest()
    return {
        f"plans/{key}.md": plan,
        f"plans/{key}.read.md": f"---\nround: 1\nread_hash: {blob}\n---\n\n## Round 1\n\nNo findings.\n",
        f".factory/stories/{key}/story.json": {
            "status": "approved", "title": key,
            "approval": {"hash": digest, "at": NOW, "by": login, "login": login},
        },
    }


def _commit_files(cwd: Path, files: dict[str, str | dict], message: str) -> None:
    for rel, content in files.items():
        target = cwd / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(content, indent=2) + "\n" if isinstance(content, dict) else content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=cwd, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-n", "-m", message], cwd=cwd, check=True, capture_output=True)


def _push_remote_commit(repo_path: Path, tmp_path: Path, files: dict[str, str | dict], message: str,
                        branch: str = "") -> None:
    clone = tmp_path / f"remote-{time.monotonic_ns()}"
    origin = subprocess.run(["git", "remote", "get-url", "origin"], cwd=repo_path, check=True,
                            capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "clone", "-q", origin, str(clone)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=clone, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=clone, check=True, capture_output=True)
    if branch:
        subprocess.run(["git", "checkout", "-q", "-b", branch], cwd=clone, check=True, capture_output=True)
    _commit_files(clone, files, message)
    subprocess.run(["git", "push", "-q", "origin", branch or "HEAD"], cwd=clone, check=True, capture_output=True)
    shutil.rmtree(clone, ignore_errors=True)


def _install_git_trace(bin_dir: Path, log: Path, *, fail_after_fetch: Path | None = None,
                       fail_active: Path | None = None) -> None:
    real_git = shutil.which("git")
    fail_after_expr = f"pathlib.Path({json.dumps(fail_after_fetch.as_posix())})" if fail_after_fetch else "None"
    fail_now_expr = f"pathlib.Path({json.dumps(fail_active.as_posix())})" if fail_active else "None"
    _install(bin_dir, "git", f'''#!{sys.executable}
import pathlib, subprocess, sys
from json_log import append_json
log, fail_after, fail_now, args = pathlib.Path({json.dumps(log.as_posix())}), {fail_after_expr}, {fail_now_expr}, sys.argv[1:]
if fail_now and fail_now.exists() and args[:1] == ["diff-tree"]:
    append_json(log, ["FAILED", *args])
    sys.stderr.write("simulated git record refresh failure\\n")
    sys.exit(1)
append_json(log, args)
done = subprocess.run([{json.dumps(real_git)}, *args])
if fail_after and fail_now and done.returncode == 0 and args[:1] == ["fetch"] and fail_after.exists():
    fail_after.unlink(missing_ok=True)
    fail_now.write_text("1", encoding="utf-8")
sys.exit(done.returncode)
''')


def _read_trace(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()] if log.exists() else []


def _seed_queue_repo(land, tmp_path: Path, count: int, *, with_blocker: bool = True) -> None:
    files: dict[str, str | dict] = {}
    if with_blocker:
        files.update(_story_files("KEEP-1", _plan_doc("Keep runner alive", [
            ("WAIT", "Remote blocker", "keep.txt", "", "teammate"),
            ("NEXT", "Waits on remote", "keep2.txt", "WAIT", "alice"),
        ])))
    for n in range(count):
        key = f"QUEUE-{n}"
        files.update(_story_files(key, _plan_doc(f"Queued story {n}", [
            ("ONE", f"Part one {n}", f"q{n}_1.txt", "", "teammate"),
            ("TWO", f"Part two {n}", f"q{n}_2.txt", "ONE", "teammate"),
        ])))
    _commit_files(land.repo.path, files, f"Seed {count} queued stories")
    land.repo.git("push", "-q", "origin", "main")
    if with_blocker:
        _push_remote_commit(land.repo.path, tmp_path, {".factory/stories/KEEP-1/tasks/WAIT.json": {
            "status": "working", "branch": "task/KEEP-1-WAIT", "steps": [{"step": "start", "at": NOW}],
        }}, "Start remote blocker", branch="task/KEEP-1-WAIT")
        land.repo.git("fetch", "-q", "origin")


def _stop_runner(tmp_path: Path) -> None:
    repos_file = tmp_path / "config" / "forge" / "repos"
    if repos_file.exists():
        repos_file.write_text("", encoding="utf-8")
    (tmp_path / "config" / "forge" / "runner.wake").touch()
    _wait_for(lambda: _runner_exited(tmp_path), timeout=30)


def _setup_runner(land, tmp_path: Path, monkeypatch, *, with_agent: bool = False) -> Path:
    _install_multi_gh(land, tmp_path)
    if with_agent:
        _agent(land)
    land.gh.respond("api", "user", stdout="alice\n")
    monkeypatch.setenv("FORGE_NOW", NOW)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.4")
    return land.repo.bin / "git-calls.jsonl"


@pytest.mark.platform
def test_2_runner_batches_and_reuses_unchanged_queue_records(land, tmp_path, monkeypatch):
    log = _setup_runner(land, tmp_path, monkeypatch)
    _install_git_trace(land.repo.bin, log)

    _seed_queue_repo(land, tmp_path, count=1)
    log.unlink(missing_ok=True)
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: any(c[:1] == ["fetch"] for c in _read_trace(log)), timeout=30, detail=lambda: _runner_log(land))
    _wait_for(lambda: sum(c[:1] == ["for-each-ref"] for c in _read_trace(log)) >= 3, timeout=30)
    small_pass = _read_trace(log)
    _stop_runner(tmp_path)

    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    _seed_queue_repo(land, tmp_path, count=12, with_blocker=False)
    log.unlink(missing_ok=True)
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: any(c[:1] == ["fetch"] for c in _read_trace(log)), timeout=30, detail=lambda: _runner_log(land))
    _wait_for(lambda: sum(c[:1] == ["for-each-ref"] for c in _read_trace(log)) >= 3, timeout=30)
    large_pass1 = _read_trace(log)
    assert len(large_pass1) - len(small_pass) <= 10, (
        f"Git calls grew with queue size: small={len(small_pass)}, large={len(large_pass1)}"
    )
    assert sum(c[:1] == ["diff-tree"] for c in large_pass1) == 1, large_pass1

    # Warm pass in the same live runner must skip unchanged bulk reads.
    before_warm = len(_read_trace(log))
    (tmp_path / "config" / "forge" / "runner.wake").touch()
    _wait_for(lambda: sum(c[:1] == ["for-each-ref"] for c in _read_trace(log)[before_warm:]) >= 2,
              timeout=30, detail=lambda: _runner_log(land))
    warm = _read_trace(log)[before_warm:]
    assert not any(c[:1] in (["diff-tree"], ["cat-file"], ["log"]) for c in warm), warm
    _stop_runner(tmp_path)


@pytest.mark.platform
def test_3_runner_refreshes_on_ref_worktree_and_hold_changes(land, tmp_path, monkeypatch):
    log = _setup_runner(land, tmp_path, monkeypatch, with_agent=True)
    _seed_queue_repo(land, tmp_path, count=1)

    inv1_plan = _plan_doc("Ref invalidation story", [
        ("ONE", "Held after ref move", "inv1_one.txt", "", "teammate"),
        ("TWO", "Started after ref move", "inv1_two.txt", "", "teammate"),
    ])
    _commit_files(land.repo.path, _story_files("INV-1", inv1_plan), "Add INV-1")
    land.repo.git("push", "-q", "origin", "main")

    story_tree = tmp_path / "repo-story-INV-2"
    land.repo.git("worktree", "add", "-q", "-b", "story/INV-2", str(story_tree), "main")
    inv2_plan = _plan_doc("Worktree invalidation story", [("A", "Worktree part", "inv2_a.txt", "", "alice")])
    _commit_files(story_tree, _story_files("INV-2", inv2_plan), "Add INV-2")
    runner_state = land.repo.path / ".git" / "forge" / "runner.json"
    runner_state.parent.mkdir(parents=True, exist_ok=True)
    runner_state.write_text(json.dumps({"stopped": ["INV-2/A", "INV-1/ONE"], "told": {}}), encoding="utf-8")

    _install_git_trace(land.repo.bin, log)
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: sum(c[:1] == ["for-each-ref"] for c in _read_trace(log)) >= 2, timeout=30)

    # 1. Edit worktree plan without committing (reassign to teammate) and unhold INV-2/A: newly blocked start.
    (story_tree / "plans" / "INV-2.md").write_text(inv2_plan.replace("| alice |", "| teammate |"), encoding="utf-8")
    saved = json.loads(runner_state.read_text(encoding="utf-8"))
    saved["stopped"] = [item for item in saved.get("stopped", []) if item != "INV-2/A"]
    runner_state.write_text(json.dumps(saved), encoding="utf-8")
    mark = len(_read_trace(log))
    (tmp_path / "config" / "forge" / "runner.wake").touch()
    _wait_for(lambda: sum(c[:1] == ["for-each-ref"] for c in _read_trace(log)[mark:]) >= 2, timeout=30)
    assert not (tmp_path / "repo-task-INV-2-A").exists(), _runner_log(land)

    # 2. Remove the worktree: committed story/INV-2 still assigns INV-2/A to alice, so runner starts it.
    subprocess.run(["git", "worktree", "remove", "--force", str(story_tree)],
                   cwd=land.repo.path, check=True, capture_output=True)
    (tmp_path / "config" / "forge" / "runner.wake").touch()
    _wait_for(lambda: (land.repo.bin / "merged-task-INV-2-A").exists(), timeout=60, detail=lambda: _runner_log(land))

    # 3 & 4. Change ref on origin after fetch: both INV-1/ONE (held) and INV-1/TWO (unheld) become alice's.
    _push_remote_commit(land.repo.path, tmp_path,
                        _story_files("INV-1", inv1_plan.replace("| teammate |", "| alice |")),
                        "Reassign INV-1 to alice")
    (tmp_path / "config" / "forge" / "runner.wake").touch()
    _wait_for(lambda: (land.repo.bin / "merged-task-INV-1-TWO").exists(), timeout=60, detail=lambda: _runner_log(land))
    assert not (tmp_path / "repo-task-INV-1-ONE").exists(), _runner_log(land)
    assert not (land.repo.bin / "merged-task-INV-1-ONE").exists(), _runner_log(land)
    _stop_runner(tmp_path)


@pytest.mark.platform
def test_4_runner_never_starts_from_a_failed_git_record_refresh(land, tmp_path, monkeypatch):
    log = _setup_runner(land, tmp_path, monkeypatch, with_agent=True)
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0.2")

    initial_plan = _plan_doc("Fail closed refresh", [
        ("ONE", "Initially eligible", "fail_one.txt", "", "alice"),
        ("TWO", "Later eligible", "fail_two.txt", "", "teammate"),
    ])
    _commit_files(land.repo.path, _story_files("FAIL-1", initial_plan), "Add FAIL-1 eligible for alice")
    land.repo.git("push", "-q", "origin", "main")

    # Push a changed assignment to origin without fetching yet, so pre-fetch caches FAIL-1/ONE as eligible.
    reassigned_plan = initial_plan.replace("`fail_one.txt` | none |  | no | alice |",
                                           "`fail_one.txt` | none |  | no | teammate |")
    _push_remote_commit(land.repo.path, tmp_path, _story_files("FAIL-1", reassigned_plan),
                        "Reassign FAIL-1/ONE to teammate")

    fail_after, fail_active = tmp_path / "fail-after-fetch", tmp_path / "fail-refresh-active"
    fail_after.write_text("1", encoding="utf-8")
    _install_git_trace(land.repo.bin, log, fail_after_fetch=fail_after, fail_active=fail_active)

    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: "[runner] startable failed:" in _runner_log(land), timeout=30, detail=lambda: _runner_log(land))
    assert any(c[:2] == ["FAILED", "diff-tree"] for c in _read_trace(log)), _read_trace(log)
    assert not (tmp_path / "repo-task-FAIL-1-ONE").exists(), _runner_log(land)

    # Clear the injected failure: the retry refresh succeeds and still does not start FAIL-1/ONE.
    mark = len(_read_trace(log))
    fail_active.unlink(missing_ok=True)
    _wait_for(lambda: any(c[:1] == ["diff-tree"] for c in _read_trace(log)[mark:]) and _runner_exited(tmp_path),
              timeout=30, detail=lambda: _runner_log(land))
    assert not (tmp_path / "repo-task-FAIL-1-ONE").exists(), _runner_log(land)

    # Once a later successful refresh shows FAIL-1/TWO assigned to alice, only FAIL-1/TWO starts.
    two_plan = reassigned_plan.replace("`fail_two.txt` | none |  | no | teammate |",
                                       "`fail_two.txt` | none |  | no | alice |")
    _push_remote_commit(land.repo.path, tmp_path, _story_files("FAIL-1", two_plan), "Assign FAIL-1/TWO to alice")
    land.repo.git("fetch", "-q", "origin")
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(lambda: (land.repo.bin / "merged-task-FAIL-1-TWO").exists() and _runner_exited(tmp_path),
              timeout=60, detail=lambda: _runner_log(land))
    assert not (land.repo.bin / "merged-task-FAIL-1-ONE").exists(), _runner_log(land)
