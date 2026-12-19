"""SSH build rounds through `forge work`.

Test audit:
- Protects that a Codex build uses the host's Forge deny hook, reaches SSH from a terminal in a
  Codex-only repo, includes a newly advanced default commit in the host worktree, and falls back
  to the native Codex session with the build model when remote preparation fails.
- Regressions include an empty host hook list, routing refusal before SSH dispatch, omitting a
  default commit fetched after worker preparation, or keeping the remote round's model and banner
  after fallback.
- Extend `test_1_build_tests_logs_and_commits_follow_the_selected_tool`: it already proves the
  remote command boundary and commit return, but does not cover hooks, terminal routing, or a
  default branch that advances between preparation and transfer. Extend
  `test_2_unavailable_host_explains_laptop_fallback`: it owns fallback from SSH and covers a
  native-session fallback that `test_tools_native_work.test_3_build_rounds_run_as_session_subagents`
  does not exercise.
- No production seam is needed; tests use `forge work` and stub only SSH and the Codex app-server.

The same command witnesses cover Claude SDK progress before its result, Antigravity profile
reuse across worktrees, and fallback for a missing family even when another family is ready.
The Codex-only cases could pass if the other drivers always ran locally. Only the driver edges
are replaced.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ssh_host import setup_machine
from test_codex_worker import _codex_repo
from test_task import DOC, story
from test_tools_session_hold import Session

pytestmark = [pytest.mark.platform,
              pytest.mark.skipif(os.name == "nt", reason="the test machine runs shell scripts")]

STORY = "REMOTE-2"
ROOT = Path(__file__).resolve().parents[1]


def _task(repo, monkeypatch, sdk_data, tools="both", codex_fast=None, distinct_models=False,
          user_facing=True, test_place="local"):
    _codex_repo(repo, monkeypatch, sdk_data, client=True, start_task=False)
    settings = (repo.path / "forge.toml").read_text(encoding="utf-8")
    head, models, tail = settings.partition("\n[models.")
    assert models, "the Codex worker fixture must keep its model settings"
    fast = f'codex_fast = "{codex_fast}"\n' if codex_fast else ""
    if distinct_models:
        old = '[models.fix]\nmodel = "gpt-6-sol"\neffort = "medium"'
        assert old in tail
        tail = tail.replace(old, '[models.fix]\nmodel = "gpt-6-luna"\neffort = "low"', 1)
    repo.write("forge.toml", head + f'\nboxes = "ssh"\ntools = "{tools}"\n' + fast +
               f'test_place = "{test_place}"\ntest = "python3 remote_test.py"\n\n[models.' + tail)
    for path in (".codex/config.toml", ".codex/hooks.json"):
        repo.write(path, (ROOT / path).read_text(encoding="utf-8"))
    repo.write("remote_test.py", "import json, os\nfrom pathlib import Path\n"
               "Path('remote-proof.json').write_text(json.dumps({"
               "'cwd': str(Path.cwd()), 'worker': os.environ.get('FORGE_WORKER')}))\n"
               "print('Forge test ran in the Codex worktree')\n")
    repo.git("add", "forge.toml", "remote_test.py", ".codex/config.toml", ".codex/hooks.json")
    repo.git("commit", "-q", "-m", "Enable SSH build round tests")
    repo.git("push", "-q", "origin", "main")

    host, clone = setup_machine(repo, monkeypatch, sdk_data)
    doc = DOC if user_facing else DOC.replace(
        "| PAGE | The page | The board page | 1 | `web/board.py`, `web/templates/` | `tests/test_board.py` | none | yes |",
        "| PAGE | The page | The board page | 1 | `web/board.py`, `web/templates/` | `tests/test_board.py` | none | no |")
    story(repo, doc=doc, approved=doc)
    started = repo.forge("task", "start", "BOARD/PAGE")
    assert started.returncode == 0, started.stderr
    task = repo.path.parent / f"{repo.path.name}-BOARD-PAGE"
    return host, clone, task, repo.bin / "codex-app-server.jsonl"


def _stub(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()] if path.exists() else []


@pytest.mark.parametrize(("case", "tools"), [
    ("hooks", "both"),
    ("terminal_codex", "codex"),
    ("advanced_base", "both"),
    ("claude", "both"),
    ("antigravity", "both"),
])
def test_1_build_tests_logs_and_commits_follow_the_selected_tool(
        repo, monkeypatch, sdk_data, case, tools):
    host, clone, task, local_log = _task(repo, monkeypatch, sdk_data, tools)
    if case == "terminal_codex":
        monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "forge test")
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    gate = host.home / "release-codex-turn"
    monkeypatch.setenv("STUB_CODEX_WAIT_FOR", str(gate))
    advanced = None
    lanes_release = None
    if case == "advanced_base":
        host.pause_lanes()
        lanes_release = host.home / "lanes-release"
    command = [sys.executable, str(repo.bin / "forge"), "work", "BOARD/PAGE"]
    if case == "claude":
        host.install_claude()
        monkeypatch.setenv("STUB_CLAUDE_BUILD_GATE", str(gate))
        command += ["--tool", "claude"]
    elif case == "antigravity":
        host.install_antigravity()
        monkeypatch.setenv("AGY_BIN", str(repo.bin / "unavailable-agy"))
        monkeypatch.setenv("STUB_AGY_BUILD", "1")
        monkeypatch.setenv("STUB_AGY_BUILD_GATE", str(gate))
        command += ["--tool", "antigravity"]
    process = subprocess.Popen(command, cwd=repo.path, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                               start_new_session=True)
    work_log = repo.path / ".git/forge/work-BOARD-PAGE.log"
    progress = "$ forge test (completed)"
    final = "Codex ended the turn: completed"
    if case == "claude":
        progress, final = "Claude ran Forge test", "stub claude: built it"
    elif case == "antigravity":
        progress, final = "Antigravity runs", "Built it."
    deadline = time.monotonic() + 60
    progress_received = still_running = final_before_release = False
    run_directory = None
    output = ""
    try:
        if lanes_release is not None:
            lanes_ready = host.home / "lanes-ready"
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and not lanes_ready.exists() and process.poll() is None:
                time.sleep(0.05)
            assert lanes_ready.exists(), "the SSH readiness check did not reach the host"
            repo.write("default-advanced.txt", "the default branch advanced after preparation\n")
            repo.git("add", "default-advanced.txt")
            repo.git("commit", "-q", "-m", "Advance the default branch during SSH readiness")
            repo.git("push", "-q", "origin", "main")
            advanced = repo.git("rev-parse", "HEAD")
            repo.git("fetch", "origin", "main", cwd=task)
            assert repo.git("rev-parse", "origin/main", cwd=task) == advanced
            lanes_release.touch()
            deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if work_log.exists() and progress in work_log.read_text(encoding="utf-8"):
                progress_received = True
                break
            if process.poll() is not None:
                break
            time.sleep(0.05)
        if progress_received:
            still_running = process.poll() is None
            final_before_release = final in work_log.read_text(encoding="utf-8")
            lanes = json.loads(repo.forge("lanes", "--json").stdout)
            entry = next((run for run in lanes["agents"]["entries"]
                          if run["item"] == "BOARD/PAGE"), None)
            if entry and entry.get("provider") == "ssh":
                assert entry["provider"] == "ssh" and entry["host"] == "devbox"
                assert entry["round_id"] and entry["free"] is True
                run_directory = clone.parent / "runs" / entry["round_id"]
                marker = json.loads((run_directory / "process.json").read_text(encoding="utf-8"))
                assert marker["pid"] > 0 and marker["pgid"] == marker["pid"]
                started = host.run(f"LC_ALL=C TZ=UTC ps -o lstart= -p {marker['pid']}")
                assert started.returncode == 0 and started.stdout.strip(), started.stderr
                assert marker["started"] == "UTC " + " ".join(started.stdout.split())
                if sys.platform == "linux":
                    proc_stat = Path(f"/proc/{marker['pid']}/stat").read_text(encoding="utf-8")
                    assert marker["ticks"] == proc_stat.rsplit(")", 1)[1].split()[19]
                else:
                    assert marker["ticks"] is None
                assert not (run_directory / ".done").exists()
    finally:
        gate.touch()
        if lanes_release is not None:
            lanes_release.touch()
        try:
            output = process.communicate(timeout=60)[0]
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                output = process.communicate(timeout=5)[0]
            except subprocess.TimeoutExpired:
                process.kill()
                output = process.communicate(timeout=5)[0]
            pytest.fail("the SSH build did not finish after releasing the tool stub: " + output)
    built = subprocess.CompletedProcess(command, process.returncode, output, "")

    if case == "advanced_base":
        assert "could not send the build to devbox" not in built.stdout, built.stdout
    assert built.returncode == 0, built.stdout + built.stderr

    assert progress_received, "the laptop did not receive forge test progress before the remote turn ended"
    assert still_running, "the remote turn ended before the laptop received progress"
    assert not final_before_release, "the final result reached the laptop before progress was checked"

    assert run_directory is not None and (run_directory / ".done").read_text(encoding="utf-8") == "0"
    family = {"claude": "Claude", "antigravity": "Antigravity"}.get(case, "Codex")
    assert f"Building BOARD/PAGE with {family}" in built.stdout and "on devbox" in built.stdout
    if family == "Codex":
        assert "Codex app-server: process" in built.stdout
    log = work_log.read_text(encoding="utf-8")
    assert progress in built.stdout and progress in log
    assert final in built.stdout and final in log
    assert log.index(progress) < log.index(final)

    proof = json.loads((task / "remote-proof.json").read_text(encoding="utf-8"))
    run_worktree = Path(proof["cwd"])
    assert run_worktree.is_relative_to(host.home / "forge-host")
    assert "/runs/" in run_worktree.as_posix() and run_worktree.name == "worktree"
    assert proof["worker"] == "1"
    remote_head = host.git("-C", str(run_worktree), "rev-parse", "HEAD")
    assert repo.git("rev-parse", "HEAD", cwd=task) == remote_head
    if case == "hooks":
        remote_calls = _stub(host.home / ".local/bin/codex-app-server.jsonl")
        listed = [entry for call in remote_calls for entry in call.get("listed", [])]
        hooks = [hook for entry in listed for hook in entry["hooks"]]
        assert any(hook["eventName"] == "preToolUse" and "forge hook deny" in hook["command"]
                   for hook in hooks), remote_calls
    if case == "advanced_base":
        assert advanced is not None
        assert host.git("-C", str(run_worktree), "rev-parse", "origin/main") == advanced
    assert repo.git("status", "--porcelain", cwd=task) == ""
    assert any("uv tool dir" in call for call in host.calls())
    assert any("-I -m forge.box_rounds --version" in call for call in host.calls())
    assert any("nohup" in call and "request.json" in call for call in host.calls())
    if family == "Codex":
        assert any("pid" in call for call in _stub(host.home / ".local/bin/codex-app-server.jsonl"))
    if case == "antigravity":
        again = repo.forge("work", "BOARD/PAGE", "--tool", "antigravity")
        assert again.returncode == 0, again.stdout + again.stderr
        proof = json.loads((task / "remote-proof.json").read_text("utf-8"))
        assert Path(proof["cwd"]) != run_worktree and proof["worker"] == "1"
        assert repo.git("rev-parse", "HEAD", cwd=task) == host.git("-C", proof["cwd"], "rev-parse", "HEAD")
        calls = [call for call in _stub(host.home / ".local/bin/agy-calls.jsonl") if "argv" in call]
        assert len({call["cwd"] for call in calls if "/runs/" in call["cwd"]}) == 2
        assert {Path(call["argv"][2]) for call in calls} == {clone.parent / "antigravity"}
    assert not any("pid" in call for call in _stub(local_log))
    assert clone.exists()


def test_2_unavailable_host_explains_laptop_fallback(repo, monkeypatch, sdk_data, tmp_path):
    host, _, task, local_log = _task(repo, monkeypatch, sdk_data, codex_fast="needed",
                                     distinct_models=True, user_facing=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "forge test")
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")

    host.down()
    unreachable = repo.forge("work", "BOARD/PAGE")
    assert unreachable.returncode == 0, unreachable.stdout + unreachable.stderr
    assert "Forge will build on this laptop because ssh: Could not resolve hostname devbox." in unreachable.stdout
    assert "Codex ended the turn: completed" in unreachable.stdout
    assert "Forge test ran in the Codex worktree" in unreachable.stdout

    host.down(False)
    host.forge(load=8.0)
    busy = repo.forge("work", "BOARD/PAGE")
    assert busy.returncode == 0, busy.stdout + busy.stderr
    assert "Forge will build on this laptop because devbox is busy." in busy.stdout
    assert "Codex ended the turn: completed" in busy.stdout
    assert "Forge test ran in the Codex worktree" in busy.stdout

    host.forge(load=0)
    (host.home / ".codex/auth.json").unlink()
    signed_out = repo.forge("work", "BOARD/PAGE")
    assert signed_out.returncode == 0, signed_out.stdout + signed_out.stderr
    assert "Forge will build on this laptop because devbox has no signed-in Codex." in signed_out.stdout
    assert "Forge test ran in the Codex worktree" in signed_out.stdout
    host.sign_in()

    host.fail("input.bundle")
    transfer = repo.forge("work", "BOARD/PAGE")
    assert transfer.returncode == 0, transfer.stdout + transfer.stderr
    assert ("Forge will build on this laptop because it could not send the build to devbox: "
            "ssh: connect to host devbox failed.") in transfer.stdout
    assert "Codex ended the turn: completed" in transfer.stdout
    assert "Forge test ran in the Codex worktree" in transfer.stdout

    assert len([call for call in _stub(local_log) if "pid" in call]) == 4
    assert not (host.home / ".local/bin/codex-app-server.jsonl").exists()
    assert not any("nohup" in call for call in host.calls())

    codex_home = Path(os.environ["CODEX_HOME"])
    with (codex_home / "config.toml").open("a", encoding="utf-8") as trusted:
        trusted.write(f'[projects.{json.dumps(str(task))}]\ntrust_level = "trusted"\n')
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    host.fail("input.bundle")
    session = Session(repo, tmp_path / "codex-session", "codex-session")
    try:
        native = session.forge("work", "BOARD/PAGE")
    finally:
        session.close()
    assert native.returncode == 0, native.stdout + native.stderr
    assert "could not send the build to devbox" in native.stdout
    assert "Building BOARD/PAGE with Codex (gpt-6-sol, medium" in native.stdout, native.stdout
    assert "Start it on gpt-6-sol at medium effort" in native.stdout
    assert "background worker subagent of this session" in native.stdout

    proof = json.loads((task / "remote-proof.json").read_text(encoding="utf-8"))
    assert Path(proof["cwd"]).resolve() == task.resolve()
    assert proof["worker"] == "1"

    missing = repo.forge("work", "BOARD/PAGE", "--tool", "claude")
    assert missing.returncode == 0, missing.stdout + missing.stderr
    assert "Claude Code is missing" in missing.stdout
    assert "stub claude: built it" in missing.stdout


@pytest.mark.parametrize("case", [
    "older_base",
    "unchanged_base",
    "missing_ref",
    "unknown_commit",
    "non_ancestor",
    "empty_delta",
    "failed_fetch",
])
def test_8_incremental_ssh_bundle_and_full_fallback(repo, monkeypatch, sdk_data, case):
    host, clone, task, _ = _task(repo, monkeypatch, sdk_data, tools="codex")
    if case != "empty_delta":
        monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
        monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "forge test")
        monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    base_ref = "refs/remotes/origin/main"
    fetch_base = f"+{base_ref}:{base_ref}"
    initial_base = repo.git("rev-parse", "origin/main")

    # Seed the remote clone with the current default branch before testing each case.
    host.git("-C", str(clone), "fetch", "-q", str(repo.path / ".git"), f"{initial_base}:{base_ref}")
    expected_base = initial_base

    if case in ("older_base", "failed_fetch"):
        repo.write("default-advanced.txt", "advanced default branch\n")
        repo.git("add", "default-advanced.txt")
        repo.git("commit", "-q", "-m", "Advance default branch")
        repo.git("push", "-q", "origin", "main")
        repo.git("fetch", "-q", "origin", "main", cwd=task)
        expected_base = repo.git("rev-parse", "origin/main")
        if case == "failed_fetch":
            real_git = shlex.quote(shutil.which("git") or "git")
            marker = shlex.quote(str(host.home / "fail-fetch-once"))
            (host.home / "fail-fetch-once").touch()
            host.program(
                "git",
                f'if [ -f {marker} ]; then\n'
                f'    for arg; do\n'
                f'        case "$arg" in\n'
                f'            *input.bundle*) rm -f {marker}; echo "simulated fetch failure" >&2; exit 1 ;;\n'
                f'        esac\n'
                f'    done\n'
                f'fi\n'
                f'exec {real_git} "$@"',
            )
    elif case == "unchanged_base":
        (task / "task-change.txt").write_text("new task commit on unchanged base\n", encoding="utf-8")
        repo.git("add", "task-change.txt", cwd=task)
        repo.git("commit", "-q", "-m", "Add task commit", cwd=task)
    elif case == "missing_ref":
        host.git("-C", str(clone), "update-ref", "-d", base_ref)
    elif case == "unknown_commit":
        foreign = host.git("-C", str(clone), "commit-tree", f"{initial_base}^{{tree}}", "-m", "Remote-only")
        host.git("-C", str(clone), "update-ref", base_ref, foreign)
    elif case == "non_ancestor":
        (task / "side-branch.txt").write_text("not an ancestor of main\n", encoding="utf-8")
        repo.git("add", "side-branch.txt", cwd=task)
        repo.git("commit", "-q", "-m", "Side commit", cwd=task)
        side_tip = repo.git("rev-parse", "HEAD", cwd=task)
        host.git("-C", str(clone), "fetch", "-q", str(task), f"{side_tip}:{base_ref}")
    elif case == "empty_delta":
        # Advance origin/main and remote base_ref to story/BOARD HEAD so no commit is ahead.
        story_tip = repo.git("rev-parse", "story/BOARD")
        repo.git("push", "-q", "origin", f"{story_tip}:refs/heads/main")
        repo.git("fetch", "-q", "origin", "main")
        host.git("-C", str(clone), "fetch", "-q", str(repo.path / ".git"), f"{story_tip}:{base_ref}")
        expected_base = story_tip
        assert repo.git("rev-parse", "origin/main") == story_tip

    before = len(host.calls())
    if case == "empty_delta":
        read_run = repo.forge("read", "BOARD")
        assert read_run.returncode == 0, read_run.stdout + read_run.stderr
        assert "could not send the build to devbox" not in read_run.stdout, read_run.stdout
        run_worktree = None
    else:
        built = repo.forge("work", "BOARD/PAGE")
        assert built.returncode == 0, built.stdout + built.stderr
        assert "could not send the build to devbox" not in built.stdout, built.stdout
        proof = json.loads((task / "remote-proof.json").read_text(encoding="utf-8"))
        run_worktree = Path(proof["cwd"])

    transfers = [cmd for cmd in host.calls()[before:] if "input.bundle" in cmd]
    assert any("rev-parse --verify -q" in cmd and base_ref in cmd for cmd in host.calls()[before:])
    if case == "older_base":
        assert len(transfers) == 1
        assert "FORGE_INCREMENTAL_FETCH_FAILED" in transfers[0]
        assert fetch_base in transfers[0]
    elif case == "unchanged_base":
        assert len(transfers) == 1
        assert "FORGE_INCREMENTAL_FETCH_FAILED" in transfers[0]
        assert fetch_base not in transfers[0]
    elif case == "failed_fetch":
        assert len(transfers) == 2
        assert "FORGE_INCREMENTAL_FETCH_FAILED" in transfers[0]
        assert "FORGE_INCREMENTAL_FETCH_FAILED" not in transfers[1]
        assert fetch_base in transfers[1]
    else:
        assert len(transfers) == 1
        assert "FORGE_INCREMENTAL_FETCH_FAILED" not in transfers[0]
        assert fetch_base in transfers[0]

    if run_worktree is not None:
        assert host.git("-C", str(run_worktree), "rev-parse", "origin/main") == expected_base
        assert host.git("-C", str(run_worktree), "rev-parse", "HEAD") == repo.git("rev-parse", "HEAD", cwd=task)
