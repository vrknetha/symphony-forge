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

import base64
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
    before_head = repo.git("rev-parse", "HEAD", cwd=task)
    monkeypatch.setenv("STUB_CODEX_TOUCH", "left-uncommitted.txt")
    monkeypatch.setenv(
        "STUB_CODEX_TEST_COMMAND",
        "if [ ! -f committed.txt ]; then "
        "printf 'committed\\n' > committed.txt && git add committed.txt && git commit -qm 'Worker commit'; "
        "fi",
    )

    built = repo.forge("work", "BOARD/PAGE")
    output = built.stdout + built.stderr
    assert "The build left uncommitted changes on devbox" in output, output
    assert "left-uncommitted.txt" in output, output

    runs_dir = clone.parent / "runs"
    remaining = sorted(p for p in runs_dir.iterdir() if p.is_dir()) if runs_dir.exists() else []
    assert len(remaining) == 1, f"Expected dirty build run dir to be preserved, found {remaining}"
    dirty_run_dir = remaining[0]
    wt = dirty_run_dir / "worktree"
    assert wt.is_dir()
    assert (wt / "left-uncommitted.txt").read_text(encoding="utf-8") == "changed by the reader\n"
    remote_head = host.git("-C", str(wt), "rev-parse", "HEAD")
    assert remote_head != before_head
    assert repo.git("rev-parse", "HEAD", cwd=task) == remote_head
    assert (task / "committed.txt").read_text(encoding="utf-8") == "committed\n"
    assert not (task / "left-uncommitted.txt").exists()
    assert str(wt) in _remote_worktrees(host, clone) or "runs/" in _remote_worktrees(host, clone)
    branches = _remote_round_branches(host, clone)
    assert any(b.startswith(f"forge-round/{dirty_run_dir.name}/") for b in branches), branches

    pending_check = _run_py(
        "import json\n"
        "from pathlib import Path\n"
        "from forge.workflows import box_rounds\n"
        f"print(json.dumps(box_rounds.pending(Path({str(task)!r}), 'BOARD/PAGE')))\n",
        cwd=task,
    )
    assert pending_check.returncode == 0, pending_check.stderr
    assert json.loads(pending_check.stdout) is None

    # Clean-vs-dirty comparison: a subsequent clean build removes its own run dir, worktree,
    # and temp branch while leaving the dirty build's recovery artifacts intact.
    monkeypatch.delenv("STUB_CODEX_TOUCH", raising=False)
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "forge test")
    clean_built = repo.forge("work", "BOARD/PAGE")
    assert clean_built.returncode == 0, clean_built.stdout + clean_built.stderr
    after_clean = sorted(p for p in runs_dir.iterdir() if p.is_dir()) if runs_dir.exists() else []
    assert after_clean == [dirty_run_dir], f"Expected only dirty run dir to remain, found {after_clean}"
    assert repo.git("rev-parse", "HEAD", cwd=task) != remote_head
    assert _remote_round_branches(host, clone) == branches
    assert dirty_run_dir.name in _remote_worktrees(host, clone)


