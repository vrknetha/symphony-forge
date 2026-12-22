"""Cross-platform OS login/keep-alive service and upgrade restart helpers for forge-slack."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import plistlib
import shlex
import signal
import stat
import subprocess
import sys
import threading
import time
import uuid
from xml.sax.saxutils import escape as xml_escape

from forge.state import slack_format, slack_inbox, slack_platform

LAUNCHD_LABEL = "dev.symphony-forge.slack-listener"
SYSTEMD_UNIT = "forge-slack-listener.service"
WINDOWS_TASK_NAME = "ForgeSlackListener"
WINDOWS_STARTUP_FILE = "forge-slack-listener.cmd"
MANUAL_STOP_MARKER = "listener.stopped"
SUPERVISOR_LOCK_FILE = "supervisor.lock"
MANAGED_SERVICE_ENV = "FORGE_SLACK_MANAGED_SERVICE"
_SYSTEM_BIN_PREFIXES = ("/bin/", "/usr/bin/", "/sbin/", "/usr/sbin/", "/system/", "/library/")
_SYSTEMD_UNAVAILABLE_MARKERS = (
    "failed to connect to bus",
    "failed to connect to user scope bus",
    "system has not been booted with systemd",
)
_WINDOWS_TASK_ABSENT_MARKERS = (
    "cannot find the file specified",
    "cannot find the path specified",
    "does not exist",
)
_LAUNCHD_ABSENT_MARKERS = (
    "could not find service",
    "no such process",
)
_SKIP_RESTART_ENV = ("FORGE_NO_RUNNER", "FORGE_BOX_GUEST", "CI")


@dataclass(frozen=True)
class ServiceResult:
    registered: bool
    started: bool
    backend: str
    path: Path | None = None
    error: str | None = None


@dataclass(frozen=True)
class ServiceRemoval:
    removed: bool
    error: str | None = None


def listener_command() -> list[str]:
    """Return the argv used to launch forge-slack listen cleanly."""
    return [sys.executable, "-P", "-m", "forge.slack", "listen"]


def supervisor_command() -> list[str]:
    """Return the argv used to launch the crash-supervising listener loop."""
    return [sys.executable, "-P", "-m", "forge.slack", "listen", "--supervise"]


def _slack_dir(directory: Path) -> Path:
    return directory / "slack"


def manual_stop_path(directory: Path) -> Path:
    return _slack_dir(directory) / MANUAL_STOP_MARKER


def supervisor_lock_path(directory: Path) -> Path:
    return _slack_dir(directory) / SUPERVISOR_LOCK_FILE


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


def _open_append_log(log_path: Path) -> tuple[int, int]:
    """Open listener.log in owner-only append mode positioned at EOF."""
    slack_platform.ensure_private_dir(log_path.parent, allow_existing_posix=True)
    if os.name == "nt":
        slack_platform.reject_reparse_point(log_path)
    created = False
    base_flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    try:
        log_fd = os.open(log_path, base_flags | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
    except FileExistsError:
        if os.name == "nt":
            slack_platform.reject_reparse_point(log_path)
        log_fd = os.open(log_path, base_flags, 0o600)
    try:
        if created and os.name == "nt":
            slack_platform.restrict_private_path(log_path, is_dir=False)
        slack_platform.private(log_path, os.fstat(log_fd), stat.S_IFREG, 0o600)
        offset = os.lseek(log_fd, 0, os.SEEK_END)
        return log_fd, offset
    except Exception:
        os.close(log_fd)
        raise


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


def _is_abs_search_dir(entry: str) -> bool:
    if not entry or not os.path.isabs(entry):
        return False
    if os.name == "nt":
        return bool(os.path.splitdrive(entry)[0])
    return True


def _resolve_dir_safe(value: str | Path) -> Path:
    try:
        return Path(value).resolve()
    except OSError:
        return Path(os.path.normpath(os.path.abspath(str(value))))


def _excluded_search_dirs(exclude_dirs: tuple[Path | str, ...]) -> tuple[tuple[Path, str], ...]:
    raw_targets: list[Path | str] = list(exclude_dirs)
    try:
        raw_targets.append(os.getcwd())
    except OSError:
        pass
    targets: list[tuple[Path, str]] = []
    for raw in raw_targets:
        resolved = _resolve_dir_safe(raw)
        targets.append((resolved, os.path.normcase(os.path.normpath(str(resolved)))))
    return tuple(targets)


def _is_excluded_dir(entry: str, excluded: tuple[tuple[Path, str], ...]) -> bool:
    resolved = _resolve_dir_safe(entry)
    entry_key = os.path.normcase(os.path.normpath(str(resolved)))
    for target_resolved, target_key in excluded:
        if (
            entry_key == target_key
            or slack_platform.same_checkout(entry, target_resolved)
            or slack_platform.same_checkout(resolved, target_resolved)
        ):
            return True
    return False


def _which_without_cwd(
    name: str,
    *,
    path: str | None = None,
    exclude_dirs: tuple[Path | str, ...] = (),
) -> str | None:
    """Resolve an executable from absolute PATH entries, excluding CWD and given checkouts."""
    if os.sep in name or (os.altsep and os.altsep in name):
        return None
    raw_path = os.environ.get("PATH", "") if path is None else path
    if not raw_path:
        return None
    excluded = _excluded_search_dirs(exclude_dirs)
    if sys.platform == "win32" or os.name == "nt":
        pathext_raw = os.environ.get("PATHEXT")
        if pathext_raw is None:
            exts = [".COM", ".EXE", ".BAT", ".CMD"]
        else:
            sep = ";" if ";" in pathext_raw else os.pathsep
            exts = [ext.strip() for ext in pathext_raw.split(sep) if ext.strip()]
        lower_name = name.lower()
        if any(lower_name.endswith(ext.lower()) for ext in exts):
            candidates = [name, *(name + ext for ext in exts)]
        else:
            candidates = [*(name + ext for ext in exts), name]
    else:
        candidates = [name]
    for entry in raw_path.split(os.pathsep):
        cleaned = entry.strip('"') if (sys.platform == "win32" or os.name == "nt") else entry
        if not _is_abs_search_dir(cleaned) or _is_excluded_dir(cleaned, excluded):
            continue
        for candidate_name in candidates:
            candidate = os.path.join(cleaned, candidate_name)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def _forge_slack_executable(checkout: Path | None = None) -> str | None:
    """Resolve forge-slack from non-checkout PATH entries or sys.executable's directory."""
    excluded: tuple[Path | str, ...] = (checkout,) if checkout is not None else ()
    found = _which_without_cwd("forge-slack", exclude_dirs=excluded)
    if found:
        return found
    return _which_without_cwd(
        "forge-slack",
        path=str(Path(sys.executable).resolve().parent),
        exclude_dirs=excluded,
    )


