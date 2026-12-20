"""Disconnected VM runner publishes stops, respects merge settings, and resumes on answer."""
from __future__ import annotations

STORY = "FORGE-RUNNER-EVENTS-1"

import json
import os
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import GH_STUB, _install
from test_close import env  # noqa: F401 -- pytest fixture import
from test_land import URL, _agent, land  # noqa: F401 -- pytest fixture import
from test_runner_moves_approved_work_to_merge import (
    MULTI_GH,
    TWO_PART_PLAN,
    _approve,
    _install_process_tracker,
    _lock_is_free,
    _setup_two_part_story,
    _wait_for,
    runner_cleanup,  # noqa: F401 -- pytest fixture cleans up background runner
)

INDEPENDENT_PLAN = TWO_PART_PLAN.replace("| ONE | no | |", "| | no | |", 1)
UNAPPROVED_PLAN = """# Draft story

## What changes for you

- Draft change stays unstarted.

Design: none (no screen)

## Why

Need an unapproved control story.

## Done when

1. Draft part is done.

## For the builders

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| HOLD | Draft part | Draft change | 1 | `draft.txt` | none | | no | |

New moving parts: none

## Risks

Risks: none.
"""

REST_OPEN_PULLS = '''
if args[:1] == ["api"] and "repos/{{owner}}/{{repo}}/pulls" in args[-1]:
    repo_heads = heads()
    rows = []
    for path in sorted(here.glob("pr-*.json")):
        data = json.loads(path.read_text("utf-8"))
        branch = data["headRefName"]
        if merged_file(branch).exists() or data.get("state", "OPEN") != "OPEN":
            continue
        oid = repo_heads.get("refs/heads/" + branch, "")
        pr_url = {url!r}.rsplit("/", 1)[0] + "/" + str(data["number"])
        rows.append({{
            "number": data["number"], "state": "open", "body": data.get("body", ""),
            "html_url": pr_url, "draft": False,
            "head": {{"ref": branch, "sha": oid, "repo": {{"full_name": "acme/client"}}}},
            "base": {{"ref": "main", "repo": {{"full_name": "acme/client"}}}},
        }})
    payload = "\\n".join(json.dumps(row) for row in rows)
    answer("HTTP/2 200\\n\\n" + (payload + "\\n" if payload else ""))
'''


def _install_vm_gh(land_env, tmp_path: Path, vm_top: Path) -> None:
    remote = str(tmp_path / "remote.git")
    script = (
        MULTI_GH.format(
            python=sys.executable, remote=remote, url=URL,
            clock_file=(tmp_path / "clock" / "elapsed").as_posix(),
            runner_log=(vm_top / ".git" / "forge" / "runner.log").as_posix(),
        )
        + REST_OPEN_PULLS.format(url=URL)
        + GH_STUB.format(python=sys.executable).split("\n", 1)[1]
    )
    _install(land_env.repo.bin, "gh", script)
    _install_process_tracker(land_env, tmp_path)


def _install_vm_claude(bin_dir: Path) -> None:
    module = bin_dir / "claude_agent_sdk" / "__init__.py"
    source = module.read_text(encoding="utf-8")
    patch = '''    if options.permission_mode != "plan":
        import subprocess as _sp
        _br = _sp.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        if _br == "task/SHOP-1-ONE" and "Use v2" not in prompt:
            yield ResultMessage(session_id=session, is_error=False, result="Question: Which API version should this use?")
            return
'''
    old = 'if options.permission_mode != "plan" and not int(os.environ.get("STUB_CLAUDE_EXIT", "0")):'
    assert old in source
    source = source.replace("    " + old, patch + "    " + old, 1)
    source = source.replace(
        'Path(f"work-{done + 1}.txt").write_text("worked\\n", encoding="utf-8")',
        'Path("one.txt" if _br == "task/SHOP-1-ONE" else "two.txt").write_text("worked\\n", encoding="utf-8")',
    )
    source = source.replace(
        '"Worker round"',
        '"Worker round\\n\\nProof list:\\n- 1: check: built\\n- 2: check: built"',
    )
    module.write_text(source, encoding="utf-8")