def test_3_failed_remote_preparation_cleans_partial_remote_artifacts(repo, monkeypatch, sdk_data):
    host, clone, task, _ = _task(repo, monkeypatch, sdk_data)
    branch = repo.git("rev-parse", "--abbrev-ref", "HEAD", cwd=task)
    source = repo.git("rev-parse", "HEAD", cwd=task)

    bad_round = "failed-prep-round-1"
    host.program(
        "git",
        'if [ "$3" = "worktree" ] && [ "$4" = "add" ]; then\n'
        '    /usr/bin/git "$@" || exit $?\n'
        '    if [ -d "$6" ] && /usr/bin/git -C "$2" show-ref --verify --quiet "refs/heads/$7"; then\n'
        '        : > "$HOME/created-partial-worktree"\n'
        '    fi\n'
        '    exit 1\n'
        'fi\n'
        'exec /usr/bin/git "$@"',
    )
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
    assert (host.home / "created-partial-worktree").is_file()
    assert not (clone.parent / "runs" / bad_round).exists()
    assert "runs/" not in _remote_worktrees(host, clone)
    assert _remote_round_branches(host, clone) == []

    bad_review = "failed-prep-review-1"
    host.program(
        "git",
        'if [ "$1" = "index-pack" ]; then\n'
        '    /usr/bin/git "$@" || exit $?\n'
        '    if [ -d ".git/objects" ]; then\n'
        '        : > "$HOME/ran-index-pack"\n'
        '    fi\n'
        '    exit 1\n'
        'fi\n'
        'exec /usr/bin/git "$@"',
    )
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
    assert (host.home / "ran-index-pack").is_file()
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
    host, clone, task, local_log = _task(repo, monkeypatch, sdk_data)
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

    # Reported free space depends on whether the stale artifacts are still present:
    # 3.0 GiB while any stale artifact exists (below the 5 GiB floor), 6.0 GiB after sweeping,
    # and 2.0 GiB when forced low to verify real local execution fallback.
    low_flag = host.home / ".force-low-disk"
    site_file = next((host.tool_dir / "symphony-forge").rglob("sitecustomize.py"))
    site_file.write_text(
        site_file.read_text(encoding="utf-8")
        + "\nimport shutil\nfrom collections import namedtuple\n"
        "_DU = namedtuple('usage', 'total used free')\n"
        f"_RUNS_DIR = Path({str(runs_dir)!r})\n"
        f"_ORPHAN_REVIEW = Path({str(orphan_home / 'review')!r})\n"
        f"_LOW_FLAG = Path({str(low_flag)!r})\n"
        "def _dynamic_disk_usage(_p):\n"
        "    if _LOW_FLAG.exists():\n"
        "        return _DU(10 * 1024**3, 8 * 1024**3, 2 * 1024**3)\n"
        "    stale = any((_RUNS_DIR / n).exists() for n in ('done-review', 'done-read', 'abandoned-old'))\n"
        "    if stale or _ORPHAN_REVIEW.exists():\n"
        "        return _DU(10 * 1024**3, 7 * 1024**3, 3 * 1024**3)\n"
        "    return _DU(10 * 1024**3, 4 * 1024**3, 6 * 1024**3)\n"
        "shutil.disk_usage = _dynamic_disk_usage\n",
        encoding="utf-8",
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

    # When free space stays below 5 GiB after sweeping, forge work visibly runs on this laptop.
    low_flag.touch()
    before_runs = {p.name for p in runs_dir.iterdir()}
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "forge test")
    built = repo.forge("work", "BOARD/PAGE")
    output = built.stdout + built.stderr
    assert built.returncode == 0, output
    assert "Forge will build on this laptop because devbox has only 2.0 GiB free disk space (minimum 5 GiB required)." in output
    proof = json.loads((task / "remote-proof.json").read_text(encoding="utf-8"))
    assert Path(proof["cwd"]).resolve() == task.resolve()
    assert local_log.is_file() and "turn_started" in local_log.read_text(encoding="utf-8")
    assert {p.name for p in runs_dir.iterdir()} == before_runs
    assert active_review.is_dir()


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


