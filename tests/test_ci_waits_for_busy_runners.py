"""Queued checks keep close and land waiting for runner activity.

Audit: real close, land and doctor commands consume GitHub run/job responses. The
regression is the old age-only refusal; elapsed time and GitHub alone are faked.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import GH_STUB, ROOT, _end_left, _install, machine_cores
from test_close import GREEN, env, run  # noqa: F401
from test_fix_agent_runs_wait_in_line import _until
from test_land import GH, ITEM, RUNS, URL, _agent, _fix, _queue, _runs, land  # noqa: F401
from test_land_releases_check_wait_slots import _advance_remote_main, _approved_story, _docs_fix, _start_task
from test_land_waits_for_check_progress import clock  # noqa: F401
from test_queue_land_all import _edit, _fix as _qfix, _number, _settings, client  # noqa: F401 -- pytest fixture
from test_runner_moves_approved_work_to_merge import _idle_macos_memory

STORY = "FIX-BUSY-NOT-MISSING"
ACTIONS = ["api", "--jq", ".workflow_runs[]"]
JOBS = ["api", "--jq", ".jobs[]"]


def _client(env, history, runner):
    repo = env.repo
    config = (repo.path / "forge.toml").read_text("utf-8")
    if history == "upgraded":
        repo.git("switch", "-qc", "fix/upgrade-client")
        shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", repo.path,
                        dirs_exist_ok=True)
        repo.git("add", "-A")
        repo.git("commit", "-qm", "Adopt the earlier release")
        env.commit(repo.path, ".factory/fixes/upgrade-client.json", json.dumps({
            "kind": "fix", "branch": "fix/upgrade-client", "why": "Upgrade Forge",
            "done_when": "The client uses this release", "status": "started"}))
    else:
        remote, client = env.tmp / "client.git", env.tmp / "client"
        repo.git("init", "-q", "--bare", "-b", "main", str(remote))
        repo.git("init", "-q", "-b", "main", str(client))
        repo.git("remote", "add", "origin", str(remote), cwd=client)
        env.gh.respond("api", stdout="{}")
        made = repo.forge("init", "--actions", "yes", cwd=client)
        assert made.returncode == 0, made.stderr
        repo.path = client
        _install(repo.bin, "gh", GH.format(python=sys.executable, remote=remote.as_posix(), url=URL)
                 + GH_STUB.format(python=sys.executable).split("\n", 1)[1])
        repo.git("switch", "-qc", "fix/configure-client")
        env.commit(repo.path, ".factory/fixes/configure-client.json", json.dumps({
            "kind": "fix", "branch": "fix/configure-client", "why": "Configure Forge",
            "done_when": "The client is configured", "status": "started"}))
    env.commit(repo.path, "forge.toml", config + f"runner = {json.dumps(runner)}\n")
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stderr
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Configure this release")
    branch = repo.git("branch", "--show-current")
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", branch)
    remote_url = repo.git("remote", "get-url", "origin")
    checkout = env.tmp / "configured-client"
    repo.git("clone", "-q", str(repo.path), str(checkout))
    repo.path = checkout
    repo.git("remote", "set-url", "origin", remote_url)
    repo.git("push", "-q", "origin", "main")
    env.checks(GREEN)


def _runner_activity(env, history, command, activity):
    runner = "GPU" if activity in ("busy-case", "missing-case") else "ubuntu-latest"
    _client(env, history, runner)
    if command == "land-merge":
        _agent(env)
    where = _fix(env, "working", worked=True)
    # A started matching job in a recent run suppresses the warning regardless of branch.
    now = datetime.now(timezone.utc)
    queued_at = now - timedelta(minutes=10)
    queued = {"id": 101, "status": "queued", "head_sha": "current-head",
              "created_at": queued_at.isoformat(), "updated_at": queued_at.isoformat()}
    other = {"id": 102, "status": "completed", "conclusion": "failure", "head_sha": "0" * 40,
             "created_at": (now - timedelta(days=6)).isoformat(), "updated_at": now.isoformat()}
    job = {"status": "completed", "labels": ["ubuntu-latest"], "runner_id": 9,
           "started_at": (now - timedelta(minutes=4)).isoformat()}
    if activity == "busy-running":
        other.update(status="in_progress", updated_at=other["created_at"])
        job["status"] = "in_progress"
        # A running workflow's update time need not advance for each job start.
    elif activity == "busy-rerun":
        other.update(status="queued", run_attempt=2)
    elif activity in ("busy-case", "missing-case"):
        job["labels"] = ["gpu" if activity == "busy-case" else "other"]
    elif activity == "wrong-label":
        job["labels"] = ["self-hosted"]
    elif activity == "busy-days-ago":
        job["started_at"] = (now - timedelta(days=6)).isoformat()
    elif activity == "old-job":
        other["created_at"] = (now - timedelta(days=8)).isoformat()
        job["started_at"] = (now - timedelta(days=7, minutes=1)).isoformat()
    elif activity == "future-job":
        job["started_at"] = (now + timedelta(minutes=10)).isoformat()
    elif activity == "unassigned":
        job.update(status="queued", runner_id=0)
    _queue(env, ACTIONS, *_runs([queued, other]))
    current_job = {"status": "queued", "labels": [runner], "runner_id": 0,
                   "started_at": None}
    for run_id, jobs in ((101, [current_job]), (102, [] if activity == "missing" else [job])):
        endpoint = f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}/jobs"
        _queue(env, JOBS + [endpoint + "?per_page=100"], *_runs(jobs))
    pending = [{**run("tests", None, "queued"), "started_at": queued_at.isoformat()},
               run("forge-pr-check")]
    looks = [pending, pending, GREEN]
    if command == "land-merge":
        looks.insert(0, GREEN)
    _queue(env, RUNS, *_runs(*looks))
    if command == "doctor":
        env.open_pr("")
        env.gh.respond("pr", "list", stdout=json.dumps([
            {"number": 7, "state": "OPEN", "headRefOid": env.repo.git("rev-parse", "HEAD", cwd=where)}]))
    # Windows cannot remove the worktree while the invoking process uses it as cwd.
    done = env.repo.forge("land" if command == "land-merge" else command,
                          *([] if command == "doctor" else [ITEM]),
                          cwd=env.repo.path if command == "land-merge" else where)
    output = done.stdout + done.stderr
    if command == "doctor" and not activity.startswith("busy"):
        assert done.returncode != 0, output
        assert "likely" in output.lower() and "runner" in output.lower(), output
        assert f"runner = {json.dumps(runner)}" in output and "forge.toml" in output, output
    else:
        assert "likely missing" not in output.lower(), output
        if command != "doctor":
            assert done.returncode == 0, output
            assert "clean review and green checks" in output, output
            assert len(env.gh_calls(*RUNS)) >= len(looks), output


@pytest.mark.platform
@pytest.mark.timeout(180)
def test_4_runner_yields_merge_priority_and_isolates_ci_pools(client, monkeypatch):
    """The background runner yields merge priority when a ready PR waits on remote checks, admits
    free-pool, already-green, and local-build work while blocking full-pool CI plus disjoint After
    dependencies, stacking and overlapping-file conflicts, and resumes automatically once the pool clears."""
    env = client
    env.repo.enable_claude_sdk()
    _idle_macos_memory(env.repo)
    machine_cores(env.repo, 4)
    monkeypatch.setenv("FORGE_CHECKS_POLL", "0.05")
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "120")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    monkeypatch.setenv("FORGE_TEST_ROOT", env.tmp.as_posix())
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    monkeypatch.setenv("STUB_CLAUDE_LEAVE", "local_built.py")
    monkeypatch.setenv("STUB_CLAUDE_COMMIT_FROM", "1")
    _settings(env, runner="ubuntu-24.04", test_runner="gpu")
    _approved_story(env, [
        ("BASE", "Base part", "shared.py", ""),
        ("DEP", "Dependent part", "dep.py", "BASE"),
        ("LOCAL", "Local part", "local_built.py", ""),
    ])

    _start_task(env, monkeypatch, "SHOP-1/BASE", 1, {"shared.py": _edit(1, "base")}, close_it=True)
    _advance_remote_main(env)
    # Unstacked, disjoint-file dependency (only After: BASE in plans/SHOP-1.md), plus a child stacked
    # on DEP (transitive dependency: BASE <- DEP <- dep-child).
    _start_task(env, monkeypatch, "SHOP-1/DEP", 3, {"dep.py": "DEP = True\n"})
    _qfix(env, monkeypatch, "dep-child", 4, {"dep_child.py": "DEP_CHILD = True\n"}, parent="task/SHOP-1-DEP")
    _qfix(env, monkeypatch, "child", 5, {"child.py": "CHILD = True\n"}, parent="task/SHOP-1-BASE")
    _qfix(env, monkeypatch, "shared", 6, {"shared.py": _edit(7, "shared")})
    _docs_fix(env, monkeypatch, "docs-free", 7, {"docs/guide.md": "Plain docs update.\n"})
    _qfix(env, monkeypatch, "code-gpu", 8, {"code.py": "CODE = True\n"})

    docs_merged = env.repo.bin / f"merged-{_number('fix/docs-free')}"
    code_merged = env.repo.bin / f"merged-{_number('fix/code-gpu')}"
    base_merged = env.repo.bin / f"merged-{_number('task/SHOP-1-BASE')}"
    dep_merged = env.repo.bin / f"merged-{_number('task/SHOP-1-DEP')}"
    dep_child_merged = env.repo.bin / f"merged-{_number('fix/dep-child')}"
    child_merged = env.repo.bin / f"merged-{_number('fix/child')}"
    shared_merged = env.repo.bin / f"merged-{_number('fix/shared')}"
    base_waiting = env.tmp / "runner-base-waiting"
    release_gpu = env.tmp / "runner-release-gpu"
    hook = f'''if args[:3] == ["api", "--jq", ".jobs[]"] and "/actions/runs/902/jobs" in args[-1]:
    answer(json.dumps({{"id": 9011, "name": "tests", "status": "queued", "labels": ["gpu"]}}) + "\\n"
           + json.dumps({{"id": 9012, "name": "Review pull request", "status": "in_progress", "labels": ["ubuntu-24.04"]}}))
if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:
    branch = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
    if branch == "task/SHOP-1-BASE":
        pathlib.Path({base_waiting.as_posix()!r}).touch()
        if pathlib.Path({code_merged.as_posix()!r}).exists():
            rows = [{{"name": "tests", "status": "completed", "conclusion": "success"}},
                    {{"name": "forge-pr-check", "status": "completed", "conclusion": "success"}}]
        elif pathlib.Path({release_gpu.as_posix()!r}).exists():
            rows = [{{"name": "tests", "status": "in_progress", "conclusion": None,
                      "details_url": "https://github.com/acme/shop/actions/runs/902/job/9011"}},
                    {{"name": "Review pull request", "status": "in_progress", "conclusion": None,
                      "details_url": "https://github.com/acme/shop/actions/runs/902/job/9012"}}]
        else:
            rows = [{{"name": "tests", "status": "queued", "conclusion": None,
                      "details_url": "https://github.com/acme/shop/actions/runs/902/job/9011"}},
                    {{"name": "Review pull request", "status": "in_progress", "conclusion": None,
                      "details_url": "https://github.com/acme/shop/actions/runs/902/job/9012"}}]
        answer("\\n".join(json.dumps(r) for r in rows))
'''
    gh = env.repo.bin / "gh"
    gh.write_text(gh.read_text("utf-8").replace(
        'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:',
        hook + 'if args[:4] == ["api", "--paginate", "--jq", ".check_runs[]"]:', 1), encoding="utf-8")

    # Start the real background runner through the CLI boundary (`forge lanes`).
    state_dir = Path(os.environ.get("APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME")
                     or Path.home() / ("AppData/Roaming" if os.name == "nt" else ".config")) / "forge"
    runner_info = state_dir / "runner.json"
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    monkeypatch.delenv("CI", raising=False)
    woke = env.repo.forge("lanes")
    assert woke.returncode == 0, woke.stdout + woke.stderr
    _until(lambda: runner_info.exists(), "background runner to write runner.json")
    runner_pid = json.loads(runner_info.read_text("utf-8"))["pid"]

    reviews_file = env.tmp / "review-starts.jsonl"
    runner_log = env.repo.path / ".git" / "forge" / "runner.log"
    gh_timed = env.repo.bin / "gh-timed.jsonl"

    def runner_alive() -> bool:
        return runner_info.exists()

    def log_text() -> str:
        return runner_log.read_text("utf-8") if runner_log.exists() else ""

    def reviewed() -> list[str]:
        if not reviews_file.exists():
            return []
        return [json.loads(line)["fix"] for line in reviews_file.read_text("utf-8").splitlines() if line.strip()]

    def pr_exists(branch: str) -> bool:
        return any(json.loads(p.read_text("utf-8")).get("headRefName") == branch
                   for p in env.repo.bin.glob("pr-*.json"))

    def local_built() -> bool:
        out = env.repo.git("worktree", "list", "--porcelain")
        match = re.search(r"^worktree (.+)\n[^\n]*\nbranch refs/heads/task/SHOP-1-LOCAL$", out, re.M)
        return bool(match and (Path(match[1]) / "local_built.py").exists())

    def wait_state(cond, what: str, timeout: float = 45.0) -> None:
        deadline = time.monotonic() + timeout
        while not cond():
            if time.monotonic() >= deadline:
                pytest.fail(
                    f"timed out waiting for {what}: base_waiting={base_waiting.exists()} "
                    f"docs={docs_merged.exists()} local={local_built()} alive={runner_alive()}\n"
                    f"runner.log:\n{log_text()}"
                )
            time.sleep(0.1)

    try:
        # Phase 1: base waits with gpu queued & ubuntu-24.04 running -> docs-free merges and
        # unstarted SHOP-1/LOCAL starts & builds locally while GPU CI and DEP/dep-child/child/shared stay blocked.
        wait_state(lambda: (base_waiting.exists() and docs_merged.exists() and local_built())
                   or not runner_alive(),
                   "docs-free and local build while base waits on gpu")
        assert runner_alive(), log_text()
        assert docs_merged.exists() and local_built(), log_text()
        assert not base_merged.exists() and not dep_merged.exists() and not code_merged.exists(), log_text()
        assert "[SHOP-1/DEP]" not in log_text() and not pr_exists("task/SHOP-1-DEP"), log_text()
        assert "[dep-child]" not in log_text() and not pr_exists("fix/dep-child"), log_text()
        assert all(name not in reviewed() for name in ("code-gpu", "dep-child", "child", "shared")), reviewed()

        # An already-green PR on current origin/main needs no new CI submission and merges while gpu is queued.
        with monkeypatch.context() as paused:
            paused.setenv("FORGE_NO_RUNNER", "1")
            _qfix(env, monkeypatch, "green-ready", 9, {"green.py": "GREEN = True\n"})
            assert env.repo.forge("close", "green-ready").returncode == 0
            green_merged = env.repo.bin / f"merged-{_number('fix/green-ready')}"
            env.repo.git("fetch", "-q", "origin", "main")
            queue_out = env.repo.forge("next", "--queue")
        assert queue_out.returncode == 0, queue_out.stdout + queue_out.stderr
        green_line = next(line for line in queue_out.stdout.splitlines() if "[green-ready]" in line)
        assert "Can start now" in green_line and "Merge the changes." in green_line, green_line
        assert env.repo.forge("lanes").returncode == 0  # nudge runner
        wait_state(lambda: green_merged.exists() or not runner_alive(),
                   "already-green PR to merge while gpu stays queued")
        assert runner_alive() and green_merged.exists(), log_text()
        assert "code-gpu" not in reviewed() and "[SHOP-1/DEP]" not in log_text() and "[dep-child]" not in log_text(), log_text()

        # Phase 2: gpu clears (in_progress) -> code-gpu merges automatically while DEP/dep-child/child/shared stay blocked.
        release_gpu.touch()
        wait_state(lambda: code_merged.exists() or not runner_alive(),
                   "code-gpu to merge once gpu pool clears")
        assert runner_alive(), log_text()
        assert code_merged.exists() and not base_merged.exists(), log_text()
        assert "[SHOP-1/DEP]" not in log_text() and not pr_exists("task/SHOP-1-DEP"), log_text()
        assert "[dep-child]" not in log_text() and not pr_exists("fix/dep-child"), log_text()
        assert all(name not in reviewed() for name in ("dep-child", "child", "shared")), reviewed()

        # Phase 3: base merges -> disjoint After dependency DEP merges -> stacked dep-child, child and shared merge.
        wait_state(lambda: (base_merged.exists() and dep_merged.exists() and dep_child_merged.exists()
                            and child_merged.exists() and shared_merged.exists()
                            and "[dep-child] Merged dep-child" in log_text())
                   or not runner_alive(), "base, dep, dep-child, child and shared to merge", timeout=90.0)
        assert (base_merged.exists() and dep_merged.exists() and dep_child_merged.exists()
                and child_merged.exists() and shared_merged.exists()), log_text()
        assert reviewed().count("code-gpu") == 1, reviewed()

        # Prove strict dependency start order: both DEP's and stacked dep-child's first observable
        # starts follow BASE's merge (while BASE yielded merge priority), and dep-child merges after DEP.
        timed = [json.loads(line) for line in gh_timed.read_text("utf-8").splitlines() if line.strip()]
        base_merge_at = max(row["at"] for row in timed if row["args"][:3] == ["pr", "merge", _number("task/SHOP-1-BASE")])
        dep_first_at = min(row["at"] for row in timed if "task/SHOP-1-DEP" in row["args"])
        dep_merge_at = max(row["at"] for row in timed if row["args"][:3] == ["pr", "merge", _number("task/SHOP-1-DEP")])
        dep_child_first_at = min(row["at"] for row in timed if "fix/dep-child" in row["args"])
        dep_child_merge_at = max(row["at"] for row in timed if row["args"][:3] == ["pr", "merge", _number("fix/dep-child")])
        assert base_merge_at < dep_first_at, (base_merge_at, dep_first_at, log_text())
        assert base_merge_at < dep_child_first_at, (base_merge_at, dep_child_first_at, log_text())
        assert dep_merge_at < dep_child_merge_at, (dep_merge_at, dep_child_merge_at, log_text())
        full_log = log_text()
        assert full_log.index("[SHOP-1/BASE] Merged SHOP-1/BASE") < full_log.index("[SHOP-1/DEP] Closing SHOP-1/DEP."), full_log
        assert full_log.index("[SHOP-1/BASE] Merged SHOP-1/BASE") < full_log.index("[dep-child] Closing dep-child."), full_log
        assert full_log.index("[SHOP-1/DEP] Merged SHOP-1/DEP") < full_log.index("[dep-child] Merged dep-child"), full_log
    finally:
        release_gpu.touch()
        if runner_info.exists():
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(runner_pid)], capture_output=True)
                else:
                    os.kill(runner_pid, 15)
            except OSError:
                pass
        _end_left(env.tmp)


def test_5_check_wait_compat_reports_pools_and_shares_wait_for_reset(tmp_path):
    """The forge.github.check_wait compatibility wrapper binds the workflow CI-pool writer,
    keeps wait_for_reset identity with forge.git.github, and git.github refuses missing writers."""
    home = tmp_path / "home"
    home.mkdir()
    top = tmp_path / "repo"
    top.mkdir()
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"),
    }
    subprocess.run(["git", "init", "-q", "-b", "main", str(top)], env=env, check=True)
    script = """
