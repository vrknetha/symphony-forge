"""Prove no-waiter restart recovery across all unfinished work and guide delivery on setup/adoption."""
from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from test_close import env  # noqa: F401 -- pytest fixture import
from test_land import _agent, land  # noqa: F401 -- pytest fixture import
from test_lanes_agents import make_work
from test_live_adopt import ANSWERS as ADOPT_ANSWERS, _live_app
from test_runner_moves_approved_work_to_merge import (  # noqa: F401 -- pytest fixture import
    _install_multi_gh,
    _install_process_tracker,
    _lock_is_free,
    _runner_exited,
    _runner_lock,
    _runner_log,
    _wait_for,
    runner_cleanup,
)
from test_runner_plans_a_story_to_approval import _process_running, _runner_pids
from test_runner_recovers_by_itself import _legacy_park
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices
from test_runner_teammate_recovery import (
    _clone_env,
    _make_clone,
    _patch_multi_gh,
    _publish_stop_on_pr,
    _run_forge,
)
from test_runner_wait_for_stop import assert_unfinished_work_guide
from test_story import DOC, approved_constitution

STORY = "FORGE-NOMISS-1"
pytestmark = pytest.mark.platform


def _install_commit_only_claim_hook(remote: Path, log_path: Path) -> None:
    """Reject non-commit objects pushed to refs/forge-recovery/* (mimics GitHub commit_refs_rules)."""
    script = remote / "hooks" / "pre-receive.py"
    script.write_text(
        "import json, pathlib, subprocess, sys\n"
        f"log = pathlib.Path({json.dumps(log_path.as_posix())})\n"
        "for line in sys.stdin:\n"
        "    old, new, ref = line.strip().split()\n"
        "    if not ref.startswith('refs/forge-recovery/'):\n"
        "        continue\n"
        "    if set(new) == {'0'}:\n"
        "        continue\n"
        "    kind = subprocess.check_output(['git', 'cat-file', '-t', new], text=True).strip()\n"
        "    with log.open('a', encoding='utf-8') as out:\n"
        "        out.write(json.dumps({'ref': ref, 'type': kind, 'oid': new}) + '\\n')\n"
        "    if kind != 'commit':\n"
        "        sys.stderr.write(f'remote: fatal error in commit_refs_rules: {ref} points to {kind}\\n')\n"
        "        sys.exit(1)\n",
        encoding="utf-8",
    )
    hook = remote / "hooks" / "pre-receive"
    hook.write_text(
        "#!/bin/sh\n"
        f"exec {shlex.quote(Path(sys.executable).as_posix())} {shlex.quote(script.as_posix())}\n",
        encoding="utf-8",
    )
    hook.chmod(0o755)


def _stop_runner(tmp_path: Path) -> None:
    pids = set(_runner_pids(tmp_path))
    state = tmp_path / "config" / "forge" / "runner.json"
    if state.is_file():
        pid = json.loads(state.read_text(encoding="utf-8")).get("pid")
        if isinstance(pid, int):
            pids.add(pid)
    for pid in pids:
        if _process_running(pid):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    _wait_for(lambda: _lock_is_free(_runner_lock(tmp_path)), timeout=30)
    state.unlink(missing_ok=True)


