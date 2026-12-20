"""Admission, Git transfer and process supervision for the SSH provider."""
from __future__ import annotations

import json
import posixpath
import re
import shlex
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

from forge.workflows import repo_runtime as repo
from forge.adapters import box, box_ssh
from forge.adapters.box import TURN_NAMES, Request, Result
from forge.adapters.box_ssh import PYTHON
from forge.workflows.box_ssh import tool_problem

GUEST = "forge.box_rounds"

# Keep the model and its stdin alive when the SSH log connection drops.
LAUNCHER = """import json, os, subprocess, sys
from pathlib import Path
from forge import codex

os.setsid()
if sys.platform == 'linux':
    # Keep orphaned workers that opened their own process group under this launcher.
    import ctypes
    PR_SET_CHILD_SUBREAPER = 36
    if ctypes.CDLL(None, use_errno=True).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), 'could not supervise the round processes')
run = Path(sys.argv[1])
pid = os.getpid()
stat = Path('/proc/self/stat')
ticks = stat.read_text().rsplit(')', 1)[1].split()[19] if stat.exists() else None
identity = codex.identity(pid)
if not identity or 'started' not in identity:
    sys.exit('Forge could not record the round process identity')
marker = run / 'process.tmp'
marker.write_text(json.dumps(dict(pid=pid, pgid=os.getpgrp(), started=identity['started'], ticks=ticks)))
marker.replace(run / 'process.json')
with (run / 'request.json').open() as request, (run / 'result.json').open('w') as result:
    status = subprocess.call([sys.executable, '-I', '-m', sys.argv[2]],
                             cwd=run / 'worktree', stdin=request, stdout=result)
(run / 'done.tmp').write_text(str(status))
(run / 'done.tmp').replace(run / '.done')
"""

RELAY = """import os, sys, threading
from pathlib import Path
from forge.runner_events import EventWaiter

run, pid = Path(sys.argv[1]), int(sys.argv[2])
exited = threading.Event()
with (run / 'output.log').open('rb') as log, EventWaiter(prefer_kqueue=True) as waiter:
    waiter.watch_path(run / 'output.log', tag='log')
    waiter.watch_path(run / '.done', tag='done')

    def _reap():
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        finally:
            exited.set()
            waiter.signal('exit')

    threading.Thread(target=_reap, daemon=True).start()
    while True:
        waiter.begin_pass()
        ended = (run / '.done').exists()
        while chunk := log.read():
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
        if ended or exited.is_set():
            while chunk := log.read():
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
            if (run / '.done').exists():
                if (run / '.done').read_text() == 'stopped':
                    sys.exit(1)
                break
            sys.exit(1)
        waiter.wait()
"""