def _service_cli_path(name: str) -> str | None:
    if sys.platform == "win32" and name.lower() in ("schtasks", "schtasks.exe"):
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            sysroot = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
            if not _is_abs_search_dir(sysroot):
                sysroot = r"C:\Windows"
            candidate = Path(sysroot) / "System32" / "schtasks.exe"
            if candidate.is_file() and _service_cli_allowed(str(candidate)):
                return str(candidate)
            return None
    exe = _which_without_cwd(name)
    return exe if _service_cli_allowed(exe) else None


def _cmd_detail(result: subprocess.CompletedProcess[str] | None, fallback: str) -> str:
    if result is None:
        return fallback
    text = (result.stderr or result.stdout or "").strip()
    return text or f"exit code {result.returncode}"


def _is_systemd_unavailable(result: subprocess.CompletedProcess[str] | None) -> bool:
    if result is None or result.returncode == 0:
        return False
    text = f"{result.stderr or ''}\n{result.stdout or ''}".lower()
    return any(marker in text for marker in _SYSTEMD_UNAVAILABLE_MARKERS)


def _is_windows_task_absent(result: subprocess.CompletedProcess[str]) -> bool:
    text = f"{result.stderr or ''}\n{result.stdout or ''}".lower()
    return any(marker in text for marker in _WINDOWS_TASK_ABSENT_MARKERS)


def _unlink_if_created(path: Path, existed: bool) -> Path | None:
    if existed:
        return path
    try:
        slack_platform.unlink_retry(path)
        return None
    except OSError:
        return path