# Done-when 4 & Plan read note 8: one CLI scenario with a real Git remote and controllable clock
# seeds old work, a remote-only item with a recoverable stop on an open PR (claimed with a Git
# commit object), a stale Forge pin, and an unanswered owner question, fails the first notice,
# restarts the runner without forge next --wait, and verifies recovery or delivery for every item.
def test_4_runner_restarts_without_waiter_and_recovers_every_seeded_item(land, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("FAKE_GH_LOGIN", "alice")
    _agent(land, 'merge = "agent"\ncold_read_rounds = 2\n')
    _install_multi_gh(land, tmp_path)
    _patch_multi_gh(land)
    _install_process_tracker(land, tmp_path)
    notice_log = _install_notifier(land)

    remote = tmp_path / "remote.git"
    claim_log = tmp_path / "claim-pushes.jsonl"
    _install_commit_only_claim_hook(remote, claim_log)

    # Install a controllable wall-clock offset for the runner's notice retry schedule.
    offset_file = tmp_path / "clock-offset.txt"
    offset_file.write_text("0", encoding="utf-8")
    with (land.repo.bin / "sitecustomize.py").open("a", encoding="utf-8") as startup:
        startup.write(f"""
import pathlib as _clk_p, time as _clk_t
_clk_orig_time = _clk_t.time
_clk_offset_file = _clk_p.Path({json.dumps(offset_file.as_posix())})
def _clk_time():
    try:
        delta = float(_clk_offset_file.read_text(encoding="utf-8").strip() or "0")
    except OSError:
        delta = 0.0
    return _clk_orig_time() + delta
_clk_t.time = _clk_time
""")

    # 1. Seed a stale Forge pin: commit an older pin on main, branch stale-pin-fix from it,
    #    then restore the current pin on main so merging origin/main refreshes forge.toml cleanly.
    current_toml = (land.repo.path / "forge.toml").read_text(encoding="utf-8")
    older_toml, edits = re.subn(r'^version = ".*"$', 'version = "v1.0.0"', current_toml, count=1, flags=re.M)
    assert edits == 1
    land.commit(land.repo.path, "forge.toml", older_toml, "Pin older Forge release")
    stale_base = land.repo.git("rev-parse", "HEAD")
    stale_item = "stale-pin-fix"
    stale_branch = f"fix/{stale_item}"
    stale_tree = tmp_path / f"repo-fix-{stale_item}"
    land.repo.git("worktree", "add", "-q", "-b", stale_branch, str(stale_tree), stale_base)
    land.commit(
        stale_tree,
        f".factory/fixes/{stale_item}.json",
        json.dumps({
            "branch": stale_branch,
            "status": "started",
            "why": "Refresh a stale pin",
            "done_when": "The stale pin is refreshed and merged",
            "kind": "mechanical",
            "scope": ["stale-pin.txt"],
            "steps": [{"step": "start", "at": "2026-11-01T00:00:00+00:00"}],
        }),
        "Start stale-pin-fix",
    )
    land.repo.git("push", "-q", "-u", "origin", stale_branch, cwd=stale_tree)
    land.commit(land.repo.path, "forge.toml", current_toml, "Upgrade default branch pin")
    land.repo.git("push", "-q", "origin", "main")

    # 2. Seed old work (8+ days old) with a legacy automatic park.
    monkeypatch.setenv("FORGE_NOW", "2026-11-01T00:00:00+00:00")
    old_item, old_name = make_work(land.repo, "Old work fix")
    old_tree = tmp_path / old_name
    # Declare disjoint scopes so file-queue ordering lets seeded unrelated fixes run independently.
    old_record = old_tree / f".factory/fixes/{old_item}.json"
    old_record.write_text(json.dumps({**json.loads(old_record.read_text("utf-8")), "scope": [f"{old_item}.txt"]}), "utf-8")
    land.repo.git("commit", "-qam", "Record old-work-fix scope", cwd=old_tree)
    land.repo.git("push", "-q", "-u", "origin", f"fix/{old_item}", cwd=old_tree)
    _legacy_park(land, old_item, old_tree, "The default branch moved and checks need a new run after merging.")

    # 3. Seed a remote-only item with a recoverable stop on an open Forge pull request.
    peer_path = _make_clone(remote, tmp_path / "peer-clone")
    peer_env = _clone_env(os.environ, tmp_path / "peer-cfg", tmp_path / "peer-home", login="bob", runner=False)
    peer_env["FORGE_NOW"] = "2026-11-01T00:00:00+00:00"
    remote_item = "remote-fix"
    remote_branch = f"fix/{remote_item}"
    assert _run_forge(
        land.repo.bin, peer_path, peer_env,
        "fix", "start", "Recover remote work", "--done", "Remote work is recovered and merged",
        "--slug", remote_item,
    ).returncode == 0
    remote_tree = peer_path.parent / f"{peer_path.name}-fix-{remote_item}"
    remote_record = remote_tree / f".factory/fixes/{remote_item}.json"
    remote_record.write_text(json.dumps({**json.loads(remote_record.read_text("utf-8")), "scope": [f"{remote_item}.txt"]}), "utf-8")
    assert _run_forge(land.repo.bin, peer_path, peer_env, "work", remote_item).returncode == 0
    assert _run_forge(land.repo.bin, peer_path, peer_env, "close", remote_item).returncode == 0
    remote_head = land.repo.git("ls-remote", "--heads", "origin", f"refs/heads/{remote_branch}").split()[0]
    _publish_stop_on_pr(land.repo.bin, remote_branch, remote_head, recipient_login="bob")

    # Advance main so old_item and remote_item both need a clean default-branch merge.
    monkeypatch.setenv("FORGE_NOW", "2026-11-10T00:00:00+00:00")
    land.commit(land.repo.path, "main-update.txt", "Default branch moved\n", "Advance default branch")
    main_head = land.repo.git("rev-parse", "HEAD")
    land.repo.git("push", "-q", "origin", "main")
    land.repo.git("fetch", "-q", "origin")

    # 4. Seed an unanswered owner question (cold-read blocking question on story ASK).
    approved_constitution(land.repo)
    assert land.repo.forge("story", "new", "ASK", "Protect checkout totals").returncode == 0
    ask_tree = tmp_path / "repo-story-ASK"
    plan = DOC.replace(
        next(line for line in DOC.splitlines() if line.startswith("Design:")),
        "Design: none (existing checkout)",
    )
    land.commit(ask_tree, "plans/ASK.md", plan)
    land.commit(ask_tree, "plans/ASK.read.md", """---
round: 2
passed: no
---

## Round 1

1. Blocking: Retries drop tax lines.
   Gain 4, Work 1, Harm 5
   Disposition: keep Keep tax lines.

## Round 2

2. Blocking: Retries duplicate the shipping charge.
   Gain 4, Work 1, Harm 5
""")
    land.repo.git("push", "-q", "origin", "story/ASK", cwd=ask_tree)
    ask_pr = land.repo.bin / "pr-story-ASK.json"
    ask_pr.write_text(json.dumps({
        "number": 21,
        "state": "OPEN",
        "headRefName": "story/ASK",
        "headRefOid": land.repo.git("rev-parse", "HEAD", cwd=ask_tree),
        "body": "<!-- forge:begin -->\n<!-- forge:end -->",
    }), encoding="utf-8")

    # Make the first desktop notice for ASK fail (on non-Windows where exit code determines acceptance).
    question = "Retries duplicate the shipping charge"
    fail_once_flag = tmp_path / "fail-first-notice"
    if os.name != "nt":
        fail_once_flag.write_text("fail", encoding="utf-8")
        notifier_name = "osascript" if sys.platform == "darwin" else "notify-send"
        notifier_path = land.repo.bin / notifier_name
        original_notifier = notifier_path.read_text(encoding="utf-8")
        notifier_path.write_text(
            original_notifier + (
                f"\nflag = pathlib.Path({json.dumps(fail_once_flag.as_posix())})\n"
                f"if flag.exists() and {question!r} in ' '.join(sys.argv[1:]):\n"
                "    flag.unlink()\n"
                "    sys.exit(1)\n"
            ),
            encoding="utf-8",
        )

    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.2")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0.05")

    # Run 1: start the runner with NO forge next --wait process.
    with monkeypatch.context() as run1:
        run1.delenv("FORGE_NO_RUNNER")
        assert land.repo.forge("lanes").returncode == 0

    merged_old = land.repo.bin / f"merged-fix-{old_item}"
    merged_stale = land.repo.bin / f"merged-fix-{stale_item}"
    merged_remote = land.repo.bin / f"merged-fix-{remote_item}"

    def first_pass_ready() -> bool:
        if not (merged_old.exists() and merged_stale.exists() and merged_remote.exists()):
            return False
        if os.name == "nt":
            return _runner_exited(tmp_path)
        return not fail_once_flag.exists() and any(question in " ".join(entry) for entry in _notices(notice_log))

    def first_pass_detail() -> str:
        return (
            f"merged_old={merged_old.exists()} merged_stale={merged_stale.exists()} "
            f"merged_remote={merged_remote.exists()} fail_flag={fail_once_flag.exists()} "
            f"notices={_notices(notice_log)}\n{_runner_log(land)}"
        )

    try:
        _wait_for(first_pass_ready, timeout=60, detail=first_pass_detail)
    except Exception:
        _stop_runner(tmp_path)
        raise

    # Every seeded recovery item merged cleanly, including the refreshed stale pin and remote-only item.
    for merged in (merged_old, merged_stale, merged_remote):
        assert main_head in land.repo.git("rev-list", merged.read_text("utf-8")).splitlines(), merged
    assert land.repo.git("show", f"{merged_stale.read_text('utf-8')}:forge.toml") == current_toml.rstrip("\n")

    # Plan read note 8: every recovery claim pushed to refs/forge-recovery/* was a Git commit object.
    claim_pushes = [json.loads(line) for line in claim_log.read_text("utf-8").splitlines() if line.strip()]
    assert any(entry["ref"] == f"refs/forge-recovery/{remote_branch}" for entry in claim_pushes), claim_pushes
    assert all(entry["type"] == "commit" for entry in claim_pushes), claim_pushes
    _wait_for(
        lambda: land.repo.git("ls-remote", "origin", f"refs/forge-recovery/{remote_branch}") == "",
        timeout=30,
        detail=lambda: _runner_log(land),
    )

    def ask_board_status() -> list[bool]:
        board = land.repo.forge("board", "--json")
        assert board.returncode == 0, board.stderr
        return [
            entry["question_accepted"]
            for entry in json.loads(board.stdout)["team"]["needs_you"]
            if question in entry.get("question", "")
        ]

    def peer_ask_board_status() -> list[bool]:
        subprocess.run(["git", "fetch", "-q", "origin"], cwd=peer_path, env=peer_env, check=True)
        board = _run_forge(land.repo.bin, peer_path, peer_env, "board", "--json")
        assert board.returncode == 0, board.stderr
        return [
            entry["question_accepted"]
            for entry in json.loads(board.stdout)["team"]["needs_you"]
            if question in entry.get("question", "")
        ]

    if os.name == "nt":
        assert ask_board_status() == [False]
        assert peer_ask_board_status() == [False]
        return

    # Before restart, the failed first notice leaves the question visible and pending for owner and teammate.
    peer_env["FORGE_NOW"] = "2026-11-10T00:00:00+00:00"
    report_before = land.repo.forge("next")
    assert report_before.returncode == 0, report_before.stderr
    assert question in report_before.stdout and "Desktop notice pending." in report_before.stdout, report_before.stdout
    assert ask_board_status() == [False]
    assert peer_ask_board_status() == [False]

    # Restart the runner without any forge next --wait process after advancing the controllable clock.
    _stop_runner(tmp_path)
    offset_file.write_text("65", encoding="utf-8")
    peer_env["FORGE_NOW"] = "2026-11-10T00:02:00+00:00"
    with monkeypatch.context() as run2:
        run2.delenv("FORGE_NO_RUNNER")
        assert land.repo.forge("lanes").returncode == 0

    _wait_for(
        lambda: sum(question in " ".join(entry) for entry in _notices(notice_log)) >= 2
        and _runner_exited(tmp_path),
        timeout=60,
        detail=lambda: _runner_log(land),
    )

    # After restart, the owner question is delivered and teammates see published acceptance through the board.
    assert ask_board_status() == [True]
    assert peer_ask_board_status() == [True]
    report_after = land.repo.forge("next")
    assert report_after.returncode == 0, report_after.stderr
    assert question in report_after.stdout and "Desktop notice pending." not in report_after.stdout, report_after.stdout


