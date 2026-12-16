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
    if pid <= 0:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=10)
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and not _lock_is_free(lock):
            time.sleep(0.05)
        if not _lock_is_free(lock):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                return
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not _lock_is_free(lock):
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

    def run_vm(*cmd: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(owner.bin / "forge"), *cmd],
            cwd=vm_dir, env=vm_env, capture_output=True, text=True,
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

        def one_push_failure_recorded() -> bool:
            offline = run_vm("next", "--offline")
            return ("SHOP-1/ONE needs you:" in offline.stdout
                    and "Could not publish the worker question for SHOP-1/ONE" in offline.stdout
                    and "push -u origin task/SHOP-1-ONE" in offline.stdout)

        def two_ready_for_human() -> bool:
            return pr_two.is_file() and '"ready":' in json.loads(pr_two.read_text(encoding="utf-8")).get("body", "")

        _wait_for(lambda: one_push_failure_recorded() and two_ready_for_human(), timeout=60, detail=vm_log)
        assert not pr_one.exists(), "SHOP-1/ONE must publish its question before a pull request exists"
        assert not (owner.bin / "merged-task-SHOP-1-TWO").exists(), "human merge must wait"
        assert not owner.git("ls-remote", "origin", "refs/heads/task/DRAFT-1-HOLD"), "unapproved work must stay put"

        # Restore connectivity and complete the outstanding pre-PR question push through Forge.
        block_push.unlink()
        republish = run_vm("close", "SHOP-1/ONE")
        assert republish.returncode != 0 and "Which API version should this use?" in republish.stderr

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

        # Move SHOP-1/TWO's PR head without re-closing so its recorded Ready commit is now stale.
        two_tree = tmp_path / "vm-SHOP-1-TWO"
        (two_tree / "extra.txt").write_text("follow-up\n", encoding="utf-8")
        subprocess.run(["git", "add", "extra.txt"], cwd=two_tree, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "Move PR head"], cwd=two_tree, check=True)
        subprocess.run(["git", "push", "-q", "origin", "task/SHOP-1-TWO"], cwd=two_tree, check=True)

        # Reconnect to the VM, answer SHOP-1/ONE in the owning checkout, and wait for it to reach Ready.
        answered = run_vm("work", "SHOP-1/ONE", "--note", "Use v2")
        assert answered.returncode == 0, answered.stdout + answered.stderr
        _wait_for(lambda: pr_one.is_file() and '"ready":' in json.loads(pr_one.read_text(encoding="utf-8")).get("body", ""),
                  timeout=60, detail=vm_log)

        # A brand-new listener clone that has NEVER consumed SHOP-1/TWO's Ready notice fetches and runs
        # `forge next --wait`: it must see SHOP-1/ONE Ready, never the cleared question, and never a
        # stale Ready notice for SHOP-1/TWO's moved head.
        fresh_dir = tmp_path / "fresh-listener"
        owner.git("clone", "-q", str(remote_dir), str(fresh_dir))
        fresh = owner.at(fresh_dir)
        fresh.git("fetch", "-q", "origin")
        fresh_wait = fresh.forge("next", "--wait", timeout=30)
        assert fresh_wait.returncode == 0, fresh_wait.stdout + fresh_wait.stderr
        assert "SHOP-1/ONE is ready; a human merges its pull request:" in fresh_wait.stdout, fresh_wait.stdout
        assert "Which API version should this use?" not in fresh_wait.stdout, fresh_wait.stdout
        assert "SHOP-1/TWO" not in fresh_wait.stdout, fresh_wait.stdout

        # Under merge = "agent", agent merge still requires Ready: unready SHOP-1/TWO is refused,
        # while Ready SHOP-1/ONE merges cleanly.
        _agent(land)
        vm.git("fetch", "-q", "origin")
        vm.git("pull", "-q", "--ff-only", "origin", "main")
        unready_merge = run_vm("merge", "SHOP-1/TWO")
        assert unready_merge.returncode != 0
        assert "head changed" in unready_merge.stderr or "ready record" in unready_merge.stderr, unready_merge.stderr
        ready_merge = run_vm("merge", "SHOP-1/ONE")
        assert ready_merge.returncode == 0, ready_merge.stdout + ready_merge.stderr
        assert (owner.bin / "merged-task-SHOP-1-ONE").exists()
    finally:
        _stop_runner(vm_config)