def _install_push_blocker(remote_dir: Path, marker: Path) -> None:
    hook = remote_dir / "hooks" / "pre-receive"
    script = (
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        f"marker = pathlib.Path({marker.as_posix()!r})\n"
        "for line in sys.stdin:\n"
        "    old, new, ref = line.strip().split()\n"
        "    if marker.exists() and ref == 'refs/heads/task/SHOP-1-ONE' and set(old) != {'0'}:\n"
        "        sys.stderr.write('Simulated VM offline push rejection\\n')\n"
        "        sys.exit(1)\n"
    )
    hook.write_text(script, encoding="utf-8")
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _stop_runner(config_dir: Path) -> None:
    info = config_dir / "forge" / "runner.json"
    lock = config_dir / "forge" / "runner.lock"
    if not info.is_file():
        return
    try:
        pid = int(json.loads(info.read_text(encoding="utf-8")).get("pid", 0))
    except (OSError, ValueError):
        return
    if pid <= 0 or pid == os.getpid():
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=10)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not _lock_is_free(lock):
            time.sleep(0.05)
        return
    try:
        pgid = os.getpgid(pid)
        use_group = pgid == pid and pgid != os.getpgid(0)
    except OSError:
        use_group = False

    def signal_runner(sig: int) -> bool:
        try:
            if use_group:
                os.killpg(pid, sig)
            else:
                os.kill(pid, sig)
            return True
        except OSError:
            return False

    def gone() -> bool:
        return _lock_is_free(lock) and not signal_runner(0)

    if signal_runner(signal.SIGTERM):
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and not gone():
            time.sleep(0.05)
    if not gone() and signal_runner(signal.SIGKILL):
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not gone():
            time.sleep(0.05)


