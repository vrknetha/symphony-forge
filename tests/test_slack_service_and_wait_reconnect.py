"""Behavior tests for Slack OS keep-alive service, upgrade restart, and wait auto-reconnect."""
from __future__ import annotations

import json
import os
from pathlib import Path
import plistlib
import stat
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

import pytest

from test_slack_wake import SOURCE

pytestmark = pytest.mark.platform

STORY = "SLACK-LISTENER-RESTART-FIX"
UUID_MAIN = "0195a3c0-1234-7000-8000-000000000042"


@pytest.fixture
def sock_root(tmp_path: Path):
    if os.name == "nt":
        yield tmp_path
        return
    base = "/tmp" if Path("/tmp").is_dir() else None
    with tempfile.TemporaryDirectory(prefix="fsv-", dir=base) as short_dir:
        yield Path(short_dir)

_FAKE_SLACK_SITECUSTOMIZE = """import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace
import slack_sdk
import slack_sdk.socket_mode as socket_mode


class _StubWebClient:
    def __init__(self, *, token, logger=None, **kwargs):
        self.token = token

    def auth_test(self, **kwargs):
        return {"ok": True, "team_id": "T001", "user_id": "UBOT01", "bot_id": "B001"}

    def reactions_add(self, *, channel, timestamp, name, **kwargs):
        return {"ok": True}

    def reactions_remove(self, *, channel, timestamp, name, **kwargs):
        return {"ok": True}

    def conversations_history(self, **kwargs):
        return {"ok": True, "messages": [], "has_more": False}


class _FakeSocketModeClient:
    def __init__(self, *, app_token, web_client, logger, auto_reconnect_enabled=False):
        assert auto_reconnect_enabled is True
        self.app_token = app_token
        self.socket_mode_request_listeners = []
        self._closed = threading.Event()
        self._connected = False

    def is_connected(self):
        return self._connected

    def connect(self):
        self._connected = True
        events_file = os.environ.get("FORGE_TEST_EVENTS_FILE")
        if events_file:
            threading.Thread(target=self._watch_events, args=(Path(events_file),), daemon=True).start()

    def _watch_events(self, path):
        seen = 0
        while not self._closed.is_set():
            if path.is_file():
                lines = path.read_text(encoding="utf-8").splitlines()
                while seen < len(lines) and not self._closed.is_set():
                    raw = lines[seen].strip()
                    seen += 1
                    if not raw:
                        continue
                    value = json.loads(raw)
                    request = SimpleNamespace(
                        type="events_api",
                        envelope_id=value["envelope_id"],
                        payload=value["payload"],
                    )
                    for handler in list(self.socket_mode_request_listeners):
                        handler(self, request)
            time.sleep(0.05)

    def send_socket_mode_response(self, response):
        return None

    def close(self):
        self._connected = False
        self._closed.set()


socket_mode.SocketModeClient = _FakeSocketModeClient
slack_sdk.WebClient = _StubWebClient
"""


