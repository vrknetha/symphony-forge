"""Prove native Windows private storage, locks, checkout identity, and setup for forge-slack."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tomllib

import pytest

from test_slack_ux2 import FAKE_LIFECYCLE_CLIENT, FAKE_SETUP_WEB_CLIENT
from test_slack_wake import SOURCE, _wait_until

STORY = "FORGE-SLACK-WIN-1"
pytestmark = pytest.mark.platform

_APP_TOKEN = "xapp-1-WIN-TEST-APP-SECRET"
_BOT_TOKEN = "xoxb-WIN-TEST-BOT-SECRET"
_APP_TOKEN_2 = "xapp-1-WIN-TEST-APP-SECRET-2"
_BOT_TOKEN_2 = "xoxb-WIN-TEST-BOT-SECRET-2"


def _base_env(
    tmp_path: Path,
    *,
    extra: dict[str, str] | None = None,
) -> tuple[dict[str, str], Path, Path]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    appdata_root = tmp_path / "appdata_root"
    appdata_root.mkdir(exist_ok=True)
    xdg_root = tmp_path / "xdg_root"
    xdg_root.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_CONFIG_HOME": str(xdg_root),
        "APPDATA": str(appdata_root),
        "PYTHONPATH": str(SOURCE),
        "PYTHONIOENCODING": "utf-8",
    }
    env.pop("FORGE_SLACK_APP_TOKEN", None)
    env.pop("FORGE_SLACK_BOT_TOKEN", None)
    if extra:
        env.update(extra)
    active_dir = (appdata_root if os.name == "nt" else xdg_root) / "forge"
    other_dir = (xdg_root if os.name == "nt" else appdata_root) / "forge"
    return env, active_dir, other_dir


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path.resolve()


def _run_python(
    code: str,
    *,
    env: dict[str, str],
    cwd: Path | None = None,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd,
        env=env,
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


def _run_setup_cli(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    stdin_text: str | None = None,
    hidden_tokens: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    script_lines = [
        "import sys",
        FAKE_SETUP_WEB_CLIENT,
    ]
    if hidden_tokens is not None:
        script_lines.extend([
            "import getpass as _getpass",
            "import json as _json",
            f"_hidden_iter = iter({json.dumps(hidden_tokens)})",
            "_prompts = []",
            "def _fake_getpass(prompt='Password: ', stream=None):",
            "    _prompts.append(prompt)",
            "    return next(_hidden_iter)",
            "_getpass.getpass = _fake_getpass",
        ])
    script_lines.extend([
        "from forge import slack as _slack",
        f"_rc = _slack.main({json.dumps(argv)})",
    ])
    if hidden_tokens is not None:
        script_lines.extend([
            "if _prompts:",
            "    import os as _os",
            "    from pathlib import Path as _Path",
            "    _log = _os.environ.get('FORGE_TEST_GETPASS_LOG')",
            "    if _log:",
            "        _Path(_log).write_text(_json.dumps(_prompts), encoding='utf-8')",
        ])
    script_lines.append("raise SystemExit(_rc)")
    return _run_python("\n".join(script_lines), env=env, cwd=cwd, stdin_text=stdin_text)


@pytest.fixture
def slack_env(tmp_path: Path):
    repo_dir = _init_repo(tmp_path / "ProjectRepo")
    auth_map = {
        _BOT_TOKEN: {"ok": True, "team_id": "TWIN001", "bot_id": "BWIN001", "user_id": "UBOT001", "user": "winbot"},
        _BOT_TOKEN_2: {"ok": True, "team_id": "TWIN001", "bot_id": "BWIN001", "user_id": "UBOT001", "user": "winbot"},
    }
    channel_access = {
        _BOT_TOKEN: {"CWIN001": "ok"},
        _BOT_TOKEN_2: {"CWIN001": "ok"},
    }
    env, config_dir, other_config_dir = _base_env(
        tmp_path,
        extra={
            "FORGE_TEST_AUTH_MAP": json.dumps(auth_map),
            "FORGE_TEST_CHANNEL_ACCESS": json.dumps(channel_access),
        },
    )
    return {
        "tmp": tmp_path,
        "repo": repo_dir,
        "env": env,
        "config_dir": config_dir,
        "other_config_dir": other_config_dir,
    }


def test_1_windows_sddl_and_checkout_identity(slack_env):
    """SDDL verifier, remediation commands, config_dir isolation, and checkout identity match OS rules."""
    code = """
import os
from pathlib import Path
from forge import slack_platform

sid = "S-1-5-21-111-222-333-1001"
other = "S-1-5-21-111-222-333-1002"

assert slack_platform.check_windows_sddl(
    f"O:{sid}D:PAI(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)", sid, False
) is None
assert slack_platform.check_windows_sddl(
    f"O:BAD:P(A;;FA;;;{sid})(A;;FA;;;S-1-5-18)(A;;FA;;;S-1-5-32-544)", sid, True
) is None
assert slack_platform.check_windows_sddl(
    f"O:BAD:P(A;;FA;;;{sid})(A;;FA;;;BA)", sid, False
) is not None
# Built-in local Administrator (RID -500) is rendered as SDDL alias LA by Windows.
admin_500 = "S-1-5-21-111-222-333-500"
assert slack_platform.check_windows_sddl(
    "O:LAD:P(A;OICI;FA;;;LA)", admin_500, False
) is None
assert slack_platform.check_windows_sddl(
    "O:BAD:P(A;OICI;FA;;;LA)", admin_500, True
) is None
assert slack_platform.check_windows_sddl(
    f"O:{sid}D:P(A;;FA;;;{sid})(A;;FA;;;LA)", sid, False
) is not None
assert slack_platform.check_windows_sddl(
    f"O:LAD:P(A;;FA;;;{sid})", sid, True
) is not None

bad_cases = [
    f"O:{sid}D:P(A;;FA;;;{sid})(A;;FR;;;WD)",
    f"O:{sid}D:P(A;;FA;;;{sid})(A;;FR;;;BU)",
    f"O:{sid}D:P(A;;FA;;;{sid})(A;;FR;;;AU)",
    f"O:{sid}D:P(A;;FA;;;{sid})(A;;FR;;;{other})",
    f"O:{sid}D:P",
    f"O:{sid}",
    f"O:{sid}D:NO_ACCESS_CONTROL",
    f"O:{sid}D:P(D;;FA;;;WD)",
]
for sddl in bad_cases:
    assert slack_platform.check_windows_sddl(sddl, sid, True) is not None, sddl

# Remediation must use the trusted System32 icacls.exe path, remove explicit unsafe grants, and fix wrong owners.
expected_icacls = slack_platform._windows_icacls_exe() if os.name == "nt" else r"C:\\Windows\\System32\\icacls.exe"
expected_prefix = (f'"{expected_icacls}"' if any(ch.isspace() for ch in expected_icacls) else expected_icacls) + " "

prob_wd, fix_wd = slack_platform.windows_acl_remediation(
    "C:\\\\cfg\\\\slack.toml",
    f"O:{sid}D:P(A;;FA;;;{sid})(A;;FR;;;WD)",
    sid, False, is_dir=False,
)
assert prob_wd and "WD" in prob_wd
assert fix_wd and fix_wd.startswith(expected_prefix)
assert f'/grant:r "*{sid}:F"' in fix_wd and '/remove "*S-1-1-0"' in fix_wd

prob_dir, fix_dir = slack_platform.windows_acl_remediation(
    "C:\\\\cfg",
    f"O:{other}D:P(A;OICI;FA;;;{sid})(A;OICI;FR;;;BU)(A;OICI;FR;;;{other})",
    sid, False, is_dir=True,
)
assert prob_dir and other in prob_dir and "BU" in prob_dir
assert fix_dir and all(part.strip().startswith(expected_prefix) for part in fix_dir.split("&&"))
assert f'/setowner "*{sid}"' in fix_dir
assert f'/grant:r "*{sid}:(OI)(CI)F"' in fix_dir
assert '/remove "*S-1-5-32-545"' in fix_dir and f'/remove "*{other}"' in fix_dir

prob_owner_only, fix_owner_only = slack_platform.windows_acl_remediation(
    "C:\\\\cfg\\\\slack.toml",
    f"O:{other}D:P(A;;FA;;;{sid})",
    sid, False, is_dir=False,
)
assert prob_owner_only and other in prob_owner_only
assert fix_owner_only == f'{expected_prefix}"C:\\\\cfg\\\\slack.toml" /setowner "*{sid}"'

prob_missing, fix_missing = slack_platform.windows_acl_remediation(
    "C:\\\\cfg\\\\slack.toml",
    f"O:{sid}",
    sid, False, is_dir=False,
)
assert prob_missing == "missing DACL"
assert fix_missing and all(part.strip().startswith(expected_prefix) for part in fix_missing.split("&&"))
assert "/reset" in fix_missing and f'/grant:r "*{sid}:F"' in fix_missing

# APPDATA and XDG_CONFIG_HOME are distinct directories; config_dir picks the active OS root.
cfg = slack_platform.config_dir()
expected_base = os.environ["APPDATA"] if os.name == "nt" else os.environ["XDG_CONFIG_HOME"]
other_base = os.environ["XDG_CONFIG_HOME"] if os.name == "nt" else os.environ["APPDATA"]
assert expected_base != other_base
assert cfg == Path(expected_base) / "forge", (cfg, expected_base)
assert cfg != Path(other_base) / "forge"

repo = Path(os.environ["FORGE_TEST_REPO"])
projects = {str(repo): {"channel": "CWIN001", "sessions": ["main"]}}
assert slack_platform.find_project(projects, repo) == (str(repo), projects[str(repo)])
if os.name == "nt":
    alt = repo.as_posix().lower()
    assert slack_platform.same_checkout(str(repo), alt)
    assert slack_platform.find_project(projects, alt) == (str(repo), projects[str(repo)])
else:
    assert not slack_platform.same_checkout(str(repo), str(repo).upper())
    assert slack_platform.find_project(projects, str(repo).upper()) is None

# Windows checkout identity must distinguish case-differing existing dirs while falling back
# to normalized spelling when filesystem identity is unavailable.
from types import SimpleNamespace
_real_stat = os.stat
_fake_stats = {
    "C:\\\\work\\\\API": SimpleNamespace(st_dev=7, st_ino=101),
    "C:\\\\work\\\\api": SimpleNamespace(st_dev=7, st_ino=202),
    "C:\\\\work\\\\Repo": SimpleNamespace(st_dev=7, st_ino=303),
    "c:/work/repo/": SimpleNamespace(st_dev=7, st_ino=303),
    "C:\\\\work\\\\OnlyUpper": SimpleNamespace(st_dev=7, st_ino=404),
    "C:\\\\virt\\\\Repo": SimpleNamespace(st_dev=0, st_ino=0),
    "c:/virt/repo": SimpleNamespace(st_dev=0, st_ino=0),
}
def _fake_stat(p, *args, **kwargs):
    key = str(p)
    if key in _fake_stats:
        return _fake_stats[key]
    if key in ("C:\\\\work\\\\onlyupper", "C:\\\\gone\\\\Repo", "c:/gone/repo/"):
        raise FileNotFoundError(key)
    return _real_stat(p, *args, **kwargs)