CAPACITY = """import json, sys, threading, time
from pathlib import Path
from forge.workflows import lane_state as machine
from forge.runner_events import EventWaiter

closed = threading.Event()
queue_path = machine._repos_file().parent / 'agent-runs.json'
queue_path.parent.mkdir(parents=True, exist_ok=True)
with EventWaiter(prefer_kqueue=True) as waiter:
    waiter._ensure_watch(('queue',), queue_path, tag='queue')

    def _eof():
        try:
            while sys.stdin.buffer.read(1):
                pass
        except OSError:
            pass
        finally:
            closed.set()
            waiter.signal('eof')

    threading.Thread(target=_eof, daemon=True).start()
    snapshot = None
    last_sent = None
    while not closed.is_set():
        events = waiter.begin_pass()
        refreshed = snapshot is None or bool(events)
        if refreshed:
            lanes = machine.lane_snapshot()
            waiter.note_self_write(queue_path)
            agents = lanes['agents']
            entries = agents['entries']
            occupied = sum(not run['free'] and not run['waiting'] for run in entries)
            waiting = any(run['waiting'] and not run.get('suspended_by') for run in entries)
            active = sorted({
                Path(run['checkout_root']).parent.name
                for run in entries
                if not run['free'] and not run['waiting']
                and run.get('checkout_root') and Path(run['checkout_root']).name == 'worktree'
            })
            snapshot = (agents['size'], occupied, waiting, active, entries)
        size, occupied, waiting, active, entries = snapshot
        reading = machine.memory()
        free_mem = reading['available_bytes']
        low_mem = free_mem is not None and free_mem < machine.memory_floor(reading)
        load_val = machine._load_per_core()
        high_load = load_val is not None and load_val >= machine.LOAD_LIMIT
        slots_blocked = waiting or occupied >= size
        if not slots_blocked and not (low_mem or high_load) and not refreshed:
            lanes = machine.lane_snapshot()
            waiter.note_self_write(queue_path)
            agents = lanes['agents']
            entries = agents['entries']
            occupied = sum(not run['free'] and not run['waiting'] for run in entries)
            waiting = any(run['waiting'] and not run.get('suspended_by') for run in entries)
            active = sorted({
                Path(run['checkout_root']).parent.name
                for run in entries
                if not run['free'] and not run['waiting']
                and run.get('checkout_root') and Path(run['checkout_root']).name == 'worktree'
            })
            size = agents['size']
            snapshot = (size, occupied, waiting, active, entries)
            slots_blocked = waiting or occupied >= size
        reason = ('memory is low' if low_mem else
                  'machine load is high' if high_load else
                  'all worker places are in use' if slots_blocked else '')
        available = 0 if (slots_blocked or low_mem or high_load) else max(0, size - occupied)
        state = (available, tuple(active), reason)
        if state != last_sent and (available > 0 or reason or (last_sent and last_sent[0] > 0)):
            print(json.dumps({'available': available, 'active': active, 'reason': reason}), flush=True)
            last_sent = state
        watched = [
            proc for run in entries
            if not run['free']
            and (proc := run.get('process')) and isinstance(proc.get('pid'), int)
        ]
        registered = False
        for proc in watched:
            if waiter.watch_process(proc['pid'], identity=proc, tag=('pid', proc['pid'])):
                registered = True
        if registered:
            snapshot = None
            continue
        pressure_watch = low_mem or high_load or waiter.degraded
        deadline = (time.monotonic() + 1.0) if pressure_watch else None
        if not waiter.wait(deadline=deadline) and waiter.degraded:
            snapshot = None
"""

STOP = """import json, os, sys
from pathlib import Path
from forge import codex

run = Path(sys.argv[1])
try:
    recorded = json.loads((run / 'process.json').read_text())
    pid = recorded['pid']
    if type(pid) is not int or pid <= 1 or recorded['pgid'] != pid or os.getpgid(pid) != pid:
        sys.exit(2)
    if codex._alive(recorded) is not True:
        sys.exit(2)
    if sys.platform == 'linux':
        stat = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
        if recorded['ticks'] != stat[19]:
            sys.exit(2)
except (OSError, ValueError, TypeError, KeyError, IndexError):
    sys.exit(2)

# The model driver can have a process group of its own. End the whole tree.
if not codex._stop_tree(recorded) or codex._group_alive(pid) is not False:
    sys.exit(3)
marker = run / 'stopped.tmp'
marker.write_text('stopped')
marker.replace(run / '.done')
"""


def stop(saved: dict[str, Any], item: str) -> None:
    host = saved["host"]
    retry = f"check the round on {host}, then run forge work {item} to bring back its commits"
    try:
        done = box_ssh.ssh(host, f"{PYTHON}\n"
                           f'exec "$python" -I -c {shlex.quote(STOP)} {shlex.quote(folder(saved))}')
    except (box.ProviderError, OSError) as error:
        raise repo.Refused(f"Forge lost contact with {host} and cannot confirm the run stopped.",
                           retry) from error
    if done.returncode:
        problem = ("cannot verify this run's process; nothing was stopped" if done.returncode == 2
                   else "could not confirm the run stopped")
        raise repo.Refused(f"Forge {problem} on {host}.", retry)


MIN_FREE_BYTES = 5 * 1024**3
ABANDONED_AGE_SECONDS = 600

