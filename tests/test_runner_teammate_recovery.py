from __future__ import annotations

STORY = "FORGE-NOMISS-1"
# Done-when 5: two independent clones against one real Git remote see the same shared stop,
# contend on an expiring refs/forge-recovery/<branch> claim (including when the originating
# clone comes back online), pick up expired claims, abort on a moved tip or lost remote claim
# without reconciling or losing local commits, surface non-contention claim push errors,
# filter unrelated remote branches through one shared PR inventory read, resume dependent work
# strictly after merge under the configured merge policy, and keep owner decisions with the
# original owner.

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import _end_left
from test_close import env, finding, report  # noqa: F401 -- pytest fixture import
from test_land import _agent, land  # noqa: F401 -- pytest fixture import
from test_lanes_agents import make_work
from test_runner_moves_approved_work_to_merge import (  # noqa: F401 -- pytest fixture import
    TWO_PART_PLAN, _approve, _human_merge, _install_multi_gh, _lock_is_free,
    _runner_exited, _runner_log, _setup_two_part_story, _wait_for, runner_cleanup,
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices

pytestmark = pytest.mark.platform


def _patch_multi_gh(land) -> None:
    """Extend MULTI_GH so independent clones share open-PR inventory and per-clone logins."""
    gh = land.repo.bin / "gh"
    source = gh.read_text("utf-8")
    hook = '''
import os as _os
if args[:2] == ["api", "user"] and "--jq" in args and ".login" in args:
    login = _os.environ.get("FAKE_GH_LOGIN", "alice")
    answer(login + "\\n")

if args[:2] == ["pr", "list"] and "--head" not in args:
    repo_heads = heads()
    rows = []
    for path in sorted(here.glob("pr-*.json")):
        data = json.loads(path.read_text("utf-8"))
        branch = data.get("headRefName", "")
        mf = merged_file(branch)
        state = "MERGED" if mf.exists() else data.get("state", "OPEN")
        if "--state" in args:
            wanted = args[args.index("--state") + 1].upper()
            if wanted != "ALL" and state != wanted:
                continue
        oid = mf.read_text("utf-8") if mf.exists() else repo_heads.get("refs/heads/" + branch, data.get("headRefOid", ""))
        rows.append({**data, "state": state, "headRefOid": oid, "isDraft": False,
                     "isCrossRepository": False, "url": data.get("url") or f"https://github.com/acme/client/pull/{data.get('number', 7)}"})
    answer(json.dumps(rows))

if args[:2] == ["pr", "list"] and "--head" in args:
    branch = args[args.index("--head") + 1]
    data = saved_pr(branch)
    if data:
        mf = merged_file(branch)
        state = "MERGED" if mf.exists() else data.get("state", "OPEN")
        oid = mf.read_text("utf-8") if mf.exists() else heads().get("refs/heads/" + branch, data.get("headRefOid", ""))
        answer(json.dumps([{**data, "state": state, "headRefOid": oid, "isDraft": False,
                            "isCrossRepository": False,
                            "url": data.get("url") or f"https://github.com/acme/client/pull/{data.get('number', 7)}"}]))

'''
    marker = 'if args[:2] == ["pr", "list"] and "--head" in args:'
    gh.write_text(source.replace(marker, hook + marker, 1), "utf-8")


def _clone_env(base_env: dict[str, str], config_dir: Path, home_dir: Path, *,
               login: str = "bob", runner: bool = False) -> dict[str, str]:
    config_dir.mkdir(parents=True, exist_ok=True)
    home_dir.mkdir(parents=True, exist_ok=True)
    env = {
        **base_env,
        "HOME": str(home_dir),
        "XDG_CONFIG_HOME": str(config_dir),
        "APPDATA": str(config_dir),
        "FAKE_GH_LOGIN": login,
        "FORGE_RUNNER_TICK": "0.05",
        "FORGE_RUNNER_PASS": "0.2",
        "FORGE_NETWORK_RETRY_WAIT": "0.05",
    }
    if runner:
        env.pop("FORGE_NO_RUNNER", None)
    else:
        env["FORGE_NO_RUNNER"] = "1"
    return env


def _make_clone(remote: Path, dest: Path) -> Path:
    subprocess.run(["git", "clone", "-q", str(remote), str(dest)], check=True)
    subprocess.run(["git", "config", "user.name", "Teammate"], cwd=dest, check=True)
    subprocess.run(["git", "config", "user.email", "teammate@example.com"], cwd=dest, check=True)
    return dest


def _run_forge(bin_dir: Path, cwd: Path, env: dict[str, str], *args: str,
               timeout: int = 90) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(bin_dir / "forge"), *args],
        cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
    )


def _clone_runner_exited(config_dir: Path) -> bool:
    """Platform-safe runner exit check using the runner's lock file (no os.kill probe)."""
    lock = config_dir / "forge" / "runner.lock"
    return lock.exists() and not (config_dir / "forge" / "runner.json").exists() and _lock_is_free(lock)


def _clone_log(clone: Path) -> str:
    path = clone / ".git" / "forge" / "runner.log"
    return path.read_text("utf-8", errors="replace") if path.exists() else ""