os.stat = _fake_stat
try:
    assert slack_platform._windows_same_checkout("C:\\\\work\\\\API", "C:\\\\work\\\\api") is False
    assert slack_platform._windows_same_checkout("C:\\\\work\\\\Repo", "c:/work/repo/") is True
    assert slack_platform._windows_same_checkout("C:\\\\work\\\\OnlyUpper", "C:\\\\work\\\\onlyupper") is False
    assert slack_platform._windows_same_checkout("C:\\\\gone\\\\Repo", "c:/gone/repo/") is True
    assert slack_platform._windows_same_checkout("C:\\\\virt\\\\Repo", "c:/virt/repo") is True
finally:
    os.stat = _real_stat

# Non-following lstat checks: _load_existing, ensure_private_dir, exclusive_lock, and is_lock_held
# must never call os.stat (follow symlinks) on a symlink path before rejecting it.
from forge import slack_setup
tmp_root = Path(os.environ["FORGE_TEST_TMP"])
sym_box = tmp_root / "sym_box"
sym_box.mkdir()
if os.name == "nt":
    slack_platform.restrict_private_path(sym_box, is_dir=True)
else:
    sym_box.chmod(0o700)
dangling_file = sym_box / "dangling_file"
dangling_dir = sym_box / "dangling_dir"
os.symlink(tmp_root / "nonexistent_target_file", dangling_file)
os.symlink(tmp_root / "nonexistent_target_dir", dangling_dir, target_is_directory=True)
forbidden = {str(dangling_file), str(dangling_dir)}
def _no_follow_stat(p, *args, **kwargs):
    if str(p) in forbidden:
        raise AssertionError(f"followed symlink via os.stat: {p}")
    return _real_stat(p, *args, **kwargs)
os.stat = _no_follow_stat
try:
    for fn in (
        lambda: slack_setup._load_existing(dangling_file),
        lambda: slack_platform.ensure_private_dir(dangling_dir),
        lambda: slack_platform.exclusive_lock(dangling_file).__enter__(),
        lambda: slack_platform.is_lock_held(dangling_file),
    ):
        try:
            fn()
            raise AssertionError("expected symlink refusal")
        except (ValueError, OSError):
            pass
finally:
    os.stat = _real_stat
print("ok")
"""
    env = {**slack_env["env"], "FORGE_TEST_REPO": str(slack_env["repo"]), "FORGE_TEST_TMP": str(slack_env["tmp"])}
    result = _run_python(code, env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_2_cross_platform_exclusive_lock(slack_env):
    """Exclusive locks detect contention across processes and release cleanly."""
    lock_path = slack_env["tmp"] / "test.lock"
    ready_file = slack_env["tmp"] / "lock.ready"
    release_file = slack_env["tmp"] / "lock.release"

    holder_code = f"""
from pathlib import Path
import time
from forge import slack_platform

lock_path = Path({json.dumps(str(lock_path))})
ready_file = Path({json.dumps(str(ready_file))})
release_file = Path({json.dumps(str(release_file))})

with slack_platform.exclusive_lock(lock_path):
    ready_file.write_text("held", encoding="utf-8")
    deadline = time.monotonic() + 15.0
    while not release_file.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
"""
    holder = subprocess.Popen(
        [sys.executable, "-c", holder_code],
        env=slack_env["env"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_until(lambda: ready_file.exists() or holder.poll() is not None, timeout=10.0)
        assert holder.poll() is None, f"holder exited early: {holder.stderr.read()}"

        probe_code = f"""
from pathlib import Path
from forge import slack_platform

lock_path = Path({json.dumps(str(lock_path))})
assert slack_platform.is_lock_held(lock_path) is True
try:
    with slack_platform.exclusive_lock(lock_path):
        raise AssertionError("lock should have been busy")
except ValueError as err:
    assert "already running" in str(err)
print("contended")
"""
        probe = _run_python(probe_code, env=slack_env["env"])
        assert probe.returncode == 0, probe.stderr
        assert probe.stdout.strip() == "contended"

        release_file.write_text("go", encoding="utf-8")
        holder.wait(timeout=10)
        assert holder.returncode == 0, holder.stderr.read()
    finally:
        release_file.write_text("go", encoding="utf-8")
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=5)
        assert holder.poll() is not None

    after_code = f"""
from pathlib import Path
from forge import slack_platform

lock_path = Path({json.dumps(str(lock_path))})
assert slack_platform.is_lock_held(lock_path) is False
with slack_platform.exclusive_lock(lock_path, blocking=True):
    pass