def _run_service_cmd(args: list[str], *, timeout: float = 10.0) -> subprocess.CompletedProcess[str] | None:
    exe = _service_cli_path(args[0])
    if exe is None:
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
    env: dict[str, str] = {MANAGED_SERVICE_ENV: "1"}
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
        "EnvironmentVariables": _service_env_vars(),
    }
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
    cmdline = subprocess.list2cmdline(list(command or supervisor_command()))
    return (
        "@echo off\r\n"
        f'set "{MANAGED_SERVICE_ENV}=1"\r\n'
        f'start "" /b {cmdline} >> "{log_path}" 2>&1\r\n'
    )


def build_windows_task_xml(log_path: Path, *, command: list[str] | None = None) -> str:
    """Return Windows Task Scheduler XML with logon trigger, PT0S limit, and RestartOnFailure."""
    del log_path  # supervisor opens listener.log directly in append mode with owner-only permissions
    argv = list(command or supervisor_command())
    exe = xml_escape(argv[0])
    args = xml_escape(subprocess.list2cmdline(argv[1:])) if len(argv) > 1 else ""
    description = xml_escape("Symphony Forge Slack Listener (supervised keep-alive)")
    args_tag = f"\n      <Arguments>{args}</Arguments>" if args else ""
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\r\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\r\n'
        "  <RegistrationInfo>\r\n"
        f"    <Description>{description}</Description>\r\n"
        "  </RegistrationInfo>\r\n"
        "  <Triggers>\r\n"
        "    <LogonTrigger>\r\n"
        "      <Enabled>true</Enabled>\r\n"
        "    </LogonTrigger>\r\n"
        "  </Triggers>\r\n"
        "  <Principals>\r\n"
        '    <Principal id="Author">\r\n'
        "      <LogonType>InteractiveToken</LogonType>\r\n"
        "      <RunLevel>LeastPrivilege</RunLevel>\r\n"
        "    </Principal>\r\n"
        "  </Principals>\r\n"
        "  <Settings>\r\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\r\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\r\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\r\n"
        "    <AllowHardTerminate>true</AllowHardTerminate>\r\n"
        "    <StartWhenAvailable>true</StartWhenAvailable>\r\n"
        "    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\r\n"
        "    <RestartOnFailure>\r\n"
        "      <Interval>PT1M</Interval>\r\n"
        "      <Count>999</Count>\r\n"
        "    </RestartOnFailure>\r\n"
        "    <Enabled>true</Enabled>\r\n"
        "  </Settings>\r\n"
        '  <Actions Context="Author">\r\n'
        "    <Exec>\r\n"
        f"      <Command>{exe}</Command>{args_tag}\r\n"
        "    </Exec>\r\n"
        "  </Actions>\r\n"
        "</Task>\r\n"
    )