SWEEP_AND_DISK = """import hashlib, json, os, shutil, subprocess, sys, time
from pathlib import Path

clone = Path(sys.argv[1])
active_rounds = set(json.loads(sys.argv[2]))
active_roots = json.loads(sys.argv[3])
max_age = float(sys.argv[4])
now = time.time()

def _remove_run(run_dir, keep_metadata=False):
    removed = False
    wt = run_dir / 'worktree'
    if clone.is_dir():
        had_wt = wt.exists() or wt.is_symlink()
        subprocess.run(
            ['git', '-C', str(clone), 'worktree', 'remove', '--force', str(wt)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if had_wt and not (wt.exists() or wt.is_symlink()):
            removed = True
        prefix = f'refs/heads/forge-round/{run_dir.name}/'
        listed = subprocess.run(
            ['git', '-C', str(clone), 'for-each-ref', '--format=%(refname:short)', prefix],
            capture_output=True, text=True,
        )
        if listed.returncode == 0:
            for branch in listed.stdout.splitlines():
                if branch:
                    deleted = subprocess.run(
                        ['git', '-C', str(clone), 'branch', '-D', branch],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    if deleted.returncode == 0:
                        removed = True
    if keep_metadata:
        if wt.exists() or wt.is_symlink():
            if wt.is_symlink() or not wt.is_dir():
                wt.unlink(missing_ok=True)
            else:
                shutil.rmtree(wt, ignore_errors=True)
            removed = True
        for extra in list(run_dir.glob('*.bundle')):
            if extra.is_symlink() or extra.is_file():
                extra.unlink(missing_ok=True)
                removed = True
    else:
        shutil.rmtree(run_dir, ignore_errors=True)
        removed = True
    return removed

runs_dir = clone.parent / 'runs'
swept = 0
if runs_dir.is_dir() and not runs_dir.is_symlink():
    for run_dir in list(runs_dir.iterdir()):
        if run_dir.is_symlink() or not run_dir.is_dir():
            continue
        if run_dir.name in active_rounds:
            continue
        req_file = run_dir / 'request.json'
        done_file = run_dir / '.done'
        try:
            if done_file.is_file() and req_file.is_file():
                req = json.loads(req_file.read_text(encoding='utf-8'))
                if isinstance(req, dict) and req.get('operation') in ('review', 'read'):
                    if now - done_file.stat().st_mtime > max_age:
                        if _remove_run(run_dir, keep_metadata=True):
                            swept += 1
            elif not req_file.exists() and not done_file.exists():
                if now - run_dir.stat().st_mtime > max_age:
                    if _remove_run(run_dir):
                        swept += 1
        except (OSError, ValueError):
            continue

if clone.is_dir():
    subprocess.run(
        ['git', '-C', str(clone), 'worktree', 'prune'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

active_agy_keys = set()
for raw in active_roots:
    try:
        resolved = Path(raw).resolve()
        active_agy_keys.add(hashlib.sha256(os.fsencode(resolved)).hexdigest()[:12])
        git_file = resolved / '.git'
        if git_file.is_file():
            text = git_file.read_text(encoding='utf-8', errors='ignore').strip()
            if text.startswith('gitdir:'):
                gitdir = Path(text.split(':', 1)[1].strip())
                if not gitdir.is_absolute():
                    gitdir = (resolved / gitdir).resolve()
                if gitdir.parent.name == 'worktrees' and gitdir.parent.parent.name == '.git':
                    main = gitdir.parent.parent.parent.resolve()
                    active_agy_keys.add(hashlib.sha256(os.fsencode(main)).hexdigest()[:12])
    except OSError:
        continue

data_roots = []
xdg = os.environ.get('XDG_DATA_HOME')
if xdg:
    data_roots.append(Path(xdg) / 'forge' / 'antigravity')
default_root = Path.home() / '.local' / 'share' / 'forge' / 'antigravity'
if default_root not in data_roots:
    data_roots.append(default_root)

for agy_root in data_roots:
    if not agy_root.is_dir() or agy_root.is_symlink():
        continue
    for hashed in list(agy_root.iterdir()):
        if hashed.is_symlink() or not hashed.is_dir() or hashed.name in active_agy_keys:
            continue
        review_dir = hashed / 'review'
        if review_dir.is_dir() and not review_dir.is_symlink():
            try:
                if now - review_dir.stat().st_mtime > max_age:
                    shutil.rmtree(review_dir, ignore_errors=True)
                    swept += 1
                    try:
                        hashed.rmdir()
                    except OSError:
                        pass
            except OSError:
                continue

target = clone if clone.exists() else clone.parent
try:
    free_bytes = shutil.disk_usage(target).free
except OSError:
    free_bytes = None
print(json.dumps({'free_bytes': free_bytes, 'swept': swept}))
"""


def _safe_round_id(round_id: Any) -> bool:
    return (isinstance(round_id, str) and bool(round_id)
            and "/" not in round_id and "\\" not in round_id and round_id not in (".", ".."))