@pytest.mark.platform
def test_4_vm_publishes_and_resumes(land, tmp_path, monkeypatch, claude_payload):
    """Test-audit: proves a detached VM runner advances approved work while the owner clone is
    inactive, surfaces failed pre-PR pushes in --offline and recovers on retry, delivers passive
    owning-checkout and human-safe Ready notices (proving fresh-listener stale-Ready rejection
    after head change and merge.py refusal under merge='human'), resumes after a VM answer, and
    requires Ready before merging under merge='agent'."""
    owner = land.repo
    vm_dir = tmp_path / "vm"
    vm_config = tmp_path / "vm-config"
    vm_home = tmp_path / "vm-home"
    vm_config.mkdir()
    vm_home.mkdir()
    remote_dir = tmp_path / "remote.git"
    owner.git("clone", "-q", str(remote_dir), str(vm_dir))
    vm = owner.at(vm_dir)

    _install_vm_gh(land, tmp_path, vm_dir)
    _install_vm_claude(owner.bin)
    block_push = tmp_path / "block-one-push"
    _install_push_blocker(remote_dir, block_push)
    land.gh.respond("api", "user", stdout="alice\n")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.2")

    # Owner publishes an approved two-part story and an unapproved draft story, then goes inactive.
    owner.write("plans/DRAFT-1.md", UNAPPROVED_PLAN)
    owner.write(".factory/stories/DRAFT-1/story.json", json.dumps({"status": "draft", "branch": "story/DRAFT-1"}))
    owner.git("add", "plans/DRAFT-1.md", ".factory/stories/DRAFT-1/story.json")
    owner.git("commit", "-q", "-m", "Add draft story")
    owner.git("push", "-q", "origin", "main")
    folder = _setup_two_part_story(land, plan=INDEPENDENT_PLAN)
    _approve(land, folder, INDEPENDENT_PLAN, claude_payload, monkeypatch)

    vm_env = {
        k: v for k, v in os.environ.items() if k not in ("FORGE_NO_RUNNER", "CLAUDECODE", "CODEX_THREAD_ID")
    }
    vm_env.update({
        "HOME": str(vm_home), "USERPROFILE": str(vm_home),
        "XDG_CONFIG_HOME": str(vm_config), "APPDATA": str(vm_config),
        "FORGE_RUNNER_TICK": "0.05", "FORGE_RUNNER_PASS": "0.2",
    })

    def run_vm(*cmd: str, env_override: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(owner.bin / "forge"), *cmd],
            cwd=vm_dir, env=env_override or vm_env, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=120,
        )

    def vm_log() -> str:
        path = vm_dir / ".git" / "forge" / "runner.log"
        return path.read_text(encoding="utf-8") if path.is_file() else "<no vm runner log>"

    try:
        # Block the pre-PR question push first to verify real VM-local failure reporting and recovery.
        block_push.touch()
        vm.git("fetch", "-q", "origin")
        vm.git("pull", "-q", "--ff-only", "origin", "main")
        woke = run_vm("next")
        assert woke.returncode == 0, woke.stdout + woke.stderr

        pr_two = owner.bin / "pr-task-SHOP-1-TWO.json"
        pr_one = owner.bin / "pr-task-SHOP-1-ONE.json"

        def one_push_failure_and_two_ready() -> bool:
            offline = run_vm("next", "--offline").stdout
            return ("SHOP-1/ONE needs you:" in offline
                    and "Could not publish the worker question for SHOP-1/ONE" in offline
                    and "Next: forge close SHOP-1/ONE" in offline
                    and "SHOP-1/TWO is ready; a human merges its pull request:" in offline)

        _wait_for(one_push_failure_and_two_ready, timeout=60, detail=vm_log)
        assert not pr_one.exists(), "SHOP-1/ONE must publish its question before a pull request exists"
        assert not (owner.bin / "merged-task-SHOP-1-TWO").exists(), "human merge must wait"
        assert not owner.git("ls-remote", "origin", "refs/heads/task/DRAFT-1-HOLD"), "unapproved work must stay put"

        # Restore connectivity and complete the checked recovery step (`forge close SHOP-1/ONE`),
        # verifying the failure clears from `--offline`.
        block_push.unlink()
        republish = run_vm("close", "SHOP-1/ONE")
        assert republish.returncode != 0 and "Which API version should this use?" in republish.stderr
        assert "Could not publish the worker question for SHOP-1/ONE" not in run_vm("next", "--offline").stdout

        # Owner's clone fetches and runs passive forge next --wait:
        # 1) Receives pre-PR question directed to the owning checkout; no local runner starts.
        owner.git("fetch", "-q", "origin")
        notice = owner.forge("next", "--wait", timeout=30)
        assert notice.returncode == 0, notice.stdout + notice.stderr
        assert "SHOP-1/ONE needs you:" in notice.stdout, notice.stdout
        assert "Which API version should this use?" in notice.stdout, notice.stdout
        assert 'Next: on the owning checkout, run forge work SHOP-1/ONE --note "<answer>"' in notice.stdout, notice.stdout
        assert not (tmp_path / "config" / "forge" / "runner.json").exists()

        # 2) Next wait does not repeat SHOP-1/ONE; discovers SHOP-1/TWO is Ready with passive
        # human-merge guidance (resume `forge next --wait`, never plain `forge next` or `forge merge`).
        ready_notice = owner.forge("next", "--wait", timeout=30)
        assert ready_notice.returncode == 0, ready_notice.stdout + ready_notice.stderr
        assert "SHOP-1/ONE" not in ready_notice.stdout, ready_notice.stdout
        assert "SHOP-1/TWO needs you:" in ready_notice.stdout, ready_notice.stdout
        assert "SHOP-1/TWO is ready; a human merges its pull request:" in ready_notice.stdout, ready_notice.stdout
        assert "Next: merge https://" in ready_notice.stdout and "then forge next --wait" in ready_notice.stdout, ready_notice.stdout
        assert "forge merge SHOP-1/TWO" not in ready_notice.stdout, ready_notice.stdout
        assert "Resolve the merge conflict." not in ready_notice.stdout, ready_notice.stdout

        # Plan read note 8: prove merge.py refuses `forge merge SHOP-1/TWO` when merge = "human".
        refused_merge = owner.forge("merge", "SHOP-1/TWO")
        assert refused_merge.returncode != 0
        assert 'merge = "human"' in refused_merge.stderr, refused_merge.stderr

        # Move SHOP-1/TWO's PR head from another clone without re-closing so its recorded Ready
        # commit is now stale while the VM checkout stays parked at its previous head.
        pusher_dir = tmp_path / "two-pusher"
        owner.git("clone", "-q", "-b", "task/SHOP-1-TWO", str(remote_dir), str(pusher_dir))
        (pusher_dir / "extra.txt").write_text("follow-up\n", encoding="utf-8")
        subprocess.run(["git", "add", "extra.txt"], cwd=pusher_dir, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "Move PR head"], cwd=pusher_dir, check=True)
        subprocess.run(["git", "push", "-q", "origin", "task/SHOP-1-TWO"], cwd=pusher_dir, check=True)

        # Pause the VM runner while answering SHOP-1/ONE so we can prove pre-PR question clearance
        # BEFORE any pull request opens for SHOP-1/ONE, AND isolate SHOP-1/TWO's stale Ready head
        # with zero competing Ready notices in a brand-new listener clone.
        _stop_runner(vm_config)
        answered = subprocess.run(
            [sys.executable, str(owner.bin / "forge"), "work", "SHOP-1/ONE", "--note", "Use v2"],
            cwd=vm_dir, env={**vm_env, "FORGE_NO_RUNNER": "1"}, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=120,
        )
        assert answered.returncode == 0, answered.stdout + answered.stderr
        assert not pr_one.exists(), "SHOP-1/ONE must clear its pre-PR question before opening a PR"

        fresh_dir = tmp_path / "fresh-listener"
        owner.git("clone", "-q", str(remote_dir), str(fresh_dir))
        fresh = owner.at(fresh_dir)
        fresh.git("fetch", "-q", "origin")
        gh_log = owner.bin / "gh-calls.jsonl"
        pulls_before = sum(1 for line in gh_log.read_text(encoding="utf-8").splitlines()
                           if "repos/{owner}/{repo}/pulls" in line) if gh_log.is_file() else 0
        fresh_out = tmp_path / "fresh-wait.log"
        fresh_env = {**os.environ, "FORGE_RUNNER_PASS": "0.1"}
        with fresh_out.open("w+b") as stream, subprocess.Popen(
            [sys.executable, str(owner.bin / "forge"), "next", "--wait"],
            cwd=fresh_dir, env=fresh_env, stdin=subprocess.DEVNULL,
            stdout=stream, stderr=subprocess.STDOUT,
        ) as fresh_wait:
            try:
                _wait_for(
                    lambda: sum(1 for line in gh_log.read_text(encoding="utf-8").splitlines()
                                if "repos/{owner}/{repo}/pulls" in line) >= pulls_before + 2,
                    timeout=30,
                )
                assert fresh_wait.poll() is None, fresh_out.read_text(encoding="utf-8")
                assert fresh_out.read_text(encoding="utf-8") == ""

                # Now wake the VM runner: SHOP-1/ONE resumes, closes to Ready, and wakes the blocked listener.
                assert run_vm("next").returncode == 0
                assert fresh_wait.wait(timeout=60) == 0, fresh_out.read_text(encoding="utf-8")
            finally:
                if fresh_wait.poll() is None:
                    fresh_wait.kill()
                fresh_wait.wait(timeout=10)
        fresh_text = fresh_out.read_text(encoding="utf-8")
        assert "SHOP-1/ONE is ready; a human merges its pull request:" in fresh_text, fresh_text
        assert "Which API version should this use?" not in fresh_text, fresh_text
        assert "SHOP-1/TWO" not in fresh_text, fresh_text

        # Under merge = "agent", agent merge still requires Ready: unready SHOP-1/TWO is refused,
        # while Ready SHOP-1/ONE merges cleanly. Stop the VM runner first so its background
        # forge.toml-triggered fetch/merge does not race these direct merge commands.
        _stop_runner(vm_config)
        _agent(land)
        vm.git("fetch", "-q", "origin")
        vm.git("pull", "-q", "--ff-only", "origin", "main")
        no_runner = {**vm_env, "FORGE_NO_RUNNER": "1"}
        unready_merge = run_vm("merge", "SHOP-1/TWO", env_override=no_runner)
        assert unready_merge.returncode != 0
        assert "head changed" in unready_merge.stderr or "ready record" in unready_merge.stderr, unready_merge.stderr
        ready_merge = run_vm("merge", "SHOP-1/ONE", env_override=no_runner)
        assert ready_merge.returncode == 0, ready_merge.stdout + ready_merge.stderr
        assert (owner.bin / "merged-task-SHOP-1-ONE").exists()
    finally:
        _stop_runner(vm_config)