print("acquired")
"""
    after = _run_python(after_code, env=slack_env["env"])
    assert after.returncode == 0, after.stderr
    assert after.stdout.strip() == "acquired"


def _extract_fix_command(stderr: str) -> str:
    marker = "Fix with: "
    assert marker in stderr, f"missing remediation command in stderr: {stderr!r}"
    return stderr.split(marker, 1)[1].strip().splitlines()[0]


@pytest.mark.skipif(os.name != "nt", reason="Windows NTFS icacls, junction, and symlink checks require Windows")
def test_3_windows_acl_and_reparse_refusal(slack_env):
    """Windows setup ignores checkout-local icacls, refuses unsafe file/dir ACLs, junctions and symlinks, and printed fixes restore access."""
    base_setup_env = {
        **slack_env["env"],
        "FORGE_SLACK_APP_TOKEN": _APP_TOKEN,
        "FORGE_SLACK_BOT_TOKEN": _BOT_TOKEN,
    }
    setup_args = ["setup", "--non-interactive", "--user-id", "UWIN001", "--channel", "CWIN001"]

    # Keep competing checkout-local icacls decoys present across setup AND printed repairs run in repo cwd.
    marker = slack_env["tmp"] / "decoy_ran.txt"
    decoy_body = f'@echo off\r\necho pwned > "{marker}"\r\nexit /b 0\r\n'
    decoy_cmd = slack_env["repo"] / "icacls.cmd"
    decoy_bat = slack_env["repo"] / "icacls.bat"
    decoy_cmd.write_text(decoy_body, encoding="utf-8")
    decoy_bat.write_text(decoy_body, encoding="utf-8")
    try:
        # 1. Setup ignores competing checkout-local icacls decoys.
        setup = _run_setup_cli(setup_args, cwd=slack_env["repo"], env=base_setup_env)
        assert setup.returncode == 0, setup.stderr
        assert not marker.exists(), "checkout-local icacls decoy was executed during setup"

        toml_path = slack_env["config_dir"] / "slack.toml"
        assert toml_path.is_file()

        # 2. Explicit Everyone grant on slack.toml is refused by setup; running the printed fix in repo cwd
        #    with decoys present restores setup without running any decoy.
        subprocess.run(
            ["icacls", str(toml_path), "/grant", "*S-1-1-0:R"],
            cwd=slack_env["tmp"], check=True, capture_output=True, text=True,
        )
        bad_file_setup = _run_setup_cli(setup_args, cwd=slack_env["repo"], env=base_setup_env)
        assert bad_file_setup.returncode != 0
        assert "unsafe Windows permissions" in bad_file_setup.stderr
        assert "grants access to WD" in bad_file_setup.stderr
        file_fix = _extract_fix_command(bad_file_setup.stderr)
        assert not file_fix.lower().startswith("icacls ")
        assert '/remove "*S-1-1-0"' in file_fix
        subprocess.run(file_fix, shell=True, cwd=slack_env["repo"], check=True, capture_output=True, text=True)
        assert not marker.exists(), "checkout-local icacls decoy was executed during file repair"
        repaired_file_setup = _run_setup_cli(setup_args, cwd=slack_env["repo"], env=base_setup_env)
        assert repaired_file_setup.returncode == 0, repaired_file_setup.stderr

        # 3. Existing config directory with explicit Everyone grant is refused by setup; running the printed fix
        #    in repo cwd with decoys present restores setup without running any decoy.
        dir_appdata = slack_env["tmp"] / "area_dir"
        dir_forge = dir_appdata / "forge"
        dir_forge.mkdir(parents=True)
        subprocess.run(
            ["icacls", str(dir_forge), "/grant", "*S-1-1-0:F"],
            cwd=slack_env["tmp"], check=True, capture_output=True, text=True,
        )
        dir_env = {**base_setup_env, "APPDATA": str(dir_appdata)}
        bad_dir_setup = _run_setup_cli(setup_args, cwd=slack_env["repo"], env=dir_env)
        assert bad_dir_setup.returncode != 0
        assert "unsafe Windows permissions" in bad_dir_setup.stderr
        assert "grants access to WD" in bad_dir_setup.stderr
        dir_fix = _extract_fix_command(bad_dir_setup.stderr)
        assert not dir_fix.lower().startswith("icacls ")
        assert '/remove "*S-1-1-0"' in dir_fix
        subprocess.run(dir_fix, shell=True, cwd=slack_env["repo"], check=True, capture_output=True, text=True)
        assert not marker.exists(), "checkout-local icacls decoy was executed during directory repair"
        repaired_dir_setup = _run_setup_cli(setup_args, cwd=slack_env["repo"], env=dir_env)
        assert repaired_dir_setup.returncode == 0, repaired_dir_setup.stderr
        assert (dir_forge / "slack.toml").is_file()
    finally:
        decoy_cmd.unlink(missing_ok=True)
        decoy_bat.unlink(missing_ok=True)

    # 4. Directory junction as config directory (neutral path name, strictly private target) is refused by setup.
    area_a = slack_env["tmp"] / "area_a"
    area_a.mkdir()
    junc_forge = area_a / "forge"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junc_forge), str(slack_env["config_dir"])],
        check=True, capture_output=True, text=True,
    )
    junc_setup = _run_setup_cli(setup_args, cwd=slack_env["repo"], env={**base_setup_env, "APPDATA": str(area_a)})
    assert junc_setup.returncode != 0
    assert "must not be a symlink, junction, or reparse point." in junc_setup.stderr

    # 5. File symlink as slack.toml (neutral path name, strictly private directory and target) is refused by setup.
    area_b = slack_env["tmp"] / "area_b"
    forge_b = area_b / "forge"
    forge_b.mkdir(parents=True)
    tighten_b = _run_python(
        f"from pathlib import Path; from forge import slack_platform; "
        f"slack_platform.restrict_private_path(Path({json.dumps(str(forge_b))}), is_dir=True)",
        env=slack_env["env"],
    )
    assert tighten_b.returncode == 0, tighten_b.stderr
    os.symlink(toml_path, forge_b / "slack.toml")
    link_setup = _run_setup_cli(setup_args, cwd=slack_env["repo"], env={**base_setup_env, "APPDATA": str(area_b)})
    assert link_setup.returncode != 0
    assert "must not be a symlink, junction, or reparse point." in link_setup.stderr

    # 6. Dangling file symlink as slack.toml is rejected via lstat without following the target.
    area_c = slack_env["tmp"] / "area_c"
    forge_c = area_c / "forge"
    forge_c.mkdir(parents=True)
    tighten_c = _run_python(
        f"from pathlib import Path; from forge import slack_platform; "
        f"slack_platform.restrict_private_path(Path({json.dumps(str(forge_c))}), is_dir=True)",
        env=slack_env["env"],
    )
    assert tighten_c.returncode == 0, tighten_c.stderr
    os.symlink(slack_env["tmp"] / "missing_target_file.toml", forge_c / "slack.toml")
    dangling_setup = _run_setup_cli(setup_args, cwd=slack_env["repo"], env={**base_setup_env, "APPDATA": str(area_c)})
    assert dangling_setup.returncode != 0
    assert "must not be a symlink, junction, or reparse point." in dangling_setup.stderr

    # 7. When per-directory case sensitivity is available on Windows, two repos differing only in case
    #    remain distinct project entries in slack.toml instead of overwriting each other.
    cs_parent = slack_env["tmp"] / "cs_work"
    cs_parent.mkdir()
    cs_enable = subprocess.run(
        ["fsutil", "file", "setCaseSensitiveInfo", str(cs_parent), "enable"],
        capture_output=True, text=True,
    )
    if cs_enable.returncode == 0:
        repo_upper = _init_repo(cs_parent / "API")
        repo_lower = _init_repo(cs_parent / "api")
        cs_appdata = slack_env["tmp"] / "area_cs"
        cs_env = {**base_setup_env, "APPDATA": str(cs_appdata)}
        r_up = _run_setup_cli(
            ["setup", "--non-interactive", "--user-id", "UWIN001", "--channel", "CWIN001",
             "--alias", "upper", "--session", "upper"],
            cwd=repo_upper, env=cs_env,
        )
        assert r_up.returncode == 0, r_up.stderr
        r_lo = _run_setup_cli(
            ["setup", "--non-interactive", "--user-id", "UWIN001", "--channel", "CWIN001",
             "--alias", "lower", "--session", "lower", "--secondary"],
            cwd=repo_lower, env=cs_env,
        )
        assert r_lo.returncode == 0, r_lo.stderr
        cs_saved = tomllib.loads((cs_appdata / "forge" / "slack.toml").read_text(encoding="utf-8"))
        assert len(cs_saved["projects"]) == 2
        assert {p["alias"] for p in cs_saved["projects"].values()} == {"upper", "lower"}


def test_4_setup_non_interactive_env_and_stdin(slack_env):
    """Non-interactive setup writes only to the active OS config root, preserves POSIX dir symlinks, and hides tokens."""
    env = {
        **slack_env["env"],
        "FORGE_SLACK_APP_TOKEN": _APP_TOKEN,
        "FORGE_SLACK_BOT_TOKEN": _BOT_TOKEN,
    }
    first = _run_setup_cli(
        ["setup", "--non-interactive", "--user-id", "UWIN001", "--channel", "CWIN001", "--session", "main"],
        cwd=slack_env["repo"],
        env=env,
    )
    assert first.returncode == 0, first.stderr
    assert _APP_TOKEN not in first.stdout and _APP_TOKEN not in first.stderr
    assert _BOT_TOKEN not in first.stdout and _BOT_TOKEN not in first.stderr
    expected_perm = "owner-only Windows permissions" if os.name == "nt" else "mode 0600"
    assert expected_perm in first.stdout

    toml_path = slack_env["config_dir"] / "slack.toml"
    lock_path = slack_env["config_dir"] / "slack.toml.lock"
    assert toml_path.is_file()
    assert lock_path.is_file()
    assert not slack_env["other_config_dir"].exists()
    if os.name != "nt":
        assert stat.S_IMODE(toml_path.stat().st_mode) == 0o600
    saved = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    assert saved["app_token"] == _APP_TOKEN
    assert saved["bot_token"] == _BOT_TOKEN
    assert saved["team_id"] == "TWIN001"

    # Update via --tokens-stdin without env vars.
    stdin_payload = json.dumps({"app_token": _APP_TOKEN_2, "bot_token": _BOT_TOKEN_2})
    second = _run_setup_cli(
        [
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "UWIN001", "--channel", "CWIN001", "--session", "main", "--session", "ui",
        ],
        cwd=slack_env["repo"],
        env=slack_env["env"],
        stdin_text=stdin_payload,
    )
    assert second.returncode == 0, second.stderr
    assert _APP_TOKEN_2 not in second.stdout and _APP_TOKEN_2 not in second.stderr
    assert _BOT_TOKEN_2 not in second.stdout and _BOT_TOKEN_2 not in second.stderr
    assert not slack_env["other_config_dir"].exists()

    verify = _run_python(
        f"import json; from pathlib import Path; from forge import slack\n"
        f"data = slack.config(Path({json.dumps(str(slack_env['config_dir']))}))\n"
        f"print(json.dumps({{'app': data['app_token'], 'bot': data['bot_token'], "
        f"'projects': list(data['projects'].keys()), "
        f"'sessions': next(iter(data['projects'].values()))['sessions']}}))",
        env=slack_env["env"],
    )
    assert verify.returncode == 0, verify.stderr
    loaded = json.loads(verify.stdout)
    assert loaded["app"] == _APP_TOKEN_2
    assert loaded["bot"] == _BOT_TOKEN_2
    assert len(loaded["projects"]) == 1
    assert loaded["sessions"] == ["main", "ui"]

    # On POSIX, an existing symlinked config directory (e.g. dotfiles symlink) continues to work.
    if os.name != "nt":
        dotfiles_target = slack_env["tmp"] / "dotfiles_forge"
        dotfiles_target.mkdir()
        xdg_sym = slack_env["tmp"] / "xdg_sym"
        xdg_sym.mkdir()
        os.symlink(dotfiles_target, xdg_sym / "forge")
        sym_env = {**env, "XDG_CONFIG_HOME": str(xdg_sym)}
        sym_run = _run_setup_cli(
            ["setup", "--non-interactive", "--user-id", "UWIN001", "--channel", "CWIN001"],
            cwd=slack_env["repo"],
            env=sym_env,
        )
        assert sym_run.returncode == 0, sym_run.stderr
        assert (dotfiles_target / "slack.toml").is_file()
        assert stat.S_IMODE((dotfiles_target / "slack.toml").stat().st_mode) == 0o600


def test_5_guided_setup_hidden_tokens_and_checkout_reuse(slack_env):
    """Guided setup saves supplied tokens, hides replacements on rerun, and reuses equivalent checkout keys."""
    getpass_log = slack_env["tmp"] / "getpass.json"
    env = {**slack_env["env"], "FORGE_TEST_GETPASS_LOG": str(getpass_log)}
    interactive_answers = "\n".join([
        "UWIN001",   # user ID
        "CWIN001",   # channel ID
        "main",      # sessions
        "ravi",      # friendly name
        "",          # alias
        "laptop",    # machine label
        "n",         # secondary
    ]) + "\n"

    first = _run_setup_cli(
        ["setup"],
        cwd=slack_env["repo"],
        env=env,
        stdin_text=interactive_answers,
        hidden_tokens=[_APP_TOKEN, _BOT_TOKEN],
    )
    assert first.returncode == 0, first.stderr
    assert _APP_TOKEN not in first.stdout and _APP_TOKEN not in first.stderr
    assert _BOT_TOKEN not in first.stdout and _BOT_TOKEN not in first.stderr
    prompts = json.loads(getpass_log.read_text(encoding="utf-8"))
    assert len(prompts) == 2
    assert "xapp-" in prompts[0] and "xoxb-" in prompts[1]

    toml_path = slack_env["config_dir"] / "slack.toml"
    saved = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    assert saved["app_token"] == _APP_TOKEN
    assert saved["bot_token"] == _BOT_TOKEN
    assert len(saved["projects"]) == 1
    assert not slack_env["other_config_dir"].exists()

    # On Windows, rewrite the stored project key with alternate casing and slashes, then rerun setup
    # to prove equivalent checkout keys are reused rather than duplicated.
    if os.name == "nt":
        orig_key = next(iter(saved["projects"]))
        alt_key = Path(orig_key).as_posix().lower()
        assert alt_key != orig_key
        raw = toml_path.read_text(encoding="utf-8").replace(json.dumps(orig_key), json.dumps(alt_key))
        toml_path.write_text(raw, encoding="utf-8")

    rerun_answers = "\n".join([
        "",          # keep existing user ID
        "",          # keep existing channel ID
        "main, ui",  # update sessions
        "",          # name
        "",          # alias
        "",          # machine
        "n",         # secondary
    ]) + "\n"
    second = _run_setup_cli(
        ["setup"],
        cwd=slack_env["repo"],
        env=env,
        stdin_text=rerun_answers,
        hidden_tokens=[_APP_TOKEN_2, _BOT_TOKEN_2],
    )
    assert second.returncode == 0, second.stderr
    for secret in (_APP_TOKEN, _BOT_TOKEN, _APP_TOKEN_2, _BOT_TOKEN_2):
        assert secret not in second.stdout and secret not in second.stderr

    updated = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    assert updated["app_token"] == _APP_TOKEN_2
    assert updated["bot_token"] == _BOT_TOKEN_2
    assert len(updated["projects"]) == 1
    entry = next(iter(updated["projects"].values()))
    assert entry["sessions"] == ["main", "ui"]
    assert not slack_env["other_config_dir"].exists()

    verify = _run_python(
        f"import json; from pathlib import Path; from forge import slack\n"
        f"data = slack.config(Path({json.dumps(str(slack_env['config_dir']))}))\n"
        f"print(json.dumps({{'app': data['app_token'], 'bot': data['bot_token']}}))",
        env=slack_env["env"],
    )
    assert verify.returncode == 0, verify.stderr
    loaded = json.loads(verify.stdout)
    assert loaded == {"app": _APP_TOKEN_2, "bot": _BOT_TOKEN_2}


def test_6_authenticated_loopback_inbox_security_and_shutdown(slack_env):
    """Loopback inbox proves auth, 64 KiB cap, 16-slot limit, waiting, multi-message streaming, and clean shutdown."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="fsw6-") as short_dir:
        cfg_dir = slack_env["config_dir"] if os.name == "nt" else Path(short_dir) / "cfg"
        code = r"""
import json
import os
from pathlib import Path
import select
import socket
import struct
from threading import Event, Thread
import time
from forge import slack_inbox, slack_platform

MAX_AUTH_BYTES = 64 * 1024
PREAUTH_LIMIT = 16

cfg_dir = Path(os.environ["FORGE_TEST_CFG"])
repo = os.environ["FORGE_TEST_REPO"]
cfg_dir.mkdir(parents=True, exist_ok=True)
if os.name == "nt":
    slack_platform.restrict_private_path(cfg_dir, is_dir=True)
else:
    cfg_dir.chmod(0o700)

default_path = slack_inbox.inbox(cfg_dir, "UWIN001")
expected_suffix = ".endpoint" if os.name == "nt" else ".sock"
assert default_path.suffix == expected_suffix, default_path

# On Windows this exercises the real inbox/open_inbox/wait_one/open_channel/query_status/request_shutdown
# entry points over loopback TCP. On POSIX we verify the same loopback transport directly, plus wait_one
# and multi-message open_channel over the native POSIX inbox below.
endpoint_path = default_path if os.name == "nt" else default_path.with_suffix(".endpoint")
open_fn = slack_inbox.open_inbox if os.name == "nt" else slack_platform.open_loopback_inbox
connect_fn = slack_platform.connect_inbox if os.name == "nt" else slack_platform.connect_loopback_inbox

def _rpc(payload):
    conn = connect_fn(endpoint_path, payload, timeout=2.0)
    try:
        with conn.makefile("rb") as stream:
            line = stream.readline()
        return json.loads(line) if line else None
    finally:
        conn.close()

def _raw_send_expect_closed(port, raw_bytes):
    with socket.create_connection(("127.0.0.1", port), timeout=2.0) as raw:
        raw.settimeout(2.0)
        try:
            raw.sendall(raw_bytes)
        except OSError:
            pass
        try:
            return raw.recv(4096)
        except ConnectionError:
            return b""

def _padded_auth_status(token, total_bytes):
    base = json.dumps({"action": "status", "token": token, "pad": ""}).encode("utf-8") + b"\n"
    pad_len = total_bytes - len(base)
    assert pad_len >= 0
    line = json.dumps({"action": "status", "token": token, "pad": "x" * pad_len}).encode("utf-8") + b"\n"
    assert len(line) == total_bytes
    return line

local = slack_inbox.LocalInbox(
    cfg_dir,
    "UWIN001",
    {"CWIN001": ["main", "ui"]},
    session_checkouts={("CWIN001", "main"): repo, ("CWIN001", "ui"): repo},
)
local.set_connected(True)
stop = Event()

with open_fn(endpoint_path) as server:
    assert endpoint_path.is_file()
    assert slack_inbox.is_lock_held(endpoint_path) is True
    port, token = slack_platform.read_loopback_endpoint(endpoint_path)
    assert 1 <= port <= 65535 and len(token) == 64

    # On Windows, SO_EXCLUSIVEADDRUSE must block another local socket from hijacking the live port.
    if os.name == "nt":
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as hijack:
            hijack.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                hijack.bind(("127.0.0.1", port))
                raise AssertionError("SO_REUSEADDR hijacked active Windows loopback inbox port")
            except OSError:
                pass

    serve_thread = Thread(target=local.serve, args=(server, stop), daemon=True)
    serve_thread.start()
    try:
        # 1. Authenticated status succeeds.
        status = slack_inbox.query_status(endpoint_path) if os.name == "nt" else _rpc({"action": "status"})
        assert status and status["ok"] is True and status["connected"] is True

        # 2. Missing, wrong, non-ASCII tokens, deeply nested JSON, and RST disconnects
        #    are rejected quietly without stopping the listener or emitting tracebacks.
        for bad_bytes in (
            json.dumps({"action": "status"}).encode("utf-8") + b"\n",
            json.dumps({"action": "status", "token": "0" * 64}).encode("utf-8") + b"\n",
            json.dumps({"action": "shutdown", "token": "wrong"}).encode("utf-8") + b"\n",
            json.dumps({"action": "status", "token": "é" * 32}, ensure_ascii=False).encode("utf-8") + b"\n",
            (b"[" * 2000) + (b"]" * 2000) + b"\n",
        ):
            assert _raw_send_expect_closed(port, bad_bytes) == b"", bad_bytes[:64]

        with socket.create_connection(("127.0.0.1", port), timeout=2.0) as rst_sock:
            rst_sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        assert not stop.is_set()

        # 3. 64 KiB boundary proof using VALID authenticated requests:
        #    exactly 64 KiB succeeds; 64 KiB + 1 byte is closed with no reply.
        at_limit = _padded_auth_status(token, MAX_AUTH_BYTES)
        with socket.create_connection(("127.0.0.1", port), timeout=2.0) as ok_sock:
            ok_sock.settimeout(2.0)
            ok_sock.sendall(at_limit)
            with ok_sock.makefile("rb") as ok_stream:
                at_limit_reply = json.loads(ok_stream.readline())
        assert at_limit_reply.get("ok") is True

        over_limit = _padded_auth_status(token, MAX_AUTH_BYTES + 1)
        assert _raw_send_expect_closed(port, over_limit) == b""
        assert (_rpc({"action": "status"}) or {}).get("ok") is True

        # 4. Waiting client round-trip (real slack_inbox.wait_one on Windows).
        if os.name == "nt":
            armed = Event()
            wait_result = {}
            def _run_wait():
                wait_result["value"] = slack_inbox.wait_one(
                    endpoint_path, "CWIN001", "ui", checkout=repo,
                    on_armed=lambda _d: armed.set(),
                )
            wt = Thread(target=_run_wait, daemon=True)
            wt.start()
            assert armed.wait(timeout=5.0), "wait_one did not arm in time"
            outcome, _ = local.deliver("CWIN001", "ui", {"ts": "1.0", "text": "wake once"})
            assert outcome == "delivered"
            wt.join(timeout=5.0)
            assert not wt.is_alive()
            assert wait_result["value"] == ({"ts": "1.0", "text": "wake once"}, 0)

        # 5. Persistent channel streaming (two successive messages) while saturating
        #    all 16 pre-auth slots and proving authenticated excess requests are rejected.
        def _exercise_channel_and_preauth(chan_stream):
            outcome1, _ = local.deliver("CWIN001", "main", {"ts": "2.0", "text": "first stream"})
            assert outcome1 == "delivered"
            msg1 = json.loads(chan_stream.readline())
            assert msg1["message"]["text"] == "first stream"

            held = []
            try:
                for _ in range(PREAUTH_LIMIT):
                    held.append(socket.create_connection(("127.0.0.1", port), timeout=2.0))

                # Wait until all 16 silent sockets occupy the pre-auth slots, proven by an
                # otherwise-valid AUTHENTICATED status request being rejected with no reply.
                auth_status_line = json.dumps({"action": "status", "token": token}).encode("utf-8") + b"\n"
                rejected = False
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if _raw_send_expect_closed(port, auth_status_line) == b"":
                        rejected = True
                        break
                    time.sleep(0.02)
                assert rejected, "authenticated request was not rejected when 16 pre-auth slots were saturated"
                # Confirm a second authenticated request is also rejected while slots remain full.
                assert _raw_send_expect_closed(port, auth_status_line) == b""

                # Existing subscribed channel stays alive and receives a SECOND message.
                outcome2, _ = local.deliver("CWIN001", "main", {"ts": "2.1", "text": "second stream"})
                assert outcome2 == "delivered"
                msg2 = json.loads(chan_stream.readline())
                assert msg2["message"]["text"] == "second stream"
            finally:
                for sock in held:
                    try:
                        sock.close()
                    except OSError:
                        pass

        if os.name == "nt":
            with slack_inbox.open_channel(endpoint_path, "CWIN001", "main", checkout=repo) as (chan_stream, dropped):
                assert dropped == 0
                _exercise_channel_and_preauth(chan_stream)
        else:
            chan_conn = connect_fn(
                endpoint_path,
                {"action": "channel", "channel": "CWIN001", "session": "main", "checkout": repo},
                timeout=2.0,
            )
            chan_stream = chan_conn.makefile("rb")
            try:
                ack = json.loads(chan_stream.readline())
                assert ack.get("ok") is True
                _exercise_channel_and_preauth(chan_stream)
            finally:
                chan_stream.close()
                chan_conn.close()

        # After held silent sockets close, authenticated requests recover cleanly.
        deadline = time.monotonic() + 5.0
        recovered = None
        while time.monotonic() < deadline:
            try:
                recovered = _rpc({"action": "status"})
                if recovered and recovered.get("ok"):
                    break
            except (OSError, TimeoutError):
                time.sleep(0.05)
        assert recovered and recovered.get("ok") is True

        # 6. Authenticated shutdown stops serve() cleanly (via legacy 2-arg shim on Windows).
        if os.name == "nt":
            assert slack_platform.stop_listener_process(os.getpid(), endpoint_path) is True
        else:
            shut = _rpc({"action": "shutdown"})
            assert shut and shut.get("ok") is True
        serve_thread.join(timeout=5.0)
        assert not serve_thread.is_alive()
        assert stop.is_set()
    finally:
        stop.set()
        serve_thread.join(timeout=5.0)

assert not endpoint_path.exists()
assert slack_inbox.is_lock_held(endpoint_path) is False

# 7. Stale .endpoint left behind after a crash must never connect to or leak the token to
#    another local process bound to that loopback port: with an unlocked .lock, while a
#    restarting listener holds the startup .lock before replacing .endpoint, or with no .lock.
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as impostor:
    impostor.bind(("127.0.0.1", 0))
    impostor.listen(4)
    impostor_port = int(impostor.getsockname()[1])
    stale_token = "a" * 64
    stale_payload = json.dumps({"port": impostor_port, "token": stale_token}) + "\n"
    slack_platform.write_private_text(endpoint_path, ".endpoint", stale_payload)

    def _assert_stale_refused():
        try:
            connect_fn(endpoint_path, {"action": "status"}, timeout=2.0)
            raise AssertionError("stale loopback endpoint connected without an active ready listener")
        except ConnectionRefusedError:
            pass
        if os.name == "nt":
            assert slack_inbox.query_status(endpoint_path) is None
            assert slack_inbox.request_shutdown(endpoint_path) is False
            try:
                slack_inbox.wait_one(endpoint_path, "CWIN001", "main", checkout=repo)
                raise AssertionError("wait_one connected to stale loopback endpoint")
            except ValueError as err:
                assert "forge-slack listen" in str(err), err
        readable, _, _ = select.select([impostor], [], [], 0.05)
        assert readable == [], "impostor socket received a connection from stale endpoint"

    try:
        lock_path = endpoint_path.with_suffix(".lock")
        # 7a. Unlocked .lock after crash.
        _assert_stale_refused()
        # 7b. Startup .lock held by a restarting listener while stale .endpoint is still present.
        with slack_platform.exclusive_lock(lock_path):
            assert slack_inbox.is_lock_held(endpoint_path) is True
            _assert_stale_refused()
        # 7c. Missing .lock file.
        lock_path.unlink(missing_ok=True)
        _assert_stale_refused()
        # 7d. Restarting listener cleanly replaces stale .endpoint and serves on a new port.
        stop_restart = Event()
        with open_fn(endpoint_path) as server_restart:
            new_port, new_token = slack_platform.read_loopback_endpoint(endpoint_path)
            assert new_port != impostor_port and new_token != stale_token
            t_restart = Thread(target=local.serve, args=(server_restart, stop_restart), daemon=True)
            t_restart.start()
            try:
                restarted_status = (
                    slack_inbox.query_status(endpoint_path)
                    if os.name == "nt"
                    else _rpc({"action": "status"})
                )
                assert restarted_status and restarted_status.get("ok") is True
                assert select.select([impostor], [], [], 0.05)[0] == []
            finally:
                stop_restart.set()
                t_restart.join(timeout=5.0)
    finally:
        slack_platform.unlink_retry(endpoint_path)

# On POSIX, also verify wait_one and persistent 2-message open_channel through native open_inbox.
if os.name != "nt":
    stop2 = Event()
    with slack_inbox.open_inbox(default_path) as server2:
        t2 = Thread(target=local.serve, args=(server2, stop2), daemon=True)
        t2.start()
        try:
            armed = Event()
            wait_result = {}
            def _run_wait_posix():
                wait_result["value"] = slack_inbox.wait_one(
                    default_path, "CWIN001", "ui", checkout=repo,
                    on_armed=lambda _d: armed.set(),
                )
            wt = Thread(target=_run_wait_posix, daemon=True)
            wt.start()
            assert armed.wait(timeout=5.0)
            assert local.deliver("CWIN001", "ui", {"ts": "3.0", "text": "posix wake"})[0] == "delivered"
            wt.join(timeout=5.0)
            assert wait_result["value"] == ({"ts": "3.0", "text": "posix wake"}, 0)

            with slack_inbox.open_channel(default_path, "CWIN001", "main", checkout=repo) as (cs, dropped):
                assert dropped == 0
                assert local.deliver("CWIN001", "main", {"ts": "3.1", "text": "posix 1"})[0] == "delivered"
                assert json.loads(cs.readline())["message"]["text"] == "posix 1"
                assert local.deliver("CWIN001", "main", {"ts": "3.2", "text": "posix 2"})[0] == "delivered"
                assert json.loads(cs.readline())["message"]["text"] == "posix 2"
            # Exercise the legacy 2-arg Windows shutdown shim and canonical refusal on POSIX.
            from forge.state import slack_platform as _state_sp
            assert slack_platform._INBOX_TOKENS is _state_sp._INBOX_TOKENS
            assert slack_platform._INBOX_TOKENS_LOCK is _state_sp._INBOX_TOKENS_LOCK
            _saved_name = os.name
            _saved_connect = _state_sp.connect_inbox

            def _posix_connect(path, payload, *, timeout=2.0):
                os.name = _saved_name
                try:
                    return _saved_connect(path, payload, timeout=timeout)
                finally:
                    os.name = "nt"

            _state_sp.connect_inbox = _posix_connect
            os.name = "nt"
            try:
                try:
                    _state_sp.stop_listener_process(999999, default_path)
                    raise AssertionError("canonical stop_listener_process allowed missing shutdown on Windows")
                except ValueError as err:
                    assert "shutdown" in str(err), err
                assert slack_platform.stop_listener_process(999999, default_path) is True
            finally:
                os.name = _saved_name
                _state_sp.connect_inbox = _saved_connect
            t2.join(timeout=5.0)
            assert not t2.is_alive()
        finally:
            stop2.set()
            t2.join(timeout=5.0)

print("ok")
"""
        env = {
            **slack_env["env"],
            "FORGE_TEST_CFG": str(cfg_dir),
            "FORGE_TEST_REPO": str(slack_env["repo"]),
        }
        result = _run_python(code, env=env)
        assert result.returncode == 0, result.stderr
        assert result.stderr == "", f"unexpected worker diagnostics on stderr: {result.stderr!r}"
        assert result.stdout.strip() == "ok"


