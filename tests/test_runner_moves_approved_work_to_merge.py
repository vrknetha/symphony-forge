from __future__ import annotations

STORY = "FORGE-RUNNER-1"
# Done-when 1: after one approval, the background runner starts, builds and merges every
# unblocked part in order (or polls for a human merge), handles one-tool repos, retries short
# GitHub outages, skips CI and other-release repos, and enforces the per-item land lock.

import json
import os
import shlex
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import GH_STUB, ROOT, _end_left, _install, _left
from test_close import CLEAN, env  # noqa: F401
from test_land import COMMITS, URL, _agent, land  # noqa: F401
from test_lanes_agents import alive
from test_queue_land_all import GH, _confirm_github_merge, _number, _queue_admissions
from test_story import approved_constitution
from test_worker import calls

TWO_PART_PLAN = """# Two-part story

## What changes for you

- First part lands, then second part lands.

Design: none (no screen)

## Why

Need both parts in order.

## Done when

1. First part is done.
2. Second part is done.

## For the builders

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ONE | First part | First change | 1 | `one.txt` | none | | no | |
| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |

New moving parts: none

## Risks

Risks: none.
"""

OVERLAP_ONE = TWO_PART_PLAN.replace(
    "| ONE | First part | First change | 1 | `one.txt` | none | | no | |\n"
    "| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |",
    "| ONE | First part | First change | 1, 2 | `shared.txt` | none | | no | |",
)

MULTI_GH = '''#!{python}
import json, pathlib, re, subprocess, sys
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
remote = {remote!r}


def answer(out, code=0, err=""):
    with open(here / "gh-calls.jsonl", "a", encoding="utf-8") as log:
        log.write(json.dumps(args) + "\\n")
    sys.stdout.write(out)
    sys.stderr.write(err)
    sys.exit(code)


def heads():
    listed = subprocess.run(["git", "ls-remote", "--heads", remote], capture_output=True,
                            text=True, stdin=subprocess.DEVNULL, timeout=60).stdout.split()
    return dict(zip(listed[1::2], listed[0::2]))


def merged_file(branch):
    return here / ("merged-" + branch.replace("/", "-"))


def pr_file(branch):
    return here / ("pr-" + branch.replace("/", "-") + ".json")


def saved_pr(branch):
    path = pr_file(branch)
    return json.loads(path.read_text("utf-8")) if path.exists() else None


def record_poll(branch):
    clock_path = pathlib.Path({clock_file!r})
    log_path = pathlib.Path({runner_log!r})
    item = branch.removeprefix("fix/").removeprefix("task/")
    if (clock_path.exists() and log_path.exists()
            and f"{{item}} is ready; a human merges" in log_path.read_text("utf-8").replace("/", "-")):
        with open(here / "poll-reads.jsonl", "a", encoding="utf-8") as log:
            log.write(json.dumps({{"branch": branch, "elapsed": float(clock_path.read_text("utf-8").strip())}}) + "\\n")


if args[:2] == ["api", "graphql"] and "query=@-" in args:
    query = sys.stdin.read()
    if "FinishedFolders" in query:
        repo_heads = heads()
        pages = {{}}
        for alias, branch in re.findall(r'(\\w+): pullRequests\\(first: 25, headRefName: "([^"]+)"', query):
            mf = merged_file(branch)
            if mf.exists():
                pr = saved_pr(branch) or {{}}
                nodes = [{{**pr, "headRefOid": mf.read_text("utf-8"), "state": "MERGED"}}]
            elif "refs/heads/" + branch in repo_heads:
                pr = saved_pr(branch) or {{}}
                nodes = [{{**pr, "headRefOid": repo_heads["refs/heads/" + branch], "state": "OPEN"}}] if pr else []
            else:
                nodes = []
            pages[alias] = {{"nodes": nodes, "pageInfo": {{"hasNextPage": False, "endCursor": None}}}}
        answer(json.dumps({{"data": {{"repository": pages}}}}))
    sys.exit(1)

if args[:2] == ["api", "graphql"] and any(
        arg.startswith("query=") and re.search(r"pullRequest\\(number:\\d+\\)", arg) for arg in args):
    query = next(arg.removeprefix("query=") for arg in args if arg.startswith("query="))
    repo_heads = heads()
    found = {{}}
    for number in re.findall(r"pullRequest\\(number:(\\d+)\\)", query):
        data = next((row for path in (*here.glob("pr-*.json"), *here.glob("extra-prs-*.json"))
                     for row in (json.loads(path.read_text("utf-8")) if path.name.startswith("extra-")
                                 else [json.loads(path.read_text("utf-8"))])
                     if row.get("number") == int(number)), None)
        if data:
            branch = data["headRefName"]
            mf = merged_file(branch)
            state = "MERGED" if mf.exists() else data.get("state", "OPEN")
            oid = mf.read_text("utf-8") if mf.exists() else repo_heads.get("refs/heads/" + branch, "")
            record_poll(branch)
            found["p" + number] = {{**data, "state": state, "headRefOid": oid, "mergeable": "MERGEABLE"}}
    answer(json.dumps({{"data": {{"repository": found}}}}))

fail_view = here / "gh-fail-pr-view"
if fail_view.exists() and args[:2] == ["pr", "view"] and len(args) > 2 and args[2] == "fix/retry-fix":
    raw = fail_view.read_text("utf-8").strip().split("|", 1)
    n = int(raw[0])
    msg = raw[1] if len(raw) > 1 else "error connecting to api.github.com"
    if n > 0:
        fail_view.write_text(f"{{n - 1}}|{{msg}}", "utf-8")
        answer("", 1, msg + "\\n")

if args[:2] == ["pr", "list"] and "--head" in args:
    record_poll(args[args.index("--head") + 1])

fail_list = here / "gh-fail-pr-list"
if fail_list.exists() and args[:2] == ["pr", "list"] and "--head" in args and args[args.index("--head") + 1] == "fix/retry-fix":
    raw = fail_list.read_text("utf-8").strip().split("|", 1)
    n = int(raw[0])
    msg = raw[1] if len(raw) > 1 else "error connecting to api.github.com"
    if n > 0:
        fail_list.write_text(f"{{n - 1}}|{{msg}}", "utf-8")
        answer("", 1, msg + "\\n")

if args[:2] == ["pr", "create"]:
    branch = args[args.index("--head") + 1]
    body = pathlib.Path(args[args.index("--body-file") + 1]).read_text("utf-8")
    number = 7 + len(list(here.glob("pr-*.json")))
    data = {{"number": number, "state": "OPEN", "body": body, "headRefName": branch,
             "baseRefName": "main", "mergedAt": None, "mergeCommit": None, "mergedBy": None}}
    pr_file(branch).write_text(json.dumps(data), "utf-8")
    with open(here / "gh-bodies.jsonl", "a", encoding="utf-8") as log:
        log.write(json.dumps(body) + "\\n")
    answer({url!r}.rsplit("/", 1)[0] + "/" + str(number) + "\\n")

if args[:2] == ["pr", "edit"] and "--body-file" in args and len(args) > 2 and args[2].isdigit():
    failure = here / "gh-fail-pr-edit-once"
    if failure.exists():
        failure.unlink()
        answer("", 1, "HTTP 502: Bad Gateway\\n")
    for path in here.glob("pr-*.json"):
        data = json.loads(path.read_text("utf-8"))
        if data.get("number") == int(args[2]):
            body = pathlib.Path(args[args.index("--body-file") + 1]).read_text("utf-8")
            with open(here / "gh-bodies.jsonl", "a", encoding="utf-8") as log:
                log.write(json.dumps(body) + "\\n")
            data["body"] = body
            path.write_text(json.dumps(data), "utf-8")
            answer("")

if args[:2] == ["pr", "close"] and len(args) > 2 and args[2].isdigit():
    for path in here.glob("pr-*.json"):
        data = json.loads(path.read_text("utf-8"))
        if data.get("number") == int(args[2]):
            data["state"] = "CLOSED"
            path.write_text(json.dumps(data), "utf-8")
            answer("")

if args[:2] == ["pr", "list"] and "--head" in args:
    branch = args[args.index("--head") + 1]
    extra_path = here / ("extra-prs-" + branch.replace("/", "-") + ".json")
    extras = json.loads(extra_path.read_text("utf-8")) if extra_path.exists() else []
    data = saved_pr(branch)
    rows = list(extras)
    if data:
        mf = merged_file(branch)
        state = "MERGED" if mf.exists() else data.get("state", "OPEN")
        oid = mf.read_text("utf-8") if mf.exists() else heads().get("refs/heads/" + branch, "")
        rows.append({{**data, "state": state, "headRefOid": oid, "mergeable": "MERGEABLE", "isDraft": False}})
    if rows:
        answer(json.dumps(rows))
if args[:2] == ["pr", "view"]:
    ref = args[2]
    if ref.isdigit():
        data = next((row for path in (*here.glob("pr-*.json"), *here.glob("extra-prs-*.json"))
                     for row in (json.loads(path.read_text("utf-8")) if path.name.startswith("extra-")
                                 else [json.loads(path.read_text("utf-8"))])
                     if row.get("number") == int(ref)), None)
        if data:
            branch = data["headRefName"]
            mf = merged_file(branch)
            state = "MERGED" if mf.exists() else data.get("state", "OPEN")
            oid = mf.read_text("utf-8") if mf.exists() else heads().get("refs/heads/" + branch, "")
            pr_url = {url!r}.rsplit("/", 1)[0] + "/" + str(data.get("number", 7))
            if "--json" in args and "state" in args[args.index("--json") + 1]:
                record_poll(branch)
            if "--jq" in args:
                answer(state + "\\n")
            answer(json.dumps({{**data, "state": state, "headRefOid": oid,
                               "title": ref, "isDraft": False, "url": pr_url}}))
    branch = ref
    mf = merged_file(branch)
    data = saved_pr(branch) or {{}}
    state = "MERGED" if mf.exists() else data.get("state", "OPEN")
    oid = mf.read_text("utf-8") if mf.exists() else heads().get("refs/heads/" + branch, "")
    pr_url = {url!r}.rsplit("/", 1)[0] + "/" + str(data.get("number", 7))
    if "--json" in args and "state" in args[args.index("--json") + 1]:
        record_poll(branch)
    if "--jq" in args:
        answer(state + "\\n")
    answer(json.dumps({{**data, "number": data.get("number", 7), "state": state,
                       "baseRefName": "main", "headRefName": branch, "headRefOid": oid,
                       "title": branch, "isDraft": False, "url": pr_url}}))
if args[:2] == ["pr", "merge"] and (here / "gh-fail-pr-merge").exists():
    answer("", 1, "error connecting to api.github.com\\n")
if args[:2] == ["pr", "merge"]:
    head =args[args.index("--match-head-commit") + 1]
    subject = args[args.index("--subject") + 1]
    body_file = args[args.index("--body-file") + 1] if "--body-file" in args else None
    merge_body = (sys.stdin.read() if body_file == "-" else
                  pathlib.Path(body_file).read_text("utf-8") if body_file else "")
    branch = next((ref for ref, oid in heads().items() if oid == head), None)
    if branch is None:
        answer("", 1)
    short = branch.removeprefix("refs/heads/")
    checkout = here / ("github-merge-" + short.replace("/", "-"))
    subprocess.run(["git", "clone", "-q", remote, str(checkout)], check=True,
                   stdin=subprocess.DEVNULL, timeout=60)
    commit = ["commit", "-q", "-m", subject]
    if merge_body:
        commit.extend(["-m", merge_body])
    for step in (["fetch", "-q", "origin", branch], ["merge", "-q", "--squash", "FETCH_HEAD"],
                 commit, ["push", "-q", "origin", "main"]):
        subprocess.run(["git", *step], cwd=checkout, check=True, capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=60)
    merged_file(short).write_text(head, "utf-8")
    (here / "last-merged").write_text(short, "utf-8")
    pr_path = pr_file(short)
    if pr_path.exists():
        data = json.loads(pr_path.read_text("utf-8"))
        data.update(state="MERGED",
                    mergedAt=subprocess.run(["git", "show", "-s", "--format=%cI", "HEAD"],
                                             cwd=checkout, check=True, capture_output=True, text=True,
                                             stdin=subprocess.DEVNULL, timeout=60).stdout.strip(),
                    mergeCommit={{"oid": subprocess.run(["git", "rev-parse", "HEAD"], cwd=checkout,
                                                         check=True, capture_output=True, text=True,
                                                         stdin=subprocess.DEVNULL, timeout=60).stdout.strip(),
                                  "message": subprocess.run(["git", "show", "-s", "--format=%B", "HEAD"],
                                                            cwd=checkout, check=True, capture_output=True,
                                                            text=True, stdin=subprocess.DEVNULL,
                                                            timeout=60).stdout}},
                    mergedBy={{"__typename": "User", "login": "owner"}})
        pr_path.write_text(json.dumps(data), "utf-8")
    with open(here / "merge-order.jsonl", "a", encoding="utf-8") as log:
        log.write(json.dumps(short) + "\\n")
    answer("")
'''