def _write_private_utf16_file(path: Path, content: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            if os.name == "nt":
                slack_platform.restrict_private_path(path, is_dir=False)
            slack_platform.private(path, os.fstat(handle.fileno()), stat.S_IFREG, 0o600)
            handle.write(content.encode("utf-16"))
    except Exception:
        slack_platform.unlink_retry(path)
        raise


def _launchd_domain() -> str:
    return f"gui/{os.getuid()}" if hasattr(os, "getuid") else "gui/0"


def _launchd_job_state(domain: str) -> tuple[str, subprocess.CompletedProcess[str] | None]:
    res = _run_service_cmd(["launchctl", "print", f"{domain}/{LAUNCHD_LABEL}"])
    if res is None:
        return "unknown", None
    if res.returncode == 0:
        return "loaded", res
    text = f"{res.stderr or ''}\n{res.stdout or ''}".lower()
    if res.returncode == 113 or any(marker in text for marker in _LAUNCHD_ABSENT_MARKERS):
        return "absent", res
    return "unknown", res


def _register_launchd(log_path: Path) -> ServiceResult:
    if _service_cli_path("launchctl") is None:
        return ServiceResult(registered=False, started=False, backend="none", path=None)
    ensure_private_log_file(log_path)
    plist_path = launchd_plist_path()
    existed = slack_platform.lstat_if_exists(plist_path) is not None
    try:
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        slack_platform.write_private_text(plist_path, "launchd", build_launchd_plist(log_path).decode("utf-8"))
    except (OSError, ValueError) as exc:
        return ServiceResult(
            registered=False, started=False, backend="launchd", path=plist_path,
            error=f"could not write {plist_path.name}: {exc}",
        )
    domain = _launchd_domain()
    _run_service_cmd(["launchctl", "bootout", f"{domain}/{LAUNCHD_LABEL}"])
    res = _run_service_cmd(["launchctl", "bootstrap", domain, str(plist_path)])
    if res is not None and res.returncode == 0:
        return ServiceResult(registered=True, started=True, backend="launchd", path=plist_path)
    fallback = _run_service_cmd(["launchctl", "load", "-w", str(plist_path)])
    if fallback is not None and fallback.returncode == 0:
        # Legacy launchctl load exits 0 on operational failures; verify actual job state.
        state, print_res = _launchd_job_state(domain)
        if state == "loaded":
            return ServiceResult(registered=True, started=True, backend="launchd", path=plist_path)
        fallback_text = (fallback.stderr or fallback.stdout or "").strip()
        detail = fallback_text or (
            "service not loaded after launchctl load"
            if state == "absent"
            else f"could not verify loaded state ({_cmd_detail(print_res, 'launchctl print failed to run')})"
        )
    else:
        detail = _cmd_detail(fallback if fallback is not None else res, "launchctl failed to run")
    remaining_path = _unlink_if_created(plist_path, existed)
    return ServiceResult(
        registered=False, started=False, backend="launchd", path=remaining_path,
        error=f"launchctl could not load {plist_path.name} ({detail})",
    )


def _remove_launchd() -> ServiceRemoval:
    plist_path = launchd_plist_path()
    existed = slack_platform.lstat_if_exists(plist_path) is not None
    has_cli = _service_cli_path("launchctl") is not None
    if not has_cli:
        if existed:
            return ServiceRemoval(
                removed=False,
                error="launchctl not found; cannot unload existing LaunchAgent",
            )
        return ServiceRemoval(removed=True, error=None)
    domain = _launchd_domain()
    removed = False
    unload_failed = False
    errors: list[str] = []
    bootout = _run_service_cmd(["launchctl", "bootout", f"{domain}/{LAUNCHD_LABEL}"])
    if bootout is not None and bootout.returncode == 0:
        removed = True
    elif existed:
        unload = _run_service_cmd(["launchctl", "unload", "-w", str(plist_path)])
        if unload is not None and unload.returncode == 0:
            # Legacy launchctl unload exits 0 on operational failures; verify actual job state.
            state, print_res = _launchd_job_state(domain)
            if state == "absent":
                removed = True
            else:
                unload_failed = True
                unload_text = (unload.stderr or unload.stdout or "").strip()
                detail = unload_text or (
                    "service still loaded after launchctl unload"
                    if state == "loaded"
                    else f"could not verify unloaded state ({_cmd_detail(print_res, 'launchctl print failed to run')})"
                )
                errors.append(f"launchctl failed to unload {LAUNCHD_LABEL} ({detail})")
        else:
            unload_failed = True
            detail = _cmd_detail(unload if unload is not None else bootout, "launchctl failed to run")
            errors.append(f"launchctl failed to unload {LAUNCHD_LABEL} ({detail})")
    if existed and not unload_failed:
        try:
            slack_platform.unlink_retry(plist_path)
            removed = True
        except OSError as exc:
            errors.append(f"could not remove {plist_path}: {exc}")
    return ServiceRemoval(removed=removed and not unload_failed, error="; ".join(errors) or None)


def _register_systemd(log_path: Path) -> ServiceResult:
    if _service_cli_path("systemctl") is None:
        return ServiceResult(registered=False, started=False, backend="none", path=None)
    ensure_private_log_file(log_path)
    unit_path = systemd_unit_path()
    existed = slack_platform.lstat_if_exists(unit_path) is not None
    try:
        unit_path.parent.mkdir(parents=True, exist_ok=True)
        slack_platform.write_private_text(unit_path, "systemd", build_systemd_unit(log_path))
    except (OSError, ValueError) as exc:
        return ServiceResult(
            registered=False, started=False, backend="systemd", path=unit_path,
            error=f"could not write {unit_path.name}: {exc}",
        )
    reload_res = _run_service_cmd(["systemctl", "--user", "daemon-reload"])
    if reload_res is None or reload_res.returncode != 0:
        remaining_path = _unlink_if_created(unit_path, existed)
        if _is_systemd_unavailable(reload_res):
            return ServiceResult(registered=False, started=False, backend="none", path=remaining_path)
        detail = _cmd_detail(reload_res, "systemctl failed to run")
        return ServiceResult(
            registered=False, started=False, backend="systemd", path=remaining_path,
            error=f"systemctl --user daemon-reload failed ({detail})",
        )
    enable_res = _run_service_cmd(["systemctl", "--user", "enable", "--now", SYSTEMD_UNIT])
    if enable_res is not None and enable_res.returncode == 0:
        return ServiceResult(registered=True, started=True, backend="systemd", path=unit_path)
    remaining_path = _unlink_if_created(unit_path, existed)
    detail = _cmd_detail(enable_res, "systemctl failed to run")
    return ServiceResult(
        registered=False, started=False, backend="systemd", path=remaining_path,
        error=f"systemctl --user enable --now {SYSTEMD_UNIT} failed ({detail})",
    )


def _remove_systemd() -> ServiceRemoval:
    unit_path = systemd_unit_path()
    existed = slack_platform.lstat_if_exists(unit_path) is not None
    has_cli = _service_cli_path("systemctl") is not None
    if not has_cli:
        if existed:
            return ServiceRemoval(
                removed=False,
                error="systemctl not found; cannot unload existing systemd user service",
            )
        return ServiceRemoval(removed=True, error=None)
    removed = False
    unload_failed = False
    errors: list[str] = []
    disable_res = _run_service_cmd(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT])
    if disable_res is not None and disable_res.returncode == 0:
        removed = True
    elif existed:
        unload_failed = True
        detail = _cmd_detail(disable_res, "systemctl failed to run")
        errors.append(f"systemctl --user disable --now {SYSTEMD_UNIT} failed ({detail})")
    if existed and not unload_failed:
        try:
            slack_platform.unlink_retry(unit_path)
            removed = True
        except OSError as exc:
            errors.append(f"could not remove {unit_path}: {exc}")
    if removed:
        reload_res = _run_service_cmd(["systemctl", "--user", "daemon-reload"])
        if reload_res is None or reload_res.returncode != 0:
            detail = _cmd_detail(reload_res, "systemctl failed to run")
            errors.append(f"systemctl --user daemon-reload failed ({detail})")
    return ServiceRemoval(removed=removed and not unload_failed, error="; ".join(errors) or None)


