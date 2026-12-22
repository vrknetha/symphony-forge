"""CPU budget and FIFO admission through work, read, close and stop.

Only the model providers wait at their edge; src/forge/story.py owns the plan read.
"""
import os
import json
import subprocess
import shutil
import threading
import sys
from pathlib import Path

import pytest

from conftest import ROOT, _install, machine_cores
from test_codex_worker import sdk_data, _running  # noqa: F401
from test_close import env, with_legacy_autoreview  # noqa: F401
from test_story import worktree
from test_fix_agent_runs_wait_in_line import (
    HOLDING_CLAUDE, HOLDING_AUTOREVIEW, _other_repo, _until,
)
from test_close_keeps_reviews_for_unchanged_branch_diffs import legacy_forge_source

pytestmark = pytest.mark.platform

STORY = "FORGE-LANES-1"


@pytest.fixture(params=["claude", "codex"])
def lane_adapter(env, tmp_path, monkeypatch, request, sdk_data):
    family = request.param
    if family == "codex":
        monkeypatch.setenv("XDG_DATA_HOME", str(sdk_data))
        monkeypatch.setenv("CODEX_BIN", str(env.repo.bin / ("codex-app-server.cmd" if os.name == "nt" else "codex-app-server")))
        request.getfixturevalue("claude_session")
        home = tmp_path / "codex-home"
        home.mkdir()
        (home / "config.toml").write_text("\n".join(
            f'[projects.{json.dumps(str(path))}]\ntrust_level = "trusted"'
            for path in (env.repo.path, tmp_path / "other")), "utf-8")
        monkeypatch.setenv("CODEX_HOME", str(home))
        config = (env.repo.path / "forge.toml").read_text("utf-8").replace(
            'workers = "claude"', 'workers = "codex"').replace('model = "opus"', 'model = "gpt-6-sol"')
        env.commit(env.repo.path, "forge.toml", config, "Use Codex workers")
        env.repo.git("push", "-q", "origin", "main")
    return family


def alive(pid, before=None):
    return _running(pid, before) and (os.name == "nt" or not subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip().startswith("Z"))


@pytest.fixture
def person(monkeypatch):
    # A worker may start this suite; stop commands in the test represent its person.
    monkeypatch.delenv("FORGE_WORKER", raising=False)


def hold_agents(env):
    # Tool maintenance must finish while the session is held.
    env.repo.enable_claude_sdk()
    _install(env.repo.bin, "claude", HOLDING_CLAUDE.format(python=sys.executable).replace(
        "sys.stdin.read()\n", 'if sys.argv[1:] in (["update"], ["--version"]):\n'
        '    print("2.1.291 (Claude Code)")\n    sys.exit(0)\n'
        'if sys.argv[1:2] == ["plugin"]:\n    print("[]")\n    sys.exit(0)\nsys.stdin.read()\n', 1).replace(
        'while not (here / f"go-{name}").exists():',
        'while not (here / f"go-{name}").exists() and not (here / "go-all").exists():'))
    sdk = env.repo.bin / "claude_agent_sdk" / "__init__.py"
    sdk.write_text(sdk.read_text("utf-8").replace(
        '    yield SystemMessage("init", {"session_id": session, "model": options.model})',
        '    name = Path.cwd().name\n'
        '    (here / f"started-{name}").touch()\n'
        '    while not (here / f"go-{name}").exists() and not (here / "go-all").exists():\n'
        '        await asyncio.sleep(0.05)\n'
        '    yield SystemMessage("init", {"session_id": session, "model": options.model})'), "utf-8")
    server = Path(__file__).parent / "stubs/codex-app-server"
    _install(env.repo.bin, "codex-app-server", server.read_text("utf-8").replace(
        '            turns += 1',
        '            here = pathlib.Path(__file__).resolve().parent\n'
        '            name = pathlib.Path(cwd).name\n'
        '            (here / f"started-{name}").touch()\n'
        '            while not (here / f"go-{name}").exists() and not (here / "go-all").exists():\n'
        '                time.sleep(0.05)\n'
        '            turns += 1'))
    helper = Path(os.environ["AUTOREVIEW"])
    real = helper.with_name("autoreview-real")
    helper.rename(real)
    helper.write_text(HOLDING_AUTOREVIEW.format(bin=str(env.repo.bin), real=str(real)).replace(
        '.exists():', f'.exists() and not (pathlib.Path({str(env.repo.bin)!r}) / "go-all").exists():'), "utf-8")