def cleanup(saved: dict[str, Any]) -> None:
    """Best-effort removal of a remote round's worktree, temporary branch and run directory."""
    host = saved.get("host")
    clone = saved.get("clone")
    round_id = saved.get("round_id")
    if not host or not clone or not _safe_round_id(round_id):
        return
    run = folder(saved)
    branch_cmd = (f'git -C "$clone" branch -D {shlex.quote(_branch(saved))} >/dev/null 2>&1 || true'
                  if saved.get("branch") else ":")
    script = f'''clone={shlex.quote(clone)}
run={shlex.quote(run)}
if [ -d "$clone" ]; then
    git -C "$clone" worktree remove --force "$run/worktree" >/dev/null 2>&1 || true
    {branch_cmd}
fi
rm -rf "$run"
if [ -d "$clone" ]; then
    git -C "$clone" worktree prune >/dev/null 2>&1 || true
fi
'''
    try:
        box_ssh.ssh(host, script)
    except (box.ProviderError, OSError):
        return


def _sweep_and_check_disk(host: str, clone: str, active: list[str], active_roots: list[str]) -> None:
    script = (f"{PYTHON}\n"
              f'exec "$python" -I -c {shlex.quote(SWEEP_AND_DISK)} '
              f"{shlex.quote(clone)} {shlex.quote(json.dumps(active))} "
              f"{shlex.quote(json.dumps(active_roots))} {ABANDONED_AGE_SECONDS}")
    try:
        checked = box_ssh.ssh(host, script)
    except (box.ProviderError, OSError):
        return
    if checked.returncode:
        return
    try:
        data = json.loads(checked.stdout)
        free_bytes = data.get("free_bytes")
    except (ValueError, TypeError, AttributeError):
        return
    if isinstance(free_bytes, (int, float)) and free_bytes < MIN_FREE_BYTES:
        free_gib = ((int(free_bytes) * 10) // (1024**3)) / 10
        raise box.ProviderError(
            "readiness",
            f"{host} has only {free_gib:.1f} GiB free disk space (minimum 5 GiB required)",
        )


def folder(saved: dict[str, Any]) -> str:
    return posixpath.join(posixpath.dirname(saved["clone"]), "runs", saved["round_id"])


def _branch(saved: dict[str, Any]) -> str:
    return f"forge-round/{saved['round_id']}/{saved['branch']}"


def _remote_pressure(info: Any) -> str | None:
    if not isinstance(info, dict):
        return None
    from forge.workflows import lane_state as machine

    reading = info.get("memory")
    if isinstance(reading, dict):
        free = reading.get("available_bytes")
        if free is not None and free < machine.memory_floor(reading):
            return "memory is low"
    load_avg = info.get("load")
    cores = info.get("cores") or 2
    if isinstance(load_avg, list) and load_avg and load_avg[0] / cores >= machine.LOAD_LIMIT:
        return "machine load is high"
    return None


def ready(saved: dict[str, Any], version: str, family: str, operation: str = "work") -> dict[str, Any]:
    host = saved["host"]
    codex_check = f'''codex login status >/dev/null 2>&1 || exit 2
probe=$({box_ssh.KIT}/bin/python -c {shlex.quote(box_ssh.codex.PROBE)} 2>/dev/null) || exit 3
printf '%s\n' "$probe"
"$python" -I -c {shlex.quote(
    "from pathlib import Path; from forge.codex import require_trust; import sys; require_trust(Path(sys.argv[1]))"
)} {shlex.quote(saved["clone"])} >/dev/null 2>&1 || exit 4''' if family == "codex" else ""
    probe = box_ssh.ssh(host, f'''{PYTHON}
test "$("$python" -I -m {GUEST} --version)" = {shlex.quote(version.removeprefix("v"))} || exit 1
{codex_check}
forge lanes --json || exit 5''')
    problems = {1: "has the wrong Forge version or no installed Forge round runner",
                2: "has no signed-in Codex", 3: "has no working Codex kit",
                4: "does not trust this repo in Codex"}
    if probe.returncode:
        raise box.ProviderError("readiness", f"{host} {problems.get(probe.returncode, 'could not check its capacity')}")
    lanes = probe.stdout
    if family == "codex":
        kit, _, lanes = lanes.partition("\n")
        if not box_ssh.codex.GOOD.fullmatch(kit):
            raise box.ProviderError("readiness", f"{host} has no working Codex kit")
    try:
        status = json.loads(lanes)
        agents = status["agents"]
        entries = agents["entries"]
        size = int(agents["size"])
        occupied = sum(not run["free"] and not run["waiting"] for run in entries)
        active = sorted({
            Path(run["checkout_root"]).parent.name
            for run in entries
            if not run["free"] and not run["waiting"]
            and run.get("checkout_root") and Path(run["checkout_root"]).name == "worktree"
        })
        active_roots = sorted({
            run["checkout_root"]
            for run in entries
            if not run["free"] and not run["waiting"] and run.get("checkout_root")
        })
        busy = bool(status["busy"]) or occupied >= size
        pressure = _remote_pressure(status.get("machine"))
    except (ValueError, KeyError, TypeError) as error:
        raise box.ProviderError("readiness", f"{host} could not check its capacity") from error
    if not busy and operation == "work":
        from forge.workflows import lane_state as machine

        outstanding = sum(
            1 for run in machine.entries(read_only=True)
            if machine._admitted(run) and run.get("provider") == "ssh"
            and run.get("host") == host and run.get("remote_reserved")
            and run.get("round_id") not in active
        )
        if occupied + outstanding >= size:
            busy = True
    if family != "codex":
        problem, fix = tool_problem(host, saved["clone"], family, cold_read=operation == "read")
        if problem:
            label = "build" if operation == "work" else TURN_NAMES[operation]
            hint = f". To fix it, {fix}" if operation == "read" and fix else ""
            raise box.ProviderError("readiness", f"{host} cannot take this {label}: {problem.rstrip('.')}{hint}")
    if operation == "review":
        check = shlex.quote("""from forge import doctor, repo, review
try:
    review.helper()
except (repo.Refused, OSError) as error:
    print(str(error).splitlines()[0])
    print(doctor.INSTALL['autoreview'])
    raise SystemExit(1)
""")
        done = box_ssh.ssh(host, f'{PYTHON}\n"$python" -I -c {check}')
        if done.returncode:
            hint = "; ".join(done.stdout.splitlines()) or "run forge doctor"
            raise box.ProviderError("readiness", f"{host} needs the pinned Autoreview helper. On {host}, {hint}")
    _sweep_and_check_disk(host, saved["clone"], active, active_roots)
    if busy:
        error = box.ProviderError("busy", f"{host} is busy")
        error.wait_reason = pressure or "all worker places are in use"  # type: ignore[attr-defined] -- carries busy reason to queue wait metadata
        raise error
    return {"remote_size": size, "remote_occupied": occupied, "remote_active": active}


def capacity_watcher(saved: dict[str, Any]) -> box_ssh.CapacityWatch:
    script = f'{PYTHON}\nexec "$python" -I -c {shlex.quote(CAPACITY)}'
    admission = {key: saved[key] for key in ("provider", "host", "round_id")}
    return box_ssh.CapacityWatch(
        saved["host"], script, admission,
        wait_reason=saved.get("wait_reason") or "all worker places are in use",
    )


def prepare_review(tree: Path, saved: dict[str, Any], start: str) -> tuple[str, str]:
    """Send only the two filtered trees and their synthetic commits."""
    git = repo.git
    base = git("commit-tree", f"{start}^{{tree}}", "--no-gpg-sign", "-m", "Review base", cwd=tree)
    head = git("commit-tree", "HEAD^{tree}", "-p", base, "--no-gpg-sign", "-m", "Review head", cwd=tree)
    object_format = git("rev-parse", "--show-object-format", cwd=tree)
    script = f'''set -e
umask 077
run={shlex.quote(folder(saved))}
mkdir "$run" "$run/worktree"
cd "$run/worktree"
git init -q --object-format={shlex.quote(object_format)}
git index-pack --stdin >/dev/null
'''
    try:
        with tempfile.TemporaryFile() as pack:
            subprocess.run(["git", "pack-objects", "--revs", "--stdout"], input=(head + "\n").encode(),
                           cwd=tree, stdout=pack, stderr=subprocess.PIPE, check=True)
            pack.seek(0)
            box_ssh.send(saved["host"], script, pack)
    except (box.ProviderError, OSError, subprocess.CalledProcessError):
        cleanup(saved)
        raise
    return base, head


_HEX_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_FETCH_FAILED = "FORGE_INCREMENTAL_FETCH_FAILED"


def _remote_base_tip(host: str, clone: str, base: str) -> str | None:
    try:
        probe = box_ssh.ssh(host, f"git -C {clone} rev-parse --verify -q {shlex.quote(f'{base}^{{commit}}')}")
    except (box.ProviderError, OSError):
        return None
    if probe.returncode:
        return None
    candidate = probe.stdout.strip()
    return candidate if _HEX_COMMIT.fullmatch(candidate) else None


def _can_use_incremental(top: Path, base: str, remote_tip: str) -> bool:
    if repo.run("git", "cat-file", "-e", f"{remote_tip}^{{commit}}", cwd=top).returncode:
        return False
    if repo.run("git", "merge-base", "--is-ancestor", remote_tip, base, cwd=top).returncode:
        return False
    # Avoid calling git bundle create when HEAD and base are both reachable from remote_tip.
    ahead = repo.run("git", "rev-list", "-n", "1", "HEAD", base, f"^{remote_tip}", cwd=top)
    return ahead.returncode == 0 and bool(ahead.stdout.strip())


def _bundle_heads(top: Path, bundle: Path) -> dict[str, str]:
    heads: dict[str, str] = {}
    for line in repo.git("bundle", "list-heads", str(bundle), cwd=top).splitlines():
        tip, sep, ref = line.partition(" ")
        if sep:
            heads[ref] = tip
    return heads


def _send_bundle(top: Path, saved: dict[str, Any], bundle: Path, base: str,
                 directory: str, clone: str, branch: str, *, incremental: bool) -> str:
    heads = _bundle_heads(top, bundle)
    # Another checkout can fetch while we prepare. Use the actual base sent in this bundle,
    # or local rev-parse when an incremental bundle omits base because base == remote_tip.
    has_base = base in heads
    base_tip = heads[base] if has_base else repo.git("rev-parse", base, cwd=top)
    fetch_refs = f"HEAD:refs/heads/{branch}"
    if has_base:
        fetch_refs += f" {shlex.quote(f'+{base}:{base}')}"
    if incremental:
        fetch_cmd = (f'if ! git -C "$clone" fetch -q --atomic "$run/input.bundle" {fetch_refs}; then\n'
                     f'    rm -rf "$run"\n'
                     f'    echo {_FETCH_FAILED} >&2\n'
                     f'    exit 1\n'
                     f'fi')
    else:
        fetch_cmd = f'git -C "$clone" fetch -q --atomic "$run/input.bundle" {fetch_refs}'
    # Codex finds the linked worktree's project hooks at the clone root.
    hooks = (f"git -C \"$clone\" restore --source={shlex.quote(base_tip)} --worktree "
             "-- .codex/hooks.json .codex/config.toml") if saved.get("tool", "codex") == "codex" else ""
    checkout = f'git -C "$clone" worktree add -q "$run/worktree" {branch}'
    if saved["operation"] == "read" and saved["tool"] == "antigravity":
        clean_checkout = shlex.quote("""from pathlib import Path
import subprocess, sys, tempfile
from forge import antigravity
with tempfile.TemporaryDirectory() as tmp, antigravity.clean_git(Path(tmp), checkout=Path(sys.argv[1])):
    subprocess.run(['git', '-C', sys.argv[1], 'worktree', 'add', '-q', *sys.argv[2:]], check=True)
""")
        checkout = f'{PYTHON}\n"$python" -I -c {clean_checkout} "$clone" "$run/worktree" {branch}'
    script = f'''set -e
umask 077
run={directory}; clone={clone}
mkdir "$run"
cat > "$run/input.bundle"
{fetch_cmd}
rm "$run/input.bundle"
git -C "$clone" symbolic-ref refs/remotes/origin/HEAD {shlex.quote(base)}
{hooks}
{checkout}
'''
    with bundle.open("rb") as source:
        box_ssh.send(saved["host"], script, source)
    return base_tip


def prepare(top: Path, saved: dict[str, Any]) -> str:
    directory = shlex.quote(folder(saved))
    clone = shlex.quote(saved["clone"])
    branch = shlex.quote(_branch(saved))
    base = f"refs/remotes/origin/{repo.default_branch(top)}"
    remote_tip = _remote_base_tip(saved["host"], clone, base)
    with tempfile.TemporaryDirectory(prefix="forge-round-") as temporary:
        bundle = Path(temporary) / "input.bundle"
        incremental = False
        if remote_tip and _can_use_incremental(top, base, remote_tip):
            created = repo.run("git", "bundle", "create", str(bundle), "HEAD", base, f"^{remote_tip}", cwd=top)
            incremental = created.returncode == 0
        if not incremental:
            repo.git("bundle", "create", str(bundle), "HEAD", base, cwd=top)
        try:
            return _send_bundle(top, saved, bundle, base, directory, clone, branch, incremental=incremental)
        except box.ProviderError as error:
            if not incremental or _FETCH_FAILED not in str(error):
                cleanup(saved)
                raise
            repo.git("bundle", "create", str(bundle), "HEAD", base, cwd=top)
            try:
                return _send_bundle(top, saved, bundle, base, directory, clone, branch, incremental=False)
            except (box.ProviderError, OSError, subprocess.CalledProcessError):
                cleanup(saved)
                raise
        except (OSError, subprocess.CalledProcessError):
            cleanup(saved)
            raise


def launch(request: Request, saved: dict[str, Any], started: Callable[[int], None],
           emit: Callable[[str], None]) -> None:
    run = shlex.quote(folder(saved))
    script = f'''set -e
{PYTHON}
run={run}
export FORGE_BOX_AGY_PROFILE={shlex.quote(box_ssh.agy_profile(saved["clone"]))}
umask 077
cat > "$run/request.json"
: > "$run/output.log"
nohup "$python" -I -c {shlex.quote(LAUNCHER)} "$run" {GUEST} \
  </dev/null >>"$run/output.log" 2>&1 &
exec "$python" -I -c {shlex.quote(RELAY)} "$run" "$!"
'''
    box_ssh.stream(saved["host"], script, json.dumps(asdict(request)), started, emit)


def prepared_result(saved: dict[str, Any], retry: str, *, discard: bool = False) -> Result | None:
    run = shlex.quote(folder(saved))
    try:
        ended = box_ssh.ssh(saved["host"], f'''run={run}
test -f "$run/.done" || exit 1
if test "$(cat "$run/.done")" = 0; then
    cat "$run/result.json"
fi''')
        if ended.returncode:
            raise box.ProviderError("pending", "Forge could not confirm that the turn ended")
    except (box.ProviderError, OSError) as error:
        raise repo.Refused(f"Forge cannot check the {TURN_NAMES[saved['operation']]} "
                           f"on {saved['host']}: {error}.", retry) from error
    if discard:
        return None
    try:
        return Result(**json.loads(ended.stdout))
    except (ValueError, TypeError):
        return Result("failed", "", "", "")


def plan_request(saved: dict[str, Any], retry: str) -> Request:
    try:
        received = box_ssh.ssh(saved["host"], f"cat {shlex.quote(posixpath.join(folder(saved), 'request.json'))}")
        if received.returncode:
            raise box.ProviderError("request", "the saved request is unavailable")
        request = Request(**json.loads(received.stdout))
        if not isinstance(request.inputs, dict):
            raise ValueError("invalid plan inputs")
        return request
    except (box.ProviderError, OSError, ValueError, TypeError) as error:
        raise repo.Refused(f"Forge cannot load the plan request on {saved['host']}: {error}.", retry) from error


def collect(top: Path, saved: dict[str, Any]) -> tuple[Result, str]:
    run = shlex.quote(folder(saved))
    clone = shlex.quote(saved["clone"])
    branch = _branch(saved)
    ended = box_ssh.ssh(saved["host"], f'''run={run}
test -d "$run" || exit 1
if test -f "$run/.done" && test "$(cat "$run/.done")" = 0; then
    cat "$run/result.json"
elif test -f "$run/.done"; then
    git -C {clone} rev-parse refs/heads/{shlex.quote(branch)}
    git -C "$run/worktree" status --porcelain -uall
else
    exit 1
fi''')
    if ended.returncode:
        raise box.ProviderError("pending", f"the round may still run at {folder(saved)}. "
                                "Check the round on the Linux machine before retrying")
    try:
        result = Result(**json.loads(ended.stdout))
    except (ValueError, TypeError):
        head, _, dirty = ended.stdout.partition("\n")
        result = Result("failed", "", head, dirty)
    ref = f"refs/forge-rounds/{saved['round_id']}"
    fetched = repo.run("git", "-c", f"core.sshCommand={shlex.join(box_ssh.SSH)}", "-c", "ssh.variant=ssh",
                       "fetch", "--no-tags", f"{saved['host']}:{saved['clone']}",
                       f"refs/heads/{branch}:{ref}", cwd=top)
    if fetched.returncode:
        raise box.ProviderError("fetch", fetched.stderr.strip())
    return result, ref