def _register_windows(log_path: Path) -> ServiceResult:
    ensure_private_log_file(log_path)
    schtasks_error: str | None = None
    if _service_cli_path("schtasks") is not None:
        xml_path = log_path.parent / f"task-{uuid.uuid4().hex}.xml"
        try:
            _write_private_utf16_file(xml_path, build_windows_task_xml(log_path))
            res = _run_service_cmd([
                "schtasks", "/Create", "/F", "/TN", WINDOWS_TASK_NAME, "/XML", str(xml_path),
            ])
        except (OSError, ValueError) as exc:
            res = None
            schtasks_error = f"could not write task XML: {exc}"
        finally:
            slack_platform.unlink_retry(xml_path)
        if res is not None and res.returncode == 0:
            startup_path = windows_startup_cmd_path()
            unlink_error: str | None = None
            if slack_platform.lstat_if_exists(startup_path) is not None:
                try:
                    slack_platform.unlink_retry(startup_path)
                except OSError as exc:
                    unlink_error = f"could not remove old Startup script {startup_path}: {exc}"
            return ServiceResult(
                registered=True, started=False, backend="schtasks", path=None, error=unlink_error,
            )
        if schtasks_error is None:
            schtasks_error = f"schtasks /Create failed ({_cmd_detail(res, 'schtasks failed to run')})"
    startup_path = windows_startup_cmd_path()
    try:
        startup_path.parent.mkdir(parents=True, exist_ok=True)
        startup_path.write_text(build_windows_startup_cmd(log_path), encoding="utf-8", newline="")
    except OSError as exc:
        combined = f"{schtasks_error}; could not write Startup script: {exc}" if schtasks_error else f"could not write Startup script: {exc}"
        return ServiceResult(
            registered=False, started=False, backend="windows-startup", path=None, error=combined,
        )
    return ServiceResult(
        registered=True, started=False, backend="windows-startup", path=startup_path,
        error=schtasks_error,
    )


