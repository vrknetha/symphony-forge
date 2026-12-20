"""Remote SSH box cleanup, recovery sweep, Antigravity review copy cleanup, and 5 GiB disk guard.

Test audit:
- Protects that remote SSH box rounds remove their run directory, linked worktree, and temporary
  branch after verified collection or discard (while preserving dirty builds), clean partial
  artifacts on failed preparation, remove Antigravity's temporary review copy in a finally block,
  sweep only safe completed/abandoned artifacts and orphaned Antigravity review dirs on readiness,
  and fall back locally when free disk is below 5 GiB.
- Regressions include leaking run dirs or temp branches after clean builds/reviews/reads/plans,
  deleting dirty build worktrees needed for recovery, leaving partial dirs after failed setup,
  leaking Antigravity review copies, sweeping active or uncollected build/plan runs, or dispatching
  to an SSH box below the 5 GiB free-disk floor.
- New test file; closest existing test is `tests/test_ssh_build_round.py`, which checks build
  transport and commit return but does not assert cleanup of remote runs, dirty build preservation,
  failed preparation cleanup, Antigravity review copy removal, readiness sweep safety, or the
  5 GiB disk floor.
- No production seam is added; tests use real git repos, `ssh_host`, `forge`, and subprocess calls.
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_ssh_build_round import _task

pytestmark = [
    pytest.mark.platform,
    pytest.mark.skipif(os.name == "nt", reason="the test machine runs shell scripts"),
]

STORY = "clean-up-ssh-box-rounds-and-disk-guard"
ROOT = Path(__file__).resolve().parents[1]


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _remote_worktrees(host, clone: Path) -> str:
    return host.git("-C", str(clone), "worktree", "list", "--porcelain")


def _remote_round_branches(host, clone: Path) -> list[str]:
    out = host.git("-C", str(clone), "for-each-ref", "--format=%(refname:short)", "refs/heads/forge-round/")
    return [line for line in out.splitlines() if line]


def _run_py(code: str, cwd: Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    if extra_env:
        env.update(extra_env)
    return subprocess.run([sys.executable, "-c", code], cwd=cwd, env=env, capture_output=True, text=True, timeout=60)


def test_1_completed_clean_build_removes_remote_run_worktree_and_branch(repo, monkeypatch, sdk_data):
    host, clone, task, _ = _task(repo, monkeypatch, sdk_data)
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "forge test")

    built = repo.forge("work", "BOARD/PAGE")
    assert built.returncode == 0, built.stdout + built.stderr

    runs_dir = clone.parent / "runs"
    remaining = list(runs_dir.iterdir()) if runs_dir.exists() else []
    assert remaining == [], f"Expected clean build run to be removed, found {remaining}"
    assert "runs/" not in _remote_worktrees(host, clone)
    assert _remote_round_branches(host, clone) == []
    assert (task / "remote-proof.json").is_file()


def test_2_dirty_build_preserves_remote_worktree_for_recovery(repo, monkeypatch, sdk_data):
    host, clone, task, _ = _task(repo, monkeypatch, sdk_data)
    branch = repo.git("rev-parse", "--abbrev-ref", "HEAD", cwd=task)
    source = repo.git("rev-parse", "HEAD", cwd=task)
    round_id = "dirty-build-round-1"
    prep = _run_py(
        "import json\n"
        "from pathlib import Path\n"
        "from forge.adapters import box\n"
        "from forge.workflows import box_ssh_rounds\n"
        f"task = Path({str(task)!r})\n"
        "saved = box.record(task)\n"
        f"run_saved = {{**saved, 'round_id': {round_id!r}, 'operation': 'work', 'tool': 'codex', "
        f"'source': {source!r}, 'branch': {branch!r}}}\n"
        "run_saved['base'] = box_ssh_rounds.prepare(task, run_saved)\n"
        "print(json.dumps(run_saved))\n",
        cwd=task,
    )
    assert prep.returncode == 0, prep.stderr
    run_saved = json.loads(prep.stdout)

    run_dir = clone.parent / "runs" / round_id
    wt = run_dir / "worktree"
    (wt / "notes.txt").write_text("left uncommitted\n", encoding="utf-8")
    (wt / "committed.txt").write_text("committed change\n", encoding="utf-8")
    host.git("-C", str(wt), "add", "committed.txt")
    done = host.run(
        f"git -C {shlex.quote(str(wt))} "
        f"-c core.hooksPath=/dev/null -c user.name=Test -c user.email=test@example.com "
        f"commit -q -m 'Remote build commit'"
    )
    assert done.returncode == 0, done.stderr
    new_head = host.git("-C", str(wt), "rev-parse", "HEAD")

    result = {
        "outcome": "completed",
        "output": "done",
        "head": new_head,
        "uncommitted": "?? notes.txt",
        "nudged": "",
        "files": {},
        "review": None,
        "usage": [],
    }
    _write_json(run_dir / "result.json", result)
    (run_dir / ".done").write_text("0", encoding="utf-8")

    rec = _run_py(
        "import json\n"
        "from pathlib import Path\n"
        "from forge.workflows import box_rounds\n"
        f"task = Path({str(task)!r})\n"
        f"run_saved = {json.dumps(run_saved)!r}\n"
        "box_rounds.record(task, 'BOARD/PAGE', box_round=json.loads(run_saved))\n"
        "recovered = box_rounds.recover(task, 'BOARD/PAGE')\n"
        "print(json.dumps({'uncommitted': recovered.uncommitted, 'pending': box_rounds.pending(task, 'BOARD/PAGE')}))\n",
        cwd=task,
    )
    assert rec.returncode == 0, rec.stderr
    assert "The build left uncommitted changes on devbox" in rec.stdout
    info = json.loads(rec.stdout.splitlines()[-1])
    assert info["uncommitted"] == "?? notes.txt"
    assert info["pending"] is None
    assert wt.is_dir() and (wt / "notes.txt").read_text(encoding="utf-8") == "left uncommitted\n"
    assert repo.git("rev-parse", "HEAD", cwd=task) == new_head


def test_3_failed_remote_preparation_cleans_partial_remote_artifacts(repo, monkeypatch, sdk_data):
    host, clone, task, _ = _task(repo, monkeypatch, sdk_data)
    branch = repo.git("rev-parse", "--abbrev-ref", "HEAD", cwd=task)
    source = repo.git("rev-parse", "HEAD", cwd=task)

    bad_round = "failed-prep-round-1"
    host.program("git", 'if [ "$3" = "worktree" ] && [ "$4" = "add" ]; then exit 1; fi\nexec /usr/bin/git "$@"')
    failed_work = _run_py(
        "from pathlib import Path\n"
        "from forge.adapters import box\n"
        "from forge.workflows import box_ssh_rounds\n"
        f"task = Path({str(task)!r})\n"
        "saved = box.record(task)\n"
        f"run_saved = {{**saved, 'round_id': {bad_round!r}, 'operation': 'work', 'tool': 'codex', "
        f"'source': {source!r}, 'branch': {branch!r}}}\n"
        "try:\n"
        "    box_ssh_rounds.prepare(task, run_saved)\n"
        "except box.ProviderError:\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(1)\n",
        cwd=task,
    )
    assert failed_work.returncode == 0, failed_work.stderr
    assert not (clone.parent / "runs" / bad_round).exists()
    assert _remote_round_branches(host, clone) == []

    bad_review = "failed-prep-review-1"
    host.program("git", 'if [ "$1" = "index-pack" ]; then exit 1; fi\nexec /usr/bin/git "$@"')
    failed_review = _run_py(
        "from pathlib import Path\n"
        "from forge.adapters import box\n"
        "from forge.workflows import box_ssh_rounds\n"
        f"task = Path({str(task)!r})\n"
        "saved = box.record(task)\n"
        f"review_saved = {{**saved, 'round_id': {bad_review!r}, 'operation': 'review', 'tool': 'codex'}}\n"
        "try:\n"
        f"    box_ssh_rounds.prepare_review(task, review_saved, {source!r})\n"
        "except box.ProviderError:\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(1)\n",
        cwd=task,
    )
    assert failed_review.returncode == 0, failed_review.stderr
    assert not (clone.parent / "runs" / bad_review).exists()


def test_4_antigravity_review_removes_temporary_copy_on_success_and_error(tmp_path):
    top = tmp_path / "repo"
    top.mkdir()
    tree = tmp_path / "review-tree"
    tree.mkdir()
    spent = tmp_path / "spent"
    spent.mkdir()
    data_home = tmp_path / "agy-home"
    helper = tmp_path / "fake_autoreview.py"
    helper.write_text(
        "def sanitized_main():\n"
        "    run_engine(None, '.', 'prompt')\n"
        "    return 0\n"
        "def validate_report(report, repo, *args):\n"
        "    pass\n"
        "def tracked_sensitive_paths(paths):\n"
        "    return set()\n"
        "def extract_json(text):\n"
        "    return {}\n"
        "def run_reviewer(args, *inputs):\n"
        "    return run_engine(args, inputs[0], inputs[1])\n"
        "class ReviewerUnavailable(Exception):\n"
        "    reason = 'invalid_report'\n",
        encoding="utf-8",
    )

    script = (
        "import io, json, sys\n"
        "from pathlib import Path\n"
        "from types import SimpleNamespace\n"
        "from forge.adapters import review_process\n"
        f"data_home = Path({str(data_home)!r})\n"
        "fail = sys.argv[1] == 'fail'\n"
        "class FakeAgy:\n"
        "    @staticmethod\n"
        "    def home(_top):\n"
        "        data_home.mkdir(parents=True, exist_ok=True)\n"
        "        return data_home\n"
        "    @staticmethod\n"
        "    def review_engine(_top, _item, _checkout, copy, *_args, **_kwargs):\n"
        "        copy.mkdir(parents=True, exist_ok=True)\n"
        "        (copy / 'snapshot.txt').write_text('copied repo\\n', encoding='utf-8')\n"
        "        if fail:\n"
        "            raise SystemExit('boom')\n"
        "        return '{\"findings\": []}', ''\n"
        "sys.stdin = SimpleNamespace(buffer=io.BytesIO(b'1'))\n"
        f"sys.argv = ['review_process.py', {str(tree)!r}, {str(top)!r}, 'launcher', 'serial', {str(helper)!r}]\n"
        "review_process.main(antigravity=FakeAgy)\n"
    )
    ctx = json.dumps({"top": str(top), "item": "FIX-1", "model": "m", "effort": "low", "spent": str(spent)})
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "FORGE_REVIEW_CONTEXT": ctx}

    # Success with sibling profile preserves the hashed home dir and profile.
    data_home.mkdir(parents=True, exist_ok=True)
    profile = data_home / "profile.json"
    profile.write_text('{"signed_in": true}', encoding="utf-8")
    ok = subprocess.run([sys.executable, "-c", script, "ok"], env=env, capture_output=True, text=True, timeout=30)
    assert ok.returncode == 0, ok.stderr
    assert not (data_home / "review").exists()
    assert profile.read_text(encoding="utf-8") == '{"signed_in": true}'

    # Error without sibling profile cleans both the review copy and empty hashed home dir.
    profile.unlink()
    bad = subprocess.run([sys.executable, "-c", script, "fail"], env=env, capture_output=True, text=True, timeout=30)
    assert bad.returncode != 0 and "boom" in bad.stderr
    assert not data_home.exists()


def test_5_readiness_sweep_reclaims_safe_artifacts_and_enforces_disk_floor(repo, monkeypatch, sdk_data):
    host, clone, task, _ = _task(repo, monkeypatch, sdk_data)
    runs_dir = clone.parent / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    source = repo.git("rev-parse", "HEAD", cwd=task)
    branch = repo.git("rev-parse", "--abbrev-ref", "HEAD", cwd=task)

    # (a) Completed review run -> swept
    done_review = runs_dir / "done-review"
    _write_json(done_review / "request.json", {"operation": "review", "item": "BOARD/PAGE"})
    (done_review / ".done").write_text("0", encoding="utf-8")

    # (b) Completed read run with linked worktree & temp branch -> swept
    read_id = "done-read"
    prep_read = _run_py(
        "from pathlib import Path\n"
        "from forge.adapters import box\n"
        "from forge.workflows import box_ssh_rounds\n"
        f"task = Path({str(task)!r})\n"
        "saved = box.record(task)\n"
        f"box_ssh_rounds.prepare(task, {{**saved, 'round_id': {read_id!r}, 'operation': 'read', "
        f"'tool': 'codex', 'source': {source!r}, 'branch': {branch!r}}})\n",
        cwd=task,
    )
    assert prep_read.returncode == 0, prep_read.stderr
    done_read = runs_dir / read_id
    _write_json(done_read / "request.json", {"operation": "read", "item": "BOARD"})
    (done_read / ".done").write_text("0", encoding="utf-8")

    # (c) Abandoned pre-launch dir older than 10 minutes -> swept
    abandoned_old = runs_dir / "abandoned-old"
    abandoned_old.mkdir()
    old_time = time.time() - 900
    os.utime(abandoned_old, (old_time, old_time))

    # (d) Fresh pre-launch dir (< 10 minutes old) -> preserved
    abandoned_fresh = runs_dir / "abandoned-fresh"
    abandoned_fresh.mkdir()

    # (e) Uncollected completed work build -> preserved
    uncollected_work = runs_dir / "uncollected-work"
    _write_json(uncollected_work / "request.json", {"operation": "work", "item": "BOARD/PAGE"})
    (uncollected_work / ".done").write_text("0", encoding="utf-8")

    # (f) Uncollected completed plan -> preserved
    uncollected_plan = runs_dir / "uncollected-plan"
    _write_json(uncollected_plan / "request.json", {"operation": "plan", "item": "BOARD"})
    (uncollected_plan / ".done").write_text("0", encoding="utf-8")

    # (g) Active review run reported by forge lanes --json -> preserved
    active_review = runs_dir / "active-review"
    (active_review / "worktree").mkdir(parents=True)
    _write_json(active_review / "request.json", {"operation": "review", "item": "BOARD/PAGE"})
    (active_review / ".done").write_text("0", encoding="utf-8")

    # (h) Orphaned Antigravity review dir -> swept (sibling profile preserved)
    agy_root = host.home / ".local/share/forge/antigravity"
    orphan_home = agy_root / "deadbeef0000"
    (orphan_home / "review" / "OLD-1" / "1").mkdir(parents=True)
    (orphan_home / "profile.json").write_text("{}", encoding="utf-8")

    # (i) Active Antigravity review dir matching active checkout_root -> preserved
    active_key = hashlib.sha256(os.fsencode((active_review / "worktree").resolve())).hexdigest()[:12]
    active_home = agy_root / active_key
    (active_home / "review" / "BOARD-PAGE" / "1").mkdir(parents=True)

    real_forge = host.home / ".local/bin/forge"
    orig_forge = host.home / ".local/bin/forge-orig"
    real_forge.rename(orig_forge)
    payload = json.dumps({
        "busy": False,
        "agents": {
            "size": 2,
            "entries": [{
                "free": False,
                "waiting": False,
                "checkout_root": str((active_review / "worktree").resolve()),
            }],
        },
        "machine": {},
    })
    host.program(
        "forge",
        f'if [ "$1 $2" = "lanes --json" ]; then printf %s {shlex.quote(payload)}; exit 0; fi\n'
        f'exec {shlex.quote(str(orig_forge))} "$@"',
    )

    ready_ok = _run_py(
        "import json\n"
        "from pathlib import Path\n"
        "from forge import __version__\n"
        "from forge.adapters import box\n"
        "from forge.workflows import box_ssh_rounds\n"
        f"task = Path({str(task)!r})\n"
        "saved = box.record(task)\n"
        "print(json.dumps(box_ssh_rounds.ready(saved, __version__, 'codex', 'work')))\n",
        cwd=task,
    )
    assert ready_ok.returncode == 0, ready_ok.stderr
    assert json.loads(ready_ok.stdout)["remote_size"] == 2
    assert not done_review.exists()
    assert not done_read.exists()
    assert not abandoned_old.exists()
    assert not (orphan_home / "review").exists()
    assert (orphan_home / "profile.json").is_file()
    assert abandoned_fresh.is_dir()
    assert uncollected_work.is_dir()
    assert uncollected_plan.is_dir()
    assert active_review.is_dir()
    assert (active_home / "review").is_dir()
    assert _remote_round_branches(host, clone) == []

    # Simulate low disk (< 5 GiB) in guest Python sitecustomize; Forge must refuse readiness and fall back locally.
    site_file = next((host.tool_dir / "symphony-forge").rglob("sitecustomize.py"))
    site_file.write_text(
        site_file.read_text(encoding="utf-8")
        + "\nimport shutil\nfrom collections import namedtuple\n"
        "_DU = namedtuple('usage', 'total used free')\n"
        "shutil.disk_usage = lambda _p: _DU(10 * 1024**3, 8 * 1024**3, 2 * 1024**3)\n",
        encoding="utf-8",
    )
    low_disk = _run_py(
        "import json\n"
        "from pathlib import Path\n"
        "from forge import __version__\n"
        "from forge.adapters import box\n"
        "from forge.workflows import box_rounds, box_ssh_rounds\n"
        f"task = Path({str(task)!r})\n"
        "saved = box.record(task)\n"
        "try:\n"
        "    box_ssh_rounds.ready(saved, __version__, 'codex', 'work')\n"
        "    raise SystemExit(1)\n"
        "except box.ProviderError as exc:\n"
        "    reason = exc.message\n"
        "problems = []\n"
        "cand = box_rounds.candidate(task, {'boxes': 'ssh', 'version': __version__}, 'codex', '', operation='work', problems=problems)\n"
        "print(json.dumps({'reason': reason, 'candidate': cand, 'problems': problems}))\n",
        cwd=task,
    )
    assert low_disk.returncode == 0, low_disk.stderr
    info = json.loads(low_disk.stdout)
    assert "2.0 GiB" in info["reason"] and "5 GiB" in info["reason"]
    assert info["candidate"] is None
    assert info["problems"] and "2.0 GiB" in info["problems"][0] and "5 GiB" in info["problems"][0]


def test_6_discarded_and_finished_read_plan_review_rounds_clean_up_remote_runs(repo, monkeypatch, sdk_data):
    host, clone, task, _ = _task(repo, monkeypatch, sdk_data)
    branch = repo.git("rev-parse", "--abbrev-ref", "HEAD", cwd=task)
    source = repo.git("rev-parse", "HEAD", cwd=task)

    out = _run_py(
        "import json\n"
        "from pathlib import Path\n"
        "from forge.adapters import box\n"
        "from forge.workflows import box_rounds, box_ssh_rounds\n"
        f"task = Path({str(task)!r})\n"
        f"repo_path = Path({str(repo.path)!r})\n"
        f"clone = Path({str(clone)!r})\n"
        f"source, branch = {source!r}, {branch!r}\n"
        "saved = box.record(task)\n"
        # Discarded read round via clear_prepared().
        "d_id = 'discard-read-1'\n"
        "d_saved = {**saved, 'round_id': d_id, 'operation': 'read', 'tool': 'codex', 'source': source, 'branch': branch}\n"
        "d_saved['base'] = box_ssh_rounds.prepare(task, d_saved)\n"
        "d_dir = clone.parent / 'runs' / d_id\n"
        "(d_dir / '.done').write_text('0', encoding='utf-8')\n"
        "(d_dir / 'result.json').write_text(json.dumps({'outcome': 'completed', 'output': '', 'head': source, 'uncommitted': ''}), encoding='utf-8')\n"
        "box_rounds.record(task, 'BOARD/PAGE', box_round=d_saved)\n"
        "box_rounds.clear_prepared(task, 'BOARD/PAGE', 'read', 'retry')\n"
        "assert box_rounds.pending(task, 'BOARD/PAGE') is None\n"
        "assert not d_dir.exists()\n"
        # Finished plan round via _finish_prepared().
        "p_id = 'finish-plan-1'\n"
        "p_saved = {**saved, 'round_id': p_id, 'operation': 'plan', 'tool': 'codex', 'source': source, 'branch': branch}\n"
        "p_saved['base'] = box_ssh_rounds.prepare(task, p_saved)\n"
        "p_dir = clone.parent / 'runs' / p_id\n"
        "(p_dir / '.done').write_text('0', encoding='utf-8')\n"
        "files = {n: box_rounds._file_bytes(task, n) for n in ('plans/BOARD.md', 'plans/BOARD.read.md')}\n"
        "req = box.Request('plan', 'BOARD', 'codex', 'm', 'low', source, p_saved['base'], {'round_id': p_id, 'prompt': 'p', 'files': files})\n"
        "res = box.Result('completed', 'ok', source, '', receipt=box_rounds._receipt(req), files={})\n"
        "rec_path = repo_path / '.git/forge/plan.json'\n"
        "rec_path.parent.mkdir(parents=True, exist_ok=True)\n"
        "rec_path.write_text(json.dumps({'box_round': p_saved}), encoding='utf-8')\n"
        "assert box_rounds._finish_prepared(task, rec_path, p_saved, req, res, 'retry') == 'ok'\n"
        "assert not p_dir.exists()\n"
        # Standalone review round cleanup.
        "r_id = 'finish-review-1'\n"
        "r_saved = {**saved, 'round_id': r_id, 'operation': 'review', 'tool': 'codex'}\n"
        "box_ssh_rounds.prepare_review(task, r_saved, source)\n"
        "r_dir = clone.parent / 'runs' / r_id\n"
        "assert r_dir.is_dir()\n"
        "box_ssh_rounds.cleanup(r_saved)\n"
        "assert not r_dir.exists()\n",
        cwd=task,
    )
    assert out.returncode == 0, out.stderr
    assert _remote_round_branches(host, clone) == []