def _stop_clone_runner(config_dir: Path) -> None:
    info = config_dir / "forge" / "runner.json"
    if not info.exists():
        return
    try:
        pid = json.loads(info.read_text("utf-8")).get("pid")
    except (OSError, ValueError):
        return
    if not pid:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def _gh_calls(bin_dir: Path) -> list[list[str]]:
    path = bin_dir / "gh-calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def _publish_stop_on_pr(bin_dir: Path, branch: str, head: str, *,
                        kind: str = "routine",
                        reason: str = "Forge needs to update this branch before it can continue.",
                        next_step: str = "Wait for Forge to retry.",
                        recipient_login: str | None = "Alice",
                        question: dict | None = None) -> Path:
    pr_path = bin_dir / ("pr-" + branch.replace("/", "-") + ".json")
    pr = json.loads(pr_path.read_text("utf-8"))
    payload = {
        "head": head,
        "kind": kind,
        "reason": reason,
        "next_step": next_step,
        "recipient_login": recipient_login,
    }
    if question is not None:
        payload["question"] = question
    marker = f"<!-- forge:runner-stop {json.dumps(payload, ensure_ascii=True)} -->\n"
    body = re.sub(r"(?m)^<!-- forge:runner-stop \{[^\n]*\} -->\n", "", pr["body"])
    body = body.replace("<!-- forge:end -->", marker + "<!-- forge:end -->", 1)
    pr["body"] = body
    pr["headRefOid"] = head
    pr["isCrossRepository"] = False
    pr_path.write_text(json.dumps(pr), "utf-8")
    return pr_path


def _push_claim_blob(clone: Path, branch: str, head: str, expires_at: datetime,
                     token: str = "seeded-token") -> str:
    payload = json.dumps({
        "head": head,
        "token": token,
        "expires_at": expires_at.astimezone(timezone.utc).isoformat(),
    }, sort_keys=True) + "\n"
    oid = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        input=payload, text=True, cwd=clone, check=True, capture_output=True,
    ).stdout.strip()
    subprocess.run(
        ["git", "push", "-q", "--force", "origin", f"{oid}:refs/forge-recovery/{branch}"],
        cwd=clone, check=True, capture_output=True,
    )
    return oid


def _seed_unrelated_remote_prs(land, tmp_path: Path, count: int = 4) -> list[str]:
    """Seed remote-only open PRs with published owner stops (not routine stops) to verify inventory filtering.

    Before FORGE-ORPHAN-1, any remote-only open PR without a routine stop was ignored by the runner;
    now the runner resumes unstopped remote-only open PRs, while PRs with a published owner stop
    remain ineligible for automatic pickup and must still be filtered without per-branch --head reads.
    """
    branches = []
    for idx in range(count):
        slug = f"unrelated-remote-{idx}"
        branch = f"fix/{slug}"
        item, name = make_work(land.repo, f"Unrelated remote {idx}")
        assert item == slug
        tree = tmp_path / name
        land.commit(tree, f"u-{idx}.txt", f"work {idx}\n", f"Work {idx}")
        land.repo.git("push", "-q", "-u", "origin", branch, cwd=tree)
        head = land.repo.git("rev-parse", "HEAD", cwd=tree)
        stop = json.dumps({
            "head": head, "kind": "owner",
            "reason": f"{slug} waits for the owner.",
            "next_step": f"forge land {slug}",
            "recipient_login": "alice",
        })
        pr_path = land.repo.bin / f"pr-fix-{slug}.json"
        pr_path.write_text(json.dumps({
            "number": 50 + idx, "state": "OPEN",
            "body": f"<!-- forge:begin -->\n<!-- forge:runner-stop {stop} -->\n<!-- forge:end -->",
            "headRefName": branch, "baseRefName": "main", "headRefOid": head,
            "isCrossRepository": False, "url": f"https://github.com/acme/client/pull/{50 + idx}",
        }), "utf-8")
        land.repo.git("worktree", "remove", "--force", str(tree))
        land.repo.git("branch", "-D", branch)
        branches.append(branch)
    return branches


def _seed_blocking_story_pr(land, tmp_path, monkeypatch, claude_payload, *,
                            merge_policy: str = "agent",
                            recipient_login: str | None = "Alice") -> tuple[str, str, str]:
    _install_multi_gh(land, tmp_path)
    _patch_multi_gh(land)
    _agent(land, f'merge = "{merge_policy}"\n')
    old = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()
    monkeypatch.setenv("FORGE_NOW", old)
    plan = TWO_PART_PLAN.replace(
        "| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |",
        "| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | bob |",
    )
    folder = _setup_two_part_story(land, key=STORY, plan=plan)
    _approve(land, folder, plan, claude_payload, monkeypatch)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    item = f"{STORY}/ONE"
    branch = f"task/{STORY}-ONE"
    assert land.repo.forge("task", "start", item).returncode == 0
    assert land.repo.forge("work", item).returncode == 0
    assert land.repo.forge("close", item).returncode == 0
    monkeypatch.delenv("FORGE_NOW")
    head = land.repo.git("rev-parse", f"origin/{branch}")
    # Advance main so the blocking PR is genuinely behind default and cleanly mergeable.
    land.commit(land.repo.path, "main-advance.txt", "Main moved forward\n", "Advance main")
    land.repo.git("push", "-q", "origin", "main")
    _publish_stop_on_pr(land.repo.bin, branch, head, recipient_login=recipient_login)
    # Record matching routine stop locally in Clone A so Clone A's forge next also sees it.
    runner_json = land.repo.path / ".git" / "forge" / "runner.json"
    runner_json.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "branch": branch, "head": head, "kind": "routine",
        "reason": "Forge needs to update this branch before it can continue.",
        "next_step": "Wait for Forge to retry.",
        "recipient_login": recipient_login, "retry_at": None,
    }
    runner_json.write_text(json.dumps({
        "stopped": [], "told": {},
        "runner_stops": {item: record},
        "shared_stops": {item: record},
    }), "utf-8")
    return item, branch, head