def _remove_windows() -> ServiceRemoval:
    removed = False
    task_failed = False
    errors: list[str] = []
    if _service_cli_path("schtasks") is not None:
        query_res = _run_service_cmd(["schtasks", "/Query", "/TN", WINDOWS_TASK_NAME])
        if query_res is None:
            task_failed = True
            errors.append("schtasks /Query failed to run")
        elif query_res.returncode == 0:
            del_res = _run_service_cmd(["schtasks", "/Delete", "/F", "/TN", WINDOWS_TASK_NAME])
            if del_res is not None and del_res.returncode == 0:
                removed = True
            else:
                task_failed = True
                detail = _cmd_detail(del_res, "schtasks failed to run")
                errors.append(f"schtasks /Delete failed ({detail})")
        elif not _is_windows_task_absent(query_res):
            task_failed = True
            detail = _cmd_detail(query_res, "schtasks failed to run")
            errors.append(f"schtasks /Query failed ({detail})")
    startup_path = windows_startup_cmd_path()
    if slack_platform.lstat_if_exists(startup_path) is not None:
        try:
            slack_platform.unlink_retry(startup_path)
            removed = True
        except OSError as exc:
            errors.append(f"could not remove {startup_path}: {exc}")
    return ServiceRemoval(removed=removed and not task_failed, error="; ".join(errors) or None)


def register_service(log_path: Path) -> ServiceResult:
    """Register the OS login/keep-alive service for forge-slack listen."""
    if sys.platform == "darwin":
        return _register_launchd(log_path)
    if sys.platform == "win32":
        return _register_windows(log_path)
    if sys.platform.startswith("linux"):
        return _register_systemd(log_path)
    return ServiceResult(registered=False, started=False, backend="none", path=None)


def remove_service_result() -> ServiceRemoval:
    """Unload and remove the OS login/keep-alive service, returning removal status and any error."""
    if sys.platform == "darwin":
        return _remove_launchd()
    if sys.platform == "win32":
        return _remove_windows()
    if sys.platform.startswith("linux"):
        return _remove_systemd()
    return ServiceRemoval(removed=False, error=None)


def remove_service() -> bool:
    """Unload and remove the OS login/keep-alive service for forge-slack listen."""
    return remove_service_result().removed


def _spawn_kwargs() -> dict[str, object]:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def _terminate_child(proc: subprocess.Popen[bytes] | subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3)


def _log_supervisor(log_path: Path | None, message: str) -> None:
    if log_path is None:
        print(message, file=sys.stderr, flush=True)
        return
    try:
        log_fd, _ = _open_append_log(log_path)
        try:
            os.write(log_fd, (message + "\n").encode("utf-8", errors="replace"))
        finally:
            os.close(log_fd)
    except (OSError, ValueError):
        print(message, file=sys.stderr, flush=True)


def spawn_supervised_listener(log_path: Path) -> tuple[subprocess.Popen[bytes], int]:
    """Open private append log and spawn a detached supervised listener process."""
    log_fd, log_offset = _open_append_log(log_path)
    try:
        env = {**os.environ, MANAGED_SERVICE_ENV: "1"}
        proc = subprocess.Popen(
            supervisor_command(),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fd,
            stderr=log_fd,
            close_fds=True,
            **_spawn_kwargs(),
        )
    finally:
        os.close(log_fd)
    return proc, log_offset


def _acquire_supervisor_lock(lock_path: Path, stop: threading.Event, wait_timeout: float = 2.0):
    deadline = time.monotonic() + wait_timeout
    while not stop.is_set():
        ctx = slack_platform.exclusive_lock(
            lock_path, busy_message="Another Slack listener supervisor is already running.",
        )
        try:
            ctx.__enter__()
            return ctx
        except ValueError:
            if time.monotonic() >= deadline:
                return None
            stop.wait(0.05)
    return None


