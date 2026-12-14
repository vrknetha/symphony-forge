from __future__ import annotations

STORY = "FORGE-NOMISS-1"
# Done-when 5: two independent clones against one real Git remote see the same shared stop,
# contend on an expiring refs/forge-recovery/<branch> claim, pick up expired claims, abort on
# a moved branch tip without reconciling, resume dependent work only after merge under the
# configured merge policy, and keep owner decisions with the original owner.

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import _end_left, _left
from test_close import env, finding, report  # noqa: F401 -- pytest fixture import
from test_land import _agent, land  # noqa: F401 -- pytest fixture import
from test_lanes_agents import make_work
from test_runner_moves_approved_work_to_merge import (  # noqa: F401 -- pytest fixture import
    TWO_PART_PLAN, _approve, _human_merge, _install_multi_gh, _runner_exited,
    _runner_log, _setup_two_part_story, _wait_for, runner_cleanup,
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices

pytestmark = pytest.mark.platform


def _patch_multi_gh(land) -> None:
    """Extend MULTI_GH so two independent clones share open-PR inventory and per-clone logins."""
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
    info = config_dir / "forge" / "runner.json"
    if not info.exists():
        return True
    try:
        pid = json.loads(info.read_text("utf-8")).get("pid")
    except (OSError, ValueError):
        return False
    if not pid:
        return True
    try:
        os.kill(pid, 0)
        return False
    except OSError:
        return True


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
    if pid:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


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
    body = pr["body"].replace("<!-- forge:end -->", marker + "<!-- forge:end -->", 1)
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
    runner_json.write_text(json.dumps({
        "stopped": [], "told": {},
        "runner_stops": {
            item: {
                "branch": branch, "head": head, "kind": "routine",
                "reason": "Forge needs to update this branch before it can continue.",
                "next_step": "Wait for Forge to retry.",
                "recipient_login": recipient_login, "retry_at": None,
            }
        },
    }), "utf-8")
    return item, branch, head


@pytest.mark.parametrize("case", [
    "contested_agent_merge",
    "human_merge_policy",
    "expired_claim_pickup",
    "moved_tip_prevents_publication",
    "owner_routing_keeps_decision",
])
def test_5_teammate_recovery(case, land, tmp_path, monkeypatch, claude_payload):
    remote = tmp_path / "remote.git"
    configs: list[Path] = []
    try:
        if case == "contested_agent_merge":
            item, branch, head = _seed_blocking_story_pr(land, tmp_path, monkeypatch, claude_payload,
                                                         merge_policy="agent")
            clone_b = _make_clone(remote, tmp_path / "clone-b")
            clone_c = _make_clone(remote, tmp_path / "clone-c")
            cfg_b, cfg_c = tmp_path / "cfg-b", tmp_path / "cfg-c"
            configs.extend([cfg_b, cfg_c])
            env_a = _clone_env(os.environ, tmp_path / "config", tmp_path / "home", login="alice")
            env_b_ro = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob")
            # Both teammates see the same shared stop on the old blocking PR.
            next_a = _run_forge(land.repo.bin, land.repo.path, env_a, "next")
            next_b = _run_forge(land.repo.bin, clone_b, env_b_ro, "next")
            assert next_a.returncode == 0, next_a.stdout + next_a.stderr
            assert next_b.returncode == 0, next_b.stdout + next_b.stderr
            stop_text = "Forge needs to update this branch before it can continue."
            assert stop_text in next_a.stdout, next_a.stdout
            assert stop_text in next_b.stdout, next_b.stdout
            # Launch two independent teammate runners concurrently against the real remote.
            env_b = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob", runner=True)
            env_c = _clone_env(os.environ, cfg_c, tmp_path / "home-c", login="carol", runner=True)
            assert _run_forge(land.repo.bin, clone_b, env_b, "lanes").returncode == 0
            assert _run_forge(land.repo.bin, clone_c, env_c, "lanes").returncode == 0

            def done():
                order_path = land.repo.bin / "merge-order.jsonl"
                if not order_path.exists():
                    return False
                merges = [json.loads(line) for line in order_path.read_text("utf-8").splitlines()]
                return (f"task/{STORY}-ONE" in merges and f"task/{STORY}-TWO" in merges
                        and _clone_runner_exited(cfg_b) and _clone_runner_exited(cfg_c))

            _wait_for(done, timeout=60,
                      detail=lambda: f"B:\n{_clone_log(clone_b)}\nC:\n{_clone_log(clone_c)}")
            merges = [json.loads(line) for line in (land.repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines()]
            assert merges == [f"task/{STORY}-ONE", f"task/{STORY}-TWO"], merges
            # Only one runner recovered ONE; claim ref is released after completion.
            rec_b = f"[{item}] Closing {item}." in _clone_log(clone_b)
            rec_c = f"[{item}] Closing {item}." in _clone_log(clone_c)
            assert rec_b ^ rec_c, f"Expected exactly one winner.\nB:\n{_clone_log(clone_b)}\nC:\n{_clone_log(clone_c)}"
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
            # Under merge = "human", ONE is Ready (not merged) and TWO has not started yet.
            assert not (land.repo.bin / f"merged-task-{STORY}-ONE").exists()
            assert not (tmp_path / f"clone-b-{STORY}-TWO").exists()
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
            # First seed an active unexpired claim -> Clone B must NOT recover ONE.
            active_oid = _push_claim_blob(
                clone_b, branch, head, datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            env_b = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob", runner=True)
            assert _run_forge(land.repo.bin, clone_b, env_b, "lanes").returncode == 0
            # Wait a couple passes; ONE must remain unmerged and the active claim untouched.
            _wait_for(lambda: (cfg_b / "forge" / "runner.json").exists(), timeout=15)
            _stop_clone_runner(cfg_b)
            assert not (land.repo.bin / f"merged-task-{STORY}-ONE").exists()
            current_claim = subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0]
            assert current_claim == active_oid
            # Now replace with an expired claim -> Clone B picks it up and merges ONE and TWO.
            _push_claim_blob(
                clone_b, branch, head, datetime.now(timezone.utc) - timedelta(minutes=10),
            )
            (cfg_b / "forge" / "runner.json").unlink(missing_ok=True)
            assert _run_forge(land.repo.bin, clone_b, env_b, "lanes").returncode == 0
            _wait_for(lambda: (land.repo.bin / f"merged-task-{STORY}-TWO").exists()
                      and _clone_runner_exited(cfg_b),
                      timeout=45, detail=lambda: _clone_log(clone_b))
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
            # Inject a hook in sitecustomize so right before Clone B's guarded atomic push,
            # Clone A pushes a newer commit to the real remote branch.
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
                      timeout=90, detail=lambda: _clone_log(clone_b))
            owner_sha = moved_marker.read_text("utf-8").strip()
            remote_sha = subprocess.run(
                ["git", "ls-remote", "--heads", str(remote), f"refs/heads/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.split()[0]
            assert remote_sha == owner_sha, "Guarded push must not overwrite the moved branch tip"
            assert "guarded recovery push was rejected" in _clone_log(clone_b).lower(), _clone_log(clone_b)
            assert not (land.repo.bin / f"merged-fix-{item}").exists()
            # Local checkout in Clone B is preserved (not reset or deleted).
            assert (tmp_path / f"clone-b-fix-{item}").exists()
            # No owner stop was recorded on Clone B.
            runner_json_b = clone_b / ".git" / "forge" / "runner.json"
            if runner_json_b.exists():
                assert item not in json.loads(runner_json_b.read_text("utf-8")).get("told", {})
            # Claim is released after abort.
            claim_refs = subprocess.run(
                ["git", "ls-remote", str(remote), f"refs/forge-recovery/{branch}"],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            assert claim_refs == "", claim_refs

        elif case == "owner_routing_keeps_decision":
            _install_multi_gh(land, tmp_path)
            _patch_multi_gh(land)
            _agent(land, 'merge = "human"\ntask_review_rounds = 1\n')
            notices = _install_notifier(land)
            # 1. Seed a fix with an owner question (recipient "Alice" -> matches "alice" case-insensitively).
            item_q, name_q = make_work(land.repo, "Owner question fix")
            branch_q = f"fix/{item_q}"
            tree_q = tmp_path / name_q
            assert land.repo.forge("work", item_q).returncode == 0
            assert land.repo.forge("close", item_q).returncode == 0
            head_q = land.repo.git("rev-parse", f"origin/{branch_q}")
            # Record a worker question on Clone A and park it.
            q_text = "Should this keep the old format?"
            codex_file = land.repo.path / ".git" / "forge" / "threads" / "fix" / f"{item_q}.json"
            codex_file.parent.mkdir(parents=True, exist_ok=True)
            codex_file.write_text(json.dumps({"question": q_text, "question_id": "q-owner-1"}), "utf-8")
            state_q = (tree_q / f".factory/fixes/{item_q}.json").read_text("utf-8")
            import hashlib
            sig_q = hashlib.sha256(json.dumps([head_q, state_q, q_text], sort_keys=True).encode()).hexdigest()
            runner_json_a = land.repo.path / ".git" / "forge" / "runner.json"
            runner_json_a.parent.mkdir(parents=True, exist_ok=True)
            runner_json_a.write_text(json.dumps({
                "stopped": [], "told": {item_q: sig_q},
                "runner_stops": {
                    item_q: {
                        "branch": branch_q, "head": head_q, "kind": "owner",
                        "reason": q_text, "next_step": f'forge work {item_q} --note "<answer>"',
                        "recipient_login": "Alice", "retry_at": None,
                        "question": {
                            "id": "q-owner-1", "text": q_text, "first_accepted_at": None,
                            "next_attempt_at": 0, "failed_attempts": 0, "retry_until": 9e12,
                        },
                    }
                },
            }), "utf-8")
            _publish_stop_on_pr(
                land.repo.bin, branch_q, head_q, kind="owner", reason=q_text,
                next_step=f'forge work {item_q} --note "<answer>"',
                recipient_login="Alice", question={"text": q_text, "accepted": False},
            )
            # 2. Also seed a routine-stopped fix that will hit a P0 review stop during Clone B's recovery.
            item_r, name_r = make_work(land.repo, "Routine to owner fix")
            branch_r = f"fix/{item_r}"
            assert land.repo.forge("work", item_r).returncode == 0
            assert land.repo.forge("close", item_r).returncode == 0
            head_r = land.repo.git("rev-parse", f"origin/{branch_r}")
            land.commit(land.repo.path, "main-p0.txt", "Main moved\n", "Advance main")
            land.repo.git("push", "-q", "origin", "main")
            _publish_stop_on_pr(land.repo.bin, branch_r, head_r, recipient_login="Alice")
            p0 = finding("P0", "Saving deletes user data", file="work-1.txt")
            land.reviews({"exit": 0, "report": report(p0)}, {"exit": 0, "report": report(p0)})

            # Clone B (bob) runs: must NOT claim item_q, must NOT deliver item_q,
            # and when item_r hits an owner review stop, must NOT notify bob or park a stop for bob.
            clone_b = _make_clone(remote, tmp_path / "clone-b")
            cfg_b = tmp_path / "cfg-b"
            configs.append(cfg_b)
            env_b = _clone_env(os.environ, cfg_b, tmp_path / "home-b", login="bob", runner=True)
            assert _run_forge(land.repo.bin, clone_b, env_b, "lanes").returncode == 0
            _wait_for(lambda: _clone_runner_exited(cfg_b), timeout=90, detail=lambda: _clone_log(clone_b))
            assert not (tmp_path / f"clone-b-fix-{item_q}").exists()
            runner_json_b = clone_b / ".git" / "forge" / "runner.json"
            if runner_json_b.exists():
                data_b = json.loads(runner_json_b.read_text("utf-8"))
                assert item_q not in data_b.get("told", {})
                assert item_r not in data_b.get("told", {})
            if os.name != "nt":
                bob_notices = [n for n in _notices(notices) if any(q_text in x or item_r in x for x in n)]
                assert bob_notices == [], bob_notices

            # Now Clone A (alice — case-insensitive match for "Alice") runs and receives her pending question!
            env_a = _clone_env(os.environ, tmp_path / "config", tmp_path / "home", login="alice", runner=True)
            assert _run_forge(land.repo.bin, land.repo.path, env_a, "lanes").returncode == 0
            configs.append(tmp_path / "config")
            def alice_got_question():
                saved = json.loads(runner_json_a.read_text("utf-8"))
                stop = saved.get("runner_stops", {}).get(item_q, {})
                if os.name == "nt":
                    return stop.get("recipient_login") == "Alice"
                return stop.get("question", {}).get("first_accepted_at") is not None

            _wait_for(alice_got_question, timeout=45, detail=lambda: _runner_log(land))
            saved_a = json.loads(runner_json_a.read_text("utf-8"))
            assert saved_a["runner_stops"][item_q]["recipient_login"] == "Alice"
            if os.name != "nt":
                alice_notices = [n for n in _notices(notices) if any(q_text in x for x in n)]
                assert len(alice_notices) >= 1, _notices(notices)
                assert saved_a["runner_stops"][item_q]["question"]["first_accepted_at"] is not None
    finally:
        for cfg in configs:
            _stop_clone_runner(cfg)
        _end_left(tmp_path)