@pytest.mark.skipif(os.name != "nt", reason="Windows PATH/PATHEXT codex discovery exclusion requires Windows")
def test_7_windows_codex_discovery_excludes_checkout(slack_env):
    """Windows deliver_codex isolates shim cwd/PATH and excludes checkout A/B roots and nested tools."""
    checkout_b = slack_env["repo"]
    nested_b = checkout_b / "node_modules" / ".bin"
    nested_b.mkdir(parents=True)
    checkout_a = _init_repo(slack_env["tmp"] / "ListenerCheckoutA")
    sub_a = checkout_a / "sub"
    sub_a.mkdir()
    nested_a = checkout_a / "node_modules" / ".bin"
    nested_a.mkdir(parents=True)
    bin_dir = slack_env["tmp"] / "installed_codex_bin"
    bin_dir.mkdir()
    node_dir = slack_env["tmp"] / "installed_node_bin"
    node_dir.mkdir()

    decoy_marker = slack_env["tmp"] / "codex_decoy_ran.txt"
    good_log = slack_env["tmp"] / "codex_installed_ran.txt"
    decoy_script = f'@echo off\r\necho %~f0 >> "{decoy_marker}"\r\nexit /b 1\r\n'
    for decoy_dir in (checkout_a, sub_a, nested_a, checkout_b, nested_b):
        (decoy_dir / "codex.cmd").write_text(decoy_script, encoding="utf-8")
        (decoy_dir / "codex-node.cmd").write_text(decoy_script, encoding="utf-8")

    # Installed codex.cmd mimics npm's Windows shim: resolves its interpreter by name via PATH.
    (bin_dir / "codex.cmd").write_text(
        "@echo off\r\ncall codex-node %*\r\nexit /b %ERRORLEVEL%\r\n",
        encoding="utf-8",
    )
    (node_dir / "codex-node.cmd").write_text(
        f'@echo off\r\necho CD=%CD% ARGS=%* >> "{good_log}"\r\necho resumed ok\r\nexit /b 0\r\n',
        encoding="utf-8",
    )
    base_env = {
        **slack_env["env"],
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
        "FORGE_TEST_CFG": str(slack_env["config_dir"]),
        "FORGE_TEST_REPO": str(checkout_b),
    }
    code = """
import os
from pathlib import Path
from forge import slack_inbox, slack_platform

cfg_dir = Path(os.environ["FORGE_TEST_CFG"])
repo = os.environ["FORGE_TEST_REPO"]
cfg_dir.mkdir(parents=True, exist_ok=True)
slack_platform.restrict_private_path(cfg_dir, is_dir=True)

status = slack_inbox.deliver_codex(
    cfg_dir,
    "main",
    "11111111-1111-4111-8111-111111111111",
    {"ts": "1.0", "text": "hello windows"},
    repo,
)
assert status == "delivered", status
print("ok")
"""
    # 1. Listener started inside Checkout A (subdir) delivering to Checkout B excludes A/B roots and nested tools
    #    for both codex.cmd discovery and the shim's unqualified codex-node interpreter lookup.
    env_cross = {
        **base_env,
        "PATH": (
            f".;{checkout_a};{sub_a};{nested_a};{checkout_b};{nested_b};"
            f"{bin_dir};{node_dir};{os.environ.get('PATH', '')}"
        ),
    }
    res_cross = _run_python(code, env=env_cross, cwd=sub_a)
    assert res_cross.returncode == 0, res_cross.stderr
    assert res_cross.stdout.strip() == "ok"

    # 2. Listener started directly inside Checkout B isolates shim cwd/PATH so codex-node resolves installed node_dir.
    env_same = {
        **base_env,
        "PATH": f".;{checkout_b};{nested_b};{bin_dir};{node_dir};{os.environ.get('PATH', '')}",
    }
    res_same = _run_python(code, env=env_same, cwd=checkout_b)
    assert res_same.returncode == 0, res_same.stderr
    assert res_same.stdout.strip() == "ok"

    assert not decoy_marker.exists(), (
        f"untrusted decoy executed: {decoy_marker.read_text(encoding='utf-8') if decoy_marker.exists() else ''}"
    )
    assert good_log.is_file(), "installed PATH codex shim + interpreter did not run"
    lines = [ln for ln in good_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 2
    for ln in lines:
        assert "11111111-1111-4111-8111-111111111111" in ln
        assert f"-C {checkout_b}" in ln or f'-C "{checkout_b}"' in ln
        cd_part = ln.split(" ARGS=", 1)[0].removeprefix("CD=").lower()
        assert str(checkout_a).lower() not in cd_part and str(checkout_b).lower() not in cd_part, ln


def test_8_checkout_identity_bind_reload_and_restart(slack_env):
    """Initial bind, live reload, and restart preserve bindings and queues across distinct equivalent spellings."""
    import tempfile

    other_repo = _init_repo(slack_env["tmp"] / "OtherRepo")
    # macOS limits AF_UNIX socket paths to 104 bytes; use a short temp dir on POSIX.
    with tempfile.TemporaryDirectory(prefix="fsw8-") as short_dir:
        cfg_dir = slack_env["config_dir"] if os.name == "nt" else Path(short_dir) / "cfg"
        code = r"""
import json
import os
from pathlib import Path
from threading import Event, Thread
from forge import slack_inbox, slack_platform

cfg_dir = Path(os.environ["FORGE_TEST_CFG"])
repo = Path(os.environ["FORGE_TEST_REPO"])
other = Path(os.environ["FORGE_TEST_OTHER"])
cfg_dir.mkdir(parents=True, exist_ok=True)
if os.name == "nt":
    slack_platform.restrict_private_path(cfg_dir, is_dir=True)
else:
    cfg_dir.chmod(0o700)

spelling_initial = str(repo)
spelling_bind = repo.as_posix().lower() if os.name == "nt" else str(repo)
spelling_restart = str(repo).upper() if os.name == "nt" else str(repo)
if os.name == "nt":
    assert len({spelling_initial, spelling_bind, spelling_restart}) == 3, (
        spelling_initial, spelling_bind, spelling_restart,
    )

thread_id = "22222222-2222-4222-8222-222222222222"
allowed = {"CWIN001": ["main", "ui"]}
checkouts_initial = {("CWIN001", "main"): spelling_initial, ("CWIN001", "ui"): spelling_initial}
inbox_path = slack_inbox.inbox(cfg_dir, "UWIN001")

local = slack_inbox.LocalInbox(cfg_dir, "UWIN001", allowed, session_checkouts=checkouts_initial)
stop = Event()
with slack_inbox.open_inbox(inbox_path) as server:
    serve_thread = Thread(target=local.serve, args=(server, stop), daemon=True)
    serve_thread.start()
    try:
        # 1. Initial bind succeeds with spelling_bind (!= spelling_initial on Windows).
        reply = slack_inbox.bind_codex(inbox_path, "CWIN001", "main", thread_id, spelling_bind)
        assert reply.get("ok") is True and reply.get("thread") == thread_id

        # 2. Binding from a genuinely different checkout is rejected with CheckoutMismatchError.
        try:
            slack_inbox.bind_codex(inbox_path, "CWIN001", "ui", thread_id, str(other))
            raise AssertionError("expected CheckoutMismatchError for different checkout")
        except slack_inbox.CheckoutMismatchError:
            pass

        # 3. Buffer a pending message on ui under spelling_initial.
        outcome1, _ = local.deliver("CWIN001", "ui", {"ts": "2.0", "text": "keep across reload"}, buffer_unarmed=True)
        assert outcome1 == "unregistered_buffered"

        # 4. Live reload switches configured checkouts to spelling_bind (!= spelling_initial on Windows);
        #    both the Codex binding and the queued message survive.
        local.update_routing(allowed, {("CWIN001", "main"): spelling_bind, ("CWIN001", "ui"): spelling_bind})
        snap = local.status_snapshot()
        by_name = {s["session"]: s for s in snap["sessions"]}
        assert by_name["main"]["mode"] == "codex" and by_name["main"]["thread"] == thread_id
        assert by_name["ui"]["queued"] == 1
        assert [m["text"] for m in local.pending_receipts()] == ["keep across reload"]

        # Buffer a second message under spelling_bind so pending-*.json records spelling_bind.
        outcome2, _ = local.deliver("CWIN001", "ui", {"ts": "2.1", "text": "keep across restart"}, buffer_unarmed=True)
        assert outcome2 == "unregistered_buffered"

        assert slack_inbox.request_shutdown(inbox_path) is True
        serve_thread.join(timeout=5.0)
        assert not serve_thread.is_alive()
    finally:
        stop.set()
        serve_thread.join(timeout=5.0)

# Confirm persisted checkout spellings on disk differ from spelling_restart on Windows.
saved_bindings = json.loads(slack_inbox.bindings_file(cfg_dir, "UWIN001").read_text(encoding="utf-8"))
saved_pending = json.loads(slack_inbox.pending_file(cfg_dir, "UWIN001").read_text(encoding="utf-8"))
assert saved_bindings["CWIN001"]["main"]["checkout"] == spelling_bind
assert saved_pending["CWIN001"]["ui"]["checkout"] == spelling_bind
if os.name == "nt":
    assert saved_bindings["CWIN001"]["main"]["checkout"] != spelling_restart
    assert saved_pending["CWIN001"]["ui"]["checkout"] != spelling_restart

# 5. Restarting LocalInbox under spelling_restart (!= saved spelling_bind on Windows)
#    independently restores both the persisted Codex binding and queued messages.
restarted = slack_inbox.LocalInbox(
    cfg_dir,
    "UWIN001",
    allowed,
    session_checkouts={("CWIN001", "main"): spelling_restart, ("CWIN001", "ui"): spelling_restart},
)
snap2 = restarted.status_snapshot()
by_name2 = {s["session"]: s for s in snap2["sessions"]}
assert by_name2["main"]["mode"] == "codex" and by_name2["main"]["thread"] == thread_id
assert by_name2["ui"]["queued"] == 2
assert [m["text"] for m in restarted.pending_receipts()] == ["keep across reload", "keep across restart"]

# 6. Restarting with a genuinely different checkout drops both binding and queue.
moved = slack_inbox.LocalInbox(
    cfg_dir,
    "UWIN001",
    allowed,
    session_checkouts={("CWIN001", "main"): str(other), ("CWIN001", "ui"): str(other)},
)
snap3 = moved.status_snapshot()
by_name3 = {s["session"]: s for s in snap3["sessions"]}
assert by_name3["main"]["mode"] == "unarmed"
assert by_name3["ui"]["queued"] == 0
assert moved.pending_receipts() == []
print("ok")
"""
        env = {
            **slack_env["env"],
            "FORGE_TEST_CFG": str(cfg_dir),
            "FORGE_TEST_REPO": str(slack_env["repo"]),
            "FORGE_TEST_OTHER": str(other_repo),
        }
        result = _run_python(code, env=env)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "ok"


def test_9_listener_lifecycle_cli_redirecting_launcher_and_clean_stop(slack_env):
    """CLI lifecycle proves Windows/POSIX start, redirecting launcher PID, wait, channel, bind, UTF-8, and clean stop."""
    import tempfile

    uuid_api = "33333333-3333-4333-8333-333333333333"
    # macOS limits AF_UNIX socket paths to 104 bytes; use a short temp dir under /tmp on POSIX.
    temp_dir_root = "/tmp" if os.name != "nt" else None
    with tempfile.TemporaryDirectory(prefix="fsw9-", dir=temp_dir_root) as short_dir:
        short_root = Path(short_dir)
        cfg_root = slack_env["tmp"] / "appdata_life" if os.name == "nt" else short_root / "xdg"
        cfg_root.mkdir(parents=True, exist_ok=True)
        forge_dir = cfg_root / "forge"
        stub_dir = short_root / "stub"
        stub_dir.mkdir()
        spawned_pids_file = short_root / "spawned_pids.jsonl"
        pid_hook = '''
_orig_fake_init = FakeLifecycleSocketModeClient.__init__
def _tracked_fake_init(self, *args, **kwargs):
    _orig_fake_init(self, *args, **kwargs)
    _track = _os.environ.get("FORGE_TEST_SPAWNED_PIDS")
    if _track:
        from forge.adapters import process_control as _pc
        _rec = _pc.identity(_os.getpid()) or {"pid": _os.getpid()}
        with _Path(_track).open("a", encoding="utf-8") as _fh:
            _fh.write(_json.dumps(_rec) + "\\n")
FakeLifecycleSocketModeClient.__init__ = _tracked_fake_init
'''
        (stub_dir / "sitecustomize.py").write_text(FAKE_LIFECYCLE_CLIENT + pid_hook, encoding="utf-8")

        events_file = short_root / "events.jsonl"
        closed_file = short_root / "closed.log"
        fail_flag = short_root / "fail_connect"
        fail_close_flag = short_root / "fail_close"
        codex_log = short_root / "codex_called.log"

        bin_dir = short_root / "codex_bin"
        bin_dir.mkdir()
        if os.name == "nt":
            (bin_dir / "codex.cmd").write_text(
                f'@echo off\r\necho %* >> "{codex_log}"\r\nexit /b 0\r\n',
                encoding="utf-8",
            )
        else:
            codex_exe = bin_dir / "codex"
            codex_exe.write_text(
                f'#!/bin/sh\nprintf "%s\\n" "$*" >> {json.dumps(str(codex_log))}\nexit 0\n',
                encoding="utf-8",
            )
            codex_exe.chmod(0o755)

        repo_dir = slack_env["repo"]
        env = {
            **{
                k: v for k, v in slack_env["env"].items()
                if k not in ("CODEX_THREAD_ID", "CLAUDECODE")
            },
            "APPDATA": str(cfg_root),
            "XDG_CONFIG_HOME": str(cfg_root),
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "PYTHONPATH": os.pathsep.join([str(stub_dir), str(SOURCE)]),
            "FORGE_TEST_EVENTS": str(events_file),
            "FORGE_TEST_CLOSED": str(closed_file),
            "FORGE_TEST_FAIL_CONNECT_FILE": str(fail_flag),
            "FORGE_TEST_FAIL_CLOSE_FILE": str(fail_close_flag),
            "FORGE_TEST_SPAWNED_PIDS": str(spawned_pids_file),
        }

        def run_slack(*args: str, cwd: Path = repo_dir) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, "-P", "-m", "forge.slack", *args],
                cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=25,
            )

        # 1. Verify --help documents Windows config path while preserving POSIX contracts,
        #    missing config directs users to forge-slack setup, _is_listener_cmdline matches
        #    POSIX and Windows command lines, and _alive(...) is None never falsely reports stopped.
        help_res = run_slack("--help")
        assert help_res.returncode == 0, help_res.stderr
        for expected in (r"%APPDATA%\forge\slack.toml", "~/.config/forge/slack.toml", "0600", "codex resume"):
            assert expected in help_res.stdout, expected

        missing_cfg = run_slack("status", cwd=short_root)
        assert missing_cfg.returncode == 1
        assert "forge-slack setup" in missing_cfg.stderr

        unit_code = f"""
from pathlib import Path
from forge import slack, slack_platform
from forge.adapters import process_control

for good in (
    ["forge-slack", "listen"],
    ["/usr/local/bin/forge-slack", "listen"],
    ["forge-slack.exe", "listen"],
    [r"C:\\Users\\dev\\.local\\bin\\FORGE-SLACK.EXE", "listen"],
    [r"C:\\Python311\\python.exe", "-P", "-m", "forge.slack", "listen"],
    [r"C:\\Windows\\py.exe", "-3.11", "-P", "-m", "forge.slack", "listen"],
):
    assert slack._is_listener_cmdline(good) is True, good

for bad in (
    [],
    ["forge-slack", "wait", "listen"],
    ["forge-slack.exe", "status"],
    [r"C:\\Python311\\python.exe", "-c", "import time", "forge-slack", "listen"],
    [r"C:\\Python311\\python.exe", "-m", "forge.slack", "wait", "main"],
):
    assert slack._is_listener_cmdline(bad) is False, bad

# Unreadable process identity (pid-only dict) must return None from _alive, never False.
orig_id = process_control.identity
try:
    process_control.identity = lambda _pid: {{"pid": 999999}}
    assert process_control._alive({{"pid": 999999, "started": "123", "command": "python"}}) is None
finally:
    process_control.identity = orig_id

# Write private slack.toml using platform helpers so ACLs/modes are valid on every OS.
fdir = slack_platform.ensure_private_dir(Path({json.dumps(str(forge_dir))}))
repo_key = json.dumps({json.dumps(str(repo_dir))})
cfg_text = (
    'app_token = "{_APP_TOKEN}"\\n'
    'bot_token = "{_BOT_TOKEN}"\\n'
    'team_id = "T1"\\n'
    'user_id = "U1"\\n\\n'
    '[bots]\\n'
    'B1 = "U1"\\n\\n'
    f'[projects.{{repo_key}}]\\n'
    'channel = "C1"\\n'
    'sessions = ["main", "ui", "api"]\\n'
)
slack_platform.write_private_text(fdir / "slack.toml", ".slack-toml", cfg_text)
from forge import slack_inbox
print(slack_inbox.inbox(fdir, "U1"))
"""
        prep = _run_python("import json\n" + unit_code, env=env, cwd=repo_dir)
        assert prep.returncode == 0, prep.stderr
        inbox_path = Path(prep.stdout.strip())
        assert inbox_path.suffix == (".endpoint" if os.name == "nt" else ".sock")

        def status_json() -> dict:
            res = run_slack("status", "--json", cwd=short_root)
            assert res.returncode == 0, res.stderr
            assert _APP_TOKEN not in res.stdout and _BOT_TOKEN not in res.stdout
            return json.loads(res.stdout)

        def closed_pids() -> list[int]:
            if not closed_file.exists():
                return []
            return [int(ln.strip()) for ln in closed_file.read_text(encoding="utf-8").splitlines() if ln.strip()]

        def push_event(event_id: str, ts: str, text: str) -> None:
            payload = {
                "type": "event",
                "envelope_id": f"env-{event_id}",
                "payload": {
                    "team_id": "T1",
                    "event_id": event_id,
                    "event": {
                        "type": "message",
                        "channel": "C1",
                        "user": "U1",
                        "text": text,
                        "ts": ts,
                    },
                },
            }
            with events_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")

        slack_state = forge_dir / "slack"
        pid_path = slack_state / "listener-U1.pid"
        log_path = slack_state / "listener.log"
        child_procs: list[subprocess.Popen] = []

        try:
            # 2. Initial stopped status.
            init_st = status_json()
            assert init_st["running"] is False and init_st["connected"] is False

            # 3. Failed-connect startup reports error promptly without leaking tokens, PID file, or live supervisor.
            import time as _time
            fail_flag.write_text("fail", encoding="utf-8")
            fail_t0 = _time.monotonic()
            failed_start = run_slack("listen", "--background")
            fail_elapsed = _time.monotonic() - fail_t0
            assert failed_start.returncode == 1
            assert fail_elapsed < 10.0, f"failed startup waited {fail_elapsed:.2f}s: {failed_start.stderr}"
            assert "failed to start" in failed_start.stderr
            assert "forge-slack supervisor:" not in failed_start.stderr
            assert _APP_TOKEN not in failed_start.stderr and _BOT_TOKEN not in failed_start.stderr
            assert not pid_path.exists()
            sup_lock_check = _run_python(
                f"from pathlib import Path; from forge.state import slack_platform; "
                f"lock = Path({json.dumps(str(slack_state / 'supervisor.lock'))}); "
                f"ctx = slack_platform.exclusive_lock(lock, busy_message='busy'); "
                f"ctx.__enter__(); ctx.__exit__(None, None, None); print('free')",
                env=env, cwd=repo_dir,
            )
            assert sup_lock_check.returncode == 0 and sup_lock_check.stdout.strip() == "free", sup_lock_check.stderr
            assert log_path.is_file()
            prior_log = log_path.read_text(encoding="utf-8")
            assert prior_log.strip() != ""
            assert _APP_TOKEN not in prior_log
            fail_flag.unlink()

            # 4. Successful background launch + duplicate-start refusal.
            started = run_slack("listen", "--background")
            assert started.returncode == 0, started.stderr
            assert pid_path.is_file() and inbox_path.exists()
            pid1 = int(pid_path.read_text(encoding="utf-8").strip())
            assert f"pid {pid1}" in started.stdout
            st1 = status_json()
            assert st1["running"] is True and st1["connected"] is True and st1["pid"] == pid1

            dup = run_slack("listen", "--background")
            assert dup.returncode == 1 and "already running" in dup.stderr

            # 5. End-to-end wait (UTF-8), channel (JSON-RPC), and bind (fake codex).
            wait_proc = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "wait", "main"],
                cwd=repo_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8",
            )
            child_procs.append(wait_proc)

            chan_proc = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "channel", "ui"],
                cwd=repo_dir, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
            )
            child_procs.append(chan_proc)
            assert chan_proc.stdin is not None and chan_proc.stdout is not None
            chan_proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}) + "\n")
            chan_proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
            chan_proc.stdin.flush()
            assert json.loads(chan_proc.stdout.readline())["id"] == 1

            bind_res = run_slack("bind", "api", "--thread", uuid_api)
            assert bind_res.returncode == 0, bind_res.stderr

            def sessions_by_name() -> dict[str, dict]:
                return {item["session"]: item for item in status_json()["sessions"]}

            _wait_until(
                lambda: (
                    sessions_by_name()["main"]["mode"] == "wait"
                    and sessions_by_name()["ui"]["mode"] == "channel"
                    and sessions_by_name()["api"]["mode"] == "codex"
                ),
                message="wait, channel, and bind sessions did not arm",
            )

            push_event("win-ev-1", "1700000101.000100", "<@U1> Ship → check ✓")
            wait_out, wait_err = wait_proc.communicate(timeout=10)
            assert wait_proc.returncode == 0, wait_err
            assert json.loads(wait_out)["text"] == "<@U1> Ship → check ✓"

            push_event("win-ev-2", "1700000102.000100", "<@U1> ui: Stream → ready ✓")
            chan_msg = json.loads(chan_proc.stdout.readline())
            assert chan_msg["method"] == "notifications/claude/channel"
            assert chan_msg["params"]["content"] == "<@U1> ui: Stream → ready ✓"
            chan_proc.stdin.close()
            chan_proc.wait(timeout=5)

            push_event("win-ev-3", "1700000103.000100", "<@U1> api: Wake codex → now")
            _wait_until(
                lambda: codex_log.exists() and uuid_api in codex_log.read_text(encoding="utf-8"),
                message="fake codex was not invoked for bound session",
            )

            # 6. Clean stop closes SocketModeClient, removes .endpoint/.sock and .pid, and unlocks .lock.
            stop1 = run_slack("stop")
            assert stop1.returncode == 0, stop1.stderr
            assert f"Stopped Slack listener (pid {pid1})" in stop1.stdout
            assert pid1 in closed_pids()
            assert not pid_path.exists() and not inbox_path.exists()
            assert status_json()["running"] is False
            lock_check = _run_python(
                f"from pathlib import Path; from forge import slack_inbox; "
                f"assert slack_inbox.is_lock_held(Path({json.dumps(str(inbox_path))})) is False; print('unlocked')",
                env=env,
            )
            assert lock_check.returncode == 0 and lock_check.stdout.strip() == "unlocked"

            # 7. Redirecting launcher: Popen.pid is a wrapper shim process that spawns the real listener child
            #    (child_pid != shim_pid). Startup must report child_pid, keep the listener running, preserve
            #    prior listener.log contents across restarts, and surface new Socket Mode close errors.
            shim_pid_file = short_root / "shim.pid"
            redirect_code = f"""
import json, subprocess, sys
from pathlib import Path
from forge import slack
from forge.adapters import process_control

_real_popen = subprocess.Popen
def _redirecting_popen(cmd, *args, **kwargs):
    if isinstance(cmd, list) and "forge.slack" in cmd and cmd[-1] == "listen":
        wrapper = [
            sys.executable, "-c",
            "import subprocess, sys; p = subprocess.Popen(sys.argv[1:]); sys.exit(p.wait())",
            *cmd,
        ]
        proc = _real_popen(wrapper, *args, **kwargs)
        Path({json.dumps(str(shim_pid_file))}).write_text(str(proc.pid), encoding="utf-8")
        rec = process_control.identity(proc.pid) or {{"pid": proc.pid}}
        with Path({json.dumps(str(spawned_pids_file))}).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\\n")
        return proc
    return _real_popen(cmd, *args, **kwargs)

subprocess.Popen = _redirecting_popen
raise SystemExit(slack.main(["listen", "--background"]))
"""
            redir = _run_python(redirect_code, env=env, cwd=repo_dir)
            assert redir.returncode == 0, redir.stderr
            shim_pid = int(shim_pid_file.read_text(encoding="utf-8").strip())
            pid2 = int(pid_path.read_text(encoding="utf-8").strip())
            assert pid2 != shim_pid and pid2 != pid1
            assert f"pid {pid2}" in redir.stdout
            st2 = status_json()
            assert st2["running"] is True and st2["connected"] is True and st2["pid"] == pid2

            fail_close_flag.write_text("boom", encoding="utf-8")
            stop2 = run_slack("stop")
            assert stop2.returncode == 1
            assert "closing Slack Socket Mode failed" in stop2.stderr
            assert "RuntimeError" in stop2.stderr
            assert _APP_TOKEN not in stop2.stderr and _BOT_TOKEN not in stop2.stderr
            assert pid2 in closed_pids()
            assert not pid_path.exists() and not inbox_path.exists()
            assert status_json()["running"] is False
            updated_log = log_path.read_text(encoding="utf-8")
            assert updated_log.startswith(prior_log), "listener restart overwrote earlier listener.log entries"
            assert "Slack Socket Mode did not close cleanly" in updated_log[len(prior_log):]
            fail_close_flag.unlink()
        finally:
            for proc in child_procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
                assert proc.poll() is not None
            run_slack("stop")
            cleanup_code = f"""
import json
from pathlib import Path
from forge.adapters import process_control

records = []
track_file = Path({json.dumps(str(spawned_pids_file))})
if track_file.exists():
    for line in track_file.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
pid_file = Path({json.dumps(str(pid_path))})
if pid_file.exists():
    try:
        raw_pid = int(pid_file.read_text(encoding="utf-8").strip())
    except ValueError:
        raw_pid = None
    if raw_pid and all(r.get("pid") != raw_pid for r in records):
        rec = process_control.identity(raw_pid)
        if rec:
            records.append(rec)
for rec in records:
    if process_control._alive(rec) is not False:
        assert process_control._stop(rec, group=True), f"failed to stop {{rec}}"
    assert process_control._alive(rec) is False, f"process still alive: {{rec}}"
print("cleaned")
"""
            cleaned = _run_python(cleanup_code, env=env, cwd=short_root)
            assert cleaned.returncode == 0 and cleaned.stdout.strip() == "cleaned", cleaned.stderr