@pytest.mark.parametrize("case", [
    "contested_agent_merge",
    "human_merge_policy",
    "expired_claim_pickup",
    "moved_tip_prevents_publication",
    "claim_loss_and_push_error",
    "owner_routing_keeps_decision",
])
def test_5_teammate_recovery(case, land, tmp_path, monkeypatch, claude_payload):
    remote = tmp_path / "remote.git"
    configs: list[Path] = []
    try:
        if case == "contested_agent_merge":
            item, branch, head = _seed_blocking_story_pr(land, tmp_path, monkeypatch, claude_payload,
                                                         merge_policy="agent")
            unrelated_branches = _seed_unrelated_remote_prs(land, tmp_path, count=4)
            clone_b = _make_clone(remote, tmp_path / "clone-b")
            clone_c = _make_clone(remote, tmp_path / "clone-c")
            cfg_a, cfg_b, cfg_c = tmp_path / "config", tmp_path / "cfg-b", tmp_path / "cfg-c"
            configs.extend([cfg_a, cfg_b, cfg_c])
            env_a_ro = _clone_env(os.environ, cfg_a, tmp_path / "home", login="alice")
            env_b_ro = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob")
            # Both teammates see the same shared stop on the old blocking PR.
            next_a = _run_forge(land.repo.bin, land.repo.path, env_a_ro, "next")
            next_b = _run_forge(land.repo.bin, clone_b, env_b_ro, "next")
            assert next_a.returncode == 0, next_a.stdout + next_a.stderr
            assert next_b.returncode == 0, next_b.stdout + next_b.stderr
            stop_text = "Forge needs to update this branch before it can continue."
            assert stop_text in next_a.stdout, next_a.stdout
            assert stop_text in next_b.stdout, next_b.stdout

            # Hold the claim winner inside land at two stages:
            # 1) Before advancing the branch (while claim points to `head`), proving BOTH Clone C
            #    and Clone A separately inspect the live claim and leave the branch untouched.
            # 2) After pushing the advanced tip (before merge, while claim points to the new tip),
            #    proving Clone A (with cached shared_stops at old `head`) still defers while
            #    Clone B owns the advanced tip.
            winner_ready = tmp_path / "winner-claimed"
            release_winner = tmp_path / "release-winner"
            advanced_ready = tmp_path / "winner-advanced"
            release_advanced = tmp_path / "release-advanced"
            claim_checks = tmp_path / "claim-checks.jsonl"
            shim = land.repo.bin / "sitecustomize.py"
            with shim.open("a", encoding="utf-8") as out:
                out.write(f"""
import json as _j_claim, subprocess as _sp_claim
_orig_run_claim = _sp_claim.run
def _track_claim_checks(cmd, *args, **kwargs):
    res = _orig_run_claim(cmd, *args, **kwargs)
    if (isinstance(cmd, (list, tuple)) and len(cmd) >= 4
            and _p.Path(str(cmd[0])).stem == "git" and cmd[1] == "ls-remote"
            and any("refs/forge-recovery/" in str(a) for a in cmd)):
        cwd = str(_p.Path(kwargs.get("cwd") or _o.getcwd()).resolve())
        with open({claim_checks.as_posix()!r}, "a", encoding="utf-8") as log:
            log.write(_j_claim.dumps({{"cwd": cwd, "cmd": [str(a) for a in cmd]}}) + "\\n")
    if (_o.environ.get("FORGE_RECOVERY_CLAIM") and _s.argv[1:3] == ["land", {item!r}]
            and isinstance(cmd, (list, tuple)) and len(cmd) >= 4
            and _p.Path(str(cmd[0])).stem == "git" and cmd[1] == "ls-remote"
            and "refs/forge-recovery/{branch}" in cmd
            and _p.Path({release_winner.as_posix()!r}).exists()
            and not _p.Path({advanced_ready.as_posix()!r}).exists()):
        _p.Path({advanced_ready.as_posix()!r}).write_text(
            (res.stdout.decode("utf-8", errors="replace") if isinstance(res.stdout, bytes) else res.stdout).strip(),
            encoding="utf-8")
        _deadline = _t.monotonic() + 60
        while not _p.Path({release_advanced.as_posix()!r}).exists() and _t.monotonic() < _deadline:
            _t.sleep(0.05)
    return res
_sp_claim.run = _track_claim_checks
if _o.environ.get("FORGE_RECOVERY_CLAIM") and _s.argv[1:3] == ["land", {item!r}]:
    _p.Path({winner_ready.as_posix()!r}).write_text(_o.environ["FORGE_RECOVERY_CLAIM"], encoding="utf-8")
    _deadline = _t.monotonic() + 60
    while not _p.Path({release_winner.as_posix()!r}).exists() and _t.monotonic() < _deadline:
        _t.sleep(0.05)
""")
            env_b = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob", runner=True)
            assert _run_forge(land.repo.bin, clone_b, env_b, "lanes").returncode == 0
            _wait_for(lambda: winner_ready.exists(), timeout=30, detail=lambda: _clone_log(clone_b))
            winner_claim = json.loads(winner_ready.read_text("utf-8"))
            live_oid = subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0]
            assert live_oid == winner_claim["blob_oid"]

            def _checks_for(clone_path: Path) -> int:
                if not claim_checks.exists():
                    return 0
                target = str(clone_path.resolve())
                return sum(
                    json.loads(line)["cwd"] == target
                    for line in claim_checks.read_text("utf-8").splitlines()
                    if line.strip()
                )

            # Now start BOTH Clone C (teammate) and Clone A (originating checkout with local worktree)
            # while Clone B holds the live claim on `head`.
            env_c = _clone_env(os.environ, cfg_c, tmp_path / "home-c", login="carol", runner=True)
            env_a = _clone_env(os.environ, cfg_a, tmp_path / "home", login="alice", runner=True)
            assert _run_forge(land.repo.bin, clone_c, env_c, "lanes").returncode == 0
            assert _run_forge(land.repo.bin, land.repo.path, env_a, "lanes").returncode == 0
            # Observe EACH contender's claim check separately while the live claim is held.
            _wait_for(
                lambda: _checks_for(clone_c) >= 2 and _checks_for(land.repo.path) >= 2,
                timeout=30,
                detail=lambda: (
                    f"checks A={_checks_for(land.repo.path)} C={_checks_for(clone_c)}\n"
                    f"A:\n{_runner_log(land)}\nC:\n{_clone_log(clone_c)}"
                ),
            )
            # While the live claim is held: neither contender recovered ONE, claim OID and branch tip
            # are untouched, and dependent TWO has not started.
            assert f"[{item}] Closing {item}." not in _clone_log(clone_c)
            assert f"[{item}] Closing {item}." not in _runner_log(land)
            assert subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0] == live_oid
            assert subprocess.run(
                ["git", "ls-remote", "--heads", str(remote), f"refs/heads/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0] == head
            assert not (tmp_path / f"clone-b-{STORY}-TWO").exists()

            # Stage 2: release Clone B to advance the branch and hold right before merge while
            # Clone B still owns the advanced tip; confirm Clone A (with cached stop at old head)
            # observes the live claim on the advanced tip and still does NOT run unclaimed recovery.
            release_winner.touch()
            _wait_for(lambda: advanced_ready.exists(), timeout=45, detail=lambda: _clone_log(clone_b))
            advanced_tip = subprocess.run(
                ["git", "ls-remote", "--heads", str(remote), f"refs/heads/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0]
            advanced_oid = subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0]
            assert advanced_tip != head and advanced_oid != live_oid
            checks_a_before_adv = _checks_for(land.repo.path)
            _wait_for(
                lambda: _checks_for(land.repo.path) >= checks_a_before_adv + 2,
                timeout=30,
                detail=lambda: f"checks A={_checks_for(land.repo.path)}\nA:\n{_runner_log(land)}",
            )
            assert f"[{item}] Closing {item}." not in _runner_log(land)
            assert subprocess.run(
                ["git", "ls-remote", "--heads", str(remote), f"refs/heads/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0] == advanced_tip
            assert subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0] == advanced_oid

            # Release Clone B so ONE merges and dependent TWO starts strictly after.
            release_advanced.touch()

            def done():
                order_path = land.repo.bin / "merge-order.jsonl"
                if not order_path.exists():
                    return False
                merges = [json.loads(line) for line in order_path.read_text("utf-8").splitlines()]
                return (f"task/{STORY}-ONE" in merges and f"task/{STORY}-TWO" in merges
                        and _clone_runner_exited(cfg_b))

            _wait_for(done, timeout=60,
                      detail=lambda: f"A:\n{_runner_log(land)}\nB:\n{_clone_log(clone_b)}\nC:\n{_clone_log(clone_c)}")
            merges = [json.loads(line) for line in (land.repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines()]
            assert merges == [f"task/{STORY}-ONE", f"task/{STORY}-TWO"], merges
            # Only Clone B recovered ONE; claim ref is released after completion.
            assert f"[{item}] Closing {item}." in _clone_log(clone_b)
            assert f"[{item}] Closing {item}." not in _clone_log(clone_c)
            assert f"[{item}] Closing {item}." not in _runner_log(land)
            # Strict Git ancestry proof: ONE's merge commit on main is an ancestor of TWO's start tag.
            one_merge = json.loads((land.repo.bin / f"pr-task-{STORY}-ONE.json").read_text("utf-8"))["mergeCommit"]["oid"]
            two_start = subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/tags/forge-start/task/{STORY}-TWO"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0]
            subprocess.run(["git", "fetch", "-q", "origin", "--tags"], cwd=clone_b, check=True)
            assert subprocess.run(
                ["git", "merge-base", "--is-ancestor", one_merge, two_start],
                cwd=clone_b,
            ).returncode == 0, "Dependent part TWO must start strictly after ONE merged into main"
            # Shared inventory filtering: unrelated remote PRs were never queried individually by --head.
            all_calls = _gh_calls(land.repo.bin)
            for unrelated in unrelated_branches:
                assert not any(
                    c[:2] == ["pr", "list"] and "--head" in c and c[c.index("--head") + 1] == unrelated
                    for c in all_calls
                ), f"Unrelated remote branch {unrelated} should not trigger individual pr list --head calls"
            claim_refs = subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            assert claim_refs == "", claim_refs

        elif case == "human_merge_policy":
            item, branch, head = _seed_blocking_story_pr(land, tmp_path, monkeypatch, claude_payload,
                                                         merge_policy="human")
            clone_b = _make_clone(remote, tmp_path / "clone-b")
            cfg_b = tmp_path / "cfg-b"
            configs.append(cfg_b)
            env_b = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob", runner=True)
            assert _run_forge(land.repo.bin, clone_b, env_b, "lanes").returncode == 0
            _wait_for(lambda: f"{item} is ready; a human merges" in _clone_log(clone_b),
                      timeout=45, detail=lambda: _clone_log(clone_b))
            # Wait for at least two runner scheduling passes (git fetch updates FETCH_HEAD) while ONE remains open.
            fetch_head = clone_b / ".git" / "FETCH_HEAD"
            passes = 0
            last_mtime = fetch_head.stat().st_mtime_ns if fetch_head.exists() else 0

            def two_passes():
                nonlocal passes, last_mtime
                if fetch_head.exists():
                    current = fetch_head.stat().st_mtime_ns
                    if current > last_mtime:
                        last_mtime = current
                        passes += 1
                return passes >= 2

            _wait_for(two_passes, timeout=20, detail=lambda: _clone_log(clone_b))
            # Under merge = "human", ONE stays Ready (not merged) and TWO has NOT started across passes.
            assert not (land.repo.bin / f"merged-task-{STORY}-ONE").exists()
            assert not (tmp_path / f"clone-b-{STORY}-TWO").exists()
            assert f"[task start {STORY}/TWO]" not in _clone_log(clone_b)
            # Claim is released once recovery finishes.
            claim_refs = subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            assert claim_refs == "", claim_refs
            # Human merges ONE -> dependent TWO resumes to Ready.
            _human_merge(land, tmp_path, branch)
            _wait_for(lambda: f"{STORY}/TWO is ready; a human merges" in _clone_log(clone_b),
                      timeout=45, detail=lambda: _clone_log(clone_b))

        elif case == "expired_claim_pickup":
            item, branch, head = _seed_blocking_story_pr(land, tmp_path, monkeypatch, claude_payload,
                                                         merge_policy="agent")
            clone_b = _make_clone(remote, tmp_path / "clone-b")
            cfg_b = tmp_path / "cfg-b"
            configs.append(cfg_b)
            # First seed an active unexpired claim -> Clone B must inspect the PR, observe the live
            # claim, leave it untouched, and NOT recover ONE.
            active_oid = _push_claim_blob(
                clone_b, branch, head, datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            head_reads_before = sum(
                c[:2] == ["pr", "list"] and "--head" in c and c[c.index("--head") + 1] == branch
                for c in _gh_calls(land.repo.bin)
            )
            env_b = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob", runner=True)
            assert _run_forge(land.repo.bin, clone_b, env_b, "lanes").returncode == 0
            # Wait until Clone B has actually inspected the candidate PR twice against the live claim.
            _wait_for(
                lambda: sum(
                    c[:2] == ["pr", "list"] and "--head" in c and c[c.index("--head") + 1] == branch
                    for c in _gh_calls(land.repo.bin)
                ) >= head_reads_before + 2,
                timeout=30, detail=lambda: _clone_log(clone_b),
            )
            assert f"[{item}] Closing {item}." not in _clone_log(clone_b)
            assert not (land.repo.bin / f"merged-task-{STORY}-ONE").exists()
            current_claim = subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0]
            assert current_claim == active_oid
            assert subprocess.run(
                ["git", "ls-remote", "--heads", str(remote), f"refs/heads/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0] == head
            # Now replace with an expired claim while Clone B is running -> Clone B picks it up
            # on the next pass, recovers and merges ONE and TWO, and releases the claim.
            _push_claim_blob(
                clone_b, branch, head, datetime.now(timezone.utc) - timedelta(minutes=10),
            )
            _wait_for(lambda: (land.repo.bin / f"merged-task-{STORY}-TWO").exists()
                      and _clone_runner_exited(cfg_b),
                      timeout=60, detail=lambda: _clone_log(clone_b))
            claim_refs = subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            assert claim_refs == "", claim_refs

        elif case == "moved_tip_prevents_publication":
            _install_multi_gh(land, tmp_path)
            _patch_multi_gh(land)
            _agent(land)
            item, name = make_work(land.repo, "Moved tip fix")
            branch = f"fix/{item}"
            tree_a = tmp_path / name
            assert land.repo.forge("work", item).returncode == 0
            assert land.repo.forge("close", item).returncode == 0
            head = land.repo.git("rev-parse", f"origin/{branch}")
            land.commit(land.repo.path, "main-moved.txt", "Main moved\n", "Advance main")
            land.repo.git("push", "-q", "origin", "main")
            _publish_stop_on_pr(land.repo.bin, branch, head)
            clone_b = _make_clone(remote, tmp_path / "clone-b")
            cfg_b = tmp_path / "cfg-b"
            configs.append(cfg_b)
            # Push a newer commit from Clone A right before Clone B's guarded atomic push.
            moved_marker = tmp_path / "moved-tip-sha"
            shim = land.repo.bin / "sitecustomize.py"
            with shim.open("a", encoding="utf-8") as out:
                out.write(f"""
if _o.environ.get("FORGE_RECOVERY_CLAIM") and _s.argv[1:3] == ["land", {item!r}]:
    import subprocess as _sp
    _orig_run = _sp.run
    def _push_race(cmd, *args, **kwargs):
        marker = _p.Path({moved_marker.as_posix()!r})
        if (isinstance(cmd, (list, tuple)) and len(cmd) >= 4
                and _p.Path(str(cmd[0])).stem == "git" and cmd[1] == "push"
                and any("refs/heads/{branch}:" in str(a) for a in cmd)
                and not marker.exists()):
            tree_a = _p.Path({tree_a.as_posix()!r})
            (tree_a / "owner-update.txt").write_text("Owner pushed a newer commit\\n", encoding="utf-8")
            _orig_run(["git", "add", "owner-update.txt"], cwd=tree_a, check=True)
            _orig_run(["git", "commit", "-q", "-m", "Owner update"], cwd=tree_a, check=True)
            _orig_run(["git", "push", "-q", "origin", {branch!r}], cwd=tree_a, check=True)
            new_sha = _orig_run(["git", "rev-parse", "HEAD"], cwd=tree_a, check=True,
                                capture_output=True, text=True).stdout.strip()
            marker.write_text(new_sha, encoding="utf-8")
        return _orig_run(cmd, *args, **kwargs)
    _sp.run = _push_race
""")
            env_b = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob", runner=True)
            assert _run_forge(land.repo.bin, clone_b, env_b, "lanes").returncode == 0
            _wait_for(lambda: moved_marker.exists() and _clone_runner_exited(cfg_b),
                      timeout=60, detail=lambda: _clone_log(clone_b))
            owner_sha = moved_marker.read_text("utf-8").strip()
            remote_sha = subprocess.run(
                ["git", "ls-remote", "--heads", str(remote), f"refs/heads/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0]
            assert remote_sha == owner_sha, "Guarded push must not overwrite the moved branch tip"
            log_b = _clone_log(clone_b)
            assert "guarded recovery push was rejected" in log_b.lower(), log_b
            assert "run forge next" in log_b.lower(), log_b
            assert not (land.repo.bin / f"merged-fix-{item}").exists()
            # Local recovered commit in Clone B is preserved (neither reset nor reconciled with owner_sha).
            worktree_b = tmp_path / f"clone-b-fix-{item}"
            assert worktree_b.exists()
            local_head = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=worktree_b, capture_output=True, text=True, check=True,
            ).stdout.strip()
            assert local_head not in (head, owner_sha), "Recovered commit must be preserved locally"
            assert (worktree_b / "main-moved.txt").is_file()
            assert not (worktree_b / "owner-update.txt").exists(), "Must skip push reconciliation"
            # Claim is released after abort.
            claim_refs = subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            assert claim_refs == "", claim_refs

        elif case == "claim_loss_and_push_error":
            # 1. Remote claim replaced right before merge (with unchanged branch commit) aborts merge.
            _install_multi_gh(land, tmp_path)
            _patch_multi_gh(land)
            _agent(land)
            item, _ = make_work(land.repo, "Lost claim merge fix")
            branch = f"fix/{item}"
            assert land.repo.forge("work", item).returncode == 0
            assert land.repo.forge("close", item).returncode == 0
            head = land.repo.git("rev-parse", f"origin/{branch}")
            land.commit(land.repo.path, "main-loss.txt", "Main moved\n", "Advance main")
            land.repo.git("push", "-q", "origin", "main")
            _publish_stop_on_pr(land.repo.bin, branch, head)
            clone_b = _make_clone(remote, tmp_path / "clone-b")
            cfg_b = tmp_path / "cfg-b"
            configs.append(cfg_b)
            hijack_marker = tmp_path / "hijacked-claim"
            shim = land.repo.bin / "sitecustomize.py"
            with shim.open("a", encoding="utf-8") as out:
                out.write(f"""
if _o.environ.get("FORGE_RECOVERY_CLAIM") and _s.argv[1:3] == ["land", {item!r}]:
    import subprocess as _sp
    _orig_run = _sp.run
    def _hijack_before_merge(cmd, *args, **kwargs):
        marker = _p.Path({hijack_marker.as_posix()!r})
        if (isinstance(cmd, (list, tuple)) and len(cmd) >= 4
                and _p.Path(str(cmd[0])).stem == "git" and cmd[1] == "ls-remote"
                and "refs/forge-recovery/{branch}" in cmd and not marker.exists()):
            # Simulate another runner replacing the claim ref on origin while checks ran.
            oid = _orig_run(["git", "hash-object", "-w", "--stdin"], input='{{"head":"x","token":"other","expires_at":"2099-01-01T00:00:00+00:00"}}\\n',
                            text=True, cwd={land.repo.path.as_posix()!r}, check=True, capture_output=True).stdout.strip()
            _orig_run(["git", "push", "-q", "--force", "origin", f"{{oid}}:refs/forge-recovery/{branch}"],
                      cwd={land.repo.path.as_posix()!r}, check=True, capture_output=True)
            marker.write_text(oid, encoding="utf-8")
        return _orig_run(cmd, *args, **kwargs)
    _sp.run = _hijack_before_merge
""")
            env_b = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob", runner=True)
            assert _run_forge(land.repo.bin, clone_b, env_b, "lanes").returncode == 0
            _wait_for(lambda: hijack_marker.exists() and _clone_runner_exited(cfg_b),
                      timeout=60, detail=lambda: _clone_log(clone_b))
            assert not (land.repo.bin / f"merged-fix-{item}").exists(), "Must not merge after losing remote claim"
            assert "claim was lost or replaced before merge" in _clone_log(clone_b).lower(), _clone_log(clone_b)
            # The other runner's replacement claim was NOT deleted on release.
            assert subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0] == hijack_marker.read_text("utf-8").strip()

            # 2. Operational claim-push failure (permission denied, not contention) is surfaced.
            item_p, _ = make_work(land.repo, "Perm fail fix")
            branch_p = f"fix/{item_p}"
            assert land.repo.forge("work", item_p).returncode == 0
            assert land.repo.forge("close", item_p).returncode == 0
            head_p = land.repo.git("rev-parse", f"origin/{branch_p}")
            land.commit(land.repo.path, "main-perm.txt", "Main moved again\n", "Advance main again")
            land.repo.git("push", "-q", "origin", "main")
            _publish_stop_on_pr(land.repo.bin, branch_p, head_p)
            # Install a real bare-repo pre-receive hook refusing refs/forge-recovery/ with permission denied.
            hook_path = remote / "hooks" / "pre-receive"
            hook_path.write_text(
                f"#!{sys.executable}\nimport sys\nfor line in sys.stdin:\n"
                f"    if 'refs/forge-recovery/{branch_p}' in line:\n"
                "        sys.stderr.write('remote: Permission denied to push recovery ref\\n')\n"
                "        sys.exit(1)\n",
                encoding="utf-8",
            )
            hook_path.chmod(0o755)
            clone_d = _make_clone(remote, tmp_path / "clone-d")
            cfg_d = tmp_path / "cfg-d"
            configs.append(cfg_d)
            env_d = _clone_env(os.environ, cfg_d, tmp_path / "home-d", login="dave", runner=True)
            assert _run_forge(land.repo.bin, clone_d, env_d, "lanes").returncode == 0
            _wait_for(
                lambda: (clone_d / ".git" / "forge" / "runner.json").exists()
                and any("could not claim" in msg.lower()
                        for msg in json.loads((clone_d / ".git" / "forge" / "runner.json").read_text("utf-8")).get("failures", [])),
                timeout=45, detail=lambda: _clone_log(clone_d),
            )
            failures = json.loads((clone_d / ".git" / "forge" / "runner.json").read_text("utf-8")).get("failures", [])
            assert any(f"Forge could not claim {item_p} for recovery." in f for f in failures), failures

        elif case == "owner_routing_keeps_decision":
            _install_multi_gh(land, tmp_path)
            _patch_multi_gh(land)
            _agent(land, 'merge = "human"\ntask_review_rounds = 1\n')
            notices = _install_notifier(land)
            def _isolate_work_file(tree: Path, slug: str) -> None:
                if (tree / "work-1.txt").is_file():
                    land.repo.git("mv", "work-1.txt", f"work-{slug}.txt", cwd=tree)
                    land.repo.git("commit", "-q", "--amend", "--no-edit", cwd=tree)

            # 1. Owner question with explicit recipient "Alice" (case-insensitive match with "alice").
            item_q, name_q = make_work(land.repo, "Owner question fix")
            branch_q = f"fix/{item_q}"
            tree_q = tmp_path / name_q
            assert land.repo.forge("work", item_q).returncode == 0
            _isolate_work_file(tree_q, item_q)
            assert land.repo.forge("close", item_q).returncode == 0
            head_q = land.repo.git("rev-parse", f"origin/{branch_q}")
            q_text = "Should this keep the old format?"
            codex_file = land.repo.path / ".git" / "forge" / "threads" / "fix" / f"{item_q}.json"
            codex_file.parent.mkdir(parents=True, exist_ok=True)
            codex_file.write_text(json.dumps({"question": q_text, "question_id": "q-owner-1"}), "utf-8")
            state_q = (tree_q / f".factory/fixes/{item_q}.json").read_text("utf-8")
            sig_q = hashlib.sha256(json.dumps([head_q, state_q, q_text], sort_keys=True).encode()).hexdigest()

            # 2. Owner question with UNKNOWN recipient (None) on originating Clone A.
            item_u, name_u = make_work(land.repo, "Unknown recipient fix")
            branch_u = f"fix/{item_u}"
            tree_u = tmp_path / name_u
            assert land.repo.forge("work", item_u).returncode == 0
            _isolate_work_file(tree_u, item_u)
            assert land.repo.forge("close", item_u).returncode == 0
            head_u = land.repo.git("rev-parse", f"origin/{branch_u}")
            u_text = "Should the unknown-owner fix keep the fallback?"
            codex_u = land.repo.path / ".git" / "forge" / "threads" / "fix" / f"{item_u}.json"
            codex_u.write_text(json.dumps({"question": u_text, "question_id": "q-unknown-1"}), "utf-8")
            state_u = (tree_u / f".factory/fixes/{item_u}.json").read_text("utf-8")
            sig_u = hashlib.sha256(json.dumps([head_u, state_u, u_text], sort_keys=True).encode()).hexdigest()

            runner_json_a = land.repo.path / ".git" / "forge" / "runner.json"
            runner_json_a.parent.mkdir(parents=True, exist_ok=True)
            runner_json_a.write_text(json.dumps({
                "stopped": [], "told": {item_q: sig_q, item_u: sig_u},
                "runner_stops": {
                    item_q: {
                        "branch": branch_q, "head": head_q, "kind": "owner",
                        "reason": q_text, "next_step": f'forge work {item_q} --note "<answer>"',
                        "recipient_login": "Alice", "retry_at": None,
                        "question": {
                            "id": "q-owner-1", "text": q_text, "first_accepted_at": None,
                            "next_attempt_at": 0, "failed_attempts": 0, "retry_until": 9e12,
                        },
                    },
                    item_u: {
                        "branch": branch_u, "head": head_u, "kind": "owner",
                        "reason": u_text, "next_step": f'forge work {item_u} --note "<answer>"',
                        "recipient_login": None, "retry_at": None,
                        "question": {
                            "id": "q-unknown-1", "text": u_text, "first_accepted_at": None,
                            "next_attempt_at": 0, "failed_attempts": 0, "retry_until": 9e12,
                        },
                    },
                },
            }), "utf-8")
            _publish_stop_on_pr(
                land.repo.bin, branch_q, head_q, kind="owner", reason=q_text,
                next_step=f'forge work {item_q} --note "<answer>"',
                recipient_login="Alice", question={"text": q_text, "accepted": False},
            )
            _publish_stop_on_pr(
                land.repo.bin, branch_u, head_u, kind="owner", reason=u_text,
                next_step=f'forge work {item_u} --note "<answer>"',
                recipient_login=None, question={"text": u_text, "accepted": False},
            )

            # 3. Routine-stopped fix (recipient "Alice") that hits a P0 review-loop stop during Bob's recovery.
            item_r, name_r = make_work(land.repo, "Routine to owner fix")
            branch_r = f"fix/{item_r}"
            tree_r = tmp_path / name_r
            assert land.repo.forge("work", item_r).returncode == 0
            _isolate_work_file(tree_r, item_r)
            assert land.repo.forge("close", item_r).returncode == 0
            land.commit(tree_r, "unreviewed.txt", "Needs fresh review\n", "Add unreviewed change")
            land.repo.git("push", "-q", "origin", branch_r, cwd=tree_r)
            head_r = land.repo.git("rev-parse", f"origin/{branch_r}")

            # 4. Routine-stopped fix with UNKNOWN recipient (None) where Bob ALREADY has a local
            # checkout before recovery (proving a pre-existing local checkout does not grant ownership).
            item_lu, name_lu = make_work(land.repo, "Local unknown owner fix")
            branch_lu = f"fix/{item_lu}"
            tree_lu = tmp_path / name_lu
            assert land.repo.forge("work", item_lu).returncode == 0
            _isolate_work_file(tree_lu, item_lu)
            assert land.repo.forge("close", item_lu).returncode == 0
            land.commit(tree_lu, "unreviewed-lu.txt", "Needs fresh review too\n", "Add unreviewed change")
            land.repo.git("push", "-q", "origin", branch_lu, cwd=tree_lu)
            head_lu = land.repo.git("rev-parse", f"origin/{branch_lu}")

            land.commit(land.repo.path, "main-p0.txt", "Main moved\n", "Advance main")
            land.repo.git("push", "-q", "origin", "main")
            _publish_stop_on_pr(land.repo.bin, branch_r, head_r, recipient_login="Alice")
            _publish_stop_on_pr(land.repo.bin, branch_lu, head_lu, recipient_login=None)
            p0 = finding("P0", "Saving deletes user data", file="unreviewed.txt")
            land.reviews(*([{"exit": 0, "report": report(p0)}] * 6))

            # Clone B (bob) runs with a pre-existing local checkout of item_lu: must NOT claim
            # item_q or item_u; recovers item_r and item_lu which hit review-loop stops; must
            # publish both owner stops to their PRs without notifying bob or parking them locally.
            clone_b = _make_clone(remote, tmp_path / "clone-b")
            pre_tree_lu = tmp_path / f"clone-b-fix-{item_lu}"
            subprocess.run(
                ["git", "worktree", "add", "-q", "--track", "-b", branch_lu, str(pre_tree_lu), f"origin/{branch_lu}"],
                cwd=clone_b, check=True,
            )
            cfg_b = tmp_path / "cfg-b"
            configs.append(cfg_b)
            env_b = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob", runner=True)
            assert _run_forge(land.repo.bin, clone_b, env_b, "lanes").returncode == 0
            _wait_for(lambda: _clone_runner_exited(cfg_b), timeout=90, detail=lambda: _clone_log(clone_b))
            log_b = _clone_log(clone_b)
            assert not (tmp_path / f"clone-b-fix-{item_q}").exists()
            assert not (tmp_path / f"clone-b-fix-{item_u}").exists()
            assert pre_tree_lu.exists(), "Pre-existing local checkout on teammate clone must be kept"
            # Prove both item_r and item_lu genuinely hit the injected P0 review-loop stop.
            assert f"Stopped: {item_r} needs you." in log_b or "reached the round limit" in log_b, log_b
            assert f"Stopped: {item_lu} needs you." in log_b, log_b
            # Verify PR bodies carry the newly raised owner stops with preserved recipients.
            pr_r = json.loads((land.repo.bin / f"pr-fix-{item_r}.json").read_text("utf-8"))
            stop_match = re.search(r"<!-- forge:runner-stop (\{[^\n]*\}) -->\n", pr_r["body"])
            assert stop_match is not None, pr_r["body"]
            shared_r = json.loads(stop_match[1])
            assert shared_r["kind"] == "owner", shared_r
            assert shared_r["recipient_login"] == "Alice", shared_r
            assert shared_r.get("question") and shared_r["question"]["accepted"] is False, shared_r
            pr_lu = json.loads((land.repo.bin / f"pr-fix-{item_lu}.json").read_text("utf-8"))
            stop_match_lu = re.search(r"<!-- forge:runner-stop (\{[^\n]*\}) -->\n", pr_lu["body"])
            assert stop_match_lu is not None, pr_lu["body"]
            shared_lu = json.loads(stop_match_lu[1])
            assert shared_lu["kind"] == "owner", shared_lu
            assert shared_lu["recipient_login"] is None, shared_lu
            assert shared_lu.get("question") and shared_lu["question"]["accepted"] is False, shared_lu
            # Bob has NO local owner stop and received ZERO notices for item_q, item_u, item_r, or item_lu.
            runner_json_b = clone_b / ".git" / "forge" / "runner.json"
            if runner_json_b.exists():
                data_b = json.loads(runner_json_b.read_text("utf-8"))
                for other in (item_q, item_u, item_r, item_lu):
                    assert other not in data_b.get("told", {}), data_b
            if os.name != "nt":
                bob_notices = [n for n in _notices(notices)
                               if any(x in " ".join(n) for x in (q_text, u_text, item_r, item_lu))]
                assert bob_notices == [], bob_notices

            # Verify through Alice's CLI (Clone A) that Alice sees AND can act on item_r's pending decision.
            env_a_ro = _clone_env(os.environ, tmp_path / "config", tmp_path / "home", login="alice")
            next_a = _run_forge(land.repo.bin, land.repo.path, env_a_ro, "next")
            assert next_a.returncode == 0, next_a.stdout + next_a.stderr
            assert f"forge close {item_r} --resolve" in next_a.stdout, next_a.stdout
            assert "Desktop notice pending." in next_a.stdout, next_a.stdout
            from test_close import answer_stop
            answer_stop(land.repo, item_r, "accept")
            resolved = _run_forge(
                land.repo.bin, land.repo.path, env_a_ro,
                "close", item_r, "--resolve", "accept", "--reason", "Owner accepts after review",
            )
            assert resolved.returncode == 0, resolved.stdout + resolved.stderr
            assert "Recorded the human's choice." in resolved.stdout, resolved.stdout

            # Now Clone A's runner (alice — case-insensitive match for "Alice", and originating checkout
            # for unknown recipient item_u) delivers BOTH owner questions to Alice.
            env_a = _clone_env(os.environ, tmp_path / "config", tmp_path / "home", login="alice", runner=True)
            assert _run_forge(land.repo.bin, land.repo.path, env_a, "lanes").returncode == 0
            configs.append(tmp_path / "config")

            def alice_got_questions():
                saved = json.loads(runner_json_a.read_text("utf-8"))
                stops_a = saved.get("runner_stops", {})
                if item_q not in stops_a or item_u not in stops_a:
                    return False
                if os.name == "nt":
                    return (stops_a[item_q]["question"]["failed_attempts"] >= 1
                            and stops_a[item_u]["question"]["failed_attempts"] >= 1)
                return (stops_a[item_q]["question"]["first_accepted_at"] is not None
                        and stops_a[item_u]["question"]["first_accepted_at"] is not None)

            _wait_for(alice_got_questions, timeout=45, detail=lambda: _runner_log(land))
            saved_a = json.loads(runner_json_a.read_text("utf-8"))
            assert saved_a["runner_stops"][item_q]["recipient_login"] == "Alice"
            assert saved_a["runner_stops"][item_u]["recipient_login"] is None
            if os.name != "nt":
                all_notices = [" ".join(n) for n in _notices(notices)]
                assert any(q_text in n for n in all_notices), all_notices
                assert any(u_text in n for n in all_notices), all_notices
    finally:
        for gate in ("release-winner", "release-advanced"):
            (tmp_path / gate).touch()
        for cfg in configs:
            _stop_clone_runner(cfg)
        _end_left(tmp_path)
