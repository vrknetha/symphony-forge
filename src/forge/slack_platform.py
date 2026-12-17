"""Cross-platform private storage, file locking, and checkout identity for forge-slack."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
import ntpath
import os
from pathlib import Path
import stat
import subprocess
import time
from typing import Any, Iterator
import uuid

if os.name == "nt":
    import ctypes.wintypes
    import msvcrt
else:
    import fcntl

_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x00000001
_DACL_SECURITY_INFORMATION = 0x00000004
_SDDL_REVISION_1 = 1
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_REPLACE_RETRIES = 10
_REPLACE_BASE_DELAY = 0.01
_TOKEN_ENV_VARS = frozenset({"FORGE_SLACK_APP_TOKEN", "FORGE_SLACK_BOT_TOKEN"})
_SDDL_WELL_KNOWN_SIDS: dict[str, str] = {
    "WD": "S-1-1-0",
    "AU": "S-1-5-11",
    "BU": "S-1-5-32-545",
    "BG": "S-1-5-32-546",
    "AN": "S-1-5-7",
    "IU": "S-1-5-4",
    "NU": "S-1-5-2",
    "SU": "S-1-5-6",
    "AC": "S-1-15-2-1",
    "CO": "S-1-3-0",
    "CG": "S-1-3-1",
    "OW": "S-1-3-4",
    "PS": "S-1-5-10",
    "LS": "S-1-5-19",
    "NS": "S-1-5-20",
    "PU": "S-1-5-32-547",
    "SO": "S-1-5-32-549",
    "PO": "S-1-5-32-550",
    "BO": "S-1-5-32-551",
    "RU": "S-1-5-32-554",
    "RD": "S-1-5-32-555",
    "NO": "S-1-5-32-556",
}

_CACHED_WINDOWS_USER_SID: str | None = None
_CACHED_WINDOWS_IS_ADMIN: bool | None = None
_CACHED_WINDOWS_ICACLS: str | None = None


def config_dir() -> Path:
    """Return the user's Forge config folder (%APPDATA%\\forge on Windows, XDG on POSIX)."""
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        return Path(base or Path.home() / "AppData/Roaming") / "forge"
    base = os.environ.get("XDG_CONFIG_HOME")
    return Path(base or Path.home() / ".config") / "forge"


def _strip_windows_extended_prefix(raw: str) -> str:
    if raw.startswith("\\\\?\\UNC\\"):
        return "\\\\" + raw[8:]
    if raw.startswith("\\\\?\\"):
        return raw[4:]
    return raw


def _normalize_windows_spelling(path: str | Path) -> str:
    raw = str(path)
    if os.name == "nt":
        try:
            raw = str(Path(raw).resolve())
        except OSError:
            pass
    cleaned = _strip_windows_extended_prefix(raw)
    return ntpath.normcase(ntpath.normpath(cleaned))


def _windows_path_identity(path: str | Path) -> tuple[str, tuple[int, int] | None]:
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return "absent", None
    except OSError:
        return "unavailable", None
    if st.st_dev and st.st_ino:
        return "id", (st.st_dev, st.st_ino)
    return "unavailable", None


def _windows_same_checkout(a: str | Path, b: str | Path) -> bool:
    if str(a) == str(b):
        return True
    state_a, id_a = _windows_path_identity(a)
    state_b, id_b = _windows_path_identity(b)
    if state_a == "id" and state_b == "id":
        return id_a == id_b
    if (state_a == "id" and state_b == "absent") or (state_a == "absent" and state_b == "id"):
        return False
    return _normalize_windows_spelling(a) == _normalize_windows_spelling(b)


def normalize_checkout(path: str | Path) -> str:
    """Normalize a checkout path spelling (case/slash/8.3 on Windows, exact on POSIX)."""
    if os.name != "nt":
        return str(path)
    return _normalize_windows_spelling(path)


def same_checkout(a: str | Path, b: str | Path) -> bool:
    """Return True when two checkout paths refer to the same checkout on this OS."""
    if os.name != "nt":
        return str(a) == str(b)
    return _windows_same_checkout(a, b)


def find_project(projects: dict[str, Any], checkout: Path | str) -> tuple[str, dict[str, Any]] | None:
    """Find a project entry matching checkout, returning (stored_key, project_dict) or None."""
    if not isinstance(projects, dict):
        return None
    direct_key = str(checkout)
    direct = projects.get(direct_key)
    if isinstance(direct, dict):
        return direct_key, direct
    if os.name != "nt":
        return None
    for key, value in projects.items():
        if isinstance(key, str) and isinstance(value, dict) and same_checkout(key, checkout):
            return key, value
    return None