def _install_multi_gh(env, tmp_path: Path, *, source: Path = ROOT / "src") -> None:
    # Ensure every runner test keeps machine-wide config inside tmp_path.
    assert Path(os.environ.get("APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME", "")).resolve() == (
        tmp_path / "config").resolve()
    _install(env.repo.bin, "gh", MULTI_GH.format(
        python=sys.executable, remote=str(tmp_path / "remote.git"), url=URL,
        clock_file=(tmp_path / "clock" / "elapsed").as_posix(),
        runner_log=(env.repo.path / ".git" / "forge" / "runner.log").as_posix())
        + GH_STUB.format(python=sys.executable).split("\n", 1)[1])
    _install_process_tracker(env, tmp_path, source)


# Closing and merging both changes can exceed 90 seconds on Windows.
BATCH_TIMEOUT = 240 if os.name == "nt" else 90
BATCH_WORKFLOW = """on:
  push:
    branches: ['forge-batch/**']
jobs:
  tests:
    env:
      FORGE_GROUPS: '1'
    steps:
      - run: forge test --full
"""


def _install_batch_gh(env, tmp_path: Path) -> None:
    remote = (tmp_path / "remote.git").as_posix()
    script = GH.replace("PYTHON", sys.executable).replace("REMOTE", repr(remote))
    listing = 'if args[:2] == ["pr", "list"] and "--head" in args:'
    script = script.replace(listing, listing + '''
    transient = here / "gh-transient-pr-list"
    if transient.exists() and args[args.index("--head") + 1] == "fix/cart":
        failures = int(transient.read_text("utf-8"))
        if failures:
            transient.write_text(str(failures - 1), "utf-8")
            sys.stderr.write("HTTP 503: Service Unavailable")
            answer("", 1)
''')
    batch = '''if args[:2] == ["run", "list"] and "--commit" in args:
    branch = args[args.index("--branch") + 1]
    commit = heads()["refs/heads/" + branch]
    result = (here / "result").read_text("utf-8")
    append_json(here / "batch-runs.jsonl", {"branch": branch, "commit": commit})
    deadline = time.monotonic() + 90
    while (here / "waiting").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    answer(json.dumps([{"databaseId": 42, "headBranch": branch, "headSha": commit,
                        "status": "completed", "conclusion": result}]))
if args[:3] == ["run", "view", "42"]:
    answer(json.dumps({"jobs": [{"name": "tests", "status": "completed", "conclusion": "success"}]}))
'''
    _install(env.repo.bin, "gh", script + batch + GH_STUB.format(python=sys.executable).split("\n", 1)[1])
    _install_process_tracker(env, tmp_path)
    env.gh.respond("api", "repos/{owner}/{repo}/rules/branches/main", stdout="[]")


def _wake_batch(land, monkeypatch, *command):
    with monkeypatch.context() as wake:
        wake.setenv("FORGE_RUNNER_TICK", "0.05")
        wake.setenv("FORGE_RUNNER_PASS", "0.5")
        wake.delenv("FORGE_NO_RUNNER")
        result = land.repo.forge(*(command or ("lanes",)))
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout


def _ready_pair(land, tmp_path, queued, *, shared_input=False):
    repo = land.repo
    _install_batch_gh(land, tmp_path)
    land.commit(repo.path, ".github/workflows/forge.yml", BATCH_WORKFLOW)
    _agent(land, 'merge = "agent"\ntest_place = "ci"\nfast_test = "python quick.py"\n')
    if queued:
        (repo.bin / "merge-queue-enabled").touch()
    ready = {}
    for slug in ("cart", "shipping"):
        _start_runner_fix(land, slug, f"{slug}/conftest.py" if shared_input else f"{slug}.py")
        closed = land.close(slug)
        assert closed.returncode == 0 and f"Ready: {slug} " in closed.stdout, closed.stdout + closed.stderr
        ready[_number(f"fix/{slug}")] = repo.git("rev-parse", f"fix/{slug}")
    return ready


def _idle_macos_memory(repo) -> None:
    # Keep inline children off the real memory reading without importing their Forge package.
    if sys.platform == "darwin":
        stats = "Mach Virtual Memory Statistics: (page size of 4096 bytes)\nPages free: 2097152.\nPages inactive: 0."
        _install(repo.bin, "vm_stat", f"#!{sys.executable}\nprint({stats!r})\n")


def _install_process_tracker(env, tmp_path: Path, source: Path = ROOT / "src") -> None:
    """Record every detached runner and runner child in *.owned-process.json for crash cleanup,
    log every Popen call launching forge.runner so CI-skip tests are deterministic, and keep
    direct `python -c` runner/land children from stalling on host load or memory in CI."""
    src_posix = source.as_posix()
    snippet = (
        "\nimport json as _j, os as _o, pathlib as _p, subprocess as _sp, sys as _s, time as _t\n"
        f"_runner_tmp = _p.Path({tmp_path.as_posix()!r})\n"
        "if hasattr(_o, 'getloadavg'):\n"
        "    _o.getloadavg = lambda: (0.0, 0.0, 0.0)\n"
        f"_forge_src = {src_posix!r}\n"
        "if any(_module in _a for _a in getattr(_s, 'orig_argv', ())\n"
        "       for _module in ('forge.runner', 'forge.cli', 'forge.planrun')):\n"
        "    if _forge_src not in _s.path:\n"
        "        _s.path.insert(0, _forge_src)\n"
        "    from forge import machine as _m\n"
        "    _m.memory = lambda: dict(total_bytes=16_000_000_000, available_bytes=8_000_000_000)\n"
        "    _m.busy_runners = lambda: 0\n"
        # The parent and child can both record a PID. Publish separate complete records so
        # teardown can still read the parent's record if it kills the child during its write.
        "def _record_owned_process(pid):\n"
        "    marker = _runner_tmp / f'runner-{pid}-{_o.getpid()}.owned-process.json'\n"
        "    temp = marker.with_suffix('.tmp')\n"
        "    temp.write_text(_j.dumps({'pid': pid, 'at_ns': _t.time_ns()}), encoding='utf-8')\n"
        "    temp.replace(marker)\n"
        "if _s.argv[:1] == ['-c'] or _o.environ.get('FORGE_RUNNER') == '1':\n"
        "    _record_owned_process(_o.getpid())\n"
        "_orig_popen = _sp.Popen\n"
        "class _TrackedPopen(_orig_popen):\n"
        "    def __init__(self, args, *a, **kw):\n"
        "        super().__init__(args, *a, **kw)\n"
        "        text = ' '.join(map(str, args)) if isinstance(args, (list, tuple)) else str(args)\n"
        "        env_map = kw.get('env') or {}\n"
        "        if 'forge.runner' in text or env_map.get('FORGE_RUNNER') == '1':\n"
        "            _record_owned_process(self.pid)\n"
        "        if 'forge.runner' in text:\n"
        "            with _runner_tmp.joinpath('runner-spawns.jsonl').open('a', encoding='utf-8') as _f:\n"
        "                _f.write(_j.dumps({'pid': self.pid}) + '\\n')\n"
        "_sp.Popen = _TrackedPopen\n"
    )
    for target in (env.repo.bin / "sitecustomize.py", tmp_path / "clock" / "sitecustomize.py"):
        if target.parent.is_dir():
            existing = target.read_text("utf-8") if target.exists() else ""
            if "_TrackedPopen" not in existing:
                target.write_text(existing + snippet, encoding="utf-8")