def make_work(repo, name):
    made = repo.forge("fix", "start", name, "--done", "The typo is corrected")
    assert made.returncode == 0, made.stderr
    item = name.lower().replace(" ", "-")
    tree = worktree(repo, "fix/" + item)
    # Declare a unique scope so unrelated lane tests do not hold each other as unknown-scope fixes.
    rel = f".factory/fixes/{item}.json"
    record = tree / rel
    record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{item}.txt"]}), "utf-8")
    repo.git("add", rel, cwd=tree)
    repo.git("commit", "-qm", f"Declare scope for {item}", cwd=tree)
    return item, tree.name


def start(where, directory, repo, *args, launcher=None, via=None):
    directory.mkdir(exist_ok=True)
    output = directory / f"{args[0]}.out"
    with output.open("w", encoding="utf-8") as sink:
        process = subprocess.Popen([sys.executable, *([str(via)] if via else []),
                                    str(launcher or repo.bin / "forge"), *args], cwd=where,
            stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT)
    return process, output


def finish(repo, processes):
    (repo.bin / "go-all").touch()
    for marker in repo.bin.glob("started-*"):
        marker.with_name(marker.name.replace("started-", "go-", 1)).touch()
    for process in processes:
        try:
            process.wait(timeout=30)
        except Exception:
            process.kill()
            process.wait(timeout=10)
            raise


