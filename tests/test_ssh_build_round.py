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


_TOKEN_FIELDS = (
    "uncached_input_tokens",
    "cache_read_tokens",
    "cache_write_5m_tokens",
    "cache_write_1h_tokens",
    "cache_write_tokens",
    "output_tokens",
    "reasoning_tokens",
)


def _receipts(repo_path: Path, item: str) -> tuple[list[dict], dict]:
    events_file = repo_path / ".git/forge/events.jsonl"
    by_id: dict[str, dict] = {}
    if events_file.exists():
        for line in events_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("event") != "usage attempt" or row.get("item") != item:
                continue
            attempt_id = row.get("attempt_id")
            if not attempt_id:
                continue
            merged = by_id.setdefault(attempt_id, dict(row))
            for key, value in row.items():
                if value is not None:
                    if key == "billing" and value == "unknown" and merged.get("billing") not in (None, "unknown"):
                        continue
                    merged[key] = value
    found = list(by_id.values())
    with_usage = sum(any(type(r.get(f)) is int for f in _TOKEN_FIELDS) for r in found)
    tokens = {
        f: sum(r[f] for r in found if type(r.get(f)) is int)
        if any(type(r.get(f)) is int for r in found) else None
        for f in _TOKEN_FIELDS
    }
    return found, {"attempts": len(found), "with_usage": with_usage,
                   "unknown": len(found) - with_usage, "tokens": tokens}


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
    repo.git("config", "user.name", "Laptop Builder")
    host.git("-C", str(clone), "config", "user.name", "Guest Box")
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
    receipts, totals = _receipts(repo.path, "BOARD/PAGE")
    guest_result = json.loads((run_directory / "result.json").read_text(encoding="utf-8"))
    assert isinstance(guest_result.get("usage"), list) and guest_result["usage"]
    assert all("starter" not in entry for entry in guest_result["usage"])
    assert all(r["activity"] == "build" and r["starter"] == "Laptop Builder" for r in receipts)
    assert totals["attempts"] == len(receipts)
    if case == "claude":
        assert any(r["family"] == "claude" and r["uncached_input_tokens"] == 10
                   and r["output_tokens"] == 5 for r in receipts), receipts
    elif case == "antigravity":
        assert len(receipts) == 2 and totals["with_usage"] == 2
        assert all(r["family"] == "antigravity" and r["uncached_input_tokens"] == 200
                   and r["cache_read_tokens"] == 1000 and r["output_tokens"] == 300
                   and r["reasoning_tokens"] == 120 for r in receipts), receipts
    else:
        assert any(r["family"] == "codex" and r["attempt_id"] == guest_result["usage"][0]["attempt_id"]
                   for r in receipts), (receipts, guest_result["usage"])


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


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8")


def _bundle_header(bundle: Path) -> tuple[set[str], dict[str, str]]:
    prereqs: set[str] = set()
    heads: dict[str, str] = {}
    with bundle.open("rb") as raw:
        for line_bytes in raw:
            line = line_bytes.decode("utf-8", errors="replace").rstrip("\r\n")
            if not line:
                break
            if line.startswith("#"):
                continue
            if line.startswith("-"):
                prereqs.add(line[1:].split(" ", 1)[0])
            else:
                tip, sep, ref = line.partition(" ")
                if sep:
                    heads[ref] = tip
    return prereqs, heads


