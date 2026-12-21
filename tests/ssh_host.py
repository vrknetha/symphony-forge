"""A stand-in for a Linux machine reached with ssh: a folder with its own home, programs and git.

The `ssh` program it installs runs the command with `sh -c` in that home. Like the real ssh, it
relays its pipes, so ending it closes the command's stdin. Not a test file.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from conftest import FORGE_SHIM, IDLE_MACHINE, ROOT, _install, _install_claude_sdk

AUTOREVIEW_PIN = "cde3fcb2cbc032eeed269f975979f09ed023d8fe"

SSH = '''#!{python}
import json, os, shutil, subprocess, sys, threading, time
hosts = {hosts!r}
args, host, command, i = sys.argv[1:], None, "", 0
while i < len(args):
    if args[i] in ("-o", "-p", "-l", "-i", "-F"):
        i += 2
    elif args[i].startswith("-"):
        i += 1
    else:
        host, command = args[i], " ".join(args[i + 1:])
        break
home = os.path.join(hosts, host or "", "home")
with open(os.path.join(hosts, "ssh-calls.jsonl"), "a", encoding="utf-8") as log:
    log.write(json.dumps({{"host": host, "command": command}}) + "\\n")
def cut(text):
    print(text, file=sys.stderr)
    sys.exit(255)
if not os.path.isdir(home) or os.path.exists(os.path.join(hosts, host, "down")):
    cut("ssh: Could not resolve hostname " + str(host))
for name in os.listdir(os.path.join(hosts, host)):
    if name.startswith("fail-") and name[5:] in command:
        os.remove(os.path.join(hosts, host, name))
        cut("ssh: connect to host " + host + " failed")
    if name.startswith("hold-") and name[5:] in command:
        gate = os.path.join(hosts, host, name)
        while os.path.exists(gate):
            time.sleep(0.05)
env = {{k: v for k, v in os.environ.items() if not k.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_", "FORGE_", "PYTEST_", "AUTOREVIEW"))
       and k not in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")}}
path = [folder for folder in env["PATH"].split(os.pathsep)
        if not any(shutil.which(tool, path=folder) for tool in ("claude", "agy"))]
env.update(HOME=home, XDG_CONFIG_HOME=home + "/.config", XDG_DATA_HOME=home + "/.local/share",
           CODEX_HOME=home + "/.codex", PATH=os.pathsep.join([home + "/.local/bin", *path]),
           PYTHONPATH=home + "/.local/bin")
env.pop("CODEX_BIN", None)
env.pop("AGY_BIN", None)
child = subprocess.Popen(["sh", "-c", command], cwd=home, env=env, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
def feed():
    try:
        while data := os.read(0, 65536):
            child.stdin.write(data)
            child.stdin.flush()
    except OSError:
        pass
    finally:
        try:
            child.stdin.close()
        except OSError:
            pass
def copy(src, fd):
    while data := src.read1(65536):
        os.write(fd, data)
threads = [threading.Thread(target=feed, daemon=True),
           threading.Thread(target=copy, args=(child.stdout, 1)),
           threading.Thread(target=copy, args=(child.stderr, 2))]
for thread in threads:
    thread.start()
code = child.wait()
for thread in threads[1:]:
    thread.join()
disconnect = os.path.join(hosts, host, "disconnect-round")
if "nohup" in command and os.path.exists(disconnect):
    os.remove(disconnect)
    cut("ssh: connection dropped after the remote build")
sys.exit(code)
'''


class Host:
    def __init__(self, repo, name: str, kit: Path):
        self.name, self.hosts = name, repo.path.parent / "hosts"
        self.folder = self.hosts / name
        self.home = self.folder / "home"
        self.kit = kit
        (self.home / ".local/bin").mkdir(parents=True)
        self.program("codex", 'if [ "$1 $2" = "login status" ]; then [ -f "$HOME/.codex/auth.json" ]; exit $?; fi; exit 0')
        self.tool_dir = self.home / ".local/share/uv/tools"
        self.program("uv", f'[ "$1 $2" = "tool dir" ] && {{ echo {shlex.quote(str(self.tool_dir))}; exit 0; }}\n'
                           'echo "$*" >> "$HOME/uv.log"\n'
                           '[ "$1" = venv ] && { for last; do :; done; mkdir -p "$(dirname "$last")"; '
                           'case "$last" in */claude-sdk/*) cp -a "$HOME/claude-kit" "$last";; '
                           f'*) cp -a "{kit}" "$last";; esac; }}\nexit 0')
        self._load = 0.0
        self._cores = 4
        self._site: Path | None = None
        self._relay_log: Path | None = None
        self._queue_log: Path | None = None
        self.forge()
        self.cores(4)
        upstream = ROOT / "tests/fixtures" / f"autoreview-{AUTOREVIEW_PIN[:8]}" / "scripts/autoreview"
        url = f"https://raw.githubusercontent.com/openclaw/agent-skills/{AUTOREVIEW_PIN}/skills/autoreview/scripts/autoreview"
        self.program("curl", 'for url; do :; done\n'
                             f'[ "$url" = {shlex.quote(url)} ] || exit 22\n'
                             f'cat {shlex.quote(str(upstream))}')

    def program(self, name: str, body: str) -> None:
        _install(self.home / ".local/bin", name, "#!/bin/sh\n" + body + "\n")

    def cores(self, count: int) -> None:
        self.program("getconf", f'[ "$1" = _NPROCESSORS_ONLN ] && {{ echo {count}; exit 0; }}; '
                                'exec /usr/bin/getconf "$@"')

    def forge(self, version: str | None = None, load: float = 0.0, cores: int = 4) -> None:
        """The test's own forge, with a load and processor count, or a forge of another version."""
        target = self.home / ".local/bin/forge"
        if version:
            self.program("forge", f'echo "forge {version}"')
            return
        self._load, self._cores = load, cores
        text = FORGE_SHIM.format(python=sys.executable, src=str(ROOT / "src")).replace(
            "(0.0, 0.0, 0.0)", repr((load,) * 3)).replace(
            "from forge.cli import main", f"import os\nos.cpu_count = os.process_cpu_count = lambda: {cores}\n"
            "from forge.cli import main")
        _install(target.parent, "forge", text)
        if self._site is not None:
            self._write_sitecustomize(self._site)
        else:
            (self.home / ".load").write_text(str(self._load), encoding="utf-8")

    def trace_activity(self, relay_log: Path, queue_log: Path) -> None:
        """Record relay idle checks and remote queue-file reads in the guest Python."""
        self._relay_log = relay_log
        self._queue_log = queue_log
        if self._site is not None:
            self._write_sitecustomize(self._site)

    def _write_sitecustomize(self, site: Path) -> None:
        load_file = self.home / ".load"
        load_file.write_text(str(self._load), encoding="utf-8")
        parts = [
            "import os, sys, time",
            "from pathlib import Path",
            f"_LOAD_FILE = Path({str(load_file)!r})",
            "def _test_load():",
            "    try:",
            "        v = float(_LOAD_FILE.read_text(encoding='utf-8').strip())",
            "    except (OSError, ValueError):",
            f"        v = {self._load!r}",
            "    return (v, v, v)",
            "os.getloadavg = _test_load",
            f"os.cpu_count = os.process_cpu_count = lambda: {self._cores}",
            IDLE_MACHINE,
        ]
        if self._relay_log is not None:
            parts.append(
                f"if len(sys.argv) >= 3 and sys.argv[2].isdigit() and (Path(sys.argv[1]) / 'output.log').exists():\n"
                f"    import atexit as _atexit, io as _io\n"
                f"    _relay_log = Path({str(self._relay_log)!r})\n"
                f"    _relay_run = Path(sys.argv[1])\n"
                f"    _relay_open = _io.open\n"
                f"    _real_stat, _real_lstat, _real_sleep, _real_waitpid = os.stat, os.lstat, time.sleep, os.waitpid\n"
                f"    def _note(event):\n"
                f"        with _relay_open(_relay_log, 'a', encoding='utf-8') as out:\n"
                f"            out.write(f'{{os.getpid()}}:{{event}}\\n')\n"
                f"    def _note_exit():\n"
                f"        try:\n"
                f"            _note(f'output_bytes:{{(_relay_run / \"output.log\").stat().st_size}}')\n"
                f"            _done_path = _relay_run / '.done'\n"
                f"            if _done_path.is_file():\n"
                f"                _note(f'done:{{_done_path.read_text(encoding=\"utf-8\")}}')\n"
                f"        except OSError:\n"
                f"            pass\n"
                f"    _atexit.register(_note_exit)\n"
                f"    def _traced_stat(path, *args, **kwargs):\n"
                f"        if isinstance(path, (str, bytes, os.PathLike)) and os.path.basename(os.fsdecode(path)) == '.done':\n"
                f"            _note('check_done')\n"
                f"        return _real_stat(path, *args, **kwargs)\n"
                f"    def _traced_lstat(path, *args, **kwargs):\n"
                f"        if isinstance(path, (str, bytes, os.PathLike)) and os.path.basename(os.fsdecode(path)) == '.done':\n"
                f"            _note('check_done')\n"
                f"        return _real_lstat(path, *args, **kwargs)\n"
                f"    def _traced_sleep(secs):\n"
                f"        _note(f'sleep:{{secs}}')\n"
                f"        return _real_sleep(secs)\n"
                f"    def _traced_waitpid(pid, opts):\n"
                f"        _note(f'waitpid:{{opts}}')\n"
                f"        return _real_waitpid(pid, opts)\n"
                f"    os.stat, os.lstat, time.sleep, os.waitpid = _traced_stat, _traced_lstat, _traced_sleep, _traced_waitpid\n"
            )
        if self._queue_log is not None:
            parts.append(
                f"import builtins as _builtins, io as _io\n"
                f"_queue_log = Path({str(self._queue_log)!r})\n"
                f"_real_io_open, _real_os_open = _io.open, os.open\n"
                f"_evtonly = getattr(os, 'O_EVTONLY', 0)\n"
                f"def _note_queue_read():\n"
                f"    with _real_io_open(_queue_log, 'a', encoding='utf-8') as out:\n"
                f"        out.write(f'{{os.getpid()}}\\n')\n"
                f"def _traced_open(file, mode='r', *args, **kwargs):\n"
                f"    if (isinstance(file, (str, bytes, os.PathLike)) and 'r' in str(mode)\n"
                f"            and os.path.basename(os.fsdecode(file)) == 'agent-runs.json'):\n"
                f"        _note_queue_read()\n"
                f"    return _real_io_open(file, mode, *args, **kwargs)\n"
                f"def _traced_os_open(path, flags, *args, **kwargs):\n"
                f"    if (isinstance(path, (str, bytes, os.PathLike)) and not (flags & _evtonly)\n"
                f"            and (flags & (os.O_WRONLY | os.O_RDWR)) == 0\n"
                f"            and os.path.basename(os.fsdecode(path)) == 'agent-runs.json'):\n"
                f"        _note_queue_read()\n"
                f"    return _real_os_open(path, flags, *args, **kwargs)\n"
                f"_io.open = _builtins.open = _traced_open\n"
                f"os.open = _traced_os_open\n"
            )
        (site / "sitecustomize.py").write_text("\n".join(parts) + "\n", encoding="utf-8")

    def install_round_runner(self) -> None:
        """Install this checkout's Forge package in the isolated guest Python."""
        env = self.tool_dir / "symphony-forge"
        subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(env)],
                       check=True, capture_output=True, timeout=60)
        python = env / "bin/python"
        site = Path(subprocess.run([python, "-I", "-c",
                                    "import sysconfig; print(sysconfig.get_path('purelib'))"],
                                   check=True, capture_output=True, text=True, timeout=10).stdout.strip())
        shutil.copytree(ROOT / "src/forge", site / "forge", ignore=shutil.ignore_patterns("__pycache__"))
        import watchdog
        for entry in Path(watchdog.__file__).resolve().parent.parent.glob("*watchdog*"):
            dest = site / entry.name
            if entry.is_dir():
                shutil.copytree(entry, dest, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(entry, dest)
        self._site = site
        self._write_sitecustomize(site)

    def install_codex_app_server(self) -> None:
        """Let the remote SDK find the same app-server stand-in through host PATH."""
        _install(self.home / ".local/bin", "codex-app-server",
                 (ROOT / "tests/stubs/codex-app-server").read_text(encoding="utf-8"))

    def install_claude(self) -> None:
        self.program("claude", 'test "$1 $2" = "auth status"')
        _install_claude_sdk(self.home / ".local/bin", self.home / ".local/share")

    def install_antigravity(self) -> None:
        _install(self.home / ".local/bin", "agy", (ROOT / "tests/stubs/agy").read_text("utf-8"))

    def pause_lanes(self) -> None:
        """Hold the readiness probe so a test can advance the default during preparation."""
        executable = self.home / ".local/bin/forge"
        original = self.home / ".local/bin/forge-original"
        executable.rename(original)
        _install(self.home / ".local/bin", "forge", f'''#!{sys.executable}
import os, sys, time
from pathlib import Path

if sys.argv[1:] == ["lanes", "--json"]:
    home = Path(os.environ["HOME"])
    ready, release = home / "lanes-ready", home / "lanes-release"
    ready.touch()
    deadline = time.monotonic() + 60
    while not release.exists() and time.monotonic() < deadline:
        time.sleep(.05)
    if not release.exists():
        sys.exit(1)
os.execv({json.dumps(str(original))}, [{json.dumps(str(original))}, *sys.argv[1:]])
''')

    def sign_in(self) -> None:
        (self.home / ".codex").mkdir(exist_ok=True)
        (self.home / ".codex/auth.json").write_text("{}", encoding="utf-8")

    def trust(self, path: str) -> None:
        (self.home / ".codex").mkdir(exist_ok=True)
        with (self.home / ".codex/config.toml").open("a", encoding="utf-8") as out:
            out.write(f'[projects.{json.dumps(path)}]\ntrust_level = "trusted"\n')

    def down(self, on: bool = True) -> None:
        (self.folder / "down").touch() if on else (self.folder / "down").unlink()

    def no_git(self, on: bool = True) -> None:
        if on:
            self.program("git", "exit 127")
        else:
            (self.home / ".local/bin/git").unlink()

    def fail(self, word: str) -> None:
        (self.folder / f"fail-{word}").touch()

    def hold(self, word: str, on: bool = True) -> None:
        gate = self.folder / f"hold-{word}"
        gate.touch() if on else gate.unlink(missing_ok=True)

    def disconnect_round(self) -> None:
        (self.folder / "disconnect-round").touch()

    def run(self, script: str) -> subprocess.CompletedProcess[str]:
        """Run a shell script on the machine, as the stand-in ssh does."""
        return subprocess.run(["ssh", self.name, script], capture_output=True, text=True, timeout=60)

    def git(self, *args: str) -> str:
        done = self.run("git " + " ".join(f"'{a}'" for a in args))
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    def calls(self) -> list[str]:
        log = self.hosts / "ssh-calls.jsonl"
        return [json.loads(line)["command"] for line in log.read_text("utf-8").splitlines()] if log.exists() else []


def machine(repo, name: str = "devbox", kit: Path | None = None) -> Host:
    """Put a stand-in ssh first on PATH and make the machine NAME."""
    _install(repo.bin, "ssh", SSH.format(python=sys.executable, hosts=str(repo.path.parent / "hosts")))
    data = Path(kit or os.environ["XDG_DATA_HOME"])
    env = data / "forge" / "codex-sdk"
    host = Host(repo, name, next(p for p in env.glob("openai-codex-*") if p.is_dir()))
    host.install_codex_app_server()
    return host


def setup_machine(repo, monkeypatch, sdk_data: Path, name: str = "devbox", *,
                  claude: bool = False) -> tuple[Host, Path]:
    """Set up a signed-in test machine for a repo that already has boxes = "ssh" on main."""
    program = repo.bin / "codex-app-server"
    _install(repo.bin, "codex-app-server",
             (ROOT / "tests/stubs/codex-app-server").read_text(encoding="utf-8"))
    monkeypatch.setenv("CODEX_BIN", str(program))
    monkeypatch.setenv("XDG_DATA_HOME", str(sdk_data))
    host = machine(repo, name)
    host.install_round_runner()
    host.sign_in()

    setup = repo.forge("lanes", "--box", "setup", "--host", name)
    assert setup.returncode == 1 and f"Codex on {name} does not trust" in setup.stderr, setup.stderr
    clone = next(host.home.glob("forge-host/*/clone"))
    host.trust(str(clone))
    if claude:
        host.install_claude()
    setup = repo.forge("lanes", "--box", "setup", "--host", name)
    assert setup.returncode == 0, setup.stderr
    return host, clone