@pytest.mark.parametrize("cancel_between", [False, True], ids=["nudge", "stop-between"])
def test_1_half_the_cores_admit_work_rounds_while_reads_and_reviews_skip_the_line(env, tmp_path, person, lane_adapter, cancel_between):
    # Reads and reviews wait on the model's API, not this machine's cores. They used to take
    # agent places; now they start while one work round holds the only place.
    env.repo.enable_claude_sdk()
    repo = env.repo
    machine_cores(repo, 2)
    first, first_name = make_work(repo, "First typo")
    # Windows's venv redirector can have a different pid from the Forge interpreter.
    parent_pid = tmp_path / "forge-parent-pid"
    launcher = repo.bin / "forge"
    launcher.write_text(launcher.read_text("utf-8").replace("from forge.cli import main",
        "import os, pathlib\n"
        f"if sys.argv[1:] == ['work', {first!r}]:\n"
        f"    pathlib.Path({str(parent_pid)!r}).write_text(str(os.getpid()))\n"
        "from forge.cli import main"), "utf-8")
    # Exercise a redirecting launcher on every OS, rather than only Windows CI.
    redirector = tmp_path / "redirector.py"
    redirector.write_text("import subprocess, sys\n"
        f"raise SystemExit(subprocess.call([sys.executable, {str(launcher)!r}, *sys.argv[1:]]))\n", "utf-8")
    closing, _ = env.start_fix()
    other = _other_repo(tmp_path, repo.bin)
    if lane_adapter == "codex":
        config = (other.path / "forge.toml").read_text("utf-8").replace(
            'model = "opus"', 'model = "gpt-6-sol"').replace('grill.claude', 'grill.codex')
        folder = worktree(other, "story/SHOP")
        (folder / "forge.toml").write_text(config, "utf-8")
    read_name = worktree(other, "story/SHOP").name
    queued = [make_work(repo, name) for name in ("Fourth typo", "Fifth typo", "Sixth typo")]
    hold_agents(env)
    legacy = None
    if cancel_between and os.name != "nt":
        # The supported base checker really launches an ungrouped reviewer.
        source = legacy_forge_source(tmp_path)
        legacy = tmp_path / "base-forge"
        # Keep the same simulated six-core OS boundary for the older checker.
        launcher = (repo.bin / "forge").read_text("utf-8").replace(str(ROOT / "src"), str(source))
        legacy.write_text(with_legacy_autoreview(launcher, source), "utf-8")
    # A dirty first turn forces a second model launch in the same work round.
    # Hold Git between launches: a per-launch reservation must not admit a waiter.
    for provider, indent, naming, marker, path_type in (
            ("claude_agent_sdk/__init__.py", "    ", 'name = Path.cwd().name',
             '    yield AssistantMessage([TextBlock("SDK worker output")], options.model)', "Path"),
            ("codex-app-server", "            ", 'name = pathlib.Path(cwd).name',
             '            turns += 1', "pathlib.Path")):
        stub = repo.bin / provider
        source = stub.read_text("utf-8")
        source = source.replace(naming, naming +
            f'\n{indent}if name == {first_name!r} and (here / "first-ended").exists():\n'
            f'{indent}    name += "-nudge"')
        source = source.replace(marker,
            f'{indent}if name == {first_name!r}:\n'
            f'{indent}    {path_type}({json.dumps((worktree(repo, "fix/" + first) / "dirty.txt").as_posix())}).write_text("needs committing")\n'
            f'{indent}    (here / "first-ended").touch()\n' + marker)
        stub.write_text(source, "utf-8")
    started = lambda name: (repo.bin / f"started-{name}").exists()
    processes = []
    try:
        for where, command, item, marker in (
            (repo.path, "work", first, first_name),
            (other.path, "read", "SHOP", read_name),
            (repo.path, "close", closing, "review"),
        ):
            process, _ = start(where, tmp_path / str(len(processes)), repo, command, item,
                               launcher=redirector if command == "work" else legacy if command == "close" else None)
            processes.append(process)
            _until(lambda: started(marker), f"{command} agent")
        for place, (item, marker) in enumerate(queued, 1):
            process, output = start(repo.path, tmp_path / f"waiting-{place}", repo, "work", item)
            processes.append(process)
            _until(lambda: f"number {place} in line." in output.read_text("utf-8"), "queue position")
            assert not started(marker)
        def entries():
            board = repo.forge("board", "--json")
            assert board.returncode == 0, board.stderr
            return json.loads(board.stdout)["lanes"]["agents"]["entries"]
        rows = entries()
        admitted = next(e for e in rows if e["item"] == first)
        # A plan read carries its round, so the Claude Code pane can show it.
        assert next(e for e in rows if e["kind"] == "read")["round"] == 1
        if legacy:
            old_review = next(e for e in rows if e["kind"] == "review")
            assert os.getpgid(old_review["process"]["pid"]) != old_review["process"]["pid"]
        if lane_adapter == "codex" and os.name != "nt":
            # A process can exit between two queue liveness reads. Replay its last
            # real OS snapshot once at the gap, then let ps report that it is gone.
            real_ps = shutil.which("ps")
            ps_args = ["-ww", "-o", "stat=,lstart=,command=", "-p", str(admitted["process"]["pid"])]
            snapshot = subprocess.run([real_ps, *ps_args], capture_output=True, text=True, check=True,
                                      env={**os.environ, "TZ": "UTC", "LC_ALL": "C", "LANG": "C"}).stdout
        waiting = lambda rows: {e["item"]: (e["id"], e["started_at"]) for e in rows
                                if e["item"] in {q[0] for q in queued}}
        waiters = waiting(rows)
        assert len(waiters) == len(queued) and all(start is None for _, start in waiters.values())
        real_git = shutil.which("git")
        _install(repo.bin, "git", f'''#!{sys.executable}
import os, pathlib, signal, subprocess, sys, time
here = pathlib.Path(__file__).resolve().parent
if sys.argv[1:] == ["status", "--porcelain", "-uall"] and pathlib.Path.cwd().name == {first_name!r} and (here / "first-ended").exists() and not (here / "between-launches").exists():
    if {cancel_between!r}:
        if os.name != "nt": signal.signal(signal.SIGTERM, signal.SIG_IGN)
        child = subprocess.Popen([sys.executable, "-c", "import os, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN) if os.name != 'nt' else None; time.sleep(600)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (here / "git-tree").write_text(str(os.getpid()) + " " + str(child.pid))
    (here / "between-launches").touch()
    while not (here / "go-between").exists() and not (here / "go-all").exists():
        time.sleep(0.05)
sys.exit(subprocess.call([{real_git!r}, *sys.argv[1:]]))
''')
        (repo.bin / f"go-{first_name}").touch()
        _until(lambda: (repo.bin / "between-launches").exists(), "between model launches")
        if lane_adapter == "codex" and os.name != "nt":
            _install(repo.bin, "ps", f'''#!{sys.executable}
import pathlib, subprocess, sys
here = pathlib.Path(__file__).resolve().parent
if sys.argv[1:] == {ps_args!r} and not (here / "last-process-snapshot").exists():
    (here / "last-process-snapshot").touch()
    sys.stdout.write({snapshot!r})
else:
    sys.exit(subprocess.call([{real_ps!r}, *sys.argv[1:]]))
''')
            sampled = entries()
            assert next(e for e in sampled if e["item"] == first)["id"] == admitted["id"]
            assert waiting(sampled) == waiters
        rows = entries()
        between = next(e for e in rows if e["item"] == first)
        assert between["id"] == admitted["id"] and between["joined_at"] == admitted["joined_at"]
        assert between["process"]["pid"] == int(parent_pid.read_text("utf-8"))
        assert waiting(rows) == waiters
        assert all(not started(marker) for _, marker in queued)
        # cmd.exe resumes the .cmd after Python returns: keep this live launcher.
        # The one-shot marker makes subsequent Git calls forward without holding.
        if cancel_between:
            tree = [int(pid) for pid in (repo.bin / "git-tree").read_text("utf-8").split()]
            reaper = threading.Thread(target=processes[0].wait, daemon=True)
            reaper.start()
            stopped = repo.forge("stop", "--id", admitted["id"])
            assert stopped.returncode == 0, stopped.stderr
            assert all(not alive(pid) for pid in tree), "stop freed admission while Git or its hook still ran"
            reaper.join(timeout=30)
            assert not started(first_name + "-nudge")
        else:
            (repo.bin / "go-between").touch()
            _until(lambda: started(first_name + "-nudge"), "commit nudge model")
            rows = entries()
            nudging = next(e for e in rows if e["item"] == first)
            assert nudging["id"] == admitted["id"] and nudging["joined_at"] == admitted["joined_at"]
            assert nudging["process"]["pid"] != int(parent_pid.read_text("utf-8"))
            assert waiting(rows) == waiters
            assert all(not started(marker) for _, marker in queued)
            (repo.bin / f"go-{first_name}-nudge").touch()
            assert processes[0].wait(timeout=30) == 0
        _until(lambda: started(queued[0][1]), "the first waiting agent")
        assert not started(queued[1][1]) and not started(queued[2][1])
        stopped = repo.forge("stop", queued[1][0])
        assert stopped.returncode == 0, stopped.stderr
        _until(lambda: "number 1 in line." in (tmp_path / "waiting-3/work.out").read_text("utf-8"), "updated position")
        (repo.bin / f"go-{queued[0][1]}").touch()
        assert processes[3].wait(timeout=30) == 0
        _until(lambda: started(queued[2][1]), "the last waiting agent")
        assert not started(queued[1][1])
        assert processes[4].wait(timeout=30) != 0
        cancelled = (tmp_path / "waiting-2/work.out").read_text("utf-8")
        assert cancelled.splitlines()[-1] == "This run was stopped while waiting; it will not start."
        assert "Traceback" not in cancelled
        if legacy:
            stopped = repo.forge("stop", "--id", old_review["id"])
            assert stopped.returncode == 0, stopped.stderr
            assert not alive(old_review["process"]["pid"])
    finally:
        if cancel_between and (repo.bin / "git-tree").exists():
            for pid in map(int, (repo.bin / "git-tree").read_text("utf-8").split()):
                if alive(pid):
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
                    else:
                        os.kill(pid, 9)
        finish(repo, processes)