@pytest.fixture(autouse=True)
def runner_cleanup(tmp_path: Path):
    """Ensure any detached runner or child spawned in a test is terminated on teardown."""
    yield
    if os.name == "nt":
        # no_process_left checks the creation time in each marker before cleanup.
        # Windows can already have assigned an old PID to another pytest worker's Git.
        return
    pids: set[int] = set()
    info = tmp_path / "config" / "forge" / "runner.json"
    if info.exists():
        try:
            pid = json.loads(info.read_text("utf-8")).get("pid")
            if isinstance(pid, int):
                pids.add(pid)
        except (OSError, ValueError):
            pass
    for marker in tmp_path.glob("runner-*.owned-process.json"):
        try:
            pid = json.loads(marker.read_text("utf-8")).get("pid")
            if isinstance(pid, int):
                pids.add(pid)
        except (OSError, ValueError):
            pass
    for pid in pids:
        if pid == os.getpid():
            continue
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not _lock_is_free(_runner_lock(tmp_path)):
        time.sleep(0.05)


def _runner_lock(tmp_path: Path) -> Path:
    return tmp_path / "config" / "forge" / "runner.lock"


def _runner_started(tmp_path: Path) -> bool:
    return _runner_lock(tmp_path).exists()


def _lock_is_free(path: Path) -> bool:
    if not path.exists():
        return True
    try:
        with path.open("ab") as handle:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    return False
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                return True
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            fcntl.flock(handle, fcntl.LOCK_UN)
            return True
    except OSError:
        return False


def _runner_exited(tmp_path: Path) -> bool:
    """True only once the detached runner actually started, removed runner.json, and freed its lock."""
    return (
        _runner_started(tmp_path)
        and not (tmp_path / "config" / "forge" / "runner.json").exists()
        and _lock_is_free(_runner_lock(tmp_path))
    )


def _wait_for(predicate, timeout: float = 30.0, detail=None) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    extra = f"\n{detail()}" if detail else ""
    raise AssertionError(f"Timed out waiting for background runner condition{extra}")


def _runner_log(env) -> str:
    log = env.repo.path / ".git" / "forge" / "runner.log"
    return log.read_text("utf-8") if log.exists() else ""


def _pause_ready_push(env, tmp_path: Path, ready: tuple[str, ...], older: str) -> None:
    # Pause the push that brings a ready branch up to date with main.
    # The branch's local head has moved, and Forge has yet to update its ready receipt.
    refs = tuple(f"refs/heads/fix/{slug}" for slug in ready)
    pause = env.repo.bin / "pause-catch-up.py"
    pause.write_text(f'''import pathlib, subprocess, sys, time

def includes_main(commit):
    return subprocess.run(['git', 'merge-base', '--is-ancestor', 'refs/heads/main', commit],
                          timeout=30).returncode == 0

if any(ref in {refs!r} and new.strip('0') and not includes_main(old) and includes_main(new)
       for old, new, ref in map(str.split, sys.stdin)):
    gate = pathlib.Path(__file__).parent
    (gate / 'catch-up-paused').touch()
    deadline = time.monotonic() + 120
    while not (gate / 'resume-catch-up').exists():
        if time.monotonic() >= deadline:
            sys.exit('Timed out waiting to resume the catch-up push')
        time.sleep(0.05)
''', encoding="utf-8")
    hook = tmp_path / "remote.git" / "hooks" / "pre-receive"
    python = shlex.quote(Path(sys.executable).as_posix())
    hook.write_text(f"#!/bin/sh\nexec {python} {shlex.quote(pause.as_posix())}\n", encoding="utf-8")
    hook.chmod(0o755)
    # Observe completed passes and actual land launches in the detached runner.
    with (env.repo.bin / "sitecustomize.py").open("a", encoding="utf-8") as startup:
        startup.write(f'''
if any('from forge.runner import main' in arg for arg in _s.orig_argv):
    import threading as _th
    gate = _p.Path(__file__).parent
    real_wait = _th.Condition.wait

    def report_pass(self, timeout=None):
        frame = _s._getframe(1)
        if frame.f_code.co_filename.endswith('runner_events.py') and (gate / 'catch-up-paused').exists():
            with (gate / 'catch-up-passes').open('a', encoding='utf-8') as passes:
                passes.write('pass\\n')
        return real_wait(self, timeout)

    class ObserveLand(_TrackedPopen):
        def __init__(self, args, *a, **kw):
            first_launch = gate / 'merges-before-unready-start'
            if list(args[-2:]) == ['land', {older!r}] and not first_launch.exists():
                order = gate / 'merge-order.jsonl'
                merged = order.read_text('utf-8') if order.exists() else ''
                super().__init__(args, *a, **kw)
                first_launch.write_text(merged, encoding='utf-8')
                return
            super().__init__(args, *a, **kw)

    _th.Condition.wait = report_pass
    _sp.Popen = ObserveLand
''')


def _human_merge(env, tmp_path: Path, branch: str, *, merged_at: str = "2026-12-06T11:00:00Z",
                 missing_body: bool = False) -> None:
    """Simulate a person merging a pull request on GitHub (squash into origin/main + stub state)."""
    remote = tmp_path / "remote.git"
    checkout = tmp_path / ("human-merge-" + branch.replace("/", "-"))
    if checkout.exists():
        import shutil
        shutil.rmtree(checkout)
    subprocess.run(["git", "clone", "-q", str(remote), str(checkout)], check=True,
                   stdin=subprocess.DEVNULL, timeout=60)
    listed = subprocess.run(["git", "ls-remote", "--heads", str(remote), f"refs/heads/{branch}"],
                            capture_output=True, text=True, check=True,
                            stdin=subprocess.DEVNULL, timeout=60).stdout.split()
    head = listed[0]
    for step in (["fetch", "-q", "origin", f"refs/heads/{branch}"],
                 ["merge", "-q", "--squash", "FETCH_HEAD"],
                 ["commit", "-q", "-m", f"Merge {branch}"],
                 ["push", "-q", "origin", "main"]):
        subprocess.run(["git", *step], cwd=checkout, check=True, capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=60)
    pr_path = env.repo.bin / ("pr-" + branch.replace("/", "-") + ".json")
    if pr_path.exists():
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=checkout, check=True,
                                capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                timeout=60).stdout.strip()
        message = subprocess.run(["git", "show", "-s", "--format=%B", "HEAD"], cwd=checkout, check=True,
                                 capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                 timeout=60).stdout
        pr = json.loads(pr_path.read_text("utf-8"))
        pr.update(state="MERGED", mergedAt=merged_at,
                  mergeCommit={"oid": commit, "message": message},
                  mergedBy={"__typename": "User", "login": "owner"})
        if missing_body:
            pr["body"] = None
        pr_path.write_text(json.dumps(pr), "utf-8")
    (env.repo.bin / ("merged-" + branch.replace("/", "-"))).write_text(head, "utf-8")
    (env.repo.bin / "last-merged").write_text(branch, "utf-8")


def _setup_two_part_story(env, key: str = "SHOP-1", plan: str = TWO_PART_PLAN, *, fresh: bool = False) -> Path:
    env.approve_working_build()
    if fresh:
        approved_constitution(env.repo)
    env.commit(env.repo.path, "plans/roadmap.json", json.dumps({"items": [{"key": key, "title": "Two-part story"}]}),
               "Add story to roadmap")
    env.repo.git("push", "-q", "origin", "main")
    folder = env.tmp / f"repo-story-{key}"
    if fresh:
        started = env.repo.forge("story", "new", key, "Two-part story")
        assert started.returncode == 0, started.stderr
    else:
        env.repo.git("worktree", "add", "-q", "-b", f"story/{key}", str(folder))
        env.commit(folder, f".factory/stories/{key}/story.json",
                   json.dumps({"key": key, "title": "Two-part story", "status": "planning", "branch": f"story/{key}"}),
                   f"Start {key}")
    env.commit(folder, f"plans/{key}.md", plan, f"Write {key} plan")
    doc_hash = env.repo.git("hash-object", f"plans/{key}.md", cwd=folder)
    env.commit(folder, f"plans/{key}.read.md",
               f"---\nround: 1\nread_hash: {doc_hash}\n---\n\n## Round 1\n\nNo findings.\n", "Clean cold read")
    env.repo.git("push", "-q", "-u", "origin", f"story/{key}", cwd=folder)
    return folder


def _approve(env, folder: Path, plan: str, claude_payload, monkeypatch) -> None:
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    plan_text = plan.split("## For the builders")[0].strip()
    payload = claude_payload("PostToolUse", "ExitPlanMode", {"plan": plan_text},
                             {"plan": plan_text, "isAgent": False}, cwd=folder)
    approved = env.repo.forge("hook", "approval", input=json.dumps(payload), cwd=folder)
    assert approved.returncode == 0, approved.stderr


