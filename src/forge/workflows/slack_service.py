"""Cross-platform OS login/keep-alive service and upgrade restart helpers for forge-slack."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys

from forge.state import slack_format, slack_inbox, slack_platform

LAUNCHD_LABEL = "dev.symphony-forge.slack-listener"
SYSTEMD_UNIT = "forge-slack-listener.service"
WINDOWS_TASK_NAME = "ForgeSlackListener"
WINDOWS_STARTUP_FILE = "forge-slack-listener.cmd"
MANUAL_STOP_MARKER = "listener.stopped"
_SYSTEM_BIN_PREFIXES = ("/bin/", "/usr/bin/", "/sbin/", "/usr/sbin/", "/system/", "/library/")
_SKIP_RESTART_ENV = ("FORGE_NO_RUNNER", "FORGE_BOX_GUEST", "CI")


@dataclass(frozen=True)
class ServiceResult:
    registered: bool
    started: bool
    backend: str
    path: Path | None = None


def listener_command() -> list[str]:
    """Return the argv used to launch forge-slack listen cleanly."""
    return [sys.executable, "-P", "-m", "forge.slack", "listen"]


def _slack_dir(directory: Path) -> Path:
    return directory / "slack"


def manual_stop_path(directory: Path) -> Path:
    return _slack_dir(directory) / MANUAL_STOP_MARKER


def is_manually_stopped(directory: Path) -> bool:
    return slack_platform.lstat_if_exists(manual_stop_path(directory)) is not None


def record_manual_stop(directory: Path) -> Path:
    target = manual_stop_path(directory)
    slack_platform.ensure_private_dir(_slack_dir(directory), allow_existing_posix=True)
    slack_platform.write_private_text(target, "listener-stop", "stopped\n")
    return target


def clear_manual_stop(directory: Path) -> None:
    target = manual_stop_path(directory)
    if slack_platform.lstat_if_exists(target) is not None:
        slack_platform.unlink_retry(target)


def ensure_private_log_file(log_path: Path) -> None:
    """Create listener.log with owner-only permissions if it does not already exist."""
    slack_platform.ensure_private_dir(log_path.parent, allow_existing_posix=True)
    if os.name == "nt":
        slack_platform.reject_reparse_point(log_path)
    if slack_platform.lstat_if_exists(log_path) is not None:
        return
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(log_path, flags, 0o600)
    except FileExistsError:
        return
    try:
        if os.name == "nt":
            slack_platform.restrict_private_path(log_path, is_dir=False)
        slack_platform.private(log_path, os.fstat(fd), stat.S_IFREG, 0o600)
    finally:
        os.close(fd)


def _service_cli_allowed(cmd_path: str | None) -> bool:
    if not cmd_path:
        return False
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    try:
        resolved = str(Path(cmd_path).resolve()).replace("\\", "/").lower()
    except OSError:
        return False
    if any(resolved.startswith(prefix) for prefix in _SYSTEM_BIN_PREFIXES):
        return False
    windir = os.environ.get("WINDIR") or os.environ.get("SYSTEMROOT")
    if windir:
        win_prefix = str(Path(windir).resolve()).replace("\\", "/").lower().rstrip("/") + "/"
        if resolved.startswith(win_prefix):
            return False
    return True


def _run_service_cmd(args: list[str], *, timeout: float = 10.0) -> subprocess.CompletedProcess[str] | None:
    exe = shutil.which(args[0])
    if not _service_cli_allowed(exe):
        return None
    clean_env = {k: v for k, v in os.environ.items() if k.upper() not in slack_platform._TOKEN_ENV_VARS}
    try:
        return subprocess.run(
            [exe, *args[1:]],
            env=clean_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _service_env_vars() -> dict[str, str]:
    env: dict[str, str] = {}
    for key in ("XDG_CONFIG_HOME", "APPDATA", "PATH"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    return env


def launchd_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def build_launchd_plist(log_path: Path, *, command: list[str] | None = None) -> bytes:
    payload: dict[str, object] = {
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": list(command or listener_command()),
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
    }
    env_vars = _service_env_vars()
    if env_vars:
        payload["EnvironmentVariables"] = env_vars
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True)


def systemd_unit_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    return Path(base or Path.home() / ".config") / "systemd" / "user" / SYSTEMD_UNIT


def _systemd_quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")


def build_systemd_unit(log_path: Path, *, command: list[str] | None = None) -> str:
    exec_start = " ".join(f'"{_systemd_quote(arg)}"' for arg in (command or listener_command()))
    lines = [
        "[Unit]",
        "Description=Symphony Forge Slack Listener",
        "After=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"ExecStart={exec_start}",
        "Restart=always",
        "RestartSec=5",
        f"StandardOutput=append:{str(log_path).replace('%', '%%')}",
        f"StandardError=append:{str(log_path).replace('%', '%%')}",
    ]
    for key, value in sorted(_service_env_vars().items()):
        lines.append(f'Environment="{key}={_systemd_quote(value)}"')
    lines.extend([
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])
    return "\n".join(lines)


def windows_startup_cmd_path() -> Path:
    base = os.environ.get("APPDATA")
    root = Path(base or Path.home() / "AppData" / "Roaming")
    return root / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / WINDOWS_STARTUP_FILE


def build_windows_startup_cmd(log_path: Path, *, command: list[str] | None = None) -> str:
    cmdline = subprocess.list2cmdline(list(command or listener_command()))
    return f'@echo off\r\nstart "" /b {cmdline} >> "{log_path}" 2>&1\r\n'


def _launchd_domain() -> str:
    return f"gui/{os.getuid()}" if hasattr(os, "getuid") else "gui/0"


def _register_launchd(log_path: Path) -> ServiceResult:
    ensure_private_log_file(log_path)
    plist_path = launchd_plist_path()
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    slack_platform.write_private_text(plist_path, "launchd", build_launchd_plist(log_path).decode("utf-8"))
    domain = _launchd_domain()
    _run_service_cmd(["launchctl", "bootout", f"{domain}/{LAUNCHD_LABEL}"])
    res = _run_service_cmd(["launchctl", "bootstrap", domain, str(plist_path)])
    if res is not None and res.returncode == 0:
        return ServiceResult(registered=True, started=True, backend="launchd", path=plist_path)
    fallback = _run_service_cmd(["launchctl", "load", "-w", str(plist_path)])
    if fallback is not None and fallback.returncode == 0:
        return ServiceResult(registered=True, started=True, backend="launchd", path=plist_path)
    return ServiceResult(registered=False, started=False, backend="launchd", path=plist_path)


def _remove_launchd() -> bool:
    plist_path = launchd_plist_path()
    domain = _launchd_domain()
    removed = False
    if _run_service_cmd(["launchctl", "bootout", f"{domain}/{LAUNCHD_LABEL}"]) is not None:
        removed = True
    if slack_platform.lstat_if_exists(plist_path) is not None:
        _run_service_cmd(["launchctl", "unload", "-w", str(plist_path)])
        slack_platform.unlink_retry(plist_path)
        removed = True
    return removed


def _register_systemd(log_path: Path) -> ServiceResult:
    if not _service_cli_allowed(shutil.which("systemctl")):
        return ServiceResult(registered=False, started=False, backend="none", path=None)
    ensure_private_log_file(log_path)
    unit_path = systemd_unit_path()
    unit_path.parent.mkdir(parents=True, exist_ok=True)
    slack_platform.write_private_text(unit_path, "systemd", build_systemd_unit(log_path))
    reload_res = _run_service_cmd(["systemctl", "--user", "daemon-reload"])
    if reload_res is None or reload_res.returncode != 0:
        return ServiceResult(registered=False, started=False, backend="systemd", path=unit_path)
    enable_res = _run_service_cmd(["systemctl", "--user", "enable", "--now", SYSTEMD_UNIT])
    if enable_res is not None and enable_res.returncode == 0:
        return ServiceResult(registered=True, started=True, backend="systemd", path=unit_path)
    return ServiceResult(registered=False, started=False, backend="systemd", path=unit_path)


def _remove_systemd() -> bool:
    unit_path = systemd_unit_path()
    removed = False
    if _service_cli_allowed(shutil.which("systemctl")):
        _run_service_cmd(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT])
        removed = True
    if slack_platform.lstat_if_exists(unit_path) is not None:
        slack_platform.unlink_retry(unit_path)
        removed = True
    if removed and _service_cli_allowed(shutil.which("systemctl")):
        _run_service_cmd(["systemctl", "--user", "daemon-reload"])
    return removed


def _register_windows(log_path: Path) -> ServiceResult:
    ensure_private_log_file(log_path)
    cmdline = subprocess.list2cmdline(listener_command())
    res = _run_service_cmd([
        "schtasks", "/Create", "/F", "/SC", "ONLOGON", "/RL", "LIMITED",
        "/TN", WINDOWS_TASK_NAME, "/TR", cmdline,
    ])
    if res is not None and res.returncode == 0:
        startup_path = windows_startup_cmd_path()
        if slack_platform.lstat_if_exists(startup_path) is not None:
            slack_platform.unlink_retry(startup_path)
        return ServiceResult(registered=True, started=False, backend="schtasks", path=None)
    startup_path = windows_startup_cmd_path()
    try:
        startup_path.parent.mkdir(parents=True, exist_ok=True)
        startup_path.write_text(build_windows_startup_cmd(log_path), encoding="utf-8", newline="")
    except OSError:
        return ServiceResult(registered=False, started=False, backend="windows-startup", path=None)
    return ServiceResult(registered=True, started=False, backend="windows-startup", path=startup_path)


def _remove_windows() -> bool:
    removed = False
    res = _run_service_cmd(["schtasks", "/Delete", "/F", "/TN", WINDOWS_TASK_NAME])
    if res is not None and res.returncode == 0:
        removed = True
    startup_path = windows_startup_cmd_path()
    if slack_platform.lstat_if_exists(startup_path) is not None:
        slack_platform.unlink_retry(startup_path)
        removed = True
    return removed


def register_service(log_path: Path) -> ServiceResult:
    """Register the OS login/keep-alive service for forge-slack listen."""
    if sys.platform == "darwin":
        return _register_launchd(log_path)
    if os.name == "nt":
        return _register_windows(log_path)
    if sys.platform.startswith("linux"):
        return _register_systemd(log_path)
    return ServiceResult(registered=False, started=False, backend="none", path=None)


def remove_service() -> bool:
    """Unload and remove the OS login/keep-alive service for forge-slack listen."""
    if sys.platform == "darwin":
        return _remove_launchd()
    if os.name == "nt":
        return _remove_windows()
    if sys.platform.startswith("linux"):
        return _remove_systemd()
    return False


def restart_after_install(top: Path) -> None:
    """Restart a running forge-slack listener (or start if unstopped) via PATH after upgrade."""
    if any(os.environ.get(name) for name in _SKIP_RESTART_ENV):
        return
    directory = slack_platform.config_dir()
    if slack_platform.lstat_if_exists(directory / "slack.toml") is None:
        return
    try:
        data = slack_format.config(directory)
    except (ValueError, OSError):
        return
    forge_slack = shutil.which("forge-slack")
    if not forge_slack:
        return
    inbox_path = slack_inbox.inbox(directory, data["user_id"])
    running = slack_inbox.is_lock_held(inbox_path) or slack_inbox.query_status(inbox_path) is not None
    if not running and is_manually_stopped(directory):
        return
    clean_env = {k: v for k, v in os.environ.items() if k.upper() not in slack_platform._TOKEN_ENV_VARS}
    try:
        if running:
            subprocess.run(
                [forge_slack, "stop"],
                cwd=top, env=clean_env,
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
            )
        start = subprocess.run(
            [forge_slack, "listen", "--background"],
            cwd=top, env=clean_env,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=25,
        )
        if start.returncode != 0:
            detail = (start.stderr or start.stdout or "").strip()
            if detail:
                print(f"forge: Could not restart Slack listener after upgrade ({detail}).", file=sys.stderr)
    except (OSError, subprocess.SubprocessError):
        print("forge: Could not restart Slack listener after upgrade.", file=sys.stderr)


def format_service_cmd(command: list[str] | None = None) -> str:
    """Format listener command for display."""
    args = list(command or listener_command())
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
