"""SSH scripts, transfers and streamed output for a Linux machine."""
import contextlib
import json
import posixpath
import re
import shlex
import subprocess
import threading
from pathlib import Path
from typing import Any, BinaryIO, Callable

from forge.adapters import box, codex
from forge.git import transport

PYTHON = '''tools=$(uv tool dir) || exit 1
python="$tools/symphony-forge/bin/python"
[ -x "$python" ] || python="$tools/forge/bin/python"
[ -x "$python" ] || exit 1
export PATH="$(dirname "$python"):$PATH"
'''
# The SSH launcher writes runs/<round>/.done after the driver exits.
DONE = ".done"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=30",
       "-o", "ServerAliveCountMax=4"]
NAME = re.compile(r"[A-Za-z0-9_.@:%\[\]-]+")
PATH = 'PATH="$HOME/.local/bin:$PATH"; '
KIT = f'"${{XDG_DATA_HOME:-$HOME/.local/share}}/forge/codex-sdk/openai-codex-{codex.SDK_PIN}"'
CONFIG = '"${CODEX_HOME:-$HOME/.codex}/config.toml"'
SETUP_REVIEW_AND_TRUST = """
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

clone, pin = sys.argv[1:]
skill = Path.home() / ".codex/skills/autoreview"
helper = skill / "scripts/autoreview"
stamp = skill / ".upstream-sha"
if not (helper.is_file() and os.access(helper, os.X_OK) and stamp.is_file()
        and stamp.read_text(encoding="utf-8").strip() == pin):
    helper.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://raw.githubusercontent.com/openclaw/agent-skills/{pin}/skills/autoreview/scripts/autoreview"
    with TemporaryDirectory(dir=skill) as staging:
        download = Path(staging) / "autoreview"
        with download.open("wb") as out:
            result = subprocess.run(["curl", "-fsSL", "--max-time", "60", url], stdout=out)
        if result.returncode or not download.stat().st_size:
            sys.exit("Could not download the pinned Autoreview helper.")
        download.chmod(0o755)
        downloaded_pin = Path(staging) / stamp.name
        downloaded_pin.write_text(pin + "\\n", encoding="utf-8")
        download.replace(helper)
        downloaded_pin.replace(stamp)

config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()) / ".claude.json"
config = config.resolve()
try:
    settings = json.loads(config.read_text(encoding="utf-8"))
except FileNotFoundError:
    settings = {}
except (UnicodeError, ValueError):
    sys.exit(f"Claude Code settings in {config} are not valid JSON. Repair the file and run setup again.")
project = settings.setdefault("projects", {}).setdefault(str(Path(clone).resolve()), {})
if project.get("hasTrustDialogAccepted") is not True:
    project["hasTrustDialogAccepted"] = True
    config.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=config.parent) as staging:
        pending = Path(staging) / config.name
        pending.touch(mode=0o600)
        pending.write_text(json.dumps(settings, indent=2) + "\\n", encoding="utf-8")
        pending.replace(config)
"""
PROBE_TOOLS = """
from pathlib import Path
import subprocess
import sys
from forge import antigravity, claude_sdk, repo

family, clone, setup, mode = sys.argv[1:]
if family == 'claude':
    if setup == 'yes' and claude_sdk.sdk_problem():
        try:
            claude_sdk.install()
        except repo.Refused as error:
            sys.exit(str(error).splitlines()[0])
    problem = claude_sdk.sdk_problem()
    if not problem and setup == 'yes' and subprocess.run(
        ['claude', 'auth', 'status'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ).returncode:
        print('Claude Code is not signed in.', file=sys.stderr)
        sys.exit(2)
else:
    problem = antigravity.problem()
    if not problem:
        signed_in, reason = antigravity.signed_in(Path(clone), mode=mode)
        if signed_in is not True:
            problem = "Forge's Antigravity profile is not signed in." if signed_in is False else reason
if problem:
    sys.exit(problem)
"""


def agy_profile(clone: str) -> str:
    return posixpath.join(posixpath.dirname(clone), "antigravity")


def ssh(host: str, script: str, *, input: str | None = None):
    """Run a script on the machine; ssh's own failure (exit 255) is a ProviderError."""
    done = transport.run(*SSH, host, PATH + script, input=input)
    if done.returncode == 255:
        raise box.ProviderError("ssh", _last(done.stderr))
    return done


def _last(text: str) -> str:
    return (text.strip().splitlines() or [""])[-1]


