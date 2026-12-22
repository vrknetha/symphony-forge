"""Behavior tests for Slack OS keep-alive service, upgrade restart, and wait auto-reconnect."""
from __future__ import annotations

import json
import os
from pathlib import Path
import plistlib
import stat
import subprocess
import sys

import pytest

from test_slack_wake import SOURCE

STORY = "SLACK-LISTENER-RESTART-FIX"


def _run_py(code: str, env: dict[str, str], *, cwd: Path | None = None, timeout: float = 20.0) -> subprocess.CompletedProcess[str]:
    run_env = {**os.environ, **env, "PYTHONPATH": str(SOURCE)}
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd,
        env=run_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _write_slack_toml(config_home: Path, checkout: Path, *, user_id: str = "UOWNER01") -> Path:
    cfg_dir = config_home / "forge"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(cfg_dir, 0o700)
    toml_path = cfg_dir / "slack.toml"
    checkout_key = json.dumps(str(checkout))
    content = (
        'app_token = "xapp-test-token-do-not-leak"\n'
        'bot_token = "xoxb-test-token-do-not-leak"\n'
        'team_id = "T001"\n'
        f'user_id = "{user_id}"\n'
        "[bots]\n"
        f'B001 = "{user_id}"\n'
        f"[projects.{checkout_key}]\n"
        'channel = "C001"\n'
        'sessions = ["main"]\n'
    )
    toml_path.write_text(content, encoding="utf-8")
    if os.name != "nt":
        os.chmod(toml_path, 0o600)
    return cfg_dir