def lstat_if_exists(path: Path) -> os.stat_result | None:
    """Return os.lstat(path) without following symlinks/junctions, or None only if absent."""
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _stat_is_reparse_point(st: os.stat_result) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    if os.name != "nt":
        return False
    return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def is_reparse_point(path: Path) -> bool:
    """Return True for a symlink, Windows junction, or any NTFS reparse point (Python 3.11-safe)."""
    st = lstat_if_exists(path)
    return False if st is None else _stat_is_reparse_point(st)


def reject_reparse_point(path: Path, st: os.stat_result | None = None) -> None:
    info = lstat_if_exists(path) if st is None else st
    if info is not None and _stat_is_reparse_point(info):
        raise ValueError(f"{path} must not be a symlink, junction, or reparse point.")


def _parse_sddl_sections(sddl: str) -> dict[str, str] | None:
    sections: dict[str, str] = {}
    markers: list[tuple[int, str]] = []
    depth = 0
    for idx, ch in enumerate(sddl):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return None
        elif ch == ":" and depth == 0:
            if idx == 0 or sddl[idx - 1] not in ("O", "G", "D", "S"):
                return None
            markers.append((idx - 1, sddl[idx - 1]))
    if depth != 0 or not markers:
        return None
    for pos, (start, tag) in enumerate(markers):
        end = markers[pos + 1][0] if pos + 1 < len(markers) else len(sddl)
        sections[tag] = sddl[start + 2:end]
    return sections


def _extract_aces(dacl: str) -> list[str] | None:
    first_paren = dacl.find("(")
    if first_paren == -1:
        return []
    flags = dacl[:first_paren]
    if flags and not flags.isalpha():
        return None
    aces: list[str] = []
    idx = first_paren
    while idx < len(dacl):
        if dacl[idx] != "(":
            return None
        depth = 0
        start = idx
        while idx < len(dacl):
            if dacl[idx] == "(":
                depth += 1
            elif dacl[idx] == ")":
                depth -= 1
                if depth == 0:
                    aces.append(dacl[start + 1:idx])
                    idx += 1
                    break
            idx += 1
        else:
            return None
    return aces


def _inspect_windows_sddl(
    sddl: str,
    user_sid: str,
    is_admin: bool,
) -> tuple[str | None, bool, list[str], bool, bool]:
    """Inspect SDDL and return (problem, bad_owner, bad_trustees, dacl_problem, needs_reset)."""
    if not sddl or not user_sid:
        return "missing security descriptor", True, [], True, True
    sections = _parse_sddl_sections(sddl)
    if sections is None:
        return "malformed security descriptor", True, [], True, True

    owner = sections.get("O", "")
    user_upper = user_sid.upper()
    allowed_owners = {user_upper, "BA", "S-1-5-32-544"} if is_admin else {user_upper}
    bad_owner = not owner or owner.upper() not in allowed_owners

    bad_trustees: list[str] = []
    seen_bad: set[str] = set()
    dacl_reason: str | None = None
    needs_reset = False

    if "D" not in sections:
        dacl_reason = "missing DACL"
        needs_reset = True
    else:
        dacl = sections["D"]
        if not dacl or dacl.upper() == "NO_ACCESS_CONTROL":
            dacl_reason = "empty DACL"
        else:
            aces = _extract_aces(dacl)
            if aces is None:
                dacl_reason = "malformed DACL"
                needs_reset = True
            elif not aces:
                dacl_reason = "empty DACL"
            else:
                allowed_trustees = {user_upper, "SY", "S-1-5-18", "BA", "S-1-5-32-544"}
                allow_count = 0
                for ace in aces:
                    parts = ace.split(";")
                    if len(parts) < 6:
                        dacl_reason = "malformed ACE in DACL"
                        needs_reset = True
                        break
                    ace_type = parts[0].upper()
                    trustee = parts[5]
                    if ace_type in ("D", "OD", "XD"):
                        continue
                    if ace_type in ("A", "OA", "XA"):
                        allow_count += 1
                        if not trustee or trustee.upper() not in allowed_trustees:
                            label = trustee or "unknown"
                            if label.upper() not in seen_bad:
                                seen_bad.add(label.upper())
                                bad_trustees.append(label)
                        continue
                    dacl_reason = f"unsupported ACE type {parts[0]}"
                    needs_reset = True
                    break
                if allow_count == 0 and dacl_reason is None and not bad_trustees:
                    dacl_reason = "empty DACL"

    reasons: list[str] = []
    if bad_owner:
        reasons.append(f"owned by {owner or 'unknown'}, expected {user_sid}")
    if bad_trustees:
        reasons.append(f"grants access to {', '.join(bad_trustees)}")
    elif dacl_reason:
        reasons.append(dacl_reason)

    dacl_problem = bool(bad_trustees or dacl_reason)
    problem = "; ".join(reasons) if reasons else None
    return problem, bad_owner, bad_trustees, dacl_problem, needs_reset