# Done-when 6: setup (forge init) and adoption install the updated coordinator guide explaining
# stops, owner questions, retry pacing, teammate recovery, and human merge rules.
def test_6_setup_and_adoption_install_stops_questions_and_teammate_recovery_guide(repo, gh, tmp_path):
    gh.respond("api", stdout="{}")
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    gh.respond("pr", "list", stdout="[]")

    # Fresh client setup via forge init.
    client, remote = tmp_path / "fresh-client", tmp_path / "fresh-client.git"
    repo.git("init", "-q", "--bare", "-b", "main", str(remote))
    repo.git("init", "-q", "-b", "main", str(client))
    fresh = repo.at(client)
    fresh.git("remote", "add", "origin", str(remote))
    initialized = fresh.forge("init", "--actions", "yes")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    for family in ("claude", "codex"):
        assert_unfinished_work_guide((fresh.path / f".{family}/skills/forge/SKILL.md").read_text(encoding="utf-8"))

    # Existing app adoption via forge init on a repo with history.
    _live_app(repo)
    adopted = repo.forge("init", *ADOPT_ANSWERS)
    assert adopted.returncode == 0, adopted.stdout + adopted.stderr
    for family in ("claude", "codex"):
        assert_unfinished_work_guide(repo.git("show", f"fix/adopt-forge:.{family}/skills/forge/SKILL.md"))