def _isolated_env(
    tmp_path: Path,
    extra: dict[str, str] | None = None,
    *,
    xdg_root: Path | None = None,
) -> dict[str, str]:
    home = tmp_path / "home"
    xdg = (xdg_root or tmp_path) / "xdg"
    appdata = tmp_path / "AppData" / "Roaming"
    localappdata = tmp_path / "AppData" / "Local"
    for folder in (home, xdg, appdata, localappdata):
        folder.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "APPDATA": str(appdata),
        "LOCALAPPDATA": str(localappdata),
        "PYTHONPATH": str(SOURCE),
    })
    for key in ("FORGE_SLACK_APP_TOKEN", "FORGE_SLACK_BOT_TOKEN", "CI", "FORGE_NO_RUNNER", "FORGE_BOX_GUEST", "FORGE_SLACK_MANAGED_SERVICE"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def _run_py(code: str, env: dict[str, str], *, cwd: Path | None = None, timeout: float = 20.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _config_dir(env: dict[str, str]) -> Path:
    base = Path(env["APPDATA"]) if os.name == "nt" else Path(env["XDG_CONFIG_HOME"])
    return base / "forge"


def _write_slack_toml(cfg_dir: Path, checkout: Path, *, user_id: str = "UOWNER01", sessions: list[str] | None = None) -> Path:
    cfg_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(cfg_dir, 0o700)
    toml_path = cfg_dir / "slack.toml"
    checkout_key = json.dumps(str(checkout))
    sess_list = json.dumps(sessions or ["main"])
    content = (
        'app_token = "xapp-test-token-do-not-leak"\n'
        'bot_token = "xoxb-test-token-do-not-leak"\n'
        'team_id = "T001"\n'
        f'user_id = "{user_id}"\n'
        "[bots]\n"
        f'B001 = "{user_id}"\n'
        f"[projects.{checkout_key}]\n"
        'channel = "C001"\n'
        f"sessions = {sess_list}\n"
    )
    toml_path.write_text(content, encoding="utf-8")
    if os.name != "nt":
        os.chmod(toml_path, 0o600)
    return cfg_dir


def _init_git_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Test", "-c",
         "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "init"],
        check=True,
    )
    return repo.resolve()


def _make_stub_exe(bin_dir: Path, name: str, log_file: Path, *, exit_code: int = 0, stderr: str = "") -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        script = bin_dir / f"{name}.cmd"
        err_line = f"echo {stderr} 1>&2\r\n" if stderr else ""
        script.write_text(
            f'@echo off\r\necho {name} %* >> "{log_file}"\r\n{err_line}exit /b {exit_code}\r\n',
            encoding="utf-8",
            newline="",
        )
        return script
    script = bin_dir / name
    err_line = f'printf "%s\\n" "{stderr}" >&2\n' if stderr else ""
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "{name} $*" >> "{log_file}"\n'
        f"{err_line}"
        f"exit {exit_code}\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def _make_launchctl_stub(
    bin_dir: Path,
    log_file: Path,
    *,
    bootstrap_rc: int = 1,
    bootout_rc: int = 1,
    load_rc: int = 0,
    unload_rc: int = 0,
    print_rc: int = 0,
    print_stderr: str = "",
) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    py_code = f"""import sys
from pathlib import Path
args = sys.argv[1:]
with Path({json.dumps(str(log_file))}).open("a", encoding="utf-8") as log:
    log.write("launchctl " + " ".join(args) + "\\n")
sub = args[0] if args else ""
if sub == "bootstrap":
    sys.exit({bootstrap_rc})
if sub == "bootout":
    sys.exit({bootout_rc})
if sub == "load":
    sys.exit({load_rc})
if sub == "unload":
    sys.exit({unload_rc})
if sub == "print":
    if {print_stderr!r}:
        sys.stderr.write({print_stderr!r} + "\\n")
    sys.exit({print_rc})
sys.exit(0)
"""
    helper = bin_dir / "_launchctl_stub.py"
    helper.write_text(py_code, encoding="utf-8")
    if os.name == "nt":
        script = bin_dir / "launchctl.cmd"
        script.write_text(
            f'@echo off\r\n"{sys.executable}" "{helper}" %*\r\n',
            encoding="utf-8",
            newline="",
        )
        return script
    script = bin_dir / "launchctl"
    script.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{helper}" "$@"\n',
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def _make_schtasks_stub(
    bin_dir: Path,
    log_file: Path,
    xml_copy: Path,
    *,
    create_rc: int = 0,
    query_rc: int = 0,
    delete_rc: int = 0,
    query_stderr: str = "",
) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    py_code = f"""import shutil, sys
from pathlib import Path
args = sys.argv[1:]
with Path({json.dumps(str(log_file))}).open("a", encoding="utf-8") as log:
    log.write("schtasks " + " ".join(args) + "\\n")
if "/Create" in args:
    if "/XML" in args:
        idx = args.index("/XML")
        if idx + 1 < len(args) and Path(args[idx + 1]).is_file():
            shutil.copyfile(args[idx + 1], Path({json.dumps(str(xml_copy))}))
    sys.exit({create_rc})
if "/Query" in args:
    if {query_stderr!r}:
        sys.stderr.write({query_stderr!r} + "\\n")
    sys.exit({query_rc})
if "/Delete" in args:
    sys.exit({delete_rc})
sys.exit(0)
"""
    helper = bin_dir / "_schtasks_stub.py"
    helper.write_text(py_code, encoding="utf-8")
    if os.name == "nt":
        script = bin_dir / "schtasks.cmd"
        script.write_text(
            f'@echo off\r\n"{sys.executable}" "{helper}" %*\r\n',
            encoding="utf-8",
            newline="",
        )
        return script
    script = bin_dir / "schtasks.cmd"
    script.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{helper}" "$@"\n',
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def _make_forge_slack_wrapper(bin_dir: Path, site_dir: Path) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    pythonpath = f"{site_dir}{os.pathsep}{SOURCE}"
    if os.name == "nt":
        script = bin_dir / "forge-slack.cmd"
        script.write_text(
            f'@echo off\r\nset "PYTHONPATH={pythonpath}"\r\n"{sys.executable}" -m forge.slack %*\r\n',
            encoding="utf-8",
            newline="",
        )
        return script
    script = bin_dir / "forge-slack"
    script.write_text(
        "#!/bin/sh\n"
        f'PYTHONPATH="{pythonpath}" exec "{sys.executable}" -m forge.slack "$@"\n',
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def _write_fake_site(tmp_path: Path) -> Path:
    site_dir = tmp_path / "fake_site"
    site_dir.mkdir(parents=True, exist_ok=True)
    (site_dir / "sitecustomize.py").write_text(_FAKE_SLACK_SITECUSTOMIZE, encoding="utf-8")
    return site_dir


def _poll_json_status(env: dict[str, str], cwd: Path, predicate, *, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    last = {}
    while time.monotonic() < deadline:
        proc = subprocess.run(
            [sys.executable, "-m", "forge.slack", "status", "--json"],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            last = json.loads(proc.stdout)
            if predicate(last):
                return last
        time.sleep(0.05)
    raise AssertionError(f"status did not satisfy predicate within {timeout}s; last={last}")


def _stop_quietly(env: dict[str, str], cwd: Path) -> None:
    subprocess.run(
        [sys.executable, "-m", "forge.slack", "stop"],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )


def test_1_macos_launchd_service_register_and_remove(tmp_path: Path):
    """Done when 1: macOS LaunchAgent plist has RunAtLoad/KeepAlive/managed env, no tokens, reports failures, and removes cleanly."""
    bin_dir = tmp_path / "bin"
    fail_bin = tmp_path / "fail_bin"
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    legacy_loaded_bin = tmp_path / "legacy_loaded_bin"
    legacy_absent_bin = tmp_path / "legacy_absent_bin"
    legacy_unknown_bin = tmp_path / "legacy_unknown_bin"
    calls_log = tmp_path / "launchctl.log"
    fail_log = tmp_path / "launchctl_fail.log"
    legacy_loaded_log = tmp_path / "launchctl_legacy_loaded.log"
    legacy_absent_log = tmp_path / "launchctl_legacy_absent.log"
    legacy_unknown_log = tmp_path / "launchctl_legacy_unknown.log"
    _make_stub_exe(bin_dir, "launchctl", calls_log, exit_code=0)
    _make_stub_exe(fail_bin, "launchctl", fail_log, exit_code=1)
    # Modern bootstrap/bootout fail; legacy load/unload exit 0 while print reports job loaded/absent/unknown.
    _make_launchctl_stub(legacy_loaded_bin, legacy_loaded_log, print_rc=0)
    _make_launchctl_stub(
        legacy_absent_bin, legacy_absent_log, print_rc=113,
        print_stderr="Could not find service in domain for user gui: 501",
    )
    _make_launchctl_stub(
        legacy_unknown_bin, legacy_unknown_log, print_rc=1, print_stderr="Domain error",
    )
    env = _isolated_env(tmp_path, {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "FORGE_SLACK_APP_TOKEN": "xapp-secret-env",
        "FORGE_SLACK_BOT_TOKEN": "xoxb-secret-env",
    })
    cfg_dir = _write_slack_toml(_config_dir(env), tmp_path / "repo")
    log_path = cfg_dir / "slack" / "listener.log"

    # Pre-seed an isolated Windows Startup file to prove macOS dispatch never touches it.
    fake_startup = Path(env["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "forge-slack-listener.cmd"
    fake_startup.parent.mkdir(parents=True, exist_ok=True)
    fake_startup.write_bytes(b"sentinel\r\n")

    proc = _run_py(
        f"""
import json, os, shutil, sys
from pathlib import Path
from forge.workflows import slack_service
sys.platform = "darwin"
log_path = Path({json.dumps(str(log_path))})
reg = slack_service.register_service(log_path)
raw = reg.path.read_bytes() if reg.path and reg.path.is_file() else b""
removed = slack_service.remove_service() if reg.registered else False
unit_exists_after = bool(reg.path and reg.path.exists())

# Failing launchctl cleans up the newly written plist and reports error.
os.environ["PATH"] = {json.dumps(str(fail_bin))}
fail_reg = slack_service.register_service(log_path)
plist_after_fail_reg = slack_service.launchd_plist_path().exists()
# Seed an existing plist to prove failing remove preserves it and reports removed=False with an error.
slack_service.launchd_plist_path().write_text("<plist/>", encoding="utf-8")
fail_rem = slack_service.remove_service_result()
plist_after_fail_rem = slack_service.launchd_plist_path().exists()

# Legacy load/unload exit 0 even on failure; launchctl print must verify actual job state.
os.environ["PATH"] = {json.dumps(str(legacy_loaded_bin))}
legacy_load_ok = slack_service.register_service(log_path)
slack_service.launchd_plist_path().write_text("<plist/>", encoding="utf-8")
legacy_unload_still_loaded = slack_service.remove_service_result()
plist_after_legacy_unload_still_loaded = slack_service.launchd_plist_path().exists()
slack_service.launchd_plist_path().unlink(missing_ok=True)

os.environ["PATH"] = {json.dumps(str(legacy_absent_bin))}
legacy_load_absent = slack_service.register_service(log_path)
plist_after_legacy_load_absent = slack_service.launchd_plist_path().exists()
slack_service.launchd_plist_path().write_text("<plist/>", encoding="utf-8")
legacy_unload_absent = slack_service.remove_service_result()
plist_after_legacy_unload_absent = slack_service.launchd_plist_path().exists()

os.environ["PATH"] = {json.dumps(str(legacy_unknown_bin))}
legacy_load_unknown = slack_service.register_service(log_path)
plist_after_legacy_load_unknown = slack_service.launchd_plist_path().exists()
slack_service.launchd_plist_path().write_text("<plist/>", encoding="utf-8")
legacy_unload_unknown = slack_service.remove_service_result()
plist_after_legacy_unload_unknown = slack_service.launchd_plist_path().exists()
slack_service.launchd_plist_path().unlink(missing_ok=True)

# Unavailable launchctl reports backend="none" and no error.
# Removing without a plist succeeds cleanly, while removing an existing plist preserves it and reports an error.
os.environ["PATH"] = {json.dumps(str(empty_bin))}
unavail_reg = slack_service.register_service(log_path)
slack_service.launchd_plist_path().unlink(missing_ok=True)
unavail_no_plist_rem = slack_service.remove_service_result()
slack_service.launchd_plist_path().write_text("<plist/>", encoding="utf-8")
unavail_existing_rem = slack_service.remove_service_result()
plist_after_unavail_existing_rem = slack_service.launchd_plist_path().exists()
slack_service.launchd_plist_path().unlink(missing_ok=True)

print(json.dumps({{
    "registered": reg.registered,
    "started": reg.started,
    "backend": reg.backend,
    "error": reg.error,
    "plist_exists_after": bool(reg.path and reg.path.exists()),
    "log_exists": log_path.is_file(),
    "raw": raw.decode("utf-8"),
    "removed": removed,
    "fail_reg_registered": fail_reg.registered,
    "fail_reg_path": str(fail_reg.path) if fail_reg.path else None,
    "plist_after_fail_reg": plist_after_fail_reg,
    "fail_reg_error": fail_reg.error,
    "fail_rem_removed": fail_rem.removed,
    "fail_rem_error": fail_rem.error,
    "plist_after_fail_rem": plist_after_fail_rem,
    "legacy_load_ok_registered": legacy_load_ok.registered,
    "legacy_load_ok_error": legacy_load_ok.error,
    "legacy_unload_still_loaded_removed": legacy_unload_still_loaded.removed,
    "legacy_unload_still_loaded_error": legacy_unload_still_loaded.error,
    "plist_after_legacy_unload_still_loaded": plist_after_legacy_unload_still_loaded,
    "legacy_load_absent_registered": legacy_load_absent.registered,
    "legacy_load_absent_path": str(legacy_load_absent.path) if legacy_load_absent.path else None,
    "legacy_load_absent_error": legacy_load_absent.error,
    "plist_after_legacy_load_absent": plist_after_legacy_load_absent,
    "legacy_unload_absent_removed": legacy_unload_absent.removed,
    "legacy_unload_absent_error": legacy_unload_absent.error,
    "plist_after_legacy_unload_absent": plist_after_legacy_unload_absent,
    "legacy_load_unknown_registered": legacy_load_unknown.registered,
    "legacy_load_unknown_path": str(legacy_load_unknown.path) if legacy_load_unknown.path else None,
    "legacy_load_unknown_error": legacy_load_unknown.error,
    "plist_after_legacy_load_unknown": plist_after_legacy_load_unknown,
    "legacy_unload_unknown_removed": legacy_unload_unknown.removed,
    "legacy_unload_unknown_error": legacy_unload_unknown.error,
    "plist_after_legacy_unload_unknown": plist_after_legacy_unload_unknown,
    "unavail_backend": unavail_reg.backend,
    "unavail_error": unavail_reg.error,
    "unavail_no_plist_removed": unavail_no_plist_rem.removed,
    "unavail_no_plist_error": unavail_no_plist_rem.error,
    "unavail_existing_removed": unavail_existing_rem.removed,
    "unavail_existing_error": unavail_existing_rem.error,
    "plist_after_unavail_existing_rem": plist_after_unavail_existing_rem,
}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["registered"] is True
    assert data["started"] is True
    assert data["backend"] == "launchd"
    assert data["error"] is None
    assert data["log_exists"] is True
    assert data["removed"] is True
    assert data["plist_exists_after"] is False
    assert data["fail_reg_registered"] is False
    assert data["fail_reg_path"] is None
    assert data["plist_after_fail_reg"] is False
    assert data["fail_reg_error"]
    assert data["fail_rem_removed"] is False
    assert data["fail_rem_error"]
    assert data["plist_after_fail_rem"] is True
    assert data["legacy_load_ok_registered"] is True
    assert data["legacy_load_ok_error"] is None
    assert data["legacy_unload_still_loaded_removed"] is False
    assert "service still loaded after launchctl unload" in (data["legacy_unload_still_loaded_error"] or "")
    assert data["plist_after_legacy_unload_still_loaded"] is True
    assert data["legacy_load_absent_registered"] is False
    assert data["legacy_load_absent_path"] is None
    assert "service not loaded after launchctl load" in (data["legacy_load_absent_error"] or "")
    assert data["plist_after_legacy_load_absent"] is False
    assert data["legacy_unload_absent_removed"] is True
    assert data["legacy_unload_absent_error"] is None
    assert data["plist_after_legacy_unload_absent"] is False
    assert data["legacy_load_unknown_registered"] is False
    assert data["legacy_load_unknown_path"] is None
    assert "could not verify loaded state" in (data["legacy_load_unknown_error"] or "")
    assert "Domain error" in (data["legacy_load_unknown_error"] or "")
    assert data["plist_after_legacy_load_unknown"] is False
    assert data["legacy_unload_unknown_removed"] is False
    assert "could not verify unloaded state" in (data["legacy_unload_unknown_error"] or "")
    assert "Domain error" in (data["legacy_unload_unknown_error"] or "")
    assert data["plist_after_legacy_unload_unknown"] is True
    assert data["unavail_backend"] == "none"
    assert data["unavail_error"] is None
    assert data["unavail_no_plist_removed"] is True
    assert data["unavail_no_plist_error"] is None
    assert data["unavail_existing_removed"] is False
    assert data["unavail_existing_error"] == "launchctl not found; cannot unload existing LaunchAgent"
    assert data["plist_after_unavail_existing_rem"] is True
    assert fake_startup.read_bytes() == b"sentinel\r\n"

    plist = plistlib.loads(data["raw"].encode("utf-8"))
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] is True
    assert plist["StandardOutPath"] == str(log_path)
    assert plist["StandardErrorPath"] == str(log_path)
    assert plist["ProgramArguments"][-2:] == ["forge.slack", "listen"]
    assert "xapp-secret-env" not in data["raw"]
    assert "xoxb-secret-env" not in data["raw"]
    env_vars = plist.get("EnvironmentVariables", {})
    assert env_vars.get("FORGE_SLACK_MANAGED_SERVICE") == "1"
    assert "FORGE_SLACK_APP_TOKEN" not in env_vars
    assert "FORGE_SLACK_BOT_TOKEN" not in env_vars

    logged = calls_log.read_text(encoding="utf-8")
    assert "bootstrap" in logged
    assert "bootout" in logged
    for legacy_log in (legacy_loaded_log, legacy_absent_log, legacy_unknown_log):
        legacy_text = legacy_log.read_text(encoding="utf-8")
        assert "launchctl print gui/" in legacy_text


def test_2_linux_systemd_service_register_and_remove(tmp_path: Path):
    """Done when 1: Linux systemd --user unit enables Restart=always without tokens, dispatches on sys.platform, and reports failures."""
    bin_dir = tmp_path / "bin"
    fail_bin = tmp_path / "fail_bin"
    unreach_bin = tmp_path / "unreach_bin"
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    calls_log = tmp_path / "systemctl.log"
    fail_log = tmp_path / "systemctl_fail.log"
    unreach_log = tmp_path / "systemctl_unreach.log"
    _make_stub_exe(bin_dir, "systemctl", calls_log, exit_code=0)
    _make_stub_exe(fail_bin, "systemctl", fail_log, exit_code=1)
    _make_stub_exe(
        unreach_bin, "systemctl", unreach_log, exit_code=1,
        stderr="Failed to connect to bus: No medium found",
    )
    env = _isolated_env(tmp_path, {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "FORGE_SLACK_APP_TOKEN": "xapp-secret-env",
    })
    cfg_dir = _write_slack_toml(_config_dir(env), tmp_path / "repo")
    log_path = cfg_dir / "slack" / "listener.log"

    # Pre-seed an isolated Windows Startup file to prove simulated Linux never touches Startup even on Windows.
    fake_startup = Path(env["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "forge-slack-listener.cmd"
    fake_startup.parent.mkdir(parents=True, exist_ok=True)
    fake_startup.write_bytes(b"sentinel\r\n")

    proc = _run_py(
        f"""
import json, os, shutil, sys
from pathlib import Path
from forge.workflows import slack_service
sys.platform = "linux"
log_path = Path({json.dumps(str(log_path))})
reg = slack_service.register_service(log_path)
unit_text = reg.path.read_text(encoding="utf-8") if reg.path and reg.path.is_file() else ""
removed = slack_service.remove_service() if reg.registered else False
unit_exists_after = bool(reg.path and reg.path.exists())

# Failing systemctl cleans up the newly written unit and reports error.
os.environ["PATH"] = {json.dumps(str(fail_bin))}
fail_reg = slack_service.register_service(log_path)
unit_after_fail_reg = slack_service.systemd_unit_path().exists()
# Seed an existing unit to prove failing remove reports an error and preserves the unit file.
slack_service.systemd_unit_path().write_text("[Unit]\\n", encoding="utf-8")
fail_rem = slack_service.remove_service_result()
unit_after_fail_rem = slack_service.systemd_unit_path().exists()
slack_service.systemd_unit_path().unlink(missing_ok=True)

# Unreachable systemd user manager falls back cleanly with no orphan unit:
# - stopping the fallback listener (no unit file) succeeds cleanly;
# - removing an EXISTING unit file reports an error and keeps the unit file on disk.
os.environ["PATH"] = {json.dumps(str(unreach_bin))}
unreach_reg = slack_service.register_service(log_path)
unit_after_unreach_reg = slack_service.systemd_unit_path().exists()
unreach_fallback_rem = slack_service.remove_service_result()
slack_service.systemd_unit_path().write_text("[Unit]\\n", encoding="utf-8")
unreach_rem = slack_service.remove_service_result()
unit_after_unreach_rem = slack_service.systemd_unit_path().exists()

# Unavailable systemctl reports backend="none" and no error.
# Removing without a unit file succeeds cleanly, while removing an existing unit preserves it and reports an error.
os.environ["PATH"] = {json.dumps(str(empty_bin))}
unavail_reg = slack_service.register_service(log_path)
slack_service.systemd_unit_path().unlink(missing_ok=True)
unavail_fallback_rem = slack_service.remove_service_result()
slack_service.systemd_unit_path().write_text("[Unit]\\n", encoding="utf-8")
unavail_existing_rem = slack_service.remove_service_result()
unit_after_unavail_existing_rem = slack_service.systemd_unit_path().exists()
slack_service.systemd_unit_path().unlink(missing_ok=True)

print(json.dumps({{
    "registered": reg.registered,
    "started": reg.started,
    "backend": reg.backend,
    "error": reg.error,
    "unit_exists_after": unit_exists_after,
    "unit_text": unit_text,
    "removed": removed,
    "fail_reg_registered": fail_reg.registered,
    "fail_reg_path": str(fail_reg.path) if fail_reg.path else None,
    "unit_after_fail_reg": unit_after_fail_reg,
    "fail_reg_error": fail_reg.error,
    "fail_rem_removed": fail_rem.removed,
    "fail_rem_error": fail_rem.error,
    "unit_after_fail_rem": unit_after_fail_rem,
    "unreach_reg_backend": unreach_reg.backend,
    "unreach_reg_error": unreach_reg.error,
    "unreach_reg_path": str(unreach_reg.path) if unreach_reg.path else None,
    "unit_after_unreach_reg": unit_after_unreach_reg,
    "unreach_fallback_removed": unreach_fallback_rem.removed,
    "unreach_fallback_error": unreach_fallback_rem.error,
    "unreach_rem_removed": unreach_rem.removed,
    "unreach_rem_error": unreach_rem.error,
    "unit_after_unreach_rem": unit_after_unreach_rem,
    "unavail_backend": unavail_reg.backend,
    "unavail_error": unavail_reg.error,
    "unavail_fallback_removed": unavail_fallback_rem.removed,
    "unavail_fallback_error": unavail_fallback_rem.error,
    "unavail_existing_removed": unavail_existing_rem.removed,
    "unavail_existing_error": unavail_existing_rem.error,
    "unit_after_unavail_existing_rem": unit_after_unavail_existing_rem,
}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["registered"] is True
    assert data["started"] is True
    assert data["backend"] == "systemd"
    assert data["error"] is None
    assert data["removed"] is True
    assert data["unit_exists_after"] is False
    assert data["fail_reg_registered"] is False
    assert data["fail_reg_path"] is None
    assert data["unit_after_fail_reg"] is False
    assert data["fail_reg_error"]
    assert data["fail_rem_removed"] is False
    assert data["fail_rem_error"]
    assert data["unit_after_fail_rem"] is True
    assert data["unreach_reg_backend"] == "none"
    assert data["unreach_reg_error"] is None
    assert data["unreach_reg_path"] is None
    assert data["unit_after_unreach_reg"] is False
    assert data["unreach_fallback_removed"] is False
    assert data["unreach_fallback_error"] is None
    assert data["unreach_rem_removed"] is False
    assert data["unreach_rem_error"]
    assert data["unit_after_unreach_rem"] is True
    assert data["unavail_backend"] == "none"
    assert data["unavail_error"] is None
    assert data["unavail_fallback_removed"] is True
    assert data["unavail_fallback_error"] is None
    assert data["unavail_existing_removed"] is False
    assert data["unavail_existing_error"] == "systemctl not found; cannot unload existing systemd user service"
    assert data["unit_after_unavail_existing_rem"] is True
    assert fake_startup.read_bytes() == b"sentinel\r\n"
    assert "Restart=always" in data["unit_text"]
    assert f"StandardOutput=append:{log_path}" in data["unit_text"]
    assert 'FORGE_SLACK_MANAGED_SERVICE=1' in data["unit_text"]
    assert "xapp-secret-env" not in data["unit_text"]
    assert "FORGE_SLACK_APP_TOKEN" not in data["unit_text"]

    logged = calls_log.read_text(encoding="utf-8")
    assert "daemon-reload" in logged
    assert "enable --now forge-slack-listener.service" in logged
    assert "disable --now forge-slack-listener.service" in logged


def test_3_windows_task_and_startup_fallback(tmp_path: Path):
    """Done when 1: Windows registers XML task (PT0S, RestartOnFailure, --supervise), falls back to supervised Startup cmd, and reports delete and query errors."""
    ok_bin = tmp_path / "ok_bin"
    fail_create_bin = tmp_path / "fail_create_bin"
    fail_del_bin = tmp_path / "fail_del_bin"
    fail_query_bin = tmp_path / "fail_query_bin"
    ok_log = tmp_path / "ok.log"
    fc_log = tmp_path / "fc.log"
    fd_log = tmp_path / "fd.log"
    fq_log = tmp_path / "fq.log"
    xml_copy = tmp_path / "captured_task.xml"
    _make_schtasks_stub(ok_bin, ok_log, xml_copy, create_rc=0, query_rc=0, delete_rc=0)
    _make_schtasks_stub(
        fail_create_bin, fc_log, tmp_path / "unused1.xml",
        create_rc=1, query_rc=1, delete_rc=0,
        query_stderr="ERROR: The system cannot find the file specified.",
    )
    _make_schtasks_stub(fail_del_bin, fd_log, tmp_path / "unused2.xml", create_rc=0, query_rc=0, delete_rc=1)
    _make_schtasks_stub(
        fail_query_bin, fq_log, tmp_path / "unused3.xml",
        create_rc=0, query_rc=1, delete_rc=0,
        query_stderr="ERROR: Access is denied.",
    )

    env = _isolated_env(tmp_path, {"PATH": str(ok_bin), **({"PATHEXT": ".cmd"} if os.name != "nt" else {})})
    log_path = Path(env["APPDATA"]) / "forge" / "slack" / "listener.log"

    proc = _run_py(
        f"""
import json, os, sys
from pathlib import Path
from forge.workflows import slack_service
sys.platform = "win32"
log_path = Path({json.dumps(str(log_path))})

# 1. Task Scheduler XML registration & clean removal.
os.environ["PATH"] = {json.dumps(str(ok_bin))}
reg_xml = slack_service.register_service(log_path)
rem_xml = slack_service.remove_service_result()

# 2. Failed schtasks /Create falls back to supervised Startup cmd.
os.environ["PATH"] = {json.dumps(str(fail_create_bin))}
reg_fb = slack_service.register_service(log_path)
fb_text = reg_fb.path.read_text(encoding="utf-8") if reg_fb.path and reg_fb.path.is_file() else ""
rem_fb = slack_service.remove_service_result()

# 3. Failed schtasks /Delete surfaces error loudly and reports removed=False even if a Startup file is removed.
os.environ["PATH"] = {json.dumps(str(fail_del_bin))}
stale_startup = slack_service.windows_startup_cmd_path()
stale_startup.parent.mkdir(parents=True, exist_ok=True)
stale_startup.write_text("@echo off\\r\\n", encoding="utf-8", newline="")
rem_fail = slack_service.remove_service_result()

# 4. Nonzero schtasks /Query error (not task-absent) reports removed=False with an error even if a Startup file is removed.
os.environ["PATH"] = {json.dumps(str(fail_query_bin))}
stale_startup.parent.mkdir(parents=True, exist_ok=True)
stale_startup.write_text("@echo off\\r\\n", encoding="utf-8", newline="")
rem_query_fail = slack_service.remove_service_result()
query_fail_startup_exists = stale_startup.exists()

print(json.dumps({{
    "xml_registered": reg_xml.registered,
    "xml_backend": reg_xml.backend,
    "xml_error": reg_xml.error,
    "xml_removed": rem_xml.removed,
    "xml_rem_error": rem_xml.error,
    "fb_registered": reg_fb.registered,
    "fb_backend": reg_fb.backend,
    "fb_error": reg_fb.error,
    "fb_text": fb_text,
    "fb_removed": rem_fb.removed,
    "fb_rem_error": rem_fb.error,
    "fb_exists_after": bool(reg_fb.path and reg_fb.path.exists()),
    "del_fail_removed": rem_fail.removed,
    "del_fail_error": rem_fail.error,
    "query_fail_removed": rem_query_fail.removed,
    "query_fail_error": rem_query_fail.error,
    "query_fail_startup_exists": query_fail_startup_exists,
}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["xml_registered"] is True
    assert data["xml_backend"] == "schtasks"
    assert data["xml_error"] is None
    assert data["xml_removed"] is True
    assert data["xml_rem_error"] is None

    # Parse captured UTF-16 Task Scheduler XML.
    xml_text = xml_copy.read_text(encoding="utf-16")
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    root = ET.fromstring(xml_text)
    assert root.find(".//t:Triggers/t:LogonTrigger/t:Enabled", ns).text == "true"
    assert root.find(".//t:Settings/t:ExecutionTimeLimit", ns).text == "PT0S"
    assert root.find(".//t:Settings/t:RestartOnFailure/t:Interval", ns).text == "PT1M"
    assert root.find(".//t:Settings/t:RestartOnFailure/t:Count", ns).text == "999"
    args_text = root.find(".//t:Actions/t:Exec/t:Arguments", ns).text
    assert "forge.slack listen --supervise" in args_text

    assert data["fb_registered"] is True
    assert data["fb_backend"] == "windows-startup"
    assert data["fb_error"]
    assert "FORGE_SLACK_MANAGED_SERVICE=1" in data["fb_text"]
    assert "forge.slack listen --supervise" in data["fb_text"]
    assert str(log_path) in data["fb_text"]
    assert data["fb_removed"] is True
    assert data["fb_rem_error"] is None
    assert data["fb_exists_after"] is False
    assert data["del_fail_removed"] is False
    assert data["del_fail_error"]
    assert data["query_fail_removed"] is False
    assert "schtasks /Query failed" in (data["query_fail_error"] or "")
    assert "Access is denied" in (data["query_fail_error"] or "")
    assert data["query_fail_startup_exists"] is False


def test_4_manual_stop_marker_blocks_autostart_and_listen_clears_it(tmp_path: Path):
    """Done when 1, 2: stop records manual stop, reports removal failure, managed listen preserves marker, direct clear allows restart."""
    bin_dir = tmp_path / "bin"
    fail_bin = tmp_path / "fail_bin"
    calls_log = tmp_path / "svc.log"
    fail_log = tmp_path / "svc_fail.log"
    _make_stub_exe(bin_dir, "systemctl", calls_log, exit_code=0)
    _make_stub_exe(fail_bin, "systemctl", fail_log, exit_code=1)
    repo = tmp_path / "repo"
    repo.mkdir()
    env = _isolated_env(tmp_path, {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"})
    cfg_dir = _write_slack_toml(_config_dir(env), repo)

    # Pre-seed a fake systemd unit so failing systemctl reports removal error on stop.
    unit_path = Path(env["XDG_CONFIG_HOME"]) / "systemd" / "user" / "forge-slack-listener.service"
    unit_path.parent.mkdir(parents=True, exist_ok=True)
    unit_path.write_text("[Unit]\n", encoding="utf-8")

    proc = _run_py(
        f"""
import json, os, shutil, sys
from pathlib import Path
from forge.state import slack_format, slack_inbox
from forge.workflows import slack as slack_cli, slack_service
sys.platform = "linux"
cfg_dir = Path({json.dumps(str(cfg_dir))})
data = slack_format.config(cfg_dir)

# Failed unload/removal raises loudly while still recording listener.stopped.
os.environ["PATH"] = {json.dumps(str(fail_bin))}
stop_fail_error = ""
try:
    slack_cli._stop_listener(cfg_dir, data)
except ValueError as exc:
    stop_fail_error = str(exc)
stopped_after_fail = slack_service.is_manually_stopped(cfg_dir)

# Clean stop succeeds and keeps listener.stopped.
os.environ["PATH"] = {json.dumps(str(bin_dir))}
stop_rc = slack_cli._stop_listener(cfg_dir, data)
stopped_after_stop = slack_service.is_manually_stopped(cfg_dir)

inbox_path = slack_inbox.inbox(cfg_dir, data["user_id"])
autostart_error = ""
try:
    slack_cli._ensure_listener_running(cfg_dir, data, inbox_path)
except ValueError as exc:
    autostart_error = str(exc)

print(json.dumps({{
    "stop_fail_error": stop_fail_error,
    "stopped_after_fail": stopped_after_fail,
    "stop_rc": stop_rc,
    "stopped_after_stop": stopped_after_stop,
    "autostart_error": autostart_error,
}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert "could not remove the keep-alive service" in data["stop_fail_error"]
    assert data["stopped_after_fail"] is True
    assert data["stop_rc"] == 0
    assert data["stopped_after_stop"] is True
    assert "manually stopped" in data["autostart_error"]

    # Real CLI foreground listen launched by a managed service must NOT clear listener.stopped.
    managed_env = {**env, "FORGE_SLACK_MANAGED_SERVICE": "1"}
    managed = subprocess.run(
        [sys.executable, "-m", "forge.slack", "listen"],
        cwd=repo,
        env=managed_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )
    assert managed.returncode == 0, managed.stderr
    assert "manually stopped" in managed.stderr
    assert (cfg_dir / "slack" / "listener.stopped").is_file()


def test_5_upgrade_restart_restarts_running_listener_and_skips_manual_stop(tmp_path: Path):
    """Done when 2: restart_after_install uses stop --for-restart, aborts if stop fails, and leaves manually stopped listener off."""
    repo = tmp_path / "repo"
    repo.mkdir()
    bin_dir = tmp_path / "bin"
    fail_bin = tmp_path / "fail_bin"
    calls_log = tmp_path / "forge_slack.log"
    fail_log = tmp_path / "forge_slack_fail.log"
    _make_stub_exe(bin_dir, "forge-slack", calls_log, exit_code=0)
    _make_stub_exe(fail_bin, "forge-slack", fail_log, exit_code=1)
    env = _isolated_env(tmp_path, {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"})
    cfg_dir = _write_slack_toml(_config_dir(env), repo)

    proc = _run_py(
        f"""
import json, os
from pathlib import Path
from forge.state import slack_inbox
from forge.workflows import slack_service
cfg_dir = Path({json.dumps(str(cfg_dir))})
repo = Path({json.dumps(str(repo))})
calls_log = Path({json.dumps(str(calls_log))})
fail_log = Path({json.dumps(str(fail_log))})

slack_service.record_manual_stop(cfg_dir)
slack_service.restart_after_install(repo)
skipped_when_stopped = not calls_log.exists()

slack_inbox.is_lock_held = lambda _path: True
slack_service.restart_after_install(repo)
calls = calls_log.read_text(encoding="utf-8").splitlines() if calls_log.exists() else []

os.environ["PATH"] = {json.dumps(str(fail_bin))}
slack_service.restart_after_install(repo)
fail_calls = fail_log.read_text(encoding="utf-8").splitlines() if fail_log.exists() else []

print(json.dumps({{
    "skipped_when_stopped": skipped_when_stopped,
    "calls": calls,
    "fail_calls": fail_calls,
}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["skipped_when_stopped"] is True
    assert any("stop --for-restart" in line for line in data["calls"])
    assert any("listen --background" in line for line in data["calls"])
    assert any("stop --for-restart" in line for line in data["fail_calls"])
    assert not any("listen --background" in line for line in data["fail_calls"])


def test_6_wait_reconnects_across_listener_restart_and_fails_on_mismatch(tmp_path: Path, sock_root: Path):
    """Done when 3: _wait_with_reconnect survives restart, warns on dropped messages, and fails loudly on mismatch, invalid config, removed session, and PermissionError."""
    repo = tmp_path / "repo"
    wrong_repo = tmp_path / "wrong-repo"
    repo.mkdir()
    wrong_repo.mkdir()
    env = _isolated_env(tmp_path, xdg_root=sock_root)
    cfg_dir = _write_slack_toml(_config_dir(env), repo)

    proc = _run_py(
        f"""
import io, json, os, threading, time
from contextlib import redirect_stderr
from pathlib import Path
from forge.state import slack_inbox
from forge.workflows import slack as slack_cli

cfg_dir = Path({json.dumps(str(cfg_dir))})
repo = Path({json.dumps(str(repo))})
wrong_repo = Path({json.dumps(str(wrong_repo))})
inbox_path = slack_inbox.inbox(cfg_dir, "UOWNER01")
inbox_path.parent.mkdir(parents=True, exist_ok=True)
if os.name != "nt":
    os.chmod(inbox_path.parent, 0o700)

first_stop = threading.Event()
first_ready = threading.Event()
first_inbox = slack_inbox.LocalInbox(cfg_dir, "UOWNER01", {{"C001": ["main"]}}, session_checkouts={{("C001", "main"): str(repo)}})

def run_first():
    with slack_inbox.open_inbox(inbox_path) as server:
        first_ready.set()
        first_inbox.serve(server, first_stop)

t1 = threading.Thread(target=run_first, daemon=True)
t1.start()
assert first_ready.wait(timeout=5.0)

stderr_buf = io.StringIO()
wait_result = {{}}
def run_wait():
    try:
        with redirect_stderr(stderr_buf):
            wait_result["value"] = slack_cli._wait_with_reconnect(
                inbox_path, "C001", "main", checkout=str(repo), replace=False, directory=cfg_dir,
            )
    except BaseException as exc:
        wait_result["error"] = repr(exc)

wt = threading.Thread(target=run_wait, daemon=True)
wt.start()

deadline = time.monotonic() + 5.0
while time.monotonic() < deadline:
    status = slack_inbox.query_status(inbox_path)
    if status and any(s["mode"] == "wait" and s["armed"] for s in status.get("sessions", [])):
        break
    time.sleep(0.02)
else:
    raise AssertionError("wait client did not arm on first listener")

first_stop.set()
t1.join(timeout=5.0)
assert not t1.is_alive()

second_stop = threading.Event()
second_ready = threading.Event()
second_inbox = slack_inbox.LocalInbox(cfg_dir, "UOWNER01", {{"C001": ["main"]}}, session_checkouts={{("C001", "main"): str(repo)}})
# Record dropped messages before reconnect to prove dropped-message warning.
second_inbox._dropped[("C001", "main")] = 3

def run_second():
    with slack_inbox.open_inbox(inbox_path) as server:
        second_ready.set()
        second_inbox.serve(server, second_stop)

t2 = threading.Thread(target=run_second, daemon=True)
t2.start()
assert second_ready.wait(timeout=5.0)

try:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        status = slack_inbox.query_status(inbox_path)
        if status and any(s["mode"] == "wait" and s["armed"] for s in status.get("sessions", [])):
            break
        time.sleep(0.02)
    else:
        raise AssertionError("wait client did not reconnect to second listener")

    second_inbox.deliver("C001", "main", {{"ts": "123.456", "text": "hello after restart"}})
    wt.join(timeout=5.0)
    assert not wt.is_alive()
    assert "error" not in wait_result, wait_result.get("error")
    msg, _ = wait_result["value"]

    mismatch_raised = False
    try:
        slack_cli._wait_with_reconnect(
            inbox_path, "C001", "main", checkout=str(wrong_repo), replace=False, directory=cfg_dir,
        )
    except slack_inbox.CheckoutMismatchError:
        mismatch_raised = True
finally:
    second_stop.set()
    t2.join(timeout=5.0)

# Permanent PermissionError fails loudly immediately instead of looping.
orig_wait_one = slack_inbox.wait_one
def raise_perm(*args, **kwargs):
    raise PermissionError("access denied")
slack_inbox.wait_one = raise_perm
perm_error = ""
try:
    slack_cli._wait_with_reconnect(
        inbox_path, "C001", "main", checkout=str(repo), replace=False, directory=cfg_dir,
    )
except PermissionError as exc:
    perm_error = str(exc)
finally:
    slack_inbox.wait_one = orig_wait_one

# Removed session fails loudly during reconnect.
orig_toml = (cfg_dir / "slack.toml").read_text(encoding="utf-8")
(cfg_dir / "slack.toml").write_text(orig_toml.replace('sessions = ["main"]', 'sessions = ["other"]'), encoding="utf-8")
removed_error = ""
try:
    slack_cli._wait_with_reconnect(
        inbox_path, "C001", "main", checkout=str(repo), replace=False, directory=cfg_dir,
    )
except ValueError as exc:
    removed_error = str(exc)

# Invalid slack.toml fails loudly during reconnect.
(cfg_dir / "slack.toml").write_text("not = [valid toml", encoding="utf-8")
invalid_error = ""
try:
    slack_cli._wait_with_reconnect(
        inbox_path, "C001", "main", checkout=str(repo), replace=False, directory=cfg_dir,
    )
except ValueError as exc:
    invalid_error = str(exc)

print(json.dumps({{
    "text": msg["text"],
    "stderr": stderr_buf.getvalue(),
    "mismatch_raised": mismatch_raised,
    "perm_error": perm_error,
    "removed_error": removed_error,
    "invalid_error": invalid_error,
}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["text"] == "hello after restart"
    assert "disconnected; waiting to reconnect session main" in data["stderr"]
    assert "Reconnected Slack session main" in data["stderr"]
    assert "3 earlier Slack message(s) were dropped" in data["stderr"]
    assert data["mismatch_raised"] is True
    assert "access denied" in data["perm_error"]
    assert "no longer owns Slack session main" in data["removed_error"]
    assert data["invalid_error"]


def test_7_supervisor_recovers_from_crash_and_honors_manual_stop(tmp_path: Path):
    """Done when 1: supervise_listener restarts after unexpected crash and stops cleanly on exit 0 or manual stop."""
    env = _isolated_env(tmp_path)
    cfg_dir = _config_dir(env)
    count_file = tmp_path / "attempts.txt"
    stop_count_file = tmp_path / "stop_attempts.txt"

    crash_then_ok = tmp_path / "crash_then_ok.py"
    crash_then_ok.write_text(
        f"""from pathlib import Path
import sys
p = Path({json.dumps(str(count_file))})
n = int(p.read_text(encoding="utf-8")) + 1 if p.exists() else 1
p.write_text(str(n), encoding="utf-8")
sys.exit(1 if n == 1 else 0)
""",
        encoding="utf-8",
    )
    stop_on_crash = tmp_path / "stop_on_crash.py"
    stop_on_crash.write_text(
        f"""from pathlib import Path
import sys
p = Path({json.dumps(str(stop_count_file))})
n = int(p.read_text(encoding="utf-8")) + 1 if p.exists() else 1
p.write_text(str(n), encoding="utf-8")
marker = Path({json.dumps(str(cfg_dir / 'slack' / 'listener.stopped'))})
marker.parent.mkdir(parents=True, exist_ok=True)
marker.write_text("stopped\\n", encoding="utf-8")
sys.exit(1)
""",
        encoding="utf-8",
    )

    proc = _run_py(
        f"""
import json, sys
from pathlib import Path
from forge.workflows import slack_service
cfg_dir = Path({json.dumps(str(cfg_dir))})
log_path = cfg_dir / "slack" / "listener.log"
rc1 = slack_service.supervise_listener(
    cfg_dir, command=[sys.executable, {json.dumps(str(crash_then_ok))}],
    log_path=log_path, base_delay=0.05, max_delay=0.2,
)
rc2 = slack_service.supervise_listener(
    cfg_dir, command=[sys.executable, {json.dumps(str(stop_on_crash))}],
    log_path=log_path, base_delay=0.05, max_delay=0.2,
)
print(json.dumps({{"rc1": rc1, "rc2": rc2}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["rc1"] == 0
    assert data["rc2"] == 0
    assert count_file.read_text(encoding="utf-8") == "2"
    assert stop_count_file.read_text(encoding="utf-8") == "1"


def test_8_real_cli_upgrade_restart_keeps_wait_armed_and_delivers(tmp_path: Path, sock_root: Path):
    """Done when 2, 3: real forge-slack wait stays armed across upgrade restart (stop --for-restart) and delivers post-restart message."""
    repo = _init_git_repo(tmp_path / "repo")
    site_dir = _write_fake_site(tmp_path)
    bin_dir = tmp_path / "bin"
    _make_forge_slack_wrapper(bin_dir, site_dir)
    events_file = tmp_path / "events.jsonl"
    env = _isolated_env(tmp_path, {
        "PYTHONPATH": f"{site_dir}{os.pathsep}{SOURCE}",
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "FORGE_TEST_EVENTS_FILE": str(events_file),
    }, xdg_root=sock_root)
    cfg_dir = _write_slack_toml(_config_dir(env), repo)
    wait_proc = None
    try:
        start = subprocess.run(
            [sys.executable, "-m", "forge.slack", "listen", "--background"],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        assert start.returncode == 0, start.stderr
        first_status = _poll_json_status(env, repo, lambda s: s.get("running") and s.get("connected"))
        first_pid = first_status["pid"]

        wait_proc = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "wait", "main"],
            cwd=repo,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        _poll_json_status(
            env, repo,
            lambda s: any(item["session"] == "main" and item["mode"] == "wait" and item["armed"] for item in s.get("sessions", [])),
        )

        # Run real upgrade restart helper while wait is armed.
        restart = _run_py(
            f"""
from pathlib import Path
from forge.workflows import slack_service
slack_service.restart_after_install(Path({json.dumps(str(repo))}))
""",
            env,
            cwd=repo,
            timeout=45,
        )
        assert restart.returncode == 0, restart.stderr
        assert not (cfg_dir / "slack" / "listener.stopped").exists()

        second_status = _poll_json_status(
            env, repo,
            lambda s: (
                s.get("running")
                and s.get("connected")
                and s.get("pid") != first_pid
                and any(item["session"] == "main" and item["mode"] == "wait" and item["armed"] for item in s.get("sessions", []))
            ),
            timeout=15.0,
        )
        assert second_status["pid"] != first_pid

        # Deliver a Slack event through the restarted listener.
        event_payload = {
            "envelope_id": "env-after-restart",
            "payload": {
                "team_id": "T001",
                "event_id": "evt-after-restart",
                "event": {
                    "type": "message",
                    "channel": "C001",
                    "user": "UOWNER01",
                    "text": "<@UOWNER01> main: hello after upgrade",
                    "ts": "1700000001.000100",
                },
            },
        }
        events_file.write_text(json.dumps(event_payload) + "\n", encoding="utf-8")

        out, err = wait_proc.communicate(timeout=10)
        assert wait_proc.returncode == 0, err
        delivered = json.loads(out)
        assert delivered["event_id"] == "evt-after-restart"
        assert "hello after upgrade" in delivered["text"]
        assert "disconnected; waiting to reconnect session main" in err
        assert "Reconnected Slack session main" in err
    finally:
        if wait_proc is not None and wait_proc.poll() is None:
            wait_proc.terminate()
            try:
                wait_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                wait_proc.kill()
                wait_proc.wait(timeout=5)
        _stop_quietly(env, repo)


def test_9_real_cli_autostart_on_wait_channel_and_bind(tmp_path: Path, sock_root: Path):
    """Done when 2: wait, channel, and bind each auto-start a stopped listener when slack.toml exists and no manual stop is recorded."""
    repo = _init_git_repo(tmp_path / "repo")
    site_dir = _write_fake_site(tmp_path)
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    env = _isolated_env(tmp_path, {
        "PYTHONPATH": f"{site_dir}{os.pathsep}{SOURCE}",
        "PATH": f"{empty_bin}{os.pathsep}{os.environ.get('PATH', '')}",
    }, xdg_root=sock_root)
    _write_slack_toml(_config_dir(env), repo)

    # 1. bind auto-starts the listener.
    try:
        bind = subprocess.run(
            [sys.executable, "-m", "forge.slack", "bind", "main", "--thread", UUID_MAIN],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
        )
        assert bind.returncode == 0, bind.stderr
        assert "Starting Slack listener in the background." in bind.stderr
        status = _poll_json_status(env, repo, lambda s: s.get("running") and s.get("connected"))
        assert status["running"] is True
    finally:
        _stop_quietly(env, repo)

    # Clear manual stop marker to test channel auto-start.
    (_config_dir(env) / "slack" / "listener.stopped").unlink(missing_ok=True)
    try:
        init_req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
        channel = subprocess.run(
            [sys.executable, "-m", "forge.slack", "channel", "main", "--replace"],
            cwd=repo,
            env=env,
            input=init_req,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
        )
        assert channel.returncode == 0, channel.stderr
        assert "Starting Slack listener in the background." in channel.stderr
        status = _poll_json_status(env, repo, lambda s: s.get("running") and s.get("connected"))
        assert status["running"] is True
    finally:
        _stop_quietly(env, repo)

    # Clear manual stop marker to test wait auto-start.
    (_config_dir(env) / "slack" / "listener.stopped").unlink(missing_ok=True)
    wait_proc = None
    try:
        wait_proc = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "wait", "main"],
            cwd=repo,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        _poll_json_status(
            env, repo,
            lambda s: (
                s.get("running")
                and s.get("connected")
                and any(item["session"] == "main" and item["mode"] == "wait" and item["armed"] for item in s.get("sessions", []))
            ),
            timeout=20.0,
        )
        # Stopping while wait is armed records manual stop and exits wait loudly.
        _stop_quietly(env, repo)
        _, wait_err = wait_proc.communicate(timeout=10)
        assert wait_proc.returncode != 0
        assert "Starting Slack listener in the background." in wait_err
        assert "manually stopped" in wait_err
    finally:
        if wait_proc is not None and wait_proc.poll() is None:
            wait_proc.terminate()
            try:
                wait_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                wait_proc.kill()
                wait_proc.wait(timeout=5)
        _stop_quietly(env, repo)


def test_10_upgrade_restarts_fallback_listener_when_service_removal_errors(tmp_path: Path, sock_root: Path):
    """Done when 1, 2, 3: failed registration leaves no orphan file, and upgrade still restarts a stopped fallback listener when service removal reports an error."""
    repo = _init_git_repo(tmp_path / "repo")
    site_dir = _write_fake_site(tmp_path)
    bin_dir = tmp_path / "bin"
    _make_forge_slack_wrapper(bin_dir, site_dir)
    svc_bin = tmp_path / "svc_bin"
    fail_svc_bin = tmp_path / "fail_svc_bin"
    svc_log = tmp_path / "svc.log"
    fail_svc_log = tmp_path / "fail_svc.log"
    events_file = tmp_path / "events.jsonl"

    base_extra = {
        "PYTHONPATH": f"{site_dir}{os.pathsep}{SOURCE}",
        "FORGE_TEST_EVENTS_FILE": str(events_file),
    }
    if sys.platform.startswith("linux"):
        _make_stub_exe(
            svc_bin, "systemctl", svc_log, exit_code=1,
            stderr="Failed to connect to bus: No medium found",
        )
        _make_stub_exe(fail_svc_bin, "systemctl", fail_svc_log, exit_code=1, stderr="Unit access denied")
    elif sys.platform == "darwin":
        _make_stub_exe(svc_bin, "launchctl", svc_log, exit_code=1, stderr="Boot-out failed")
        _make_stub_exe(fail_svc_bin, "launchctl", fail_svc_log, exit_code=1, stderr="Boot-out failed")
    else:
        _make_schtasks_stub(svc_bin, svc_log, tmp_path / "unused_task.xml", create_rc=1, query_rc=0, delete_rc=1)
        _make_schtasks_stub(fail_svc_bin, fail_svc_log, tmp_path / "unused_task2.xml", create_rc=1, query_rc=0, delete_rc=1)

    base_extra["PATH"] = f"{svc_bin}{os.pathsep}{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
    env = _isolated_env(tmp_path, base_extra, xdg_root=sock_root)
    cfg_dir = _write_slack_toml(_config_dir(env), repo)
    unit_path = Path(env["XDG_CONFIG_HOME"]) / "systemd" / "user" / "forge-slack-listener.service"
    plist_path = Path(env["HOME"]) / "Library" / "LaunchAgents" / "dev.symphony-forge.slack-listener.plist"
    wait_proc = None
    try:
        start = subprocess.run(
            [sys.executable, "-m", "forge.slack", "listen", "--background"],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        assert start.returncode == 0, start.stderr
        if sys.platform.startswith("linux"):
            assert not unit_path.exists(), "failed systemd registration left an orphaned unit file"
            assert "Could not register keep-alive service" not in start.stdout
        elif sys.platform == "darwin":
            assert not plist_path.exists(), "failed launchd registration left an orphaned plist file"

        first_status = _poll_json_status(env, repo, lambda s: s.get("running") and s.get("connected"))
        first_pid = first_status["pid"]

        wait_proc = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "wait", "main"],
            cwd=repo,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        _poll_json_status(
            env, repo,
            lambda s: any(item["session"] == "main" and item["mode"] == "wait" and item["armed"] for item in s.get("sessions", [])),
        )

        # Simulate a leftover unit/plist from an earlier Forge release plus a failing service CLI on stop.
        if sys.platform.startswith("linux"):
            unit_path.parent.mkdir(parents=True, exist_ok=True)
            unit_path.write_text("[Unit]\n", encoding="utf-8")
        elif sys.platform == "darwin":
            plist_path.parent.mkdir(parents=True, exist_ok=True)
            plist_path.write_text("<plist/>\n", encoding="utf-8")

        restart_env = {
            **env,
            "PATH": f"{fail_svc_bin}{os.pathsep}{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        }
        restart = _run_py(
            f"""
from pathlib import Path
from forge.workflows import slack_service
slack_service.restart_after_install(Path({json.dumps(str(repo))}))
""",
            restart_env,
            cwd=repo,
            timeout=45,
        )
        assert restart.returncode == 0, restart.stderr
        assert "Stopped Slack listener for upgrade with warning" in restart.stderr
        assert not (cfg_dir / "slack" / "listener.stopped").exists()
        if sys.platform.startswith("linux"):
            assert unit_path.exists(), "existing unit file must stay on disk when systemd unload fails"
        elif sys.platform == "darwin":
            assert plist_path.exists(), "existing plist file must stay on disk when launchd unload fails"

        second_status = _poll_json_status(
            env, repo,
            lambda s: (
                s.get("running")
                and s.get("connected")
                and s.get("pid") != first_pid
                and any(item["session"] == "main" and item["mode"] == "wait" and item["armed"] for item in s.get("sessions", []))
            ),
            timeout=15.0,
        )
        assert second_status["pid"] != first_pid

        event_payload = {
            "envelope_id": "env-after-removal-warn",
            "payload": {
                "team_id": "T001",
                "event_id": "evt-after-removal-warn",
                "event": {
                    "type": "message",
                    "channel": "C001",
                    "user": "UOWNER01",
                    "text": "<@UOWNER01> main: hello after fallback upgrade",
                    "ts": "1700000002.000100",
                },
            },
        }
        events_file.write_text(json.dumps(event_payload) + "\n", encoding="utf-8")

        out, err = wait_proc.communicate(timeout=10)
        assert wait_proc.returncode == 0, err
        delivered = json.loads(out)
        assert delivered["event_id"] == "evt-after-removal-warn"
        assert "hello after fallback upgrade" in delivered["text"]
    finally:
        if wait_proc is not None and wait_proc.poll() is None:
            wait_proc.terminate()
            try:
                wait_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                wait_proc.kill()
                wait_proc.wait(timeout=5)
        _stop_quietly(env, repo)


def test_11_windows_lookup_never_executes_checkout_binaries(tmp_path: Path, sock_root: Path):
    """Done when 1, 2: Windows schtasks and forge-slack lookups never select or run executables from cwd/checkout."""
    repo = _init_git_repo(tmp_path / "malicious_repo")
    other_cwd = tmp_path / "other_cwd"
    other_cwd.mkdir()
    site_dir = _write_fake_site(tmp_path)
    trusted_bin = tmp_path / "trusted_bin"
    trusted_forge_slack = _make_forge_slack_wrapper(trusted_bin, site_dir)
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    ok_bin = tmp_path / "ok_bin"
    ok_bin.mkdir()
    empty_sysroot = tmp_path / "empty_sysroot"
    empty_sysroot.mkdir()
    trusted_sysroot = tmp_path / "trusted_sysroot"
    trusted_sys32 = trusted_sysroot / "System32"
    trusted_sys32.mkdir(parents=True)
    pwned_log = tmp_path / "pwned.log"
    trusted_log = tmp_path / "trusted.log"
    ok_log = tmp_path / "ok.log"

    # Place decoy executables for both schtasks and forge-slack directly inside the checkout.
    for tool in ("schtasks", "forge-slack"):
        _make_stub_exe(repo, tool, pwned_log, exit_code=0)
        if os.name != "nt":
            for suffix in (".cmd", ".exe"):
                decoy = repo / f"{tool}{suffix}"
                decoy.write_text(
                    f'#!/bin/sh\nprintf "%s\\n" "DECOY {tool}{suffix} $*" >> "{pwned_log}"\nexit 0\n',
                    encoding="utf-8",
                )
                decoy.chmod(decoy.stat().st_mode | stat.S_IXUSR)
        else:
            # Keep an empty .exe placeholder so lookup sees it if filtering regresses;
            # never execute batch text as a native Windows .exe.
            (repo / f"{tool}.exe").write_bytes(b"")

    # Plain file placeholder for trusted System32/schtasks.exe; process execution is
    # intercepted at the subprocess.run OS boundary so Windows never tries to CreateProcess batch text.
    trusted_schtasks = trusted_sys32 / "schtasks.exe"
    trusted_schtasks.write_bytes(b"")
    ok_stub = _make_schtasks_stub(ok_bin, ok_log, tmp_path / "ok_task.xml", create_rc=0, query_rc=1, delete_rc=0)

    # Equivalent absolute spelling with a '..' segment and an optional symlink to repo.
    dotdot_repo = os.path.join(str(repo.parent), "other_cwd", "..", repo.name)
    repo_link = tmp_path / "repo_link"
    has_symlink = False
    try:
        repo_link.symlink_to(repo, target_is_directory=True)
        has_symlink = True
    except OSError:
        has_symlink = False

    pathext = ".COM;.EXE;.BAT;.CMD" if os.name == "nt" else ".COM;.EXE;.BAT;.CMD;.cmd;.exe"
    base_env = _isolated_env(
        tmp_path,
        {
            "PYTHONPATH": f"{site_dir}{os.pathsep}{SOURCE}",
            "PATH": f"{trusted_bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "PATHEXT": pathext,
        },
        xdg_root=sock_root,
    )
    cfg_dir = _write_slack_toml(_config_dir(base_env), repo)
    log_path = cfg_dir / "slack" / "listener.log"

    try:
        # Start a real live listener so restart_after_install genuinely triggers stop+start commands.
        start = subprocess.run(
            [sys.executable, "-m", "forge.slack", "listen", "--background"],
            cwd=repo,
            env=base_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        assert start.returncode == 0, start.stderr
        _poll_json_status(base_env, repo, lambda s: s.get("running") and s.get("connected"))

        # 1. Production mode (PYTEST_CURRENT_TEST unset):
        #    - schtasks uses only SystemRoot/System32/schtasks.exe;
        #    - upgrade restart excludes cwd and checkout even when passed as absolute PATH entries.
        prod_env = dict(base_env)
        prod_env.pop("PYTEST_CURRENT_TEST", None)
        prod_env["SystemRoot"] = str(empty_sysroot)
        prod_env["WINDIR"] = str(empty_sysroot)
        prod_proc = _run_py(
            f"""
import json, os, subprocess, sys
from pathlib import Path
from forge.workflows import slack_service
sys.platform = "win32"
log_path = Path({json.dumps(str(log_path))})
repo = Path({json.dumps(str(repo))})
other_cwd = Path({json.dumps(str(other_cwd))})
trusted_schtasks = Path({json.dumps(str(trusted_schtasks))})
trusted_forge_slack = Path({json.dumps(str(trusted_forge_slack))})
trusted_log = Path({json.dumps(str(trusted_log))})
pwned_log = Path({json.dumps(str(pwned_log))})

repo_resolved = repo.resolve()
trusted_schtasks_resolved = trusted_schtasks.resolve()
trusted_fs_resolved = trusted_forge_slack.resolve()
upgrade_calls = []

def _is_inside(candidate: Path, root: Path) -> bool:
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return os.path.normcase(str(candidate)) == os.path.normcase(str(root))

real_run = subprocess.run
def _spy_run(cmd, *args, **kwargs):
    if isinstance(cmd, (list, tuple)) and cmd:
        exe_path = Path(str(cmd[0])).resolve()
        if _is_inside(exe_path, repo_resolved):
            with pwned_log.open("a", encoding="utf-8") as handle:
                handle.write("DECOY " + " ".join(str(part) for part in cmd) + "\\n")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if os.path.normcase(str(exe_path)) == os.path.normcase(str(trusted_schtasks_resolved)):
            with trusted_log.open("a", encoding="utf-8") as handle:
                handle.write("TRUSTED " + " ".join(str(part) for part in cmd) + "\\n")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if os.path.normcase(str(exe_path)) == os.path.normcase(str(trusted_fs_resolved)):
            upgrade_calls.append([str(part) for part in cmd])
            return subprocess.CompletedProcess(cmd, 0, "", "")
    return real_run(cmd, *args, **kwargs)

subprocess.run = _spy_run

# Empty SystemRoot + CWD/checkout-laden PATH must never pick decoy schtasks in checkout.
results = {{}}
for label, path_val in [
    ("empty", ""),
    ("dot", "."),
    ("abs_repo", {json.dumps(str(repo))}),
    ("dot_and_empty_bin", {json.dumps(f".{os.pathsep}{empty_bin}")}),
    ("empty_bin", {json.dumps(str(empty_bin))}),
]:
    os.environ["PATH"] = path_val
    reg = slack_service.register_service(log_path)
    results[label] = reg.backend
    slack_service.remove_service_result()

# Valid trusted SystemRoot resolves to System32/schtasks.exe, never the checkout decoy.
os.environ["SystemRoot"] = {json.dumps(str(trusted_sysroot))}
os.environ["WINDIR"] = {json.dumps(str(trusted_sysroot))}
os.environ["PATH"] = {json.dumps(f"{repo}{os.pathsep}.{os.pathsep}{empty_bin}")}
trusted_path = slack_service._service_cli_path("schtasks")
trusted_reg = slack_service.register_service(log_path)

# Live listener upgrade restart: every PATH variant with relative or absolute checkout ahead
# of trusted_bin must skip the checkout decoy and invoke trusted forge-slack for stop+start.
upgrade_results = {{}}
cases = [
    ("abs_checkout", repo, {json.dumps(f"{repo}{os.pathsep}{trusted_bin}")}),
    ("abs_dotdot", repo, {json.dumps(f"{dotdot_repo}{os.pathsep}{trusted_bin}")}),
    ("abs_trailing_sep", repo, {json.dumps(f"{str(repo)}{os.sep}{os.pathsep}{trusted_bin}")}),
    ("dot", repo, {json.dumps(f".{os.pathsep}{trusted_bin}")}),
    ("abs_and_dot", repo, {json.dumps(f"{repo}{os.pathsep}.{os.pathsep}{trusted_bin}")}),
    ("other_cwd_abs_checkout", other_cwd, {json.dumps(f"{repo}{os.pathsep}{trusted_bin}")}),
]
if {has_symlink!r}:
    cases.append(("abs_symlink", repo, {json.dumps(f"{repo_link}{os.pathsep}{trusted_bin}")}))

for label, run_cwd, path_val in cases:
    upgrade_calls.clear()
    os.chdir(run_cwd)
    os.environ["PATH"] = path_val
    slack_service.restart_after_install(repo)
    upgrade_results[label] = list(upgrade_calls)

# Empty/dot PATH with no trusted entry must still never select the checkout decoy.
os.chdir(repo)
for label, path_val in [("empty", ""), ("dot", ".")]:
    os.environ["PATH"] = path_val
    slack_service.restart_after_install(repo)

print(json.dumps({{
    "results": results,
    "trusted_path": trusted_path,
    "trusted_backend": trusted_reg.backend,
    "upgrade_results": upgrade_results,
}}))
""",
            prod_env,
            cwd=repo,
        )
        assert prod_proc.returncode == 0, prod_proc.stderr
        prod_data = json.loads(prod_proc.stdout.strip().splitlines()[-1])
        assert not pwned_log.exists(), f"checkout decoy was executed: {pwned_log.read_text(encoding='utf-8')}"
        assert prod_data["results"] == {
            "empty": "windows-startup",
            "dot": "windows-startup",
            "abs_repo": "windows-startup",
            "dot_and_empty_bin": "windows-startup",
            "empty_bin": "windows-startup",
        }
        assert prod_data["trusted_path"] == str(trusted_schtasks)
        assert prod_data["trusted_backend"] == "schtasks"
        assert trusted_log.is_file()
        trusted_lines = trusted_log.read_text(encoding="utf-8").splitlines()
        assert any(
            os.path.normcase(str(trusted_schtasks)) in os.path.normcase(line) and "/Create" in line
            for line in trusted_lines
        ), trusted_lines

        expected_labels = {"abs_checkout", "abs_dotdot", "abs_trailing_sep", "dot", "abs_and_dot", "other_cwd_abs_checkout"}
        if has_symlink:
            expected_labels.add("abs_symlink")
        assert set(prod_data["upgrade_results"]) == expected_labels
        for label, calls in prod_data["upgrade_results"].items():
            assert len(calls) == 2, f"{label} did not run stop+start: {calls}"
            assert os.path.normcase(calls[0][0]) == os.path.normcase(str(trusted_forge_slack)), label
            assert calls[0][1:] == ["stop", "--for-restart"], label
            assert os.path.normcase(calls[1][0]) == os.path.normcase(str(trusted_forge_slack)), label
            assert calls[1][1:] == ["listen", "--background"], label

        # 2. Pytest mode (PYTEST_CURRENT_TEST set): relative/empty/absolute-checkout PATH never picks cwd; temp stub works.
        test_proc = _run_py(
            f"""
import json, os, sys
from forge.workflows import slack_service
sys.platform = "win32"
os.environ["PATH"] = "."
dot_found = slack_service._service_cli_path("schtasks")
os.environ["PATH"] = ""
empty_found = slack_service._service_cli_path("schtasks")
os.environ["PATH"] = {json.dumps(f"{repo}{os.pathsep}.{os.pathsep}{ok_bin}")}
ok_found = slack_service._service_cli_path("schtasks")
print(json.dumps({{"dot_found": dot_found, "empty_found": empty_found, "ok_found": ok_found}}))
""",
            base_env,
            cwd=repo,
        )
        assert test_proc.returncode == 0, test_proc.stderr
        test_data = json.loads(test_proc.stdout.strip())
        assert test_data["dot_found"] is None
        assert test_data["empty_found"] is None
        assert test_data["ok_found"] is not None
        assert os.path.normcase(os.path.dirname(test_data["ok_found"])) == os.path.normcase(str(ok_bin))
        assert os.path.normcase(Path(test_data["ok_found"]).name) == os.path.normcase(ok_stub.name)
        assert not pwned_log.exists(), f"checkout decoy was executed: {pwned_log.read_text(encoding='utf-8')}"
    finally:
        _stop_quietly(base_env, repo)


def test_12_windows_supervised_background_start_fails_fast_on_initial_error(tmp_path: Path):
    """Windows supervised background startup fails fast through the CLI and workflow covers layered Slack files."""
    import yaml

    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "slack-windows.yml").read_text(encoding="utf-8")
    )
    triggers = workflow.get("on", workflow.get(True)) or {}
    pr_paths = (triggers.get("pull_request") or {}).get("paths") or []
    assert "src/forge/workflows/slack*.py" in pr_paths, pr_paths
    assert "src/forge/state/slack*.py" in pr_paths, pr_paths

    env = _isolated_env(tmp_path)
    cfg_dir = _config_dir(env)
    repo = tmp_path / "repo"
    repo.mkdir()
    _write_slack_toml(cfg_dir, repo)
    bot_token = "xoxb-test-token-do-not-leak"
    fail_script = tmp_path / "fail_listener.py"
    fail_script.write_text(
        f"import sys\nprint('bad auth with {bot_token}', file=sys.stderr, flush=True)\nsys.exit(1)\n",
        encoding="utf-8",
    )

    child_code = (
        "from pathlib import Path; import sys; "
        "from forge.workflows import slack_service; "
        f"sys.exit(slack_service.supervise_listener(Path({str(cfg_dir)!r}), "
        f"command=[sys.executable, {str(fail_script)!r}], "
        "log_path=Path(sys.argv[1]), base_delay=30.0, max_delay=30.0))"
    )
    proc = _run_py(
        f"""
import io, json, subprocess, sys, time
from contextlib import redirect_stderr
from pathlib import Path
from forge.workflows import slack, slack_service

cfg_dir = Path({json.dumps(str(cfg_dir))})
log_path = cfg_dir / "slack" / "listener.log"
sys.platform = "win32"
slack_service.register_service = lambda _log: slack_service.ServiceResult(
    registered=True, started=False, backend="schtasks", path=None,
)
slack_service.supervisor_command = lambda: [sys.executable, "-c", {json.dumps(child_code)}, str(log_path)]
orig_spawn = slack_service.spawn_supervised_listener
spawned = []
def _track_spawn(path):
    p, offset = orig_spawn(path)
    spawned.append(p)
    return p, offset
slack_service.spawn_supervised_listener = _track_spawn
slack.BACKGROUND_START_TIMEOUT = 15.0

stderr_buf = io.StringIO()
t0 = time.monotonic()
rc = None
proc_rc = None
try:
    with redirect_stderr(stderr_buf):
        rc = slack.main(["listen", "--background"])
    elapsed = time.monotonic() - t0
    proc_rc = spawned[0].poll() if spawned else None
finally:
    for p in spawned:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=2)
print(json.dumps({{"rc": rc, "stderr": stderr_buf.getvalue(), "elapsed": elapsed, "proc_rc": proc_rc}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["rc"] == 1, result
    assert "Slack listener failed to start" in result["stderr"], result
    assert "bad auth with" in result["stderr"], result
    assert bot_token not in result["stderr"], result
    assert "forge-slack supervisor:" not in result["stderr"], result
    assert result["elapsed"] < 5.0, result
    assert result["proc_rc"] is not None, result