def check_windows_sddl(sddl: str, user_sid: str, is_admin: bool) -> str | None:
    """Validate a Windows SDDL string for owner-only private storage.

    Returns None when safe, or a plain-English reason string when unsafe.
    """
    return _inspect_windows_sddl(sddl, user_sid, is_admin)[0]


def windows_acl_remediation(
    path: Path | str,
    sddl: str,
    user_sid: str,
    is_admin: bool,
    *,
    is_dir: bool,
) -> tuple[str | None, str | None]:
    """Return (problem, icacls_fix_command) for a Windows SDDL, or (None, None) when safe."""
    problem, bad_owner, bad_trustees, dacl_problem, needs_reset = _inspect_windows_sddl(
        sddl, user_sid, is_admin,
    )
    if problem is None:
        return None, None

    icacls = _windows_icacls_exe() if os.name == "nt" else r"C:\Windows\System32\icacls.exe"
    icacls_cmd = f'"{icacls}"' if any(ch.isspace() for ch in icacls) else icacls
    grant = f"*{user_sid}:(OI)(CI)F" if is_dir else f"*{user_sid}:F"
    cmds: list[str] = []
    if bad_owner:
        cmds.append(f'{icacls_cmd} "{path}" /setowner "*{user_sid}"')
    if dacl_problem:
        mapped_sids: list[str] = []
        for trustee in bad_trustees:
            upper = trustee.upper()
            if upper.startswith("S-1-"):
                mapped_sids.append(trustee)
            elif upper in _SDDL_WELL_KNOWN_SIDS:
                mapped_sids.append(_SDDL_WELL_KNOWN_SIDS[upper])
            else:
                needs_reset = True
        if needs_reset:
            cmds.append(f'{icacls_cmd} "{path}" /reset')
            cmds.append(f'{icacls_cmd} "{path}" /inheritance:r /grant:r "{grant}"')
        else:
            removals = "".join(f' /remove "*{sid}"' for sid in mapped_sids)
            cmds.append(f'{icacls_cmd} "{path}" /inheritance:r /grant:r "{grant}"{removals}')
    return problem, " && ".join(cmds)


def _windows_current_user_sid() -> str:
    global _CACHED_WINDOWS_USER_SID
    if _CACHED_WINDOWS_USER_SID is not None:
        return _CACHED_WINDOWS_USER_SID

    class _SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.wintypes.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    advapi32.OpenProcessToken.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.wintypes.DWORD,
        ctypes.POINTER(ctypes.wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = ctypes.wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.wintypes.DWORD,
        ctypes.POINTER(ctypes.wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = ctypes.wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.ConvertSidToStringSidW.restype = ctypes.wintypes.BOOL

    token = ctypes.wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        raise OSError(f"OpenProcessToken failed with error {ctypes.get_last_error()}")
    try:
        needed = ctypes.wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(needed))
        if needed.value == 0:
            raise OSError(f"GetTokenInformation size query failed with error {ctypes.get_last_error()}")
        buf = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, _TOKEN_USER, buf, needed.value, ctypes.byref(needed)):
            raise OSError(f"GetTokenInformation failed with error {ctypes.get_last_error()}")
        user = _SID_AND_ATTRIBUTES.from_buffer_copy(buf.raw[:ctypes.sizeof(_SID_AND_ATTRIBUTES)])
        str_ptr = ctypes.c_void_p()
        if not advapi32.ConvertSidToStringSidW(user.Sid, ctypes.byref(str_ptr)):
            raise OSError(f"ConvertSidToStringSidW failed with error {ctypes.get_last_error()}")
        try:
            sid = ctypes.wstring_at(str_ptr.value)
        finally:
            kernel32.LocalFree(str_ptr)
    finally:
        kernel32.CloseHandle(token)

    _CACHED_WINDOWS_USER_SID = sid
    return sid


def _windows_is_admin() -> bool:
    global _CACHED_WINDOWS_IS_ADMIN
    if _CACHED_WINDOWS_IS_ADMIN is not None:
        return _CACHED_WINDOWS_IS_ADMIN
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.IsUserAnAdmin.argtypes = []
    shell32.IsUserAnAdmin.restype = ctypes.wintypes.BOOL
    _CACHED_WINDOWS_IS_ADMIN = bool(shell32.IsUserAnAdmin())
    return _CACHED_WINDOWS_IS_ADMIN