def test_7_failed_plan_and_review_collection_preserves_remote_artifacts(repo, monkeypatch, sdk_data, tmp_path):
    from ssh_host import AUTOREVIEW_PIN

    host, clone, task, _ = _task(repo, monkeypatch, sdk_data)
    branch = repo.git("rev-parse", "--abbrev-ref", "HEAD", cwd=task)
    source = repo.git("rev-parse", "HEAD", cwd=task)
    plan_path = task / "plans/BOARD.md"
    original_plan = plan_path.read_text(encoding="utf-8")
    updated_plan = original_plan + "\nRemote plan edit.\n"
    updated_b64 = base64.b64encode(updated_plan.encode("utf-8")).decode("ascii")

    # Failed plan verification and failed local application preserve the remote run and round record.
    plan_out = _run_py(
        "import json\n"
        "from dataclasses import asdict\n"
        "from pathlib import Path\n"
        "from forge.adapters import box\n"
        "from forge.workflows import box_rounds, box_ssh_rounds, repo_runtime as rr\n"
        f"task = Path({str(task)!r})\n"
        f"repo_path = Path({str(repo.path)!r})\n"
        f"clone = Path({str(clone)!r})\n"
        f"source, branch = {source!r}, {branch!r}\n"
        f"original_plan, updated_plan, updated_b64 = {original_plan!r}, {updated_plan!r}, {updated_b64!r}\n"
        "saved = box.record(task)\n"
        "p_id = 'fail-plan-1'\n"
        "p_saved = {**saved, 'round_id': p_id, 'operation': 'plan', 'tool': 'codex', 'source': source, 'branch': branch}\n"
        "p_saved['base'] = box_ssh_rounds.prepare(task, p_saved)\n"
        "p_dir = clone.parent / 'runs' / p_id\n"
        "(p_dir / '.done').write_text('0', encoding='utf-8')\n"
        "files = {n: box_rounds._file_bytes(task, n) for n in ('plans/BOARD.md', 'plans/BOARD.read.md')}\n"
        "req = box.Request('plan', 'BOARD', 'codex', 'm', 'low', source, p_saved['base'], {'round_id': p_id, 'prompt': 'p', 'files': files})\n"
        "(p_dir / 'request.json').write_text(json.dumps(asdict(req)), encoding='utf-8')\n"
        "rec_path = repo_path / '.git/forge/plan.json'\n"
        "rec_path.parent.mkdir(parents=True, exist_ok=True)\n"
        "rec_path.write_text(json.dumps({'box_round': p_saved}), encoding='utf-8')\n"
        # (a) Receipt mismatch in persisted result.json must preserve the remote recovery copy and round record.
        "bad_res = box.Result('completed', 'ok', source, '', receipt='wrong-receipt', files={'plans/BOARD.md': updated_b64})\n"
        "(p_dir / 'result.json').write_text(json.dumps(asdict(bad_res)), encoding='utf-8')\n"
        "try:\n"
        "    box_rounds.recover_plan(task, 'BOARD', rec_path, p_saved)\n"
        "    raise AssertionError('expected Refused for wrong receipt')\n"
        "except rr.Refused as exc:\n"
        "    assert 'unexpected result' in str(exc)\n"
        "assert p_dir.is_dir() and (p_dir / 'worktree').is_dir()\n"
        "assert json.loads(rec_path.read_text(encoding='utf-8')).get('box_round') == p_saved\n"
        # (b) Local edit conflict with valid persisted result.json must keep the local plan, remote copy, and round record.
        "good_res = box.Result('completed', 'ok', source, '', receipt=box_rounds._receipt(req), files={'plans/BOARD.md': updated_b64})\n"
        "(p_dir / 'result.json').write_text(json.dumps(asdict(good_res)), encoding='utf-8')\n"
        "(task / 'plans/BOARD.md').write_text(original_plan + '\\nLocal owner edit.\\n', encoding='utf-8')\n"
        "try:\n"
        "    box_rounds.recover_plan(task, 'BOARD', rec_path, p_saved)\n"
        "    raise AssertionError('expected Refused for changed local plan')\n"
        "except rr.Refused as exc:\n"
        "    assert 'changed during the Linux turn' in str(exc)\n"
        "assert (task / 'plans/BOARD.md').read_text(encoding='utf-8') == original_plan + '\\nLocal owner edit.\\n'\n"
        "assert p_dir.is_dir() and (p_dir / 'worktree').is_dir()\n"
        "assert json.loads(rec_path.read_text(encoding='utf-8')).get('box_round') == p_saved\n"
        # (c) Retrying recovery once the conflict is cleared loads the persisted remote edit, applies it, clears box_round, and removes the remote run.
        "(task / 'plans/BOARD.md').write_text(original_plan, encoding='utf-8')\n"
        "assert box_rounds.recover_plan(task, 'BOARD', rec_path, p_saved) == 'ok'\n"
        "assert (task / 'plans/BOARD.md').read_text(encoding='utf-8') == updated_plan\n"
        "assert json.loads(rec_path.read_text(encoding='utf-8')).get('box_round') is None\n"
        "assert not p_dir.exists()\n",
        cwd=task,
    )
    assert plan_out.returncode == 0, plan_out.stderr
    assert _remote_round_branches(host, clone) == []

    # Failed review validation preserves the remote review snapshot and round record until discard.
    skill = host.home / ".codex/skills/autoreview"
    helper = skill / "scripts/autoreview"
    helper.parent.mkdir(parents=True, exist_ok=True)
    stub = (ROOT / "tests/stubs/autoreview").read_text(encoding="utf-8")
    helper.write_text(stub.replace('Path(os.environ["AUTOREVIEW_STUB"])', 'Path.home() / "reviews.json"'),
                      encoding="utf-8")
    (skill / ".upstream-sha").write_text(AUTOREVIEW_PIN, encoding="utf-8")
    (host.home / "reviews.json").write_text(
        json.dumps([{"exit": 0, "report": {"findings": [], "verdict": "approve"}, "say": "autoreview done"}]),
        encoding="utf-8",
    )
    bad_review_payload = json.dumps({
        "outcome": "completed",
        "output": "",
        "head": "wrong-head",
        "uncommitted": "",
        "receipt": "wrong-receipt",
        "files": {},
        "review": {"code": 0, "last": "ok", "raw": "", "selected": {}, "spent": None},
    })
    host.program(
        "cat",
        f'for arg; do case "$arg" in *result.json) printf %s {shlex.quote(bad_review_payload)}; exit 0;; esac; done; exec /bin/cat "$@"',
    )
    (task / "forge-standards.md").write_text("standards\n", encoding="utf-8")
    log_file = tmp_path / "review.log"
    rev_out = _run_py(
        "import json\n"
        "from pathlib import Path\n"
        "from forge.adapters import box\n"
        "from forge.workflows import box_rounds, repo_runtime as rr\n"
        f"task = Path({str(task)!r})\n"
        f"clone = Path({str(clone)!r})\n"
        f"source = {source!r}\n"
        f"log_file = Path({str(log_file)!r})\n"
        "remote = {**box.record(task), 'tool': 'codex', 'operation': 'review'}\n"
        "try:\n"
        "    with rr.record_run(task, 'BOARD/PAGE', 'review', family='codex') as ran:\n"
        "        box_rounds.review_attempt(task, task, 'BOARD/PAGE', remote, source, source, source, "
        "{'model': 'm', 'effort': 'low'}, ('forge-standards.md',), log_file, ran['run_id'])\n"
        "    raise AssertionError('expected Refused for mismatched review receipt')\n"
        "except rr.Refused as exc:\n"
        "    assert 'unexpected snapshot or branch' in str(exc)\n"
        "pending = box_rounds.pending(task, 'BOARD/PAGE')\n"
        "assert pending and pending.get('operation') == 'review'\n"
        "r_dir = clone.parent / 'runs' / pending['round_id']\n"
        "assert r_dir.is_dir() and (r_dir / 'worktree').is_dir()\n"
        "box_rounds.clear_prepared(task, 'BOARD/PAGE', 'review', 'retry')\n"
        "assert box_rounds.pending(task, 'BOARD/PAGE') is None\n"
        "assert not r_dir.exists()\n",
        cwd=task,
    )
    assert rev_out.returncode == 0, rev_out.stderr