@pytest.mark.platform
@pytest.mark.parametrize("choice,earlier,signed_in", [
    ("repo", "codex", True),
    ("clone", "antigravity", True),
    ("item", "antigravity", False),
])
def test_7_runner_uses_independent_reviewer_or_reports_blocker(
        land, tmp_path, monkeypatch, choice, earlier, signed_in):
    _install_multi_gh(land, tmp_path)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    settings = 'tools = "both"\nmerge = "agent"\n'
    _agent(land, settings + (f'reviews = "{earlier}"\n' if choice == "repo" else ""))
    if choice == "clone":
        land.repo.write("forge.local.toml", f'reviews = "{earlier}"\n')
    reply = json.dumps({"loggedIn": signed_in})
    _install(land.repo.bin, "claude", f"#!{sys.executable}\nprint({reply!r})\n")
    repo = land.repo
    started = repo.forge("fix", "start", "Tidy the readme", "--slug", "tidy-readme",
                         "--done", "The readme opens with a greeting")
    assert started.returncode == 0, started.stdout + started.stderr
    folder = tmp_path / "repo-fix-tidy-readme"
    path = ".factory/fixes/tidy-readme.json"
    state = json.loads((folder / path).read_text("utf-8"))
    state.update(status="working", worker=earlier)
    if choice == "item":
        state["reviewer"] = earlier
    land.commit(folder, path, json.dumps(state), "Record the first builder")
    if earlier != "codex":
        land.commit(folder, path, json.dumps({**state, "worker": "codex"}), "Switch builders")
    land.commit(folder, "README.md", "Hello.\n",
                "Add the greeting\n\nProof list:\n- Done when: check: read the greeting")
    land.reviews(CLEAN)

    with monkeypatch.context() as start:
        start.delenv("FORGE_NO_RUNNER")
        assert land.repo.forge("lanes").returncode == 0
    # The lock file can exist before the runner acquires the lock.
    _wait_for(lambda: _runner_log(land) and _runner_exited(tmp_path),
              timeout=45, detail=lambda: _runner_log(land))
    engines = [args[args.index("--engine") + 1]
               for args in (call["args"] for call in land.review_calls())]
    merged = land.repo.bin / "merged-fix-tidy-readme"
    if signed_in:
        assert engines == ["claude"], _runner_log(land)
        assert merged.exists(), _runner_log(land)
    else:
        assert not engines and not merged.exists()
        shown = land.repo.forge("next", "--wait", timeout=15)
        assert shown.returncode == 0, shown.stderr
        assert "Antigravity built tidy-readme" in shown.stdout
        assert "No independent reviewer is signed in" in shown.stdout
        assert "forge close tidy-readme --reviewer" in shown.stdout


def _start_runner_fix(land, slug, file):
    started = land.repo.forge("fix", "start", f"Add {slug}", "--slug", slug,
                              "--done", f"Add {file}")
    assert started.returncode == 0, started.stdout + started.stderr
    land.commit(land.tmp / f"repo-fix-{slug}", file, f"# {slug}\n",
                f"Add a file\n\nProof list:\n- Done when: check: read {file}")


@pytest.mark.platform
@pytest.mark.parametrize("queued,custom", [(False, False), (True, False), (False, True)],
                         ids=["direct", "github-queue", "custom-checks"])