def test_6_released_place_admits_highest_priority_waiter_without_polling(env, tmp_path):
    """A released place admits the highest-priority waiter promptly without polling or double admission."""
    import shlex
    import time
    from test_runner_moves_approved_work_to_merge import _idle_macos_memory

    env.repo.enable_claude_sdk()
    repo = env.repo
    _idle_macos_memory(repo)
    machine_cores(repo, 2)  # 1 agent place and 1 test place; a busy external runner does not reduce it below 1
    test_started = tmp_path / "handoff-test-started"
    test_go = tmp_path / "handoff-test-go"
    helper = tmp_path / "handoff_test.py"
    helper.write_text(
        "import pathlib, time\n"
        f"pathlib.Path({test_started.as_posix()!r}).touch()\n"
        f"while not pathlib.Path({test_go.as_posix()!r}).exists():\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    argv = [sys.executable, helper.as_posix()]
    command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
    cfg = (repo.path / "forge.toml").read_text("utf-8")
    cfg = "\n".join(line for line in cfg.splitlines()
                    if line.partition("=")[0].strip() not in ("test", "fast_test"))
    env.commit(repo.path, "forge.toml", "test = " + json.dumps(command) + "\n" + cfg, "Configure handoff test")
    repo.git("push", "-q", "origin", "main")

    first, first_name = make_work(repo, "First priority")
    second, second_name = make_work(repo, "Second priority")
    third, third_name = make_work(repo, "Third priority")
    first_folder = worktree(repo, "fix/" + first)
    hold_agents(env)

    runner_polls = tmp_path / "runner-polls.log"
    if os.name != "nt":
        real_ps = shutil.which("ps")
        _install(repo.bin, "ps", f'''#!{sys.executable}
import pathlib, subprocess, sys
if sys.argv[1:] == ["-axo", "comm="]:
    with pathlib.Path({runner_polls.as_posix()!r}).open("a", encoding="utf-8") as out:
        out.write("ps\\n")
    print("Runner.Worker")
else:
    sys.exit(subprocess.call([{real_ps!r}, *sys.argv[1:]]))
''')

    activity_log = tmp_path / "agent-wait-activity.log"
    launcher = repo.bin / "forge"
    launcher.write_text(launcher.read_text("utf-8").replace("machine.busy_runners = lambda: 0\n", "").replace("from forge.cli import main",
        "import builtins, inspect, io, os, pathlib, threading, time\n"
        "if hasattr(os, 'getloadavg'):\n"
        "    os.getloadavg = lambda: (0.0,) * 3\n"
        f"if sys.argv[1:] in (['work', {second!r}], ['work', {third!r}], ['test']):\n"
        f"    _log = pathlib.Path({activity_log.as_posix()!r})\n"
        "    _cfg_dir = str((pathlib.Path(os.environ.get('APPDATA' if os.name == 'nt' else 'XDG_CONFIG_HOME') or '') / 'forge').resolve())\n"
        "    _real_open = io.open\n"
        "    _real_path_open = pathlib.Path.open\n"
        "    def _note(kind):\n"
        "        with _real_open(_log, 'a', encoding='utf-8') as out:\n"
        "            out.write(kind + '\\n')\n"
        "    _real_scandir = os.scandir\n"
        "    _real_listdir = os.listdir\n"
        "    _real_sleep = time.sleep\n"
        "    _real_cond_wait = threading.Condition.wait\n"
        "    def _tracked_open(file, *a, **kw):\n"
        "        if isinstance(file, (str, os.PathLike)) and os.path.basename(os.fspath(file)) == 'agent-runs.json':\n"
        "            _note('open')\n"
        "        return _real_open(file, *a, **kw)\n"
        "    def _tracked_path_open(self, *a, **kw):\n"
        "        if self.name == 'agent-runs.json':\n"
        "            _note('open')\n"
        "        return _real_path_open(self, *a, **kw)\n"
        "    def _tracked_scandir(path='.'):\n"
        "        if isinstance(path, (str, os.PathLike)) and str(pathlib.Path(os.fspath(path)).resolve()) == _cfg_dir:\n"
        "            _note('scandir')\n"
        "        return _real_scandir(path)\n"
        "    def _tracked_listdir(path='.'):\n"
        "        if isinstance(path, (str, os.PathLike)) and str(pathlib.Path(os.fspath(path)).resolve()) == _cfg_dir:\n"
        "            _note('listdir')\n"
        "        return _real_listdir(path)\n"
        "    def _tracked_sleep(secs):\n"
        "        frame = inspect.currentframe().f_back\n"
        "        if (threading.current_thread() is threading.main_thread()\n"
        "                and not (frame and os.path.basename(frame.f_code.co_filename) == 'subprocess.py')):\n"
        "            _note(f'sleep:{secs}')\n"
        "        return _real_sleep(secs)\n"
        "    def _tracked_cond_wait(self, timeout=None):\n"
        "        if timeout is not None and threading.current_thread() is threading.main_thread():\n"
        "            _note(f'cond_wait:{timeout}')\n"
        "        return _real_cond_wait(self, timeout=timeout)\n"
        "    builtins.open = _tracked_open\n"
        "    io.open = _tracked_open\n"
        "    pathlib.Path.open = _tracked_path_open\n"
        "    os.scandir = _tracked_scandir\n"
        "    os.listdir = _tracked_listdir\n"
        "    time.sleep = _tracked_sleep\n"
        "    threading.Condition.wait = _tracked_cond_wait\n"
        "from forge.cli import main"), "utf-8")

    started = lambda name: (repo.bin / f"started-{name}").exists()
    processes = []
    try:
        p1, _ = start(repo.path, tmp_path / "p1", repo, "work", first)
        processes.append(p1)
        _until(lambda: started(first_name), "first work agent to start")

        p2, out2 = start(repo.path, tmp_path / "p2", repo, "work", second)
        processes.append(p2)
        _until(lambda: "number 1 in line." in out2.read_text("utf-8"), "second work to queue #1")

        p3, out3 = start(repo.path, tmp_path / "p3", repo, "work", third)
        processes.append(p3)
        _until(lambda: "number 2 in line." in out3.read_text("utf-8"), "third work to queue #2")
        assert not started(second_name) and not started(third_name)

        # Prove queued competitors stay quiet across a 2.5s window (longer than old 1s/2s timers and
        # KqueueObserver's 1s snapshots) even with a busy external runner that does not constrain admission.
        _until(lambda: activity_log.exists() and activity_log.stat().st_size > 0, "waiters to enter queue")
        if os.name != "nt":
            _until(lambda: runner_polls.exists() and runner_polls.stat().st_size > 0, "waiters to query busy_runners")
        quiet_deadline = time.monotonic() + 10.0
        def _sizes():
            return (
                activity_log.stat().st_size if activity_log.exists() else 0,
                runner_polls.stat().st_size if runner_polls.exists() else 0,
            )
        last_sizes = _sizes()
        quiet_since = time.monotonic()
        while time.monotonic() < quiet_deadline:
            current_sizes = _sizes()
            if current_sizes != last_sizes:
                last_sizes = current_sizes
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since >= 2.5:
                break
            time.sleep(0.05)
        else:
            raise AssertionError(
                "Queued agents kept polling or scanning while holder ran:\n"
                + activity_log.read_text("utf-8"))
        settled_events = activity_log.read_text("utf-8").splitlines()
        assert not any(ev.startswith(("sleep:", "cond_wait:", "scandir", "listdir")) for ev in settled_events), settled_events

        # Test handoff suspends first and promptly frees the agent place for second (never third).
        pt, outt = start(first_folder, tmp_path / "pt", repo, "test")
        processes.append(pt)
        _until(lambda: test_started.exists() or pt.poll() is not None, "handoff test to start")
        assert pt.poll() is None, outt.read_text("utf-8")
        assert test_started.exists(), outt.read_text("utf-8")
        handoff_at = time.monotonic()
        _until(lambda: started(second_name), "second agent to take suspended place")
        handoff_elapsed = time.monotonic() - handoff_at
        assert handoff_elapsed < (5.0 if os.name == "nt" else 2.0), f"test handoff admission took {handoff_elapsed:.2f}s"
        assert not started(third_name)

        # Ending the test returns first at near_end priority ahead of third while second holds the place.
        test_go.touch()
        _until(lambda: "number 1 in line." in outt.read_text("utf-8"), "returning builder to queue #1")
        _until(lambda: "number 2 in line." in out3.read_text("utf-8"), "ordinary waiter to stay #2")
        assert pt.poll() is None and not started(third_name)

        # Releasing second must admit the returning builder (first) promptly before third, with no double admission.
        (repo.bin / f"go-{second_name}").touch()
        assert p2.wait(timeout=30) == 0
        reclaim_at = time.monotonic()
        assert pt.wait(timeout=30) == 0, outt.read_text("utf-8")
        reclaim_elapsed = time.monotonic() - reclaim_at
        assert reclaim_elapsed < (2.0 if os.name == "nt" else 0.75), f"returning builder reclaim took {reclaim_elapsed:.2f}s"
        assert not started(third_name)

        # Releasing first admits third promptly.
        (repo.bin / f"go-{first_name}").touch()
        assert p1.wait(timeout=30) == 0
        third_at = time.monotonic()
        _until(lambda: started(third_name), "third agent to take released place")
        third_elapsed = time.monotonic() - third_at
        assert third_elapsed < (5.0 if os.name == "nt" else 2.0), f"third waiter admission took {third_elapsed:.2f}s"
        (repo.bin / f"go-{third_name}").touch()
        assert p3.wait(timeout=30) == 0
        all_events = activity_log.read_text("utf-8").splitlines()
        assert not any(ev.startswith(("sleep:", "cond_wait:", "scandir", "listdir")) for ev in all_events), all_events
    finally:
        test_go.touch()
        finish(repo, processes)
