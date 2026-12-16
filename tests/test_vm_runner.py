"""Disconnected VM runner publishes stops, respects human merge, and resumes on answer."""
from __future__ import annotations

STORY = "FORGE-RUNNER-EVENTS-1"

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import GH_STUB, _install
from test_close import env  # noqa: F401 -- pytest fixture import
from test_land import URL, land  # noqa: F401 -- pytest fixture import
from test_runner_moves_approved_work_to_merge import (
    MULTI_GH,
    TWO_PART_PLAN,
    _approve,
    _install_process_tracker,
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


def _stop_runner(config_dir: Path) -> None:
    info = config_dir / "forge" / "runner.json"
    if not info.is_file():
        return
    try:
        pid = int(json.loads(info.read_text(encoding="utf-8")).get("pid", 0))
    except (OSError, ValueError):
        return
    if pid > 0:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.kill(pid, sig)
            except OSError:
                return
            import time
            for _ in range(50):
                try:
                    os.kill(pid, 0)
                except OSError:
                    return
                time.sleep(0.05)


@pytest.mark.platform
def test_4_vm_publishes_and_resumes(land, tmp_path, monkeypatch, claude_payload):
    """Test-audit: proves a detached VM runner advances approved work while the owner clone is
    inactive, publishes a pre-PR worker question in branch state, continues independent work,
    delivers human-safe Ready notices (never forge merge when merge = 'human' and never stale
    Ready after a head change), resumes on VM answer, and keeps VM-local stops in --offline."""
    owner = land.repo
    vm_dir = tmp_path / "vm"
    vm_config = tmp_path / "vm-config"
    vm_home = tmp_path / "vm-home"
    vm_config.mkdir()
    vm_home.mkdir()
    remote = str(tmp_path / "remote.git")
    owner.git("clone", "-q", remote, str(vm_dir))
    vm = owner.at(vm_dir)

    _install_vm_gh(land, tmp_path, vm_dir)
    _install_vm_claude(owner.bin)
    land.gh.respond("api", "user", stdout="alice\n")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.2")

    # Owner publishes one approved two-part story and one unapproved draft story, then goes inactive.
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
        vm.git("fetch", "-q", "origin")
        vm.git("pull", "-q", "--ff-only", "origin", "main")
        # Plain forge next on the VM wakes the detached runner once and returns.
        woke = run_vm("next")
        assert woke.returncode == 0, woke.stdout + woke.stderr

        # Detached VM runner starts SHOP-1/ONE (pre-PR worker question) and SHOP-1/TWO (Ready, human merge),
        # while leaving unapproved DRAFT-1/HOLD untouched.
        pr_two = owner.bin / "pr-task-SHOP-1-TWO.json"
        pr_one = owner.bin / "pr-task-SHOP-1-ONE.json"

        def one_question_published() -> bool:
            if not owner.git("ls-remote", "origin", "refs/heads/task/SHOP-1-ONE"):
                return False
            owner.git("fetch", "-q", "origin", "task/SHOP-1-ONE")
            raw = owner.git("show", "origin/task/SHOP-1-ONE:.factory/stories/SHOP-1/tasks/ONE.json")
            data = json.loads(raw) if raw.strip() else {}
            wq = data.get("worker_question") or {}
            return "Which API version should this use?" in wq.get("question", "") and bool(wq.get("wait_id"))

        def two_ready_for_human() -> bool:
            if not pr_two.is_file():
                return False
            return '"ready":' in json.loads(pr_two.read_text(encoding="utf-8")).get("body", "")

        _wait_for(lambda: one_question_published() and two_ready_for_human(), timeout=45, detail=vm_log)
        assert not pr_one.exists(), "SHOP-1/ONE must publish its question before a pull request exists"
        assert not (owner.bin / "merged-task-SHOP-1-TWO").exists(), "human merge must wait"
        assert not owner.git("ls-remote", "origin", "refs/heads/task/DRAFT-1-HOLD"), "unapproved work must stay put"

        # Owner's clone fetches and runs passive forge next --wait:
        # 1) Receives pre-PR worker question directed to the VM immediately from fetched branch state.
        owner.git("fetch", "-q", "origin")
        notice = owner.forge("next", "--wait", timeout=30)
        assert notice.returncode == 0, notice.stdout + notice.stderr
        assert "SHOP-1/ONE needs you:" in notice.stdout, notice.stdout
        assert "Which API version should this use?" in notice.stdout, notice.stdout
        assert 'on the VM or owning checkout, run forge work SHOP-1/ONE --note "<answer>"' in notice.stdout, notice.stdout

        # 2) Next wait does not repeat SHOP-1/ONE; WaitWatcher discovers SHOP-1/TWO is Ready and
        # delivers a human-safe merge notice (never conflict, never forge merge when merge = 'human').
        ready_notice = owner.forge("next", "--wait", timeout=30)
        assert ready_notice.returncode == 0, ready_notice.stdout + ready_notice.stderr
        assert "SHOP-1/ONE" not in ready_notice.stdout, ready_notice.stdout
        assert "SHOP-1/TWO needs you:" in ready_notice.stdout, ready_notice.stdout
        assert "SHOP-1/TWO is ready; a human merges its pull request:" in ready_notice.stdout, ready_notice.stdout
        assert "Next: merge https://" in ready_notice.stdout, ready_notice.stdout
        assert "forge merge SHOP-1/TWO" not in ready_notice.stdout, ready_notice.stdout
        assert "Resolve the merge conflict." not in ready_notice.stdout, ready_notice.stdout

        # Plan read note 8: prove merge.py refuses `forge merge SHOP-1/TWO` when merge = "human".
        refused_merge = owner.forge("merge", "SHOP-1/TWO")
        assert refused_merge.returncode != 0
        assert 'merge = "human"' in refused_merge.stderr, refused_merge.stderr

        # After a head change on SHOP-1/TWO without re-closing, no stale Ready notice appears.
        two_tree = tmp_path / "vm-SHOP-1-TWO"
        vm.write("../vm-SHOP-1-TWO/extra.txt", "follow-up\n")
        subprocess.run(["git", "add", "extra.txt"], cwd=two_tree, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "Move PR head"], cwd=two_tree, check=True)
        subprocess.run(["git", "push", "-q", "origin", "task/SHOP-1-TWO"], cwd=two_tree, check=True)
        owner.git("fetch", "-q", "origin")

        # Reconnect to the VM, answer SHOP-1/ONE in its owning checkout, and verify progress resumes
        # and the old pre-PR question clears from the pushed branch state.
        answered = run_vm("work", "SHOP-1/ONE", "--note", "Use v2")
        assert answered.returncode == 0, answered.stdout + answered.stderr
        owner.git("fetch", "-q", "origin")
        cleared_state = json.loads(owner.git("show", "origin/task/SHOP-1-ONE:.factory/stories/SHOP-1/tasks/ONE.json"))
        assert "worker_question" not in cleared_state, cleared_state
        _wait_for(lambda: pr_one.is_file() and '"ready":' in json.loads(pr_one.read_text(encoding="utf-8")).get("body", ""),
                  timeout=45, detail=vm_log)

        # Owner's clone receives Ready for SHOP-1/ONE and no stale Ready for SHOP-1/TWO.
        second = owner.forge("next", "--wait", timeout=30)
        assert second.returncode == 0, second.stdout + second.stderr
        assert "SHOP-1/ONE is ready; a human merges its pull request:" in second.stdout, second.stdout
        assert "SHOP-1/TWO" not in second.stdout, second.stdout

        # VM-local failures remain available via `forge next --offline` on the VM.
        runner_state = vm_dir / ".git" / "forge" / "runner.json"
        saved = json.loads(runner_state.read_text(encoding="utf-8")) if runner_state.is_file() else {}
        saved.setdefault("failures", []).append("VM-local disk check failed.")
        runner_state.write_text(json.dumps(saved), encoding="utf-8")
        offline = run_vm("next", "--offline")
        assert offline.returncode == 0, offline.stdout + offline.stderr
        assert "VM-local disk check failed." in offline.stdout, offline.stdout
    finally:
        _stop_runner(vm_config)