def _windows_icacls_exe() -> str:
    """Resolve icacls.exe from the trusted Windows System32 folder, never CWD or PATH."""
    global _CACHED_WINDOWS_ICACLS
    if _CACHED_WINDOWS_ICACLS is not None:
        return _CACHED_WINDOWS_ICACLS

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetSystemDirectoryW.argtypes = [ctypes.wintypes.LPWSTR, ctypes.wintypes.UINT]
    kernel32.GetSystemDirectoryW.restype = ctypes.wintypes.UINT
    size = kernel32.GetSystemDirectoryW(None, 0)
    if size == 0:
        raise OSError(f"GetSystemDirectoryW failed with error {ctypes.get_last_error()}")
    buf = ctypes.create_unicode_buffer(size)
    written = kernel32.GetSystemDirectoryW(buf, size)
    if written == 0 or written >= size:
        raise OSError(f"GetSystemDirectoryW failed with error {ctypes.get_last_error()}")
    exe = Path(buf.value) / "icacls.exe"
    if not exe.is_file():
        raise FileNotFoundError(f"Trusted Windows icacls executable not found at {exe}")
    _CACHED_WINDOWS_ICACLS = str(exe)
    return _CACHED_WINDOWS_ICACLS


def _windows_path_sddl(path: Path) -> str:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    advapi32.GetNamedSecurityInfoW.argtypes = [
        ctypes.wintypes.LPCWSTR,
        ctypes.wintypes.DWORD,
        ctypes.wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = ctypes.wintypes.DWORD
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p,
        ctypes.wintypes.DWORD,
        ctypes.wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.wintypes.ULONG),
    ]
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = ctypes.wintypes.BOOL

    sec_info = _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION
    sd_ptr = ctypes.c_void_p()
    err = advapi32.GetNamedSecurityInfoW(
        str(path), _SE_FILE_OBJECT, sec_info, None, None, None, None, ctypes.byref(sd_ptr),
    )
    if err != 0:
        raise OSError(f"GetNamedSecurityInfoW failed for {path} with error {err}")
    try:
        sddl_ptr = ctypes.c_void_p()
        ok = advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            sd_ptr, _SDDL_REVISION_1, sec_info, ctypes.byref(sddl_ptr), None,
        )
        if not ok:
            raise OSError(
                f"ConvertSecurityDescriptorToStringSecurityDescriptorW failed for {path} "
                f"with error {ctypes.get_last_error()}"
            )
        try:
            return ctypes.wstring_at(sddl_ptr.value)
        finally:
            kernel32.LocalFree(sddl_ptr)
    finally:
        kernel32.LocalFree(sd_ptr)


def private(path: Path, info: os.stat_result, kind: int, mode: int) -> None:
    """Verify that path is a private owner-only file or directory on POSIX or Windows."""
    if os.name != "nt":
        if (info.st_uid != os.getuid() or stat.S_IFMT(info.st_mode) != kind
                or stat.S_IMODE(info.st_mode) != mode):
            raise ValueError(f"{path} must belong to the current user and have mode {mode:04o}.")
        return

    reject_reparse_point(path)
    if stat.S_IFMT(info.st_mode) != kind:
        expected = "directory" if kind == stat.S_IFDIR else "regular file"
        raise ValueError(f"{path} must be a private {expected}.")
    user_sid = _windows_current_user_sid()
    sddl = _windows_path_sddl(path)
    problem, fix_cmd = windows_acl_remediation(
        path, sddl, user_sid, _windows_is_admin(), is_dir=(kind == stat.S_IFDIR),
    )
    if problem is not None:
        raise ValueError(f"{path} has unsafe Windows permissions ({problem}). Fix with: {fix_cmd}")


