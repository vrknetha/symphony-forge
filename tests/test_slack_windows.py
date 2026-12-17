"""Prove native Windows private storage, locks, checkout identity, and setup for forge-slack."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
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


def _base_env(tmp_path: Path, *, extra: dict[str, str] | None = None) -> tuple[dict[str, str], Path]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    cfg_root = tmp_path / "cfg"
    cfg_root.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_CONFIG_HOME": str(cfg_root),
        "APPDATA": str(cfg_root),
        "PYTHONPATH": str(SOURCE),
        "PYTHONIOENCODING": "utf-8",
    }
    env.pop("FORGE_SLACK_APP_TOKEN", None)
    env.pop("FORGE_SLACK_BOT_TOKEN", None)
    if extra:
        env.update(extra)
    return env, cfg_root / "forge"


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
    env, config_dir = _base_env(
        tmp_path,
        extra={
            "FORGE_TEST_AUTH_MAP": json.dumps(auth_map),
            "FORGE_TEST_CHANNEL_ACCESS": json.dumps(channel_access),
        },
    )
    return {"tmp": tmp_path, "repo": repo_dir, "env": env, "config_dir": config_dir}


def test_1_windows_sddl_and_checkout_identity(slack_env):
    """SDDL verifier enforces owner/DACL rules; config_dir and checkout identity match OS rules."""
    code = """
import json, os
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

cfg = slack_platform.config_dir()
expected_base = os.environ["APPDATA"] if os.name == "nt" else os.environ["XDG_CONFIG_HOME"]
assert cfg == Path(expected_base) / "forge", (cfg, expected_base)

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
print("ok")
"""
    env = {**slack_env["env"], "FORGE_TEST_REPO": str(slack_env["repo"])}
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


@pytest.mark.skipif(os.name != "nt", reason="Windows NTFS icacls, junction, and symlink checks require Windows")
def test_3_windows_acl_and_reparse_refusal(slack_env):
    """Windows refuses overbroad icacls permissions, directory junctions, and symlinks."""
    env = {
        **slack_env["env"],
        "FORGE_SLACK_APP_TOKEN": _APP_TOKEN,
        "FORGE_SLACK_BOT_TOKEN": _BOT_TOKEN,
    }
    setup = _run_setup_cli(
        ["setup", "--non-interactive", "--user-id", "UWIN001", "--channel", "CWIN001"],
        cwd=slack_env["repo"],
        env=env,
    )
    assert setup.returncode == 0, setup.stderr

    toml_path = slack_env["config_dir"] / "slack.toml"
    assert toml_path.is_file()

    # Grant Everyone read permission and verify slack.config refuses with icacls guidance.
    subprocess.run(
        ["icacls", str(toml_path), "/grant", "*S-1-1-0:R"],
        check=True,
        capture_output=True,
        text=True,
    )
    check_acl = _run_python(
        f"from pathlib import Path; from forge import slack; slack.config(Path({json.dumps(str(slack_env['config_dir']))}))",
        env=slack_env["env"],
    )
    assert check_acl.returncode != 0
    assert "icacls" in check_acl.stderr.lower()

    # Create a real Windows directory junction and verify refusal.
    real_target = slack_env["tmp"] / "real_target"
    real_target.mkdir()
    junction_dir = slack_env["tmp"] / "junction_forge"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction_dir), str(real_target)],
        check=True,
        capture_output=True,
        text=True,
    )
    check_junction = _run_python(
        f"from pathlib import Path; from forge import slack_platform; slack_platform.ensure_private_dir(Path({json.dumps(str(junction_dir))}))",
        env=slack_env["env"],
    )
    assert check_junction.returncode != 0
    assert "junction" in check_junction.stderr.lower() or "reparse" in check_junction.stderr.lower()

    # Verify symlink refusal when the Windows runner allows symlink creation.
    symlink_file = slack_env["tmp"] / "symlink_slack.toml"
    try:
        os.symlink(toml_path, symlink_file)
    except OSError:
        symlink_file = None
    if symlink_file is not None:
        check_symlink = _run_python(
            f"from pathlib import Path; from forge import slack_platform\n"
            f"with slack_platform.open_private_read(Path({json.dumps(str(symlink_file))})): pass",
            env=slack_env["env"],
        )
        assert check_symlink.returncode != 0
        assert "symlink" in check_symlink.stderr.lower() or "reparse" in check_symlink.stderr.lower()


def test_4_setup_non_interactive_env_and_stdin(slack_env):
    """Non-interactive setup saves private slack.toml from env vars and --tokens-stdin without leaking tokens."""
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
    assert toml_path.is_file()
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

    verify = _run_python(
        f"import json; from pathlib import Path; from forge import slack\n"
        f"data = slack.config(Path({json.dumps(str(slack_env['config_dir']))}))\n"
        f"print(json.dumps({{'app': data['app_token'], 'projects': list(data['projects'].keys()), "
        f"'sessions': next(iter(data['projects'].values()))['sessions']}}))",
        env=slack_env["env"],
    )
    assert verify.returncode == 0, verify.stderr
    loaded = json.loads(verify.stdout)
    assert loaded["app"] == _APP_TOKEN_2
    assert len(loaded["projects"]) == 1
    assert loaded["sessions"] == ["main", "ui"]


def test_5_guided_setup_hidden_tokens_and_checkout_reuse(slack_env):
    """Guided setup reads tokens via hidden prompts and reuses equivalent checkout keys on rerun."""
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
    assert len(saved["projects"]) == 1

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
    updated = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    assert len(updated["projects"]) == 1
    entry = next(iter(updated["projects"].values()))
    assert entry["sessions"] == ["main", "ui"]
