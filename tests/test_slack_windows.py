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