def test_9_trace_two_ready_pull_requests_through_the_runner(queued, custom, land, tmp_path, monkeypatch):
    """Before batching, each land waits on its own pushed head. The PR event tests a
    simulated merge instead (test_5_queue_tests_block_a_broken_combination).
    Direct: squash one, refresh and check the other. Queue: admit each original
    head separately. GitHub chooses the group and supplies its base and checkout.
    """
    repo = land.repo
    remote = (tmp_path / "remote.git").as_posix()
    _install(repo.bin, "gh", GH.replace("PYTHON", sys.executable).replace("REMOTE", repr(remote))
             + GH_STUB.format(python=sys.executable).split("\n", 1)[1])
    _install_process_tracker(land, tmp_path)
    if custom:
        config = (repo.path / "forge.toml").read_text("utf-8").replace('"tests", ', '')
        land.commit(repo.path, "forge.toml", config + 'test_place = "ci"\n')
        land.commit(repo.path, ".github/workflows/forge.yml", BATCH_WORKFLOW)
    _agent(land)
    if queued:
        (repo.bin / "merge-queue-enabled").touch()
    base = repo.git("rev-parse", "origin/main")
    ready = {}
    slugs = ("cart", "shipping")
    for slug in slugs:
        # Either change can go first. A shared test input forces the other to refresh.
        _start_runner_fix(land, slug, f"{slug}/conftest.py")
        closed = land.close(slug)
        assert closed.returncode == 0 and f"Ready: {slug} " in closed.stdout, closed.stdout + closed.stderr
        reviewed = land.review_calls()[-1]["head"]
        branch = f"fix/{slug}"
        pushed = repo.git("ls-remote", "origin", f"refs/heads/{branch}").split()[0]
        assert reviewed != pushed and repo.git("merge-base", reviewed, pushed) == reviewed
        assert land.gh_calls("api", path=f"/commits/{pushed}/check-runs")
        ready[_number(branch)] = pushed
    assert repo.git("merge-base", *ready.values()) == base

    if not custom:
        # A proposed trigger on this checkout cannot enable batching before it lands.
        repo.write(".github/workflows/forge.yml", BATCH_WORKFLOW)
    start = len(land.gh_calls())
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert repo.forge("lanes").returncode == 0
    if queued:
        # The runner stays awake until GitHub merges the queued pull requests.
        _wait_for(lambda: all(f"{slug} is queued on GitHub" in _runner_log(land) for slug in slugs),
                  timeout=90, detail=lambda: _runner_log(land))
    else:
        _wait_for(lambda: _runner_log(land) and _runner_exited(tmp_path), timeout=90,
                  detail=lambda: _runner_log(land))
    log = _runner_log(land)
    for slug in slugs:
        assert f"Closing {slug}." in log and f"Merging {slug}." in log, log

    checked = set()
    submitted = []
    for call in land.gh_calls()[start:]:
        if call[0] == "api" and ".check_runs[]" in call:
            endpoint = next(arg for arg in call if "/commits/" in arg)
            checked.add(endpoint.split("/commits/")[1].split("/")[0])
        elif call[:2] == ["pr", "merge"]:
            assert not queued and "--squash" in call
            head = call[call.index("--match-head-commit") + 1]
            assert head in checked
            submitted.append((call[2], head))
        elif call[:2] == ["api", "graphql"] and any("enqueuePullRequest" in arg for arg in call):
            assert queued and any("expectedHeadOid:" in arg for arg in call)
            head = next(arg.removeprefix("head=") for arg in call if arg.startswith("head="))
            assert head in checked

    assert set(ready.values()) <= checked, log
    assert not any("--commit" in call for call in land.gh_calls("run", "list"))
    if queued:
        admitted = _queue_admissions(land)
        assert sorted((row["number"], row["head"]) for row in admitted) == sorted(ready.items()), log
        assert repo.git("rev-parse", "main", cwd=tmp_path / "remote.git") == base
        # Wait for one batched shared-watcher read covering both queued PRs before simulating merges.
        def batched_pull_read():
            return [call for call in land.gh_calls()[start:]
                    if call[:2] == ["api", "graphql"]
                    and all(f"pullRequest(number:{number})" in " ".join(call) for number in ready)]

        _wait_for(batched_pull_read, timeout=30, detail=lambda: _runner_log(land))
        # Simulate GitHub's squashes only after inspecting Forge's own calls.
        for row in admitted:
            _confirm_github_merge(land, row["number"], row["head"])
        _wait_for(lambda: _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
        assert _queue_admissions(land) == admitted
        assert len(land.gh_calls("pr", "merge")) == len(admitted)  # Only the simulated squashes.
        assert batched_pull_read(), land.gh_calls()[start:]
        assert not list((repo.path / ".git" / "forge").glob("github-watch-*.sub"))
        for slug in slugs:
            assert repo.git("show", f"origin/main:{slug}/conftest.py") == f"# {slug}"
    else:
        assert len(submitted) == 2 and dict(submitted).keys() == ready.keys(), log
        (first, original), (second, refreshed) = submitted
        assert original == ready[first]
        repo.git("fetch", "-q", "origin", "main")
        squash = repo.git("rev-parse", "origin/main^")
        assert repo.git("rev-parse", f"{squash}^") == base
        assert repo.git("rev-parse", f"{squash}^{{tree}}") == repo.git("rev-parse", f"{original}^{{tree}}")
        assert refreshed != ready[second] and repo.git("merge-base", ready[second], refreshed) == ready[second]
        assert repo.git("merge-base", squash, refreshed) == squash
        assert repo.git("rev-parse", "origin/main^{tree}") == repo.git("rev-parse", f"{refreshed}^{{tree}}")


@pytest.mark.platform
@pytest.mark.parametrize("queued", [False, True], ids=["direct", "github-queue"])
@pytest.mark.parametrize("change", ["head", "target"])
def test_10_failed_shared_check_holds_the_batch_until_its_signature_changes(
        queued, change, land, tmp_path, monkeypatch):
    """The individual trace cannot detect merging past a failed or stale shared run."""
    repo = land.repo
    ready = _ready_pair(land, tmp_path, queued, shared_input=change == "target")
    runs = repo.bin / "batch-runs.jsonl"
    result = repo.bin / "result"
    spawns = tmp_path / "runner-spawns.jsonl"

    def finished():
        return _runner_exited(tmp_path) and all(
            (repo.bin / f"merged-{number}").exists() for number in ready)

    result.write_text("failure", encoding="utf-8")
    _wake_batch(land, monkeypatch)
    _wait_for(lambda: bool(calls(runs)) and _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
    assert len(calls(runs)) == 1, _runner_log(land)
    assert "The combined check did not pass for" in _runner_log(land)
    assert not land.gh_calls("pr", "merge") and not _queue_admissions(land)

    started = len(calls(spawns))
    _wake_batch(land, monkeypatch)
    _wait_for(lambda: len(calls(spawns)) > started, detail=lambda: _runner_log(land))
    # The first runner left a free lock. The next process may still be starting.
    pid = calls(spawns)[started]["pid"]
    _wait_for(lambda: not alive(pid) and _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
    assert len(calls(runs)) == 1 and not land.gh_calls("pr", "merge") and not _queue_admissions(land)

    if change == "target":
        land.commit(repo.path, "note.md", "Unrelated change\n")
        repo.git("push", "-q", "origin", "main")
    else:
        land.commit(tmp_path / "repo-fix-cart", "cart.py", "# corrected\n",
                    "Correct the cart\n\nProof list:\n- Done when: check: read cart.py")
        closed = land.close("cart")
        assert closed.returncode == 0, closed.stdout + closed.stderr
        ready[_number("fix/cart")] = repo.git("rev-parse", "fix/cart")
    result.write_text("success", encoding="utf-8")
    _wake_batch(land, monkeypatch)
    if queued:
        _wait_for(lambda: len(_queue_admissions(land)) == 2, timeout=BATCH_TIMEOUT, detail=lambda: _runner_log(land))
        admitted = _queue_admissions(land)
        assert [(row["number"], row["head"]) for row in admitted] == list(ready.items())
        assert not land.gh_calls("pr", "merge")
        for row in admitted:
            _confirm_github_merge(land, row["number"], row["head"])
    _wait_for(finished, timeout=BATCH_TIMEOUT, detail=lambda: _runner_log(land))
    if not queued:
        merged = [(call[2], call[call.index("--match-head-commit") + 1])
                  for call in land.gh_calls("pr", "merge")]
        assert [number for number, _ in merged] == list(ready), _runner_log(land)
        assert merged[0][1] == ready[merged[0][0]]
        second_head = merged[1][1]
        assert (second_head != ready[merged[1][0]]) == (change == "target")
        assert land.gh_calls("api", path=f"/commits/{second_head}/check-runs")
    first, second = calls(runs)
    assert first["branch"] != second["branch"] and first["commit"] != second["commit"]
    for head in ready.values():
        assert repo.git("merge-base", head, second["commit"]) == head


@pytest.mark.platform
@pytest.mark.parametrize("queued", [False, True], ids=["direct", "github-queue"])
def test_11_retry_rejects_a_head_changed_during_the_shared_run(queued, land, tmp_path, monkeypatch):
    """The retry action must keep both members reserved until the new result is verified."""
    repo = land.repo
    _ready_pair(land, tmp_path, queued)
    runs = repo.bin / "batch-runs.jsonl"
    (repo.bin / "result").write_text("cancelled", encoding="utf-8")
    _wake_batch(land, monkeypatch)
    _wait_for(lambda: bool(calls(runs)) and _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
    waiting = repo.bin / "waiting"
    waiting.touch()
    try:
        (repo.bin / "result").write_text("success", encoding="utf-8")
        retry = _wake_batch(land, monkeypatch, "land", "cart")
        assert "The runner will check these pull requests together again." in retry
        _wait_for(lambda: len(calls(runs)) == 2, timeout=90, detail=lambda: _runner_log(land))
        tree = tmp_path / "repo-fix-shipping"
        land.commit(tree, "shipping.py", "# changed while waiting\n")
        repo.git("push", "-q", "origin", "fix/shipping", cwd=tree)
        changed = repo.git("rev-parse", "fix/shipping")
        # The old result passes. The runner must now close the edit and check it
        # again, instead of leaving both changes stuck after rejecting that pass.
        (repo.bin / "result").write_text("failure", encoding="utf-8")
    finally:
        waiting.unlink(missing_ok=True)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=BATCH_TIMEOUT, detail=lambda: _runner_log(land))
    _, stale, replacement = calls(runs)
    assert repo.git("merge-base", changed, stale["commit"]) != changed
    assert repo.git("merge-base", changed, replacement["commit"]) == changed
    assert not land.gh_calls("pr", "merge") and not _queue_admissions(land)


@pytest.mark.platform
def test_12_a_conflicting_first_change_does_not_hide_a_compatible_pair(land, tmp_path, monkeypatch):
    """Selection must continue past a ready change incompatible with both later changes."""
    repo = land.repo
    _install_batch_gh(land, tmp_path)
    land.commit(repo.path, ".github/workflows/forge.yml", BATCH_WORKFLOW)
    _agent(land)
    for slug in ("apple", "cart", "shipping"):
        _start_runner_fix(land, slug, f"{slug}.py")
        land.commit(tmp_path / f"repo-fix-{slug}", "shared.txt", "old" if slug == "apple" else "new",
                    "Set shared value\n\nProof list:\n- Done when: check: read shared.txt")
        closed = land.close(slug)
        assert closed.returncode == 0, closed.stdout + closed.stderr
    (repo.bin / "result").write_text("failure", encoding="utf-8")
    _wake_batch(land, monkeypatch)
    _wait_for(lambda: _runner_log(land) and _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
    [run] = calls(repo.bin / "batch-runs.jsonl")
    paths = repo.git("ls-tree", "--name-only", run["commit"]).splitlines()
    assert "cart.py" in paths and "shipping.py" in paths and "apple.py" not in paths
    assert [call[2] for call in land.gh_calls("pr", "merge")] == [_number("fix/apple")]


@pytest.mark.platform
@pytest.mark.parametrize("phase", ["before-check", "after-check"])
def test_13_transient_pull_request_read_preserves_the_shared_batch(phase, land, tmp_path, monkeypatch):
    """A transient head read must not bypass or discard a shared batch."""
    repo = land.repo
    ready = _ready_pair(land, tmp_path, queued=False)
    runs = repo.bin / "batch-runs.jsonl"
    result = repo.bin / "result"
    result.write_text("success", encoding="utf-8")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    transient = repo.bin / "gh-transient-pr-list"
    waiting = repo.bin / "waiting"
    # Exhaust the GitHub client's read retries once, before or after the shared run.
    if phase == "after-check":
        waiting.touch()
        try:
            _wake_batch(land, monkeypatch)
            _wait_for(lambda: len(calls(runs)) == 1, timeout=90, detail=lambda: _runner_log(land))
            transient.write_text("4", encoding="utf-8")
        finally:
            waiting.unlink(missing_ok=True)
    else:
        transient.write_text("4", encoding="utf-8")
        _wake_batch(land, monkeypatch)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=BATCH_TIMEOUT, detail=lambda: _runner_log(land))
    assert transient.read_text("utf-8") == "0" and "Could not check pull requests" in _runner_log(land)
    batch_runs = calls(runs)
    assert len(batch_runs) == 1, _runner_log(land)
    assert not _queue_admissions(land)
    merged = land.gh_calls("pr", "merge")
    assert [call[2] for call in merged] == list(ready), _runner_log(land)


def _failed_pair(land, tmp_path, monkeypatch):
    _ready_pair(land, tmp_path, False)
    runs = land.repo.bin / "batch-runs.jsonl"
    (land.repo.bin / "result").write_text("failure", encoding="utf-8")
    _wake_batch(land, monkeypatch)
    _wait_for(lambda: bool(calls(runs)) and _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
    assert not land.gh_calls("pr", "merge")


@pytest.mark.platform
@pytest.mark.parametrize("change", ["edit", "drop", "conflict", "disabled"])
def test_14_a_held_pair_can_finish_after_members_or_workflow_change(change, land, tmp_path, monkeypatch):
    """An edit needs close before a new check. Only compatible, active partners keep the hold."""
    repo = land.repo
    _failed_pair(land, tmp_path, monkeypatch)
    if change == "edit":
        land.commit(tmp_path / "repo-fix-cart", "cart.py", "# corrected\n",
                    "Correct the cart\n\nProof list:\n- Done when: check: read cart.py")
        corrected = repo.git("rev-parse", "fix/cart")
    elif change == "drop":
        land.gh.respond("pr", "close", _number("fix/shipping"), stdout="")
        dropped = repo.forge("fix", "drop", "shipping", "--because", "Shipping can wait.")
        assert dropped.returncode == 0, dropped.stdout + dropped.stderr
    else:
        if change == "conflict":
            land.commit(repo.path, "shipping.py", "# different\n")
        else:
            land.commit(repo.path, ".github/workflows/forge.yml", BATCH_WORKFLOW.replace("forge-batch/**", "main"))
        repo.git("push", "-q", "origin", "main")
    (repo.bin / "result").write_text("success", encoding="utf-8")
    _wake_batch(land, monkeypatch)
    _wait_for(lambda: not _lock_is_free(_runner_lock(tmp_path)), detail=lambda: _runner_log(land))
    _wait_for(lambda: _runner_exited(tmp_path), timeout=BATCH_TIMEOUT, detail=lambda: _runner_log(land))
    if change == "conflict":
        assert "conflicts in shipping.py" in _runner_log(land), _runner_log(land)
        # A Windows child can outlive the completed repair attempt. Only end
        # processes whose start times match this test's ownership records.
        if os.name == "nt":
            _end_left(tmp_path)
        _wait_for(lambda: not _left(tmp_path), detail=lambda: _left(tmp_path))
    merged = [call[2] for call in land.gh_calls("pr", "merge")]
    assert _number("fix/cart") in merged, _runner_log(land)
    runs = calls(repo.bin / "batch-runs.jsonl")
    if change == "edit":
        assert len(runs) == 2 and repo.git("merge-base", corrected, runs[1]["commit"]) == corrected
    else:
        assert len(runs) == 1
    assert (_number("fix/shipping") in merged) == (change in ("edit", "disabled"))


@pytest.mark.platform
@pytest.mark.parametrize("case", ["agent", "human", "outside_current_items"])
def test_8_ready_changes_keep_their_place_in_the_runner(case, land, tmp_path, monkeypatch):
    _install_multi_gh(land, tmp_path)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "30" if case == "agent" else "0.5")
    if case != "agent":
        land.commit(land.repo.path, ".github/workflows/forge.yml", BATCH_WORKFLOW)
    _agent(land, 'merge = "human"\n' if case in ("human", "outside_current_items") else 'merge = "agent"\n')
    repo = land.repo

    older = "a-unready"

    def fix(slug):
        # Either ready change can land first. Each changes test setup, so the next
        # merge must pick up that setup and cannot reuse the earlier checks.
        file = f"{slug}/conftest.py" if case == "agent" and slug != older else f"{slug}.md"
        _start_runner_fix(land, slug, file)

    def log():
        return _runner_log(land)

    # A stopped ready fix still has its close receipt but must not block other runner work.
    ready = ("b-ready",) if case == "outside_current_items" else ("b-ready", "c-ready")
    if case == "outside_current_items":
        fix("b-ready")
        land.reviews(CLEAN)
        closed = land.close("b-ready")
        assert closed.returncode == 0 and "Ready: b-ready " in closed.stdout, closed.stdout + closed.stderr
        with monkeypatch.context() as stop_run:
            stop_run.delenv("FORGE_NO_RUNNER")
            assert repo.forge("lanes").returncode == 0
            _wait_for(lambda: "[stop b-ready " in log(), timeout=90, detail=log)
            stopped = repo.forge("stop", "b-ready")
            assert stopped.returncode == 0 and "Stopped the run." in stopped.stdout, (
                stopped.stdout + stopped.stderr)
            _wait_for(lambda: _runner_exited(tmp_path), timeout=90, detail=log)
        config = (repo.path / "forge.toml").read_text("utf-8").replace('merge = "human"', 'merge = "agent"')
        land.commit(repo.path, "forge.toml", config, "Switch to agent merge")
        repo.git("push", "-q", "origin", "main")
        fix(older)
        spawns = tmp_path / "runner-spawns.jsonl"
        started_spawns = len(calls(spawns))
    else:
        fix(older)
        for slug in ready:
            fix(slug)
            land.reviews(CLEAN)
            closed = land.close(slug)
            assert closed.returncode == 0 and f"Ready: {slug} " in closed.stdout, closed.stdout + closed.stderr
        spawns = None
        started_spawns = 0
    if case == "agent":
        _pause_ready_push(land, tmp_path, ready, older)
    land.reviews(*([CLEAN] * 6))
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert repo.forge("lanes").returncode == 0

    if case == "human":
        _wait_for(lambda: all(f"{slug} is ready; a human merges" in log()
                              for slug in (older, *ready)), timeout=90, detail=log)
        for slug in (older, *ready):
            _human_merge(land, tmp_path, f"fix/{slug}")
        _wait_for(lambda: _runner_exited(tmp_path), timeout=90, detail=log)
    else:
        if case == "agent":
            passes = repo.bin / "catch-up-passes"
            try:
                _wait_for((repo.bin / "catch-up-paused").exists, timeout=90, detail=log)
                # Allow any in-flight pass to finish, then wake and wait for a full pass while paused.
                for _ in range(2):
                    completed = len(passes.read_text("utf-8").splitlines()) if passes.exists() else 0
                    assert repo.forge("lanes").returncode == 0
                    _wait_for(lambda: passes.exists() and len(passes.read_text("utf-8").splitlines()) >= completed + 1,
                              timeout=90, detail=log)
            finally:
                (repo.bin / "resume-catch-up").touch()
        # The lock file can exist before the runner acquires the lock.
        if spawns is not None:
            _wait_for(lambda: len(calls(spawns)) > started_spawns, timeout=90, detail=log)
            pid = calls(spawns)[started_spawns]["pid"]
            _wait_for(lambda: not alive(pid) and _runner_exited(tmp_path), timeout=90, detail=log)
        else:
            _wait_for(lambda: log() and _runner_exited(tmp_path), timeout=90, detail=log)
        order = (repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines()
        branches = [json.loads(line) for line in order]
        if case == "agent":
            first_launch = repo.bin / "merges-before-unready-start"
            assert first_launch.exists(), f"The runner never started {older}.\n{log()}"
            merged_before_launch = {json.loads(line) for line in first_launch.read_text("utf-8").splitlines()}
            assert {f"fix/{slug}" for slug in ready} <= merged_before_launch, (
                f"The runner started {older} before all ready changes merged.\n{log()}"
            )
            assert set(branches[:-1]) == {f"fix/{slug}" for slug in ready}, log()
            assert branches[-1] == f"fix/{older}", log()
        else:
            assert branches == [f"fix/{older}"], log()


@pytest.mark.platform
@pytest.mark.parametrize("case", [
    "two_part_agent_merge",
    "two_part_human_merge",
    "human_merge_after_24h_resumes_dependent_work",
    "local_branch_without_worktree_resumes",
    "overlapping_scope",
    "coordinator_task_start",
    "one_tool_no_session",
    "ci_skips_runner",
    "worker_env_skips_runner",
    "older_started_fix_merges",
    "never_acts_outside_temp_folder",
    "other_pin_skipped",
    "land_lock_refuses_second_run",
    "network_retry_merges",
    "failed_land_no_restart_loop",
])
def test_1_runner_moves_approved_work_to_merge(case, land, tmp_path, monkeypatch, claude_payload, request):
    if case in ("two_part_human_merge", "human_merge_after_24h_resumes_dependent_work"):
        request.getfixturevalue("fake_clock")
        # Keep the runner's fake_clock tick advances from timing out checks.wait inside a child land run.
        monkeypatch.setenv("FORGE_CHECKS_WAIT", "999999999")
    _install_multi_gh(land, tmp_path)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "30" if case == "two_part_human_merge"
                       else "7200" if case == "human_merge_after_24h_resumes_dependent_work" else "0.05")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")

    if case == "never_acts_outside_temp_folder":
        # A runner started under pytest must refuse to act on any repo outside FORGE_TEST_ROOT.
        _agent(land)
        assert land.repo.forge("fix", "start", "Outside fix", "--done", "Never touched", "--slug", "outside-fix").returncode == 0
        # Narrow FORGE_TEST_ROOT to a separate subfolder so land.repo.path sits outside it,
        # and also list land.repo.path in the test's repos file.
        inner = tmp_path / "inner-only"
        inner.mkdir()
        inner_repo = inner / "empty"
        inner_repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(inner_repo)], check=True, stdin=subprocess.DEVNULL)
        version = land.repo.forge("--version").stdout.split()[-1]
        (inner_repo / "forge.toml").write_text(f'version = "{version}"\n', encoding="utf-8")
        repos_file = tmp_path / "config" / "forge" / "repos"
        repos_file.parent.mkdir(parents=True, exist_ok=True)
        repos_file.write_text(f"{land.repo.path.resolve()}\n{inner_repo.resolve()}\n", encoding="utf-8")
        monkeypatch.setenv("FORGE_TEST_ROOT", str(inner.resolve()))
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        assert land.repo.forge("lanes", cwd=inner_repo).returncode == 0
        _wait_for(lambda: _runner_exited(tmp_path))
        assert not (land.repo.path / ".git" / "forge" / "runner.log").exists()
        assert not calls(land.repo.bin / "claude-sdk-calls.jsonl")
        assert not (land.repo.bin / "merged-fix-outside-fix").exists()
        return

    if case == "older_started_fix_merges":
        # A started fix moves forward and merges even after eight idle days.
        _agent(land)
        monkeypatch.setenv("FORGE_NOW", (datetime.now(timezone.utc) - timedelta(days=8)).isoformat())
        assert land.repo.forge("fix", "start", "Old fix", "--done", "Moves after eight idle days", "--slug", "old-fix").returncode == 0
        monkeypatch.delenv("FORGE_NOW", raising=False)
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        assert land.repo.forge("lanes").returncode == 0
        _wait_for(lambda: (land.repo.bin / "merged-fix-old-fix").exists() and _runner_exited(tmp_path),
                  timeout=90, detail=lambda: _runner_log(land))
        assert not (tmp_path / "repo-fix-old-fix").exists()
        return

    if case == "worker_env_skips_runner":
        _agent(land)
        assert land.repo.forge("fix", "start", "Worker check", "--done", "Not built from worker", "--slug", "worker-fix").returncode == 0
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        monkeypatch.setenv("FORGE_WORKER", "1")
        assert land.repo.forge("lanes").returncode == 0
        assert not (tmp_path / "runner-spawns.jsonl").exists()
        assert not _runner_started(tmp_path)
        assert not calls(land.repo.bin / "claude-sdk-calls.jsonl")
        assert not (land.repo.bin / "merged-fix-worker-fix").exists()
        return

    if case == "ci_skips_runner":
        _agent(land)
        # Start a fix while runner is disabled, then wake under CI=true: wake() must never spawn a runner.
        assert land.repo.forge("fix", "start", "CI check", "--done", "Not built in CI", "--slug", "ci-fix").returncode == 0
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        monkeypatch.setenv("CI", "true")
        assert land.repo.forge("lanes").returncode == 0
        # Deterministic check: Popen for forge.runner was never called inside forge lanes.
        assert not (tmp_path / "runner-spawns.jsonl").exists()
        assert not _runner_started(tmp_path)
        assert not calls(land.repo.bin / "claude-sdk-calls.jsonl")
        assert not (land.repo.bin / "merged-fix-ci-fix").exists()
        # Removing CI proves the exact same command now spawns and tracks a runner that merges the fix.
        monkeypatch.delenv("CI", raising=False)
        assert land.repo.forge("lanes").returncode == 0
        _wait_for(lambda: (land.repo.bin / "merged-fix-ci-fix").exists() and _runner_exited(tmp_path))
        assert (tmp_path / "runner-spawns.jsonl").exists()
        assert list(tmp_path.glob("runner-*.owned-process.json"))
        return

    if case == "other_pin_skipped":
        _agent(land)
        assert land.repo.forge("fix", "start", "Old pin fix", "--done", "Left alone", "--slug", "other-pin").returncode == 0
        toml = land.repo.path / "forge.toml"
        lines = toml.read_text("utf-8").splitlines()
        toml.write_text("\n".join(['version = "v0.0.1"', *lines[1:]]) + "\n", "utf-8")
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        assert land.repo.forge("lanes").returncode == 0
        # Wait for the runner to actually start, skip the older-pin repo, and exit idle.
        _wait_for(lambda: _runner_exited(tmp_path))
        assert not calls(land.repo.bin / "claude-sdk-calls.jsonl")
        assert (tmp_path / "repo-fix-other-pin").exists()
        assert not (land.repo.bin / "merged-fix-other-pin").exists()
        return

    if case == "land_lock_refuses_second_run":
        _agent(land)
        assert land.repo.forge("fix", "start", "Lock check", "--done", "Lock tested", "--slug", "lock-check").returncode == 0
        lock_file = land.repo.path / ".git" / "forge" / "land-lock-check.lock"
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        holder_code = (
            f"import pathlib, sys, time\n"
            f"p = pathlib.Path({lock_file.as_posix()!r})\n"
            f"f = p.open('ab')\n"
            "if sys.platform == 'win32':\n"
            "    import msvcrt; f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)\n"
            "else:\n"
            "    import fcntl; fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "print('LOCKED', flush=True)\n"
            "time.sleep(10)\n"
        )
        holder = subprocess.Popen([sys.executable, "-c", holder_code], stdout=subprocess.PIPE, text=True)
        try:
            assert holder.stdout.readline().strip() == "LOCKED"
            refused = land.repo.forge("land", "lock-check")
            assert refused.returncode != 0
            assert "Another land run is working on lock-check." in refused.stderr
            assert not calls(land.repo.bin / "claude-sdk-calls.jsonl")
        finally:
            holder.terminate()
            holder.wait(timeout=5)
        return

    if case == "one_tool_no_session":
        _agent(land, 'merge = "agent"\ntools = "claude"\n')
        monkeypatch.delenv("CLAUDECODE", raising=False)
        monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        done = land.repo.forge("fix", "start", "One tool fix", "--done", "One tool merged", "--slug", "one-tool")
        assert done.returncode == 0, done.stderr
        _wait_for(lambda: (land.repo.bin / "merged-fix-one-tool").exists() and _runner_exited(tmp_path))
        assert not (tmp_path / "repo-fix-one-tool").exists()
        return

    if case == "network_retry_merges":
        _agent(land)
        # Fail `pr view fix/retry-fix` 4 times (past github.py's built-in retries for one land run),
        # so land exits non-zero with "GitHub did not answer" + "needs you", and runner retries and merges.
        (land.repo.bin / "gh-fail-pr-view").write_text("4", "utf-8")
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        done = land.repo.forge("fix", "start", "Retry fix", "--done", "Merged after outage", "--slug", "retry-fix")
        assert done.returncode == 0, done.stderr
        _wait_for(lambda: (land.repo.bin / "merged-fix-retry-fix").exists() and _runner_exited(tmp_path))
        log = _runner_log(land)
        # The first land run stops at the queue lookup before it can build.
        assert "GitHub did not answer" in log and "Building retry-fix." in log, log
        assert log.index("GitHub did not answer") < log.index("Building retry-fix."), log
        return

    if case == "failed_land_no_restart_loop":
        # Shared seam crossing test: non-zero land exits pass with no crash and no restart loop.
        _agent(land)
        monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        done = land.repo.forge("fix", "start", "Failing fix", "--done", "Stops cleanly", "--slug", "fail-once")
        assert done.returncode == 0, done.stderr
        # The runner creates its lock file before acquiring the lock.
        _wait_for(lambda: "Stopped: fail-once needs you." in _runner_log(land)
                  and _runner_exited(tmp_path), detail=lambda: _runner_log(land))
        assert len(calls(land.repo.bin / "claude-sdk-calls.jsonl")) == 1
        return

    if case == "coordinator_task_start":
        _agent(land)
        folder = _setup_two_part_story(land)
        _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
        # Coordinator starts ONE by hand before runner wakes: must cause no stop.
        assert land.repo.forge("task", "start", "SHOP-1/ONE").returncode == 0
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        assert land.repo.forge("lanes").returncode == 0
        _wait_for(lambda: (land.repo.bin / "merged-task-SHOP-1-TWO").exists() and _runner_exited(tmp_path), timeout=45.0)
        assert not (tmp_path / "repo-SHOP-1-ONE").exists()
        assert not (tmp_path / "repo-SHOP-1-TWO").exists()
        return

    if case == "overlapping_scope":
        _agent(land)
        land.approve_working_build()
        land.commit(land.repo.path, "plans/roadmap.json", json.dumps({"items": [
            {"key": "SHOP-1", "title": "First story"},
            {"key": "SHOP-2", "title": "Second story"},
        ]}), "Add two stories to roadmap")
        land.repo.git("push", "-q", "origin", "main")
        folders = []
        for key in ("SHOP-1", "SHOP-2"):
            plan = OVERLAP_ONE.replace("First part lands", f"{key} lands")
            folder = land.tmp / f"repo-story-{key}"
            land.repo.git("worktree", "add", "-q", "-b", f"story/{key}", str(folder))
            land.commit(folder, f".factory/stories/{key}/story.json",
                        json.dumps({"key": key, "title": key, "status": "planning", "branch": f"story/{key}"}),
                        f"Start {key}")
            land.commit(folder, f"plans/{key}.md", plan, f"Write {key} plan")
            doc_hash = land.repo.git("hash-object", f"plans/{key}.md", cwd=folder)
            land.commit(folder, f"plans/{key}.read.md",
                        f"---\nround: 1\nread_hash: {doc_hash}\n---\n\n## Round 1\n\nNo findings.\n", "Clean cold read")
            land.repo.git("push", "-q", "-u", "origin", f"story/{key}", cwd=folder)
            folders.append((folder, plan))
        _approve(land, folders[0][0], folders[0][1], claude_payload, monkeypatch)
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        _approve(land, folders[1][0], folders[1][1], claude_payload, monkeypatch)
        _wait_for(lambda: (land.repo.bin / "merged-task-SHOP-1-ONE").exists()
                  and (land.repo.bin / "merged-task-SHOP-2-ONE").exists()
                  and _runner_exited(tmp_path), timeout=60.0)
        log = _runner_log(land)
        # Overlapping parts from two stories never run together: the second starts only after the first merges.
        first, second = (("SHOP-1/ONE", "SHOP-2/ONE")
                         if log.index("Started SHOP-1/ONE") < log.index("Started SHOP-2/ONE")
                         else ("SHOP-2/ONE", "SHOP-1/ONE"))
        assert log.index(f"Merged {first}") < log.index(f"Started {second}"), log
        return

    if case == "local_branch_without_worktree_resumes":
        # Already 8-day-old local-only started branch with no worktree: runner reopens via task.pick_up and merges.
        _agent(land)
        monkeypatch.setenv("FORGE_NOW", (datetime.now(timezone.utc) - timedelta(days=8)).isoformat())
        assert land.repo.forge("fix", "start", "Local branch", "--done", "Resumes without worktree",
                               "--slug", "local-only").returncode == 0
        monkeypatch.delenv("FORGE_NOW", raising=False)
        branch = "fix/local-only"
        land.repo.git("worktree", "remove", str(tmp_path / "repo-fix-local-only"))
        # Remove the remote ref so the branch exists only locally.
        land.repo.git("push", "-q", "origin", "--delete", branch)
        assert not (tmp_path / "repo-fix-local-only").exists()
        assert land.repo.git("branch", "--list", branch)
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        assert land.repo.forge("lanes").returncode == 0
        _wait_for(lambda: (land.repo.bin / "merged-fix-local-only").exists() and _runner_exited(tmp_path),
                  timeout=60.0, detail=lambda: _runner_log(land))
        assert not (tmp_path / "repo-fix-local-only").exists()
        return

    if case == "human_merge_after_24h_resumes_dependent_work":
        # Default merge = "human": polling continues past 24 hours with no age cutoff; a merge after
        # 24 hours still removes ONE's folder and resumes dependent part TWO, and closing TWO's PR ends
        # the poll with a concrete stop and next step for the remaining branch.
        _agent(land, 'merge = "human"\n')
        folder = _setup_two_part_story(land)
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
        poll_file = land.repo.bin / "poll-reads.jsonl"
        def polled_past_24h():
            if not poll_file.exists():
                return False
            times = [json.loads(line)["elapsed"] for line in poll_file.read_text("utf-8").splitlines()
                     if json.loads(line)["branch"] == "task/SHOP-1-ONE"]
            return len(times) >= 2 and times[-1] - times[0] >= 86400.0 + 1800.0

        _wait_for(polled_past_24h, timeout=60.0, detail=lambda: _runner_log(land))
        assert not _runner_exited(tmp_path), _runner_log(land)
        assert not (tmp_path / "repo-SHOP-1-TWO").exists()
        _human_merge(land, tmp_path, "task/SHOP-1-ONE")
        _wait_for(lambda: "SHOP-1/TWO is ready; a human merges" in _runner_log(land),
                  timeout=60.0, detail=lambda: _runner_log(land))
        assert not (tmp_path / "repo-SHOP-1-ONE").exists()
        # Closing TWO's PR confirms closure, ends the poll, and records a stop with a concrete next step.
        pr_path = land.repo.bin / "pr-task-SHOP-1-TWO.json"
        pr_data = json.loads(pr_path.read_text("utf-8"))
        pr_data["state"] = "CLOSED"
        pr_path.write_text(json.dumps(pr_data), "utf-8")
        _wait_for(lambda: _runner_exited(tmp_path), timeout=60.0, detail=lambda: _runner_log(land))
        saved = json.loads((land.repo.path / ".git/forge/runner.json").read_text("utf-8"))
        stop = saved.get("runner_stops", {}).get("SHOP-1/TWO", {})
        assert "closed without merging" in stop.get("reason", ""), saved
        assert "forge land SHOP-1/TWO" in stop.get("next_step", ""), saved
        offline = land.repo.forge("next", "--offline")
        assert offline.returncode == 0 and "closed without merging" in offline.stdout, offline.stdout
        assert "Next: forge land SHOP-1/TWO" in offline.stdout, offline.stdout
        return

    if case == "two_part_human_merge":
        # Default merge = "human" with stack = "on": ONE becomes ready, TWO never stacks on ONE,
        # polling stays quiet between intervals, and TWO starts only after the human merges ONE.
        _agent(land, 'merge = "human"\nstack = "on"\n')
        folder = _setup_two_part_story(land)
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
        _wait_for(lambda: "SHOP-1/ONE is ready; a human merges" in _runner_log(land), timeout=45.0)
        assert not (tmp_path / "repo-SHOP-1-TWO").exists()
        # Human merges ONE; runner polls, removes ONE's folder, starts TWO unstacked, and makes TWO ready.
        _human_merge(land, tmp_path, "task/SHOP-1-ONE")
        _wait_for(lambda: "SHOP-1/TWO is ready; a human merges" in _runner_log(land), timeout=45.0)
        assert not (tmp_path / "repo-SHOP-1-ONE").exists()
        two_state = json.loads((tmp_path / "repo-SHOP-1-TWO" / ".factory/stories/SHOP-1/tasks/TWO.json").read_text("utf-8"))
        assert "stacked_on" not in two_state
        # Human merges TWO; runner polls, removes TWO's folder, and exits idle.
        _human_merge(land, tmp_path, "task/SHOP-1-TWO")
        _wait_for(lambda: not (tmp_path / "repo-SHOP-1-TWO").exists() and _runner_exited(tmp_path), timeout=45.0)
        return

    # two_part_agent_merge: approve via forge hook approval, runner starts & merges both in order.
    _agent(land)
    folder = _setup_two_part_story(land, fresh=True)
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    _wait_for(lambda: (land.repo.bin / "merged-task-SHOP-1-TWO").exists() and _runner_exited(tmp_path), timeout=45.0)
    order = [json.loads(line) for line in (land.repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines()]
    assert order == ["task/SHOP-1-ONE", "task/SHOP-1-TWO"]
    assert not (tmp_path / "repo-SHOP-1-ONE").exists()
    assert not (tmp_path / "repo-SHOP-1-TWO").exists()
    assert not folder.exists()
    land.repo.git("fetch", "-q", "origin", "main")
    landed = json.loads(land.repo.git("show", "origin/main:.factory/stories/SHOP-1/story.json"))
    assert landed["human_touches"] == 1


@pytest.mark.platform
def test_15_overlapping_work_waits_for_merge_while_disjoint_advances(land, tmp_path, monkeypatch, claude_payload):
    """Default ordering keeps actual overlap held until merge, lets disjoint work advance,
    and automatically starts both the held task and a held recorded-scope fix after merge."""
    _install_multi_gh(land, tmp_path)
    # Keep the actual overlap real: SHOP-1, SHOP-2, and fix-shared all write shared.txt,
    # while disjoint SHOP-3 writes other.txt.
    stub = land.repo.bin / "claude_agent_sdk" / "__init__.py"
    stub_text = stub.read_text(encoding="utf-8")
    log_line = 'log = here / ("claude-calls.jsonl" if options.permission_mode == "plan" else "claude-sdk-calls.jsonl")'
    work_line = 'Path(f"work-{done + 1}.txt").write_text("worked\\n", encoding="utf-8")'
    assert log_line in stub_text and work_line in stub_text
    stub.write_text(
        stub_text.replace(
            log_line,
            log_line
            + '\n    if options.permission_mode != "plan":'
            + '\n        _inv = here / ("builder-invocations-" + Path.cwd().name + ".jsonl")'
            + '\n        with _inv.open("a", encoding="utf-8") as _out:'
            + '\n            _out.write(json.dumps({"cwd": os.getcwd(), "shop_1_merged": (here / "merged-task-SHOP-1-ONE").exists(), "shop_2_merged": (here / "merged-task-SHOP-2-ONE").exists()}) + "\\n")',
        ).replace(
            work_line,
            'Path("other.txt" if "SHOP-3" in subprocess.check_output(["git", "branch", "--show-current"], text=True) else "shared.txt").write_text(subprocess.check_output(["git", "branch", "--show-current"], text=True).strip() + f" {done + 1}\\n", encoding="utf-8")',
        ),
        encoding="utf-8",
    )

    def _builder_invocations(tree: Path) -> list[dict]:
        path = land.repo.bin / f"builder-invocations-{tree.name}.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    _agent(land, 'merge = "human"\n')

    plan_1 = OVERLAP_ONE.replace("First part lands", "First shared change lands")
    plan_2 = OVERLAP_ONE.replace("First part lands", "Second shared change lands")
    plan_3 = OVERLAP_ONE.replace("First part lands", "Disjoint change lands").replace("`shared.txt`", "`other.txt`")

    # Approve SHOP-1 (shared.txt), SHOP-2 (shared.txt), and SHOP-3 (other.txt) on a fresh repo,
    # then register a recorded-scope fix touching shared.txt.
    folder_1 = _setup_two_part_story(land, key="SHOP-1", plan=plan_1, fresh=True)
    folder_2 = _setup_two_part_story(land, key="SHOP-2", plan=plan_2, fresh=False)
    folder_3 = _setup_two_part_story(land, key="SHOP-3", plan=plan_3, fresh=False)

    monkeypatch.setenv("FORGE_NOW", "2026-09-25T10:00:00+00:00")
    _approve(land, folder_1, plan_1, claude_payload, monkeypatch)
    monkeypatch.setenv("FORGE_NOW", "2026-09-25T10:05:00+00:00")
    _approve(land, folder_2, plan_2, claude_payload, monkeypatch)
    monkeypatch.setenv("FORGE_NOW", "2026-09-25T10:10:00+00:00")
    _approve(land, folder_3, plan_3, claude_payload, monkeypatch)
    monkeypatch.setenv("FORGE_NOW", "2026-09-25T10:15:00+00:00")
    fix_res = land.repo.forge("fix", "start", "Fix shared", "--done", "Updated shared", "--slug", "fix-shared")
    assert fix_res.returncode == 0, fix_res.stdout + fix_res.stderr
    fix_tree = tmp_path / "repo-fix-fix-shared"
    fix_state_path = fix_tree / ".factory/fixes/fix-shared.json"
    fix_state = json.loads(fix_state_path.read_text(encoding="utf-8"))
    fix_state["scope"] = ["shared.txt"]
    fix_state_path.write_text(json.dumps(fix_state, indent=2) + "\n", encoding="utf-8")
    land.repo.git("add", ".factory/fixes/fix-shared.json", cwd=fix_tree)
    land.repo.git("commit", "-qm", "Record fix scope", cwd=fix_tree)
    monkeypatch.delenv("FORGE_NOW", raising=False)

    # Confirm SHOP-2/ONE is held behind unstarted SHOP-1/ONE before runner starts.
    held = land.repo.forge("next")
    assert held.returncode == 0, held.stdout + held.stderr
    assert "SHOP-2/ONE is waiting for SHOP-1/ONE on shared.txt." in held.stdout

    # Run the background runner: SHOP-1 and SHOP-3 build and wait for human merge,
    # while SHOP-2 has NOT started and fix-shared has NOT built.
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    assert land.repo.forge("lanes").returncode == 0
    _wait_for(
        lambda: "SHOP-1/ONE is ready; a human merges" in _runner_log(land)
        and "SHOP-3/ONE is ready; a human merges" in _runner_log(land),
        timeout=90.0,
        detail=lambda: _runner_log(land),
    )
    assert (tmp_path / "repo-SHOP-1-ONE" / "shared.txt").exists()
    assert (tmp_path / "repo-SHOP-3-ONE" / "other.txt").exists()
    assert not (tmp_path / "repo-SHOP-2-ONE").exists(), _runner_log(land)
    assert "Started SHOP-2/ONE" not in _runner_log(land), _runner_log(land)
    assert not _builder_invocations(fix_tree), _builder_invocations(fix_tree)
    assert "fix-shared is ready; a human merges" not in _runner_log(land), _runner_log(land)

    # Merge SHOP-1 and SHOP-3: SHOP-2 must start automatically while fix-shared stays held.
    _human_merge(land, tmp_path, "task/SHOP-1-ONE")
    _human_merge(land, tmp_path, "task/SHOP-3-ONE")
    _wait_for(
        lambda: "SHOP-2/ONE is ready; a human merges" in _runner_log(land),
        timeout=90.0,
        detail=lambda: _runner_log(land),
    )
    assert (tmp_path / "repo-SHOP-2-ONE" / "shared.txt").exists()
    assert not _builder_invocations(fix_tree), _builder_invocations(fix_tree)
    assert "fix-shared is ready; a human merges" not in _runner_log(land), _runner_log(land)

    # Merge SHOP-2: the held recorded-scope fix must now build and become ready automatically.
    _human_merge(land, tmp_path, "task/SHOP-2-ONE")
    _wait_for(
        lambda: "fix-shared is ready; a human merges" in _runner_log(land),
        timeout=90.0,
        detail=lambda: _runner_log(land),
    )
    fix_invocations = _builder_invocations(fix_tree)
    assert fix_invocations, _runner_log(land)
    assert fix_invocations[0]["shop_1_merged"] is True, fix_invocations
    assert fix_invocations[0]["shop_2_merged"] is True, fix_invocations
    assert (tmp_path / "repo-fix-fix-shared" / "shared.txt").exists()
    _human_merge(land, tmp_path, "fix/fix-shared")
    _wait_for(
        lambda: _runner_exited(tmp_path),
        timeout=90.0,
        detail=lambda: _runner_log(land),
    )
    log = _runner_log(land)
    assert log.index("SHOP-1/ONE is ready; a human merges") < log.index("Started SHOP-2/ONE")
    assert log.index("SHOP-2/ONE is ready; a human merges") < log.index("fix-shared is ready; a human merges")
    assert (land.repo.bin / "merged-task-SHOP-1-ONE").exists()
    assert (land.repo.bin / "merged-task-SHOP-2-ONE").exists()
    assert (land.repo.bin / "merged-task-SHOP-3-ONE").exists()
    assert (land.repo.bin / "merged-fix-fix-shared").exists()