def supervise_listener(
    directory: Path,
    *,
    command: list[str] | None = None,
    log_path: Path | None = None,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
) -> int:
    """Run the Slack listener and restart it with backoff after unexpected crashes."""
    slack_platform.ensure_private_dir(_slack_dir(directory), allow_existing_posix=True)
    if is_manually_stopped(directory):
        return 0
    stop = threading.Event()

    def _on_signal(_signum, _frame) -> None:
        stop.set()

    prev_handlers: list[tuple[int, object]] = []
    if threading.current_thread() is threading.main_thread():
        for sig_name in ("SIGTERM", "SIGBREAK", "SIGINT"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                prev_handlers.append((sig, signal.signal(sig, _on_signal)))

    lock_ctx = _acquire_supervisor_lock(supervisor_lock_path(directory), stop)
    if lock_ctx is None:
        for sig, prev in prev_handlers:
            signal.signal(sig, prev)
        return 0

    active_proc: list[subprocess.Popen[bytes] | None] = [None]
    child_env = {**os.environ, MANAGED_SERVICE_ENV: "1"}
    argv = list(command or listener_command())
    delay = base_delay
    try:
        while not stop.is_set():
            if is_manually_stopped(directory):
                return 0
            started_at = time.monotonic()
            log_fd: int | None = None
            try:
                stdio_kwargs: dict[str, object] = {"stdin": subprocess.DEVNULL}
                if log_path is not None:
                    log_fd, _ = _open_append_log(log_path)
                    stdio_kwargs["stdout"] = log_fd
                    stdio_kwargs["stderr"] = log_fd
                proc = subprocess.Popen(argv, env=child_env, close_fds=True, **stdio_kwargs)
            except (OSError, ValueError) as exc:
                _log_supervisor(log_path, f"forge-slack supervisor: could not start listener ({exc}).")
                return 1
            finally:
                if log_fd is not None:
                    os.close(log_fd)
            active_proc[0] = proc
            while proc.poll() is None:
                if stop.wait(0.1):
                    _terminate_child(proc)
                    return 0
            rc = proc.returncode
            active_proc[0] = None
            if stop.is_set() or rc == 0 or is_manually_stopped(directory):
                return 0
            if time.monotonic() - started_at >= max_delay:
                delay = base_delay
            _log_supervisor(
                log_path,
                f"forge-slack supervisor: listener exited with code {rc}; restarting in {delay:.1f}s.",
            )
            if stop.wait(delay):
                return 0
            delay = min(delay * 2, max_delay)
        return 0
    finally:
        proc = active_proc[0]
        if proc is not None and proc.poll() is None:
            _terminate_child(proc)
        lock_ctx.__exit__(None, None, None)
        for sig, prev in prev_handlers:
            signal.signal(sig, prev)


def _listener_running(inbox_path: Path) -> bool:
    return slack_inbox.is_lock_held(inbox_path) or slack_inbox.query_status(inbox_path) is not None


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
    forge_slack = _forge_slack_executable(checkout=top)
    if not forge_slack:
        return
    inbox_path = slack_inbox.inbox(directory, data["user_id"])
    running = _listener_running(inbox_path)
    if not running and is_manually_stopped(directory):
        return
    clean_env = {k: v for k, v in os.environ.items() if k.upper() not in slack_platform._TOKEN_ENV_VARS}
    try:
        if running:
            stopped = subprocess.run(
                [forge_slack, "stop", "--for-restart"],
                cwd=top, env=clean_env,
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
            )
            if stopped.returncode != 0:
                detail = (stopped.stderr or stopped.stdout or "").strip()
                if _listener_running(inbox_path):
                    msg = (
                        f"forge: Could not stop Slack listener for upgrade ({detail})."
                        if detail
                        else "forge: Could not stop Slack listener for upgrade."
                    )
                    print(msg, file=sys.stderr)
                    return
                msg = (
                    f"forge: Stopped Slack listener for upgrade with warning ({detail})."
                    if detail
                    else "forge: Stopped Slack listener for upgrade with warning."
                )
                print(msg, file=sys.stderr)
        start = subprocess.run(
            [forge_slack, "listen", "--background"],
            cwd=top, env=clean_env,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=25,
        )
        if start.returncode != 0:
            detail = (start.stderr or start.stdout or "").strip()
            msg = (
                f"forge: Could not restart Slack listener after upgrade ({detail})."
                if detail
                else "forge: Could not restart Slack listener after upgrade."
            )
            print(msg, file=sys.stderr)
    except (OSError, subprocess.SubprocessError):
        print("forge: Could not restart Slack listener after upgrade.", file=sys.stderr)


def format_service_cmd(command: list[str] | None = None) -> str:
    """Format listener command for display."""
    args = list(command or listener_command())
    return subprocess.list2cmdline(args) if sys.platform == "win32" else shlex.join(args)