def _holds(top: Path, saved: dict[str, Any]) -> dict[str, Any]:
    """What Forge's folder on the machine holds: running rounds, loose files, stashes, commits not back."""
    tips = transport.git("for-each-ref", "--format=%(objectname)", "refs/heads", "refs/remotes", cwd=top)
    out = ssh(saved["host"], f'''F={shlex.quote(posixpath.dirname(saved["clone"]))}; C="$F/clone"
[ -d "$F" ] || exit 0
cd "$F" || {{ echo "ERR cannot open $F"; exit 0; }}
known=""; while read s; do git -C "$C" cat-file -e "$s^{{commit}}" 2>/dev/null && known="$known $s"; done
git --version >/dev/null 2>&1 || echo "ERR git does not run"
for d in runs/*; do
  [ -f "$d/process.json" ] || [ -f "$d/request.json" ] || continue
  [ -f "$d/{DONE}" ] || echo "RUN $d"; done
gits=$(find runs -name .git -type f 2>&1) || echo "ERR find: $gits"
for g in $gits; do d=$(dirname "$g")
  st=$(git -C "$d" status --porcelain -uall --ignored 2>&1) || {{ echo "ERR status of $d: $st"; continue; }}
  printf '%s\\n' "$st" | sed "s|^|FILE $d |"; done
st=$(git -C "$C" stash list 2>&1) || echo "ERR stash list: $st"
[ -z "$st" ] || printf '%s\\n' "$st" | sed 's/^/STASH /'
bs=$(git -C "$C" for-each-ref --format='%(refname:short) %(objectname)' refs/heads 2>&1) || echo "ERR branches: $bs"
printf '%s\\n' "$bs" | while read b s; do [ -n "$b" ] || continue
  n=$(git -C "$C" rev-list --count "$s" --not $known 2>&1) || {{ echo "ERR commits of $b: $n"; continue; }}
  echo "BRANCH $b $n"; done
exit 0''', input=tips + "\n")
    if out.returncode or "\nERR " in "\n" + out.stdout:
        error = next((line[4:] for line in out.stdout.splitlines() if line.startswith("ERR ")), _last(out.stderr))
        raise box.ProviderError("inspect", error)
    found: dict[str, Any] = {"running": None, "files": {}, "stash": [], "branches": []}
    for line in out.stdout.splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "RUN" and not found["running"]:
            found["running"] = rest
        elif kind == "FILE":
            where, _, entry = rest.partition(" ")
            path = entry[3:].strip('"')
            if not (entry.startswith("!!") and set(path.rstrip("/").split("/")) & transport.CACHES):
                found["files"].setdefault(where, []).append(path + (" (ignored)" if entry.startswith("!!") else ""))
        elif kind == "STASH":
            found["stash"].append(rest)
        elif kind == "BRANCH" and rest.rsplit(" ", 1)[1] != "0":
            found["branches"].append(rest.rsplit(" ", 1))
    return found


def send(host: str, script: str, source: BinaryIO) -> None:
    sent = subprocess.run([*SSH, host, PATH + script],
                          stdin=source, capture_output=True)
    if sent.returncode:
        raise box.ProviderError("transfer", sent.stderr.decode("utf-8", errors="replace").strip())


def stream(host: str, script: str, request: str, started: Callable[[int], None],
           emit: Callable[[str], None]) -> None:
    with subprocess.Popen([*SSH, host, PATH + script],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as process:
        try:
            started(process.pid)
            assert process.stdin is not None and process.stdout is not None
            with process.stdin:
                process.stdin.write(request + "\n")
            for line in process.stdout:
                emit(line)
            if status := process.wait():
                raise box.ProviderError("ssh", f"the connection ended with status {status}")
        finally:
            if process.poll() is None:
                process.terminate()


class CapacityWatch:
    """Demand-only SSH subscription that tracks remote capacity openings until closed."""

    def __init__(self, host: str, script: str, admission: dict[str, Any],
                 wait_reason: str = "all worker places are in use") -> None:
        self.host = host
        self._script = script
        self._admission = admission
        self._process: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._available = 0
        self._active: frozenset[str] = frozenset()
        self._reason = wait_reason
        self._ended = False
        self._closed = False
        self._lock = threading.Lock()

    def start(self, notify: Callable[[], None]) -> None:
        with self._lock:
            if self._closed or self._ended or self._process is not None:
                return
            try:
                process = subprocess.Popen(
                    [*SSH, self.host, PATH + self._script],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, encoding="utf-8", errors="replace",
                )
            except OSError:
                self._ended = True
                return
            self._process = process

        def _read() -> None:
            try:
                assert process.stdout is not None
                for line in process.stdout:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    available = max(0, int(event.get("available") or 0))
                    active = frozenset(str(round_id) for round_id in (event.get("active") or ()))
                    reason = event.get("reason")
                    with self._lock:
                        if self._closed:
                            break
                        self._available = available
                        self._active = active
                        if isinstance(reason, str):
                            self._reason = reason
                    notify()
            except OSError:
                pass
            finally:
                with self._lock:
                    self._available = 0
                    self._ended = True
                notify()

        self._thread = threading.Thread(target=_read, name=f"forge-ssh-cap-{self.host}", daemon=True)
        self._thread.start()

    @property
    def wait_reason(self) -> str:
        with self._lock:
            return self._reason

    def active(self) -> bool:
        with self._lock:
            return not self._closed and not self._ended

    def offer(self) -> tuple[str, int, frozenset[str]] | None:
        with self._lock:
            if self._closed or self._ended or self._available <= 0:
                return None
            return self.host, self._available, self._active

    def admission(self) -> dict[str, Any]:
        return {**self._admission, "free": True, "admitted": True, "remote_reserved": True}

    def try_admit(self, runs: list[dict[str, Any]], lane: list[dict[str, Any]],
                  mine: dict[str, Any], admitted: Callable[[dict[str, Any]], bool]) -> dict[str, Any] | None:
        """Reserve a remote opening for one eligible waiter while tracking unreflected reservations."""
        offer = self.offer()
        if offer is not None:
            host, available, active = offer
            outstanding = sum(
                1 for run in runs
                if admitted(run) and run.get("provider") == "ssh" and run.get("host") == host
                and run.get("remote_reserved") and run.get("round_id") not in active
            )
            ahead = sum(not admitted(run) and run.get("remote_host") == host for run in lane[:lane.index(mine)])
            if outstanding + ahead < available:
                mine.pop("remote_host", None)
                return self.admission()
        if self.active():
            mine["remote_host"] = self.host
        else:
            mine.pop("remote_host", None)
        return None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            process = self._process
            self._process = None
            thread = self._thread
            self._thread = None
        if process is not None:
            if process.stdin is not None:
                with contextlib.suppress(OSError):
                    process.stdin.close()
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    process.terminate()
                try:
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(OSError):
                        process.kill()
                    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                        process.wait(timeout=1.0)
            if process.stdout is not None:
                with contextlib.suppress(OSError):
                    process.stdout.close()
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
