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

from test_slack_ux2 import FAKE_SETUP_WEB_CLIENT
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
    """Loopback inbox enforces token auth, 64 KiB cap, pre-auth concurrency limit, and clean shutdown."""
    code = r"""
import json
import os
from pathlib import Path
import socket
from threading import Event, Thread
import time
from forge import slack_inbox, slack_platform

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

# Use the real Windows open_inbox/connect_inbox on Windows, and the same loopback
# helpers directly on POSIX so loopback auth and limits are verified on every OS.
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

    serve_thread = Thread(target=local.serve, args=(server, stop), daemon=True)
    serve_thread.start()
    try:
        # 1. Authenticated status succeeds.
        status = slack_inbox.query_status(endpoint_path) if os.name == "nt" else _rpc({"action": "status"})
        assert status and status["ok"] is True and status["connected"] is True

        # 2. Missing token and wrong token are closed with no response.
        for bad_payload in (
            {"action": "status"},
            {"action": "status", "token": "0" * 64},
            {"action": "shutdown", "token": "wrong"},
        ):
            with socket.create_connection(("127.0.0.1", port), timeout=2.0) as raw:
                raw.settimeout(2.0)
                raw.sendall(json.dumps(bad_payload).encode() + b"\n")
                assert raw.recv(4096) == b"", bad_payload
        assert not stop.is_set()

        # 3. Oversized (>64 KiB) unauthenticated payload is rejected with no response,
        #    while the listener stays responsive.
        with socket.create_connection(("127.0.0.1", port), timeout=2.0) as raw:
            raw.settimeout(2.0)
            blob = b'{"action":"status","pad":"' + (b"x" * (slack_platform.INBOX_MAX_AUTH_LINE + 4096)) + b'"}\n'
            try:
                raw.sendall(blob)
            except OSError:
                pass
            try:
                data = raw.recv(4096)
            except ConnectionResetError:
                data = b""
            assert data == b"", data
        assert (_rpc({"action": "status"}) or {}).get("ok") is True

        # 4. Keep an active subscribed channel session alive while saturating the
        #    16-slot pre-auth semaphore with silent unauthenticated connections.
        chan_conn = connect_fn(
            endpoint_path,
            {"action": "channel", "channel": "CWIN001", "session": "main", "checkout": repo},
            timeout=2.0,
        )
        chan_stream = chan_conn.makefile("rb")
        try:
            ack = json.loads(chan_stream.readline())
            assert ack.get("ok") is True

            held = []
            try:
                for _ in range(slack_platform.INBOX_PREAUTH_LIMIT):
                    s = socket.create_connection(("127.0.0.1", port), timeout=2.0)
                    held.append(s)

                # Wait until excess unauthenticated connections are rejected immediately.
                rejected = False
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    with socket.create_connection(("127.0.0.1", port), timeout=1.0) as probe:
                        probe.settimeout(0.5)
                        try:
                            probe.sendall(b'{"action":"status"}\n')
                            resp = probe.recv(1024)
                            if resp == b"":
                                rejected = True
                                break
                        except (ConnectionResetError, BrokenPipeError):
                            rejected = True
                            break
                        except TimeoutError:
                            pass
                assert rejected, "excess unauthenticated connection was not rejected"

                # Active subscribed session still receives messages while pre-auth is saturated.
                outcome, _ = local.deliver("CWIN001", "main", {"ts": "1.0", "text": "still alive"})
                assert outcome == "delivered"
                chan_conn.settimeout(2.0)
                delivered = json.loads(chan_stream.readline())
                assert delivered["message"]["text"] == "still alive"
            finally:
                for s in held:
                    try:
                        s.close()
                    except OSError:
                        pass
        finally:
            chan_stream.close()
            chan_conn.close()

        # After held unauthenticated sockets close, listener accepts authenticated requests again.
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

        # 5. Authenticated shutdown stops serve() cleanly.
        if os.name == "nt":
            assert slack_inbox.request_shutdown(endpoint_path) is True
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
print("ok")
"""
    env = {
        **slack_env["env"],
        "FORGE_TEST_CFG": str(slack_env["config_dir"]),
        "FORGE_TEST_REPO": str(slack_env["repo"]),
    }
    result = _run_python(code, env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_7_windows_codex_discovery_excludes_checkout(slack_env):
    """Windows codex lookup skips CWD and checkout-local codex.cmd in favor of installed PATH codex."""
    if os.name == "nt":
        checkout = slack_env["repo"]
        bin_dir = slack_env["tmp"] / "installed_codex_bin"
        bin_dir.mkdir()
        decoy_marker = slack_env["tmp"] / "codex_decoy_ran.txt"
        good_log = slack_env["tmp"] / "codex_installed_ran.txt"

        (checkout / "codex.cmd").write_text(
            f'@echo off\r\necho decoy > "{decoy_marker}"\r\nexit /b 1\r\n',
            encoding="utf-8",
        )
        (bin_dir / "codex.cmd").write_text(
            f'@echo off\r\necho %* > "{good_log}"\r\necho resumed ok\r\nexit /b 0\r\n',
            encoding="utf-8",
        )
        env = {
            **slack_env["env"],
            "PATH": f".;{checkout};{bin_dir};{os.environ.get('PATH', '')}",
            "PATHEXT": ".COM;.EXE;.BAT;.CMD",
            "FORGE_TEST_CFG": str(slack_env["config_dir"]),
            "FORGE_TEST_REPO": str(checkout),
        }
        code = """
import os
from pathlib import Path
from forge import slack_inbox, slack_platform

cfg_dir = Path(os.environ["FORGE_TEST_CFG"])
repo = os.environ["FORGE_TEST_REPO"]
cfg_dir.mkdir(parents=True, exist_ok=True)
slack_platform.restrict_private_path(cfg_dir, is_dir=True)

found = slack_platform.find_codex(repo)
assert found is not None
assert not slack_platform.same_checkout(Path(found).parent, repo), found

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
        result = _run_python(code, env=env, cwd=checkout)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "ok"
        assert not decoy_marker.exists(), "checkout-local codex.cmd was executed"
        assert good_log.is_file(), "installed PATH codex.cmd was not executed"
        assert "11111111-1111-4111-8111-111111111111" in good_log.read_text(encoding="utf-8")
        return

    # On POSIX, verify _is_windows_abs_dir and _find_windows_executable skip relative/checkout entries.
    code = """
from pathlib import Path
from forge import slack_platform

assert slack_platform._is_windows_abs_dir("") is False
assert slack_platform._is_windows_abs_dir(".") is False
assert slack_platform._is_windows_abs_dir("..") is False
assert slack_platform._is_windows_abs_dir("relative\\\\bin") is False
assert slack_platform._is_windows_abs_dir("\\\\root-only") is False
assert slack_platform._is_windows_abs_dir("C:\\\\Program Files\\\\Codex") is True
assert slack_platform._is_windows_abs_dir("\\\\\\\\server\\\\share\\\\bin") is True

# Relative and checkout-matching entries must never be inspected even when PATH lists them first.
inspected = []
orig_is_file = Path.is_file
def _fake_is_file(self):
    s = str(self)
    inspected.append(s)
    return s.endswith("GoodBin/codex.cmd") or s.endswith("GoodBin\\\\codex.cmd")

Path.is_file = _fake_is_file
try:
    found = slack_platform._find_windows_executable(
        "codex",
        exclude_dir="C:\\\\Work\\\\Repo",
        path_env=";.;..;c:/work/repo/;C:\\\\Tools\\\\GoodBin",
        pathext_env=".EXE;.CMD",
    )
finally:
    Path.is_file = orig_is_file

assert found is not None and "GoodBin" in found, found
assert not any("work" in p.lower() for p in inspected), inspected
print("ok")
"""
    result = _run_python(code, env=slack_env["env"])
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_8_checkout_identity_bind_reload_and_restart(slack_env):
    """Initial bind, live reload, and restart preserve bindings and queues across equivalent checkout spellings."""
    import tempfile

    other_repo = _init_repo(slack_env["tmp"] / "OtherRepo")
    # macOS limits AF_UNIX socket paths to 104 bytes; use a short temp dir on POSIX.
    with tempfile.TemporaryDirectory(prefix="fsw-") as short_dir:
        cfg_dir = slack_env["config_dir"] if os.name == "nt" else Path(short_dir) / "cfg"
        code = r"""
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

primary_spelling = str(repo)
alt_spelling = repo.as_posix().lower() if os.name == "nt" else str(repo)
if os.name == "nt":
    assert alt_spelling != primary_spelling

thread_id = "22222222-2222-4222-8222-222222222222"
allowed = {"CWIN001": ["main", "ui"]}
checkouts = {("CWIN001", "main"): primary_spelling, ("CWIN001", "ui"): primary_spelling}
inbox_path = slack_inbox.inbox(cfg_dir, "UWIN001")

local = slack_inbox.LocalInbox(cfg_dir, "UWIN001", allowed, session_checkouts=checkouts)
stop = Event()
with slack_inbox.open_inbox(inbox_path) as server:
    serve_thread = Thread(target=local.serve, args=(server, stop), daemon=True)
    serve_thread.start()
    try:
        # 1. Initial bind succeeds with equivalent checkout spelling (different case/slashes on Windows).
        reply = slack_inbox.bind_codex(inbox_path, "CWIN001", "main", thread_id, alt_spelling)
        assert reply.get("ok") is True and reply.get("thread") == thread_id

        # 2. Binding from a genuinely different checkout is rejected with CheckoutMismatchError.
        try:
            slack_inbox.bind_codex(inbox_path, "CWIN001", "ui", thread_id, str(other))
            raise AssertionError("expected CheckoutMismatchError for different checkout")
        except slack_inbox.CheckoutMismatchError:
            pass

        # 3. Buffer a pending message on ui so it persists to pending-*.json.
        outcome, _ = local.deliver("CWIN001", "ui", {"ts": "2.0", "text": "keep me"}, buffer_unarmed=True)
        assert outcome == "unregistered_buffered"

        # 4. Live reload with equivalent checkout spelling preserves both binding and queued message.
        local.update_routing(allowed, {("CWIN001", "main"): alt_spelling, ("CWIN001", "ui"): alt_spelling})
        snap = local.status_snapshot()
        by_name = {s["session"]: s for s in snap["sessions"]}
        assert by_name["main"]["mode"] == "codex" and by_name["main"]["thread"] == thread_id
        assert by_name["ui"]["queued"] == 1
        assert [m["text"] for m in local.pending_receipts()] == ["keep me"]

        # Clean shutdown via RPC.
        assert slack_inbox.request_shutdown(inbox_path) is True
        serve_thread.join(timeout=5.0)
        assert not serve_thread.is_alive()
    finally:
        stop.set()
        serve_thread.join(timeout=5.0)

# 5. Restarting LocalInbox with differently cased/slashed spelling restores persisted binding & queue.
restarted = slack_inbox.LocalInbox(
    cfg_dir,
    "UWIN001",
    allowed,
    session_checkouts={("CWIN001", "main"): alt_spelling, ("CWIN001", "ui"): alt_spelling},
)
snap2 = restarted.status_snapshot()
by_name2 = {s["session"]: s for s in snap2["sessions"]}
assert by_name2["main"]["mode"] == "codex" and by_name2["main"]["thread"] == thread_id
assert by_name2["ui"]["queued"] == 1
assert [m["text"] for m in restarted.pending_receipts()] == ["keep me"]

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