def test_10_windows_send_thread_follow_ack_and_claim_notice(slack_env):
    """CLI send proves UTF-8, thread-follow, --ack-ts swap, and real forge task start claim notices."""
    import tempfile

    # macOS limits AF_UNIX socket paths to 104 bytes; use a short temp dir under /tmp on POSIX.
    temp_dir_root = "/tmp" if os.name != "nt" else None
    with tempfile.TemporaryDirectory(prefix="fsw10-", dir=temp_dir_root) as short_dir:
        short_root = Path(short_dir)
        active_root = slack_env["tmp"] / "appdata_deliv" if os.name == "nt" else short_root / "xdg_deliv"
        other_root = slack_env["tmp"] / "xdg_deliv" if os.name == "nt" else short_root / "appdata_deliv"
        active_root.mkdir(parents=True, exist_ok=True)
        other_root.mkdir(parents=True, exist_ok=True)
        forge_dir = active_root / "forge"
        other_forge_dir = other_root / "forge"

        stub_dir = short_root / "stub"
        stub_dir.mkdir()
        posts_file = short_root / "posts.jsonl"
        reactions_file = short_root / "reactions.jsonl"
        events_file = short_root / "events.jsonl"
        spawned_pids_file = short_root / "spawned_pids.jsonl"
        delivery_hook = '''
def _stub_chat_postMessage(self, *, channel, text, thread_ts=None, blocks=None, **kwargs):
    posts_path = _os.environ.get("FORGE_TEST_POSTS")
    existing = 0
    if posts_path and _Path(posts_path).exists():
        existing = len([ln for ln in _Path(posts_path).read_text(encoding="utf-8").splitlines() if ln.strip()])
    ts = f"1700000300.{existing + 1:06d}"
    rec = {
        "channel": channel,
        "text": text,
        "thread_ts": thread_ts,
        "blocks": blocks,
        "ts": ts,
    }
    if posts_path:
        with _Path(posts_path).open("a", encoding="utf-8") as fh:
            fh.write(_json.dumps(rec, ensure_ascii=False) + "\\n")
    return {"ok": True, "ts": ts, "channel": channel}

def _stub_reactions_add(self, *, channel, timestamp, name, **kwargs):
    rpath = _os.environ.get("FORGE_TEST_REACTIONS")
    if rpath:
        with _Path(rpath).open("a", encoding="utf-8") as fh:
            fh.write(_json.dumps({"op": "add", "channel": channel, "ts": timestamp, "name": name}) + "\\n")
    return {"ok": True}

def _stub_reactions_remove(self, *, channel, timestamp, name, **kwargs):
    rpath = _os.environ.get("FORGE_TEST_REACTIONS")
    if rpath:
        with _Path(rpath).open("a", encoding="utf-8") as fh:
            fh.write(_json.dumps({"op": "remove", "channel": channel, "ts": timestamp, "name": name}) + "\\n")
    if name == "warning":
        return {"ok": False, "error": "no_reaction"}
    return {"ok": True}

_StubWebClient.chat_postMessage = _stub_chat_postMessage
_StubWebClient.reactions_add = _stub_reactions_add
_StubWebClient.reactions_remove = _stub_reactions_remove

_orig_fake_init = FakeLifecycleSocketModeClient.__init__
def _tracked_fake_init(self, *args, **kwargs):
    _orig_fake_init(self, *args, **kwargs)
    _track = _os.environ.get("FORGE_TEST_SPAWNED_PIDS")
    if _track:
        from forge.adapters import process_control as _pc
        _rec = _pc.identity(_os.getpid()) or {"pid": _os.getpid()}
        with _Path(_track).open("a", encoding="utf-8") as _fh:
            _fh.write(_json.dumps(_rec) + "\\n")
FakeLifecycleSocketModeClient.__init__ = _tracked_fake_init
'''
        (stub_dir / "sitecustomize.py").write_text(FAKE_LIFECYCLE_CLIENT + delivery_hook, encoding="utf-8")

        # Initialize main repo with a UTF-8 git user.name, a local bare origin remote, an approved
        # story on main, and a linked worktree to invoke the real `forge task start` command from.
        repo_dir = slack_env["repo"]
        remote_dir = slack_env["tmp"] / "origin.git"
        utf8_author = "Ravi — Dev ✓"
        git_env = {**slack_env["env"], "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote_dir)], env=git_env, check=True)
        for git_cmd in (
            ["git", "checkout", "-q", "-B", "main"],
            ["git", "config", "user.name", utf8_author],
            ["git", "config", "user.email", "ravi@example.com"],
            ["git", "config", "commit.gpgsign", "false"],
        ):
            subprocess.run(git_cmd, cwd=repo_dir, env=git_env, check=True)

        story_text = (
            "# Deliver Slack messages on Windows\n\n"
            "## What changes for you\n"
            "Windows developers send Slack updates and Git claim notices.\n\n"
            "Design: none\n\n"
            "## Why\n"
            "Windows developers need native Slack delivery.\n\n"
            "## Done when\n"
            "1. Sending updates and Git claim notices works on Windows.\n\n"
            "## For the builders\n\n"
            "## Tasks\n"
            "| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |\n"
            "|---|---|---|---|---|---|---|---|---|\n"
            "| DELIVERY | Windows delivery | Send and claim notices | 1 | `slack_post.py` | `tests/test_slack_windows.py` | none | no | |\n\n"
            "New moving parts: none\n\n"
            "## Risks\n"
            "Risks: none\n"
        )

        # On Windows, store the main checkout key with mismatched casing and forward slashes.
        stored_repo_key = repo_dir.as_posix().lower() if os.name == "nt" else str(repo_dir)
        if os.name == "nt":
            assert stored_repo_key != str(repo_dir)

        env = {
            **{
                k: v for k, v in slack_env["env"].items()
                if k not in ("CODEX_THREAD_ID", "CLAUDECODE")
            },
            "APPDATA": str(active_root if os.name == "nt" else other_root),
            "XDG_CONFIG_HOME": str(other_root if os.name == "nt" else active_root),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "PYTHONPATH": os.pathsep.join([str(stub_dir), str(SOURCE)]),
            "FORGE_TEST_EVENTS": str(events_file),
            "FORGE_TEST_POSTS": str(posts_file),
            "FORGE_TEST_REACTIONS": str(reactions_file),
            "FORGE_TEST_SPAWNED_PIDS": str(spawned_pids_file),
        }

        prep_code = f"""
import json
from pathlib import Path
import forge
from forge import slack_platform, story

repo = Path({json.dumps(str(repo_dir))})
story_text = {json.dumps(story_text)}
(repo / "forge.toml").write_text(f'version = "{{forge.__version__}}"\\n', encoding="utf-8")
plan_path = repo / "plans" / "WIN.md"
plan_path.parent.mkdir(parents=True, exist_ok=True)
plan_path.write_text(story_text, encoding="utf-8")
state_path = repo / ".factory" / "stories" / "WIN" / "story.json"
state_path.parent.mkdir(parents=True, exist_ok=True)
state_path.write_text(
    json.dumps({{"status": "approved", "approval": {{"hash": story.approval_hash(story_text)}}}}) + "\\n",
    encoding="utf-8",
)

fdir = slack_platform.ensure_private_dir(Path({json.dumps(str(forge_dir))}))
repo_key = json.dumps({json.dumps(stored_repo_key)})
cfg_text = (
    'app_token = "{_APP_TOKEN}"\\n'
    'bot_token = "{_BOT_TOKEN}"\\n'
    'team_id = "T1"\\n'
    'user_id = "U1"\\n\\n'
    '[bots]\\n'
    'B1 = "U1"\\n\\n'
    '[people]\\n'
    'alice = "U2"\\n\\n'
    f'[projects.{{repo_key}}]\\n'
    'channel = "C1"\\n'
    'sessions = ["main", "ui"]\\n'
)
slack_platform.write_private_text(fdir / "slack.toml", ".slack-toml", cfg_text)
print("ok")
"""
        prep = _run_python(prep_code, env=env, cwd=repo_dir)
        assert prep.returncode == 0 and prep.stdout.strip() == "ok", prep.stderr

        for git_cmd in (
            ["git", "add", "forge.toml", "plans/WIN.md", ".factory/stories/WIN/story.json"],
            ["git", "commit", "-q", "-m", "Approve WIN story"],
            ["git", "remote", "add", "origin", str(remote_dir)],
            ["git", "push", "-q", "-u", "origin", "main"],
            ["git", "remote", "set-head", "origin", "main"],
        ):
            subprocess.run(git_cmd, cwd=repo_dir, env=git_env, check=True)

        caller_worktree = slack_env["tmp"] / "LinkedCallerWorktree"
        subprocess.run(
            ["git", "worktree", "add", "-q", "-b", "work/linked-caller", str(caller_worktree), "main"],
            cwd=repo_dir, env=git_env, check=True,
        )

        def run_slack(*args: str, cwd: Path = caller_worktree) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, "-P", "-m", "forge.slack", *args],
                cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=25,
            )

        def run_forge(*args: str, cwd: Path = caller_worktree) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [
                    sys.executable, "-P", "-c",
                    "import sys; from forge.cli import main; raise SystemExit(main(sys.argv[1:]))",
                    *args,
                ],
                cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
            )

        def read_jsonl(path: Path) -> list[dict]:
            if not path.exists():
                return []
            return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]

        pid_path = forge_dir / "slack" / "listener-U1.pid"
        wait_proc: subprocess.Popen | None = None
        try:
            started = run_slack("listen", "--background")
            assert started.returncode == 0, started.stderr

            # 1. Real `forge task start` command run from a linked worktree against the local bare
            #    remote pushes task/WIN-DELIVERY and automatically posts the Slack claim notice
            #    without calling slack_post directly.
            branch = "task/WIN-DELIVERY"
            claim_cmd = run_forge("task", "start", "WIN/DELIVERY", cwd=caller_worktree)
            assert claim_cmd.returncode == 0, claim_cmd.stdout + claim_cmd.stderr
            assert claim_cmd.stderr == "", claim_cmd.stderr

            task_worktree = repo_dir.parent / f"{repo_dir.name}-WIN-DELIVERY"
            assert task_worktree.is_dir(), f"expected task worktree at {task_worktree}"
            remote_ref = subprocess.run(
                ["git", f"--git-dir={remote_dir}", "show-ref", "--verify", f"refs/heads/{branch}"],
                env=git_env, capture_output=True, text=True,
            )
            assert remote_ref.returncode == 0, remote_ref.stderr

            posts_after_claim = read_jsonl(posts_file)
            assert len(posts_after_claim) == 1
            claim_post = posts_after_claim[0]
            assert claim_post["channel"] == "C1"
            assert claim_post["text"] == f"[claimed] {utf8_author} claimed WIN/DELIVERY."
            assert branch not in claim_post["text"]
            assert "dibs locked in Git" not in claim_post["text"]
            assert utf8_author in json.dumps(claim_post["blocks"], ensure_ascii=False)

            wait_proc = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "wait", "ui"],
                cwd=task_worktree, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8",
            )
            _wait_until(
                lambda: any(
                    s["session"] == "ui" and s["mode"] == "wait"
                    for s in json.loads(run_slack("status", "--json", cwd=short_root).stdout)["sessions"]
                ),
                message="wait session ui did not arm",
            )

            # 2. forge-slack send from the claimed linked worktree with UTF-8 emoji/arrows and --ack-ts.
            ack_ts = "1700000200.000100"
            utf8_msg = "Shipped 🚀 → check ✓"
            sent = run_slack("send", "--session", "ui", "--ack-ts", ack_ts, utf8_msg, cwd=task_worktree)
            assert sent.returncode == 0, sent.stderr
            assert _APP_TOKEN not in sent.stdout and _BOT_TOKEN not in sent.stdout
            assert _APP_TOKEN not in sent.stderr and _BOT_TOKEN not in sent.stderr
            sent_data = json.loads(sent.stdout)
            assert sent_data["ok"] is True
            assert sent_data["ack_ts"] == ack_ts

            posts = read_jsonl(posts_file)
            assert len(posts) == 2
            send_post = posts[1]
            posted_channel = send_post["channel"]
            posted_ts = send_post["ts"]
            assert posted_ts != claim_post["ts"]
            assert sent_data["channel"] == posted_channel
            assert sent_data["ts"] == posted_ts
            assert sent_data["thread_ts"] == posted_ts
            assert utf8_msg in send_post["text"]
            assert utf8_author in json.dumps(send_post["blocks"], ensure_ascii=False)

            reactions = [r for r in read_jsonl(reactions_file) if r["ts"] == ack_ts]
            assert any(r["op"] == "remove" and r["name"] == "eyes" for r in reactions), reactions
            assert any(r["op"] == "add" and r["name"] == "white_check_mark" for r in reactions), reactions
            remove_idx = next(i for i, r in enumerate(reactions) if r["op"] == "remove" and r["name"] == "eyes")
            add_idx = next(i for i, r in enumerate(reactions) if r["op"] == "add" and r["name"] == "white_check_mark")
            assert remove_idx < add_idx

            # 3. Unaddressed thread reply built from Slack's recorded post channel and timestamp
            #    routes to ui via thread_follow tracked by send.
            follow_text = "Follow-up → looks good ✓"
            follow_event = {
                "type": "event",
                "envelope_id": "env-win-follow-1",
                "payload": {
                    "team_id": "T1",
                    "event_id": "win-follow-1",
                    "event": {
                        "type": "message",
                        "channel": posted_channel,
                        "user": "U2",
                        "text": follow_text,
                        "ts": "1700000301.000100",
                        "thread_ts": posted_ts,
                    },
                },
            }
            with events_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(follow_event, ensure_ascii=False) + "\n")

            wait_out, wait_err = wait_proc.communicate(timeout=10)
            assert wait_proc.returncode == 0, wait_err
            followed = json.loads(wait_out)
            assert followed["via"] == "thread_follow"
            assert followed["channel"] == posted_channel
            assert followed["thread_ts"] == posted_ts
            assert followed["text"] == follow_text
            assert not other_forge_dir.exists()

            stop_res = run_slack("stop")
            assert stop_res.returncode == 0, stop_res.stderr
        finally:
            if wait_proc is not None and wait_proc.poll() is None:
                wait_proc.terminate()
                try:
                    wait_proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    wait_proc.kill()
                    wait_proc.wait(timeout=3)
            run_slack("stop")
            cleanup_code = f"""
import json
from pathlib import Path
from forge.adapters import process_control

records = []
track_file = Path({json.dumps(str(spawned_pids_file))})
if track_file.exists():
    for line in track_file.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
pid_file = Path({json.dumps(str(pid_path))})
if pid_file.exists():
    try:
        raw_pid = int(pid_file.read_text(encoding="utf-8").strip())
    except ValueError:
        raw_pid = None
    if raw_pid and all(r.get("pid") != raw_pid for r in records):
        rec = process_control.identity(raw_pid)
        if rec:
            records.append(rec)
for rec in records:
    if process_control._alive(rec) is not False:
        assert process_control._stop(rec, group=True), f"failed to stop {{rec}}"
    assert process_control._alive(rec) is False, f"process still alive: {{rec}}"
print("cleaned")
"""
            cleaned = _run_python(cleanup_code, env=env, cwd=short_root)
            assert cleaned.returncode == 0 and cleaned.stdout.strip() == "cleaned", cleaned.stderr