import json
import sys
import time
from pathlib import Path
from forge import github
from forge.git import github as git_github
from forge.workflows import ci_pools

top = Path(sys.argv[1])
reset_at = int(time.time()) + 3600
github._quota = lambda cwd, fresh=False: {
    "core": {"remaining": 5000, "limit": 5000, "reset": reset_at},
    "graphql": {"remaining": 5000, "limit": 5000, "reset": reset_at},
}
github.wait_for_reset = True
shared_flag = git_github.wait_for_reset is True and github.wait_for_reset is True
signals = []

def slot(value):
    signals.append(value)

slot._pools = True

with github.check_wait(top, slot, poll=1.0, item="FIX-COMPAT") as (_, _, report_pools):
    report_pools({"ubuntu-24.04"}, {"gpu"}, False)
    active = ci_pools.ci_pool_state(top)
    active_summary = {
        "queued": sorted(active["queued_pools"]),
        "running": sorted(active["running_pools"]),
        "unknown": active["unknown_queued"],
        "waiting": sorted(active["waiting_items"]),
        "signals": list(signals),
    }

cleared = ci_pools.ci_pool_state(top)
cleared_summary = {
    "queued": sorted(cleared["queued_pools"]),
    "waiting": sorted(cleared["waiting_items"]),
    "signals": list(signals),
}

direct_error = ""
with git_github.check_wait(top, slot, poll=1.0, item="FIX-DIRECT") as (_, _, report_pools):
    try:
        report_pools({"ubuntu-24.04"}, set(), False)
    except ValueError as exc:
        direct_error = str(exc)

print(json.dumps({
    "shared_flag": shared_flag,
    "active": active_summary,
    "cleared": cleared_summary,
    "direct_error": direct_error,
}))
"""
    done = subprocess.run([sys.executable, "-c", script, str(top)], env=env,
                          check=True, capture_output=True, text=True)
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["shared_flag"] is True
    assert result["active"] == {
        "queued": ["ubuntu-24.04"],
        "running": ["gpu"],
        "unknown": False,
        "waiting": ["FIX-COMPAT"],
        "signals": ["pools"],
    }
    assert result["cleared"] == {
        "queued": [],
        "waiting": [],
        "signals": ["pools", "pools"],
    }
    assert "write_ci_pool" in result["direct_error"]