@pytest.mark.parametrize("case", [
    "older_base",
    "unchanged_base",
    "missing_ref",
    "unknown_commit",
    "non_ancestor",
    "empty_delta",
    "failed_fetch",
])
def test_8_incremental_ssh_bundle_and_full_fallback(repo, monkeypatch, sdk_data, tmp_path, case):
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
    fail_marker = host.home / "fail-fetch-once"

    if case in ("older_base", "failed_fetch"):
        repo.write("default-advanced.txt", "advanced default branch\n")
        repo.git("add", "default-advanced.txt")
        repo.git("commit", "-q", "-m", "Advance default branch")
        repo.git("push", "-q", "origin", "main")
        repo.git("fetch", "-q", "origin", "main", cwd=task)
        expected_base = repo.git("rev-parse", "origin/main")
        if case == "failed_fetch":
            fail_marker.touch()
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
        side_tip = repo.git(
            "commit-tree", f"{initial_base}^{{tree}}", "-p", initial_base,
            "-m", "Divergent remote commit", cwd=task,
        )
        # Keep side_tip reachable locally on a non-HEAD ref so only the ancestry check rejects it.
        repo.git("update-ref", "refs/heads/divergent-remote", side_tip, cwd=task)
        (task / "task-change.txt").write_text("newer task commit outside divergent tip\n", encoding="utf-8")
        repo.git("add", "task-change.txt", cwd=task)
        repo.git("commit", "-q", "-m", "Add task commit", cwd=task)
        host.git("-C", str(clone), "fetch", "-q", str(task), f"{side_tip}:{base_ref}")
        assert _git(task, "cat-file", "-e", f"{side_tip}^{{commit}}").returncode == 0
        assert _git(task, "merge-base", "--is-ancestor", side_tip, expected_base).returncode != 0
        assert _git(task, "rev-list", "-n", "1", "HEAD", expected_base, f"^{side_tip}").stdout.strip()
    elif case == "empty_delta":
        # Advance origin/main and remote base_ref to story/BOARD HEAD so no commit is ahead.
        story_tip = repo.git("rev-parse", "story/BOARD")
        repo.git("push", "-q", "origin", f"{story_tip}:refs/heads/main")
        repo.git("fetch", "-q", "origin", "main")
        host.git("-C", str(clone), "fetch", "-q", str(repo.path / ".git"), f"{story_tip}:{base_ref}")
        expected_base = story_tip
        assert repo.git("rev-parse", "origin/main") == story_tip

    pre_head = repo.git("rev-parse", "story/BOARD") if case == "empty_delta" else repo.git("rev-parse", "HEAD", cwd=task)
    captured_dir = host.home / "captured-bundles"
    real_git = shlex.quote(shutil.which("git") or "git")
    quoted_dir = shlex.quote(str(captured_dir))
    quoted_marker = shlex.quote(str(fail_marker))
    host.program(
        "git",
        f'bundle=""\n'
        f'for arg; do\n'
        f'    case "$arg" in\n'
        f'        *input.bundle*)\n'
        f'            if [ -f "$arg" ]; then bundle="$arg"; break; fi ;;\n'
        f'    esac\n'
        f'done\n'
        f'if [ -n "$bundle" ]; then\n'
        f'    mkdir -p {quoted_dir}\n'
        f'    n=0\n'
        f'    while [ -e {quoted_dir}/"$n.bundle" ]; do n=$((n + 1)); done\n'
        f'    cp "$bundle" {quoted_dir}/"$n.bundle"\n'
        f'    if [ -f {quoted_marker} ]; then\n'
        f'        rm -f {quoted_marker}\n'
        f'        echo "simulated fetch failure" >&2\n'
        f'        exit 1\n'
        f'    fi\n'
        f'fi\n'
        f'exec {real_git} "$@"',
    )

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
    captured = sorted(captured_dir.glob("*.bundle"), key=lambda path: int(path.stem))
    empty_bare = tmp_path / "empty-bare.git"
    repo.git("init", "-q", "--bare", str(empty_bare))

    assert any("rev-parse --verify -q" in cmd and base_ref in cmd for cmd in host.calls()[before:])
    expected_head = pre_head if run_worktree is None else host.git("-C", str(run_worktree), "rev-parse", "HEAD~1")
    if case == "older_base":
        assert len(transfers) == len(captured) == 1
        prereqs, heads = _bundle_header(captured[0])
        assert prereqs == {initial_base}
        assert heads["HEAD"] == expected_head and heads[base_ref] == expected_base
        assert _git(empty_bare, "bundle", "verify", str(captured[0])).returncode != 0
        assert fetch_base in transfers[0]
    elif case == "unchanged_base":
        assert len(transfers) == len(captured) == 1
        prereqs, heads = _bundle_header(captured[0])
        assert prereqs == {initial_base}
        assert heads["HEAD"] == expected_head and base_ref not in heads
        assert _git(empty_bare, "bundle", "verify", str(captured[0])).returncode != 0
        assert fetch_base not in transfers[0]
    elif case == "failed_fetch":
        assert len(transfers) == len(captured) == 2
        first_prereqs, first_heads = _bundle_header(captured[0])
        retry_prereqs, retry_heads = _bundle_header(captured[1])
        assert first_prereqs == {initial_base}
        assert first_heads["HEAD"] == expected_head and first_heads[base_ref] == expected_base
        assert _git(empty_bare, "bundle", "verify", str(captured[0])).returncode != 0
        assert retry_prereqs == set()
        assert retry_heads == first_heads
        assert _git(empty_bare, "bundle", "verify", str(captured[1])).returncode == 0
        assert fetch_base in transfers[1]
    else:
        assert len(transfers) == len(captured) == 1
        prereqs, heads = _bundle_header(captured[0])
        assert prereqs == set()
        assert heads["HEAD"] == expected_head and heads[base_ref] == expected_base
        assert _git(empty_bare, "bundle", "verify", str(captured[0])).returncode == 0
        assert fetch_base in transfers[0]

    if run_worktree is not None:
        assert _git(task, "merge-base", "--is-ancestor", pre_head, expected_head).returncode == 0
        assert host.git("-C", str(run_worktree), "rev-parse", "origin/main") == expected_base
        assert host.git("-C", str(run_worktree), "rev-parse", "HEAD") == repo.git("rev-parse", "HEAD", cwd=task)
