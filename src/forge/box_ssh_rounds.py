"""Admission, Git transfer and process supervision for the SSH provider."""
from __future__ import annotations

import json
import posixpath
import shlex
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

from forge import box, box_ssh, repo
from forge.box_rounds import TURN_NAMES, Request, Result

PYTHON = '''tools=$(uv tool dir) || exit 1
python="$tools/symphony-forge/bin/python"
[ -x "$python" ] || python="$tools/forge/bin/python"
[ -x "$python" ] || exit 1
export PATH="$(dirname "$python"):$PATH"
'''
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

RELAY = """import os, sys, time
from pathlib import Path

run, pid = Path(sys.argv[1]), int(sys.argv[2])
with (run / 'output.log').open('rb') as log:
    while True:
        ended = (run / '.done').exists()
        sys.stdout.buffer.write(log.read())
        sys.stdout.buffer.flush()
        if ended:
            if (run / '.done').read_text() == 'stopped':
                sys.exit(1)
            break
        try:
            if not os.waitpid(pid, os.WNOHANG)[0]:
                time.sleep(.1)
                continue
        except ChildProcessError:
            pass
        if not (run / '.done').exists():
            sys.exit(1)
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


def folder(saved: dict[str, Any]) -> str:
    return posixpath.join(posixpath.dirname(saved["clone"]), "runs", saved["round_id"])


def _branch(saved: dict[str, Any]) -> str:
    return f"forge-round/{saved['round_id']}/{saved['branch']}"


def ready(saved: dict[str, Any], version: str, family: str, operation: str = "work") -> None:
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
        occupied = sum(not run["free"] and not run["waiting"] for run in agents["entries"])
        busy = status["busy"] or occupied >= agents["size"]
    except (ValueError, KeyError, TypeError) as error:
        raise box.ProviderError("readiness", f"{host} could not check its capacity") from error
    if busy:
        raise box.ProviderError("busy", f"{host} is busy")
    if family != "codex":
        problem, fix = box_ssh.tool_problem(host, saved["clone"], family, cold_read=operation == "read")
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
    with tempfile.TemporaryFile() as pack:
        subprocess.run(["git", "pack-objects", "--revs", "--stdout"], input=(head + "\n").encode(),
                       cwd=tree, stdout=pack, stderr=subprocess.PIPE, check=True)
        pack.seek(0)
        sent = subprocess.run([*box_ssh.SSH, saved["host"], box_ssh.PATH + script],
                              stdin=pack, capture_output=True)
    if sent.returncode:
        raise box.ProviderError("transfer", sent.stderr.decode("utf-8", errors="replace").strip())
    return base, head


def prepare(top: Path, saved: dict[str, Any]) -> str:
    directory = shlex.quote(folder(saved))
    clone = shlex.quote(saved["clone"])
    branch = shlex.quote(_branch(saved))
    base = f"refs/remotes/origin/{repo.default_branch(top)}"
    with tempfile.TemporaryDirectory(prefix="forge-round-") as temporary:
        bundle = Path(temporary) / "input.bundle"
        repo.git("bundle", "create", str(bundle), "HEAD", base, cwd=top)
        # Another checkout can fetch while we prepare. Use the actual base sent in this bundle.
        base_tip = repo.git("bundle", "list-heads", str(bundle), base, cwd=top).partition(" ")[0]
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
git -C "$clone" fetch -q --atomic "$run/input.bundle" HEAD:refs/heads/{branch} {shlex.quote(f"+{base}:{base}")}
rm "$run/input.bundle"
git -C "$clone" symbolic-ref refs/remotes/origin/HEAD {shlex.quote(base)}
{hooks}
{checkout}
'''
        with bundle.open("rb") as source:
            sent = subprocess.run([*box_ssh.SSH, saved["host"], box_ssh.PATH + script],
                                  stdin=source, capture_output=True)
    if sent.returncode:
        raise box.ProviderError("transfer", sent.stderr.decode("utf-8", errors="replace").strip())
    return base_tip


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
    with subprocess.Popen([*box_ssh.SSH, saved["host"], box_ssh.PATH + script],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as process:
        try:
            started(process.pid)
            assert process.stdin is not None and process.stdout is not None
            with process.stdin:
                process.stdin.write(json.dumps(asdict(request)) + "\n")
            for line in process.stdout:
                emit(line)
            if status := process.wait():
                raise box.ProviderError("ssh", f"the connection ended with status {status}")
        finally:
            if process.poll() is None:
                process.terminate()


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