def _make_stub_exe(bin_dir: Path, name: str, log_file: Path, *, exit_code: int = 0) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        script = bin_dir / f"{name}.cmd"
        script.write_text(
            f'@echo off\r\necho {name} %* >> "{log_file}"\r\nexit /b {exit_code}\r\n',
            encoding="utf-8",
            newline="",
        )
        return script
    script = bin_dir / name
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "{name} $*" >> "{log_file}"\n'
        f"exit {exit_code}\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def test_1_macos_launchd_service_register_and_remove(tmp_path: Path):
    """Done when 1: macOS LaunchAgent plist has RunAtLoad/KeepAlive, private log, no tokens, and clean removal."""
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    bin_dir = tmp_path / "bin"
    calls_log = tmp_path / "launchctl.log"
    _make_stub_exe(bin_dir, "launchctl", calls_log, exit_code=0)
    cfg_dir = _write_slack_toml(xdg, tmp_path / "repo")
    log_path = cfg_dir / "slack" / "listener.log"

    env = {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "FORGE_SLACK_APP_TOKEN": "xapp-secret-env",
        "FORGE_SLACK_BOT_TOKEN": "xoxb-secret-env",
    }
    code = f"""
import json, sys
from pathlib import Path
from forge.workflows import slack_service
sys.platform = "darwin"
log_path = Path({json.dumps(str(log_path))})
reg = slack_service.register_service(log_path)
removed = slack_service.remove_service() if reg.registered else False
print(json.dumps({{
    "registered": reg.registered,
    "started": reg.started,
    "backend": reg.backend,
    "plist": str(reg.path) if reg.path else "",
    "removed": removed,
}}))
"""
    proc = _run_py(
        f"""
import json, sys
from pathlib import Path
from forge.workflows import slack_service
sys.platform = "darwin"
log_path = Path({json.dumps(str(log_path))})
reg = slack_service.register_service(log_path)
raw = reg.path.read_bytes() if reg.path and reg.path.is_file() else b""
removed = slack_service.remove_service() if reg.registered else False
print(json.dumps({{
    "registered": reg.registered,
    "started": reg.started,
    "backend": reg.backend,
    "plist_exists_after": bool(reg.path and reg.path.exists()),
    "log_exists": log_path.is_file(),
    "raw": raw.decode("utf-8"),
    "removed": removed,
}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["registered"] is True
    assert data["started"] is True
    assert data["backend"] == "launchd"
    assert data["log_exists"] is True
    assert data["removed"] is True
    assert data["plist_exists_after"] is False

    plist = plistlib.loads(data["raw"].encode("utf-8"))
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] is True
    assert plist["StandardOutPath"] == str(log_path)
    assert plist["StandardErrorPath"] == str(log_path)
    assert plist["ProgramArguments"][-2:] == ["forge.slack", "listen"]
    assert "xapp-secret-env" not in data["raw"]
    assert "xoxb-secret-env" not in data["raw"]
    env_vars = plist.get("EnvironmentVariables", {})
    assert "FORGE_SLACK_APP_TOKEN" not in env_vars
    assert "FORGE_SLACK_BOT_TOKEN" not in env_vars

    logged = calls_log.read_text(encoding="utf-8")
    assert "bootstrap" in logged
    assert "bootout" in logged


def test_2_linux_systemd_service_register_and_remove(tmp_path: Path):
    """Done when 1: Linux systemd --user unit enables Restart=always without tokens and removes cleanly."""
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    bin_dir = tmp_path / "bin"
    calls_log = tmp_path / "systemctl.log"
    _make_stub_exe(bin_dir, "systemctl", calls_log, exit_code=0)
    cfg_dir = _write_slack_toml(xdg, tmp_path / "repo")
    log_path = cfg_dir / "slack" / "listener.log"

    env = {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "FORGE_SLACK_APP_TOKEN": "xapp-secret-env",
    }
    proc = _run_py(
        f"""
import json, sys
from pathlib import Path
from forge.workflows import slack_service
sys.platform = "linux"
log_path = Path({json.dumps(str(log_path))})
reg = slack_service.register_service(log_path)
unit_text = reg.path.read_text(encoding="utf-8") if reg.path and reg.path.is_file() else ""
removed = slack_service.remove_service() if reg.registered else False
print(json.dumps({{
    "registered": reg.registered,
    "started": reg.started,
    "backend": reg.backend,
    "unit_exists_after": bool(reg.path and reg.path.exists()),
    "unit_text": unit_text,
    "removed": removed,
}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["registered"] is True
    assert data["started"] is True
    assert data["backend"] == "systemd"
    assert data["removed"] is True
    assert data["unit_exists_after"] is False
    assert "Restart=always" in data["unit_text"]
    assert f"StandardOutput=append:{log_path}" in data["unit_text"]
    assert "xapp-secret-env" not in data["unit_text"]
    assert "FORGE_SLACK_APP_TOKEN" not in data["unit_text"]

    logged = calls_log.read_text(encoding="utf-8")
    assert "daemon-reload" in logged
    assert "enable --now forge-slack-listener.service" in logged
    assert "disable --now forge-slack-listener.service" in logged


def test_3_windows_task_and_startup_fallback(tmp_path: Path):
    """Done when 1: Windows registers scheduled logon task, falls back to Startup cmd when schtasks fails, and removes both."""
    appdata = tmp_path / "AppData" / "Roaming"
    bin_dir = tmp_path / "bin"
    calls_log = tmp_path / "schtasks.log"
    exit_code = 0 if os.name == "nt" else 1
    _make_stub_exe(bin_dir, "schtasks", calls_log, exit_code=exit_code)
    log_path = appdata / "forge" / "slack" / "listener.log"

    env = {
        "APPDATA": str(appdata),
        "HOME": str(tmp_path / "home"),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    proc = _run_py(
        f"""
import json, os
from pathlib import Path
from forge.workflows import slack_service
log_path = Path({json.dumps(str(log_path))})
cmd = slack_service.build_windows_startup_cmd(log_path, command=["python.exe", "-P", "-m", "forge.slack", "listen"])
if os.name == "nt":
    reg = slack_service.register_service(log_path)
    removed = slack_service.remove_service()
else:
    reg = slack_service._register_windows(log_path)
    removed = slack_service._remove_windows()
print(json.dumps({{
    "cmd": cmd,
    "registered": reg.registered,
    "backend": reg.backend,
    "exists_after": bool(reg.path and reg.path.exists()),
    "removed": removed,
}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert "forge.slack listen" in data["cmd"]
    assert str(log_path) in data["cmd"]
    assert data["registered"] is True
    assert data["removed"] is True
    assert data["exists_after"] is False
    if os.name == "nt":
        assert data["backend"] == "schtasks"
        assert "ForgeSlackListener" in calls_log.read_text(encoding="utf-8")
    else:
        assert data["backend"] == "windows-startup"


def test_4_manual_stop_marker_blocks_autostart_and_listen_clears_it(tmp_path: Path):
    """Done when 1, 2: forge-slack stop records manual stop and removes service; wait refuses auto-start until listen clears it."""
    xdg = tmp_path / "xdg"
    repo = tmp_path / "repo"
    repo.mkdir()
    bin_dir = tmp_path / "bin"
    calls_log = tmp_path / "svc.log"
    _make_stub_exe(bin_dir, "systemctl", calls_log, exit_code=0)
    cfg_dir = _write_slack_toml(xdg, repo)

    env = {
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(xdg),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    proc = _run_py(
        f"""
import json, sys
from pathlib import Path
from forge.state import slack_format, slack_inbox
from forge.workflows import slack as slack_cli, slack_service
sys.platform = "linux"
cfg_dir = Path({json.dumps(str(cfg_dir))})
data = slack_format.config(cfg_dir)
stop_rc = slack_cli._stop_listener(cfg_dir, data)
stopped_after_stop = slack_service.is_manually_stopped(cfg_dir)
inbox_path = slack_inbox.inbox(cfg_dir, data["user_id"])
autostart_error = ""
try:
    slack_cli._ensure_listener_running(cfg_dir, data, inbox_path)
except ValueError as exc:
    autostart_error = str(exc)
slack_service.clear_manual_stop(cfg_dir)
stopped_after_clear = slack_service.is_manually_stopped(cfg_dir)
print(json.dumps({{
    "stop_rc": stop_rc,
    "stopped_after_stop": stopped_after_stop,
    "autostart_error": autostart_error,
    "stopped_after_clear": stopped_after_clear,
}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data["stop_rc"] == 0
    assert data["stopped_after_stop"] is True
    assert "manually stopped" in data["autostart_error"]
    assert data["stopped_after_clear"] is False


def test_5_upgrade_restart_restarts_running_listener_and_skips_manual_stop(tmp_path: Path):
    """Done when 2: restart_after_install restarts a running listener via PATH and leaves a manually stopped listener off."""
    xdg = tmp_path / "xdg"
    repo = tmp_path / "repo"
    repo.mkdir()
    bin_dir = tmp_path / "bin"
    calls_log = tmp_path / "forge_slack.log"
    _make_stub_exe(bin_dir, "forge-slack", calls_log, exit_code=0)
    cfg_dir = _write_slack_toml(xdg, repo)

    env = {
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(xdg),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "CI": "",
        "FORGE_NO_RUNNER": "",
        "FORGE_BOX_GUEST": "",
    }
    proc = _run_py(
        f"""
import json
from pathlib import Path
from forge.state import slack_inbox
from forge.workflows import slack_service
cfg_dir = Path({json.dumps(str(cfg_dir))})
repo = Path({json.dumps(str(repo))})
calls_log = Path({json.dumps(str(calls_log))})
slack_service.record_manual_stop(cfg_dir)
slack_service.restart_after_install(repo)
skipped_when_stopped = not calls_log.exists()
slack_inbox.is_lock_held = lambda _path: True
slack_service.restart_after_install(repo)
calls = calls_log.read_text(encoding="utf-8").splitlines() if calls_log.exists() else []
print(json.dumps({{"skipped_when_stopped": skipped_when_stopped, "calls": calls}}))
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["skipped_when_stopped"] is True
    assert any("stop" in line for line in data["calls"])
    assert any("listen --background" in line for line in data["calls"])


def test_6_wait_reconnects_across_listener_restart_and_fails_on_mismatch(tmp_path: Path):
    """Done when 3: _wait_with_reconnect survives listener restart and fails loudly on CheckoutMismatchError."""
    xdg = tmp_path / "xdg"
    repo = tmp_path / "repo"
    wrong_repo = tmp_path / "wrong-repo"
    repo.mkdir()
    wrong_repo.mkdir()
    cfg_dir = _write_slack_toml(xdg, repo)

    env = {
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(xdg),
    }
    proc = _run_py(
        f"""
import io, json, os, sys, threading, time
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

    print(json.dumps({{
        "text": msg["text"],
        "stderr": stderr_buf.getvalue(),
        "mismatch_raised": mismatch_raised,
    }}))
finally:
    second_stop.set()
    t2.join(timeout=5.0)
""",
        env,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["text"] == "hello after restart"
    assert "disconnected; waiting to reconnect session main" in data["stderr"]
    assert "Reconnected Slack session main" in data["stderr"]
    assert data["mismatch_raised"] is True