def restrict_private_path(path: Path, *, is_dir: bool) -> None:
    """Apply owner-only permissions to path (0700/0600 on POSIX, trusted icacls.exe on Windows)."""
    if os.name != "nt":
        os.chmod(path, 0o700 if is_dir else 0o600)
        return
    reject_reparse_point(path)
    user_sid = _windows_current_user_sid()
    grant = f"*{user_sid}:(OI)(CI)F" if is_dir else f"*{user_sid}:F"
    icacls = _windows_icacls_exe()
    clean_env = {k: v for k, v in os.environ.items() if k not in _TOKEN_ENV_VARS}
    result = subprocess.run(
        [icacls, str(path), "/inheritance:r", "/grant:r", grant],
        env=clean_env,
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise ValueError(f"Could not restrict Windows permissions on {path}: {detail}")


def verify_windows_dir(path: Path) -> None:
    """On Windows, verify an existing config directory is not a reparse point and has private ACLs."""
    if os.name != "nt":
        return
    st = path.lstat()
    reject_reparse_point(path, st)
    private(path, st, stat.S_IFDIR, 0o700)


def ensure_private_dir(path: Path, *, allow_existing_posix: bool = False) -> Path:
    """Ensure path exists as a private directory.

    On Windows, always rejects symlinks/junctions and enforces owner-only ACLs even for an
    existing directory without following symlinks. On POSIX, set allow_existing_posix=True for
    the top-level ~/.config/forge folder to preserve compatibility with existing 0755 or
    dotfiles-symlinked config directories.
    """
    if os.name != "nt" and allow_existing_posix:
        existed = path.exists()
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not existed:
            restrict_private_path(path, is_dir=True)
        return path

    st = lstat_if_exists(path)
    if st is None:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        restrict_private_path(path, is_dir=True)
        st = path.lstat()
    elif os.name == "nt":
        reject_reparse_point(path, st)
    private(path, st, stat.S_IFDIR, 0o700)
    return path


def replace_file(src: Path, dst: Path) -> None:
    """Replace dst with src, retrying transient Windows sharing violations."""
    if os.name != "nt":
        os.replace(src, dst)
        return
    last_error: PermissionError | None = None
    for attempt in range(_REPLACE_RETRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError as error:
            last_error = error
            if attempt + 1 < _REPLACE_RETRIES:
                time.sleep(_REPLACE_BASE_DELAY * (attempt + 1))
    assert last_error is not None
    raise last_error


@contextmanager
def open_private_read(path: Path, *, binary: bool = True) -> Iterator[Any]:
    """Open path read-only without following symlinks/junctions and verify private permissions."""
    if os.name == "nt":
        reject_reparse_point(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if binary:
        flags |= getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    mode = "rb" if binary else "r"
    kwargs: dict[str, Any] = {} if binary else {"encoding": "utf-8"}
    with os.fdopen(fd, mode, **kwargs) as stream:
        private(path, os.fstat(stream.fileno()), stat.S_IFREG, 0o600)
        yield stream


def write_private_text(path: Path, prefix: str, content: str) -> None:
    """Atomically write UTF-8 text to a private owner-only file."""
    temp_path = path.parent / f"{prefix}-{uuid.uuid4().hex}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(temp_path, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            if os.name == "nt":
                restrict_private_path(temp_path, is_dir=False)
            private(temp_path, os.fstat(handle.fileno()), stat.S_IFREG, 0o600)
            handle.write(content)
        replace_file(temp_path, path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


@contextmanager
def exclusive_lock(
    path: Path,
    *,
    blocking: bool = False,
    busy_message: str = "That Slack listener is already running.",
) -> Iterator[None]:
    """Acquire an exclusive cross-process lock on a private lock file."""
    if os.name == "nt":
        reject_reparse_point(path)
    created = False
    base_flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, base_flags | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
    except FileExistsError:
        if os.name == "nt":
            reject_reparse_point(path)
        fd = os.open(path, base_flags, 0o600)
    with os.fdopen(fd, "r+b") as handle:
        if created and os.name == "nt":
            restrict_private_path(path, is_dir=False)
        private(path, os.fstat(handle.fileno()), stat.S_IFREG, 0o600)
        if os.name != "nt":
            lock_flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                fcntl.flock(handle, lock_flags)
            except BlockingIOError:
                raise ValueError(busy_message) from None
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)
            return

        handle.seek(0)
        if blocking:
            while True:  # LK_LOCK times out after 10 seconds
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except (BlockingIOError, PermissionError, OSError):
                    pass
        else:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except (BlockingIOError, PermissionError, OSError):
                raise ValueError(busy_message) from None
        try:
            yield
        finally:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass


def is_lock_held(lock_path: Path) -> bool:
    """Return True if another process holds the exclusive lock on lock_path."""
    st = lstat_if_exists(lock_path)
    if st is None:
        return False
    if os.name == "nt":
        reject_reparse_point(lock_path, st)
    try:
        fd = os.open(lock_path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return False
    with os.fdopen(fd, "r+b") as handle:
        private(lock_path, os.fstat(handle.fileno()), stat.S_IFREG, 0o600)
        if os.name != "nt":
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
            return False

        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except (BlockingIOError, PermissionError, OSError):
            return True
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        return False
