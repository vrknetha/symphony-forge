"""Prove non-secret repo [slack] roster defaults, setup auto-read/snippet, and live config hot-reload."""
from __future__ import annotations

import json
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import tempfile
import threading
import tomllib

import pytest

from test_slack_ux2 import FAKE_SETUP_WEB_CLIENT, _extract_share_lines, _init_git_repo
from test_slack_wake import FAKE_SOCKET_MODE, SOURCE, UUID_API, _stop_listener, _wait_until

STORY = "fix-slack-repo-roster-and-hot-reload"


def _slack_env(
    home: Path,
    xdg: Path,
    fake_modules: Path,
    *,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{SOURCE}",
    }
    for key in ("FORGE_SLACK_APP_TOKEN", "FORGE_SLACK_BOT_TOKEN"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def _run_slack(cwd: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "forge.slack", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )


def _write_private_toml(xdg: Path, content: str) -> Path:
    forge_dir = xdg / "forge"
    forge_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = forge_dir / "slack.toml"
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)
    return path


def _init_committed_repo(path: Path) -> Path:
    proj = _init_git_repo(path)
    subprocess.run(
        ["git", "-C", str(proj), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "commit", "--allow-empty", "-qm", "init"],
        check=True,
    )
    return proj


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_1_repo_slack_roster_defaults_override_and_token_refusal(repo):
    """forge.toml accepts non-secret [slack], scopes rosters per project, and refuses tokens anywhere in forge.toml."""
    with tempfile.TemporaryDirectory(prefix="srr1-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        xdg = root / "config"
        posts_log = root / "posts.jsonl"
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_SETUP_WEB_CLIENT, encoding="utf-8")

        proj_a = _init_committed_repo(root / "proj-a")
        proj_b = _init_committed_repo(root / "proj-b")
        version = repo.forge("--version").stdout.split()[-1]
        (proj_a / "forge.toml").write_text(
            f'version = "{version}"\n\n'
            '[slack]\n'
            'channel = "C100"\n'
            'alias = "alpha"\n\n'
            '[slack.bots]\n'
            'B_A = "U2"\n'
            'B_SHARED = "U2"\n\n'
            '[slack.people]\n'
            'sakshi = "U2"\n'
            'Ravi = "U9"\n',
            encoding="utf-8",
        )
        (proj_b / "forge.toml").write_text(
            f'version = "{version}"\n\n'
            '[slack]\n'
            'channel = "C200"\n'
            'alias = "beta"\n\n'
            '[slack.bots]\n'
            'B_B = "U3"\n\n'
            '[slack.people]\n'
            'sakshi = "U3"\n',
            encoding="utf-8",
        )

        # 1. forge itself accepts [slack] in forge.toml without refusing.
        doc_ok = repo.forge("doctor", cwd=proj_a)
        assert "[slack] table is not usable" not in doc_ok.stderr
        assert "'slack' is not a forge.toml key" not in doc_ok.stderr

        # 2. Private slack.toml inherits channel/alias from each repo and overrides Ravi (case-insensitively).
        _write_private_toml(
            xdg,
            'app_token = "xapp-test-1"\n'
            'bot_token = "xoxb-test-1"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n\n'
            '[bots]\n'
            'B1 = "U1"\n'
            'B_SHARED = "U1"\n\n'
            '[people]\n'
            'ravi = "U1"\n\n'
            f'[projects.{json.dumps(str(proj_a))}]\n'
            'sessions = ["main"]\n\n'
            f'[projects.{json.dumps(str(proj_b))}]\n'
            'sessions = ["main"]\n',
        )
        env = _slack_env(home, xdg, fake_modules, extra={"FORGE_TEST_POSTS": str(posts_log)})

        status_res = _run_slack(proj_a, env, "status", "--json")
        assert status_res.returncode == 0, status_res.stderr
        projects_by_path = {p["path"]: p for p in json.loads(status_res.stdout)["projects"]}
        assert projects_by_path[str(proj_a)]["channel"] == "C100"
        assert projects_by_path[str(proj_a)]["alias"] == "alpha"
        assert projects_by_path[str(proj_b)]["channel"] == "C200"
        assert projects_by_path[str(proj_b)]["alias"] == "beta"

        # Duplicate teammate name "sakshi" stays scoped to each repository; private "ravi" overrides repo "Ravi".
        send_a = _run_slack(proj_a, env, "send", "--to", "sakshi", "Ping proj-a sakshi.")
        assert send_a.returncode == 0, send_a.stderr
        send_b = _run_slack(proj_b, env, "send", "--to", "sakshi", "Ping proj-b sakshi.")
        assert send_b.returncode == 0, send_b.stderr
        send_override = _run_slack(proj_a, env, "send", "--to", "ravi", "Ping overridden person.")
        assert send_override.returncode == 0, send_override.stderr
        posts = [json.loads(line) for line in posts_log.read_text(encoding="utf-8").splitlines()]
        assert posts[0]["channel"] == "C100" and posts[0]["text"].splitlines()[0] == "<@U2>"
        assert posts[1]["channel"] == "C200" and posts[1]["text"].splitlines()[0] == "<@U3>"
        assert posts[2]["channel"] == "C100" and posts[2]["text"].splitlines()[0] == "<@U1>"

        # Private slack.toml channel & alias override repo defaults when set.
        _write_private_toml(
            xdg,
            'app_token = "xapp-test-1"\n'
            'bot_token = "xoxb-test-1"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n\n'
            '[bots]\n'
            'B1 = "U1"\n\n'
            f'[projects.{json.dumps(str(proj_a))}]\n'
            'channel = "C999"\n'
            'alias = "custom"\n'
            'sessions = ["main"]\n',
        )
        override_status = _run_slack(proj_a, env, "status", "--json")
        assert override_status.returncode == 0, override_status.stderr
        override_report = json.loads(override_status.stdout)
        assert override_report["projects"][0]["channel"] == "C999"
        assert override_report["projects"][0]["alias"] == "custom"

        # 3. Refuse app_token or bot_token anywhere in forge.toml (inside [slack], top-level, nested tables, arrays).
        for bad_toml, secret_key in (
            (f'version = "{version}"\n\n[slack]\napp_token = "xapp-leak"\nchannel = "C100"\n', "app_token"),
            (f'version = "{version}"\n\n[slack]\nbot_token = "xoxb-leak"\nchannel = "C100"\n', "bot_token"),
            (f'version = "{version}"\napp_token = "xapp-leak"\n', "app_token"),
            (f'version = "{version}"\n\n[models.fix]\nmodel = "gpt-6.3-astra"\neffort = "medium"\napp_token = "xapp-nested"\n', "app_token"),
            (f'version = "{version}"\n\n[[extra]]\nbot_token = "xoxb-array"\n', "bot_token"),
        ):
            (proj_a / "forge.toml").write_text(bad_toml, encoding="utf-8")
            refused_slack = _run_slack(proj_a, env, "status", "--json")
            assert refused_slack.returncode != 0
            assert secret_key in refused_slack.stderr
            assert "0600" in refused_slack.stderr

            refused_forge = repo.forge("sync", cwd=proj_a)
            assert refused_forge.returncode != 0
            assert secret_key in refused_forge.stderr
            assert "0600" in refused_forge.stderr


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_2_setup_reads_repo_slack_defaults_and_prints_forge_toml_snippet():
    """forge-slack setup auto-reads repo [slack] channel/alias for live inheritance and prints a token-free forge.toml snippet."""
    with tempfile.TemporaryDirectory(prefix="srr2-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        xdg = root / "config"
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_SETUP_WEB_CLIENT, encoding="utf-8")

        proj = _init_git_repo(root / "proj-defaults")
        forge_toml = proj / "forge.toml"
        forge_toml.write_text(
            'version = "v1.2.64"\n\n'
            '[slack]\n'
            'channel = "C777"\n'
            'alias = "ukti"\n',
            encoding="utf-8",
        )
        app_tok = "xapp-setup-secret-1"
        bot_tok = "xoxb-setup-secret-1"
        auth_map = {
            bot_tok: {"ok": True, "team_id": "T1", "bot_id": "B77", "user_id": "UB77", "user": "ukti-bot"},
        }
        channel_access = {bot_tok: {"C777": "ok"}}
        env = _slack_env(
            home, xdg, fake_modules,
            extra={
                "FORGE_TEST_AUTH_MAP": json.dumps(auth_map),
                "FORGE_TEST_CHANNEL_ACCESS": json.dumps(channel_access),
                "FORGE_SLACK_APP_TOKEN": app_tok,
                "FORGE_SLACK_BOT_TOKEN": bot_tok,
            },
        )

        # Non-interactive setup omits --channel and --alias; both are auto-read from repo forge.toml and left
        # omitted in private slack.toml so future forge.toml updates inherit live.
        setup_res = _run_slack(
            proj, env,
            "setup", "--non-interactive",
            "--user-id", "U77",
            "--name", "ravi",
        )
        assert setup_res.returncode == 0, setup_res.stderr
        assert app_tok not in setup_res.stdout + setup_res.stderr
        assert bot_tok not in setup_res.stdout + setup_res.stderr

        saved = tomllib.loads((xdg / "forge" / "slack.toml").read_text(encoding="utf-8"))
        assert "channel" not in saved["projects"][str(proj)]
        assert "alias" not in saved["projects"][str(proj)]

        status_initial = _run_slack(proj, env, "status", "--json")
        assert status_initial.returncode == 0, status_initial.stderr
        initial_proj = json.loads(status_initial.stdout)["projects"][0]
        assert initial_proj["channel"] == "C777"
        assert initial_proj["alias"] == "ukti"

        # Existing slack.toml teammate lines remain intact AND a token-free forge.toml snippet is printed.
        bot_line, people_line = _extract_share_lines(setup_res.stdout)
        assert bot_line == 'B77 = "U77"'
        assert people_line == 'ravi = "U77"'
        lines = setup_res.stdout.splitlines()
        bots_hdr = lines.index("  [slack.bots]")
        people_hdr = lines.index("  [slack.people]")
        snippet_text = "\n".join(
            line.strip() for line in (
                lines[bots_hdr], lines[bots_hdr + 1],
                lines[people_hdr], lines[people_hdr + 1],
            )
        )
        parsed_snippet = tomllib.loads(snippet_text)
        assert parsed_snippet == {"slack": {"bots": {"B77": "U77"}, "people": {"ravi": "U77"}}}

        # Interactive PTY setup defaults channel and alias prompts to repo [slack] values and inherits live on Enter.
        xdg_tty = root / "config-tty"
        env_tty = _slack_env(
            home, xdg_tty, fake_modules,
            extra={
                "FORGE_TEST_AUTH_MAP": json.dumps(auth_map),
                "FORGE_TEST_CHANNEL_ACCESS": json.dumps(channel_access),
            },
        )
        master_fd, slave_fd = pty.openpty()
        proc = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "setup"],
            cwd=proj,
            env=env_tty,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            start_new_session=True,
            close_fds=True,
        )
        os.close(slave_fd)
        captured = bytearray()
        prompts = [
            (b"Slack app-level token", app_tok),
            (b"Slack bot OAuth token", bot_tok),
            (b"Your Slack user ID", "U77"),
            (b"Slack channel ID (C... or G...) [C777]:", ""),
            (b"Session names", ""),
            (b"Your friendly name for [people]", "ravi"),
            (b"Project alias (optional) [ukti]:", ""),
            (b"Machine label", ""),
            (b"Secondary machine/project", ""),
        ]
        try:
            for needle, answer in prompts:
                def _got_prompt(target: bytes = needle) -> bool:
                    while select.select([master_fd], [], [], 0.05)[0]:
                        try:
                            chunk = os.read(master_fd, 4096)
                        except OSError:
                            break
                        if not chunk:
                            break
                        captured.extend(chunk)
                    return target in captured

                _wait_until(
                    _got_prompt,
                    timeout=10.0,
                    message=f"interactive setup prompt {needle!r} did not appear; saw {captured!r}",
                )
                os.write(master_fd, (answer + "\n").encode("utf-8"))
            assert proc.wait(timeout=10) == 0, captured.decode("utf-8", errors="replace")
        finally:
            os.close(master_fd)
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        saved_tty = tomllib.loads((xdg_tty / "forge" / "slack.toml").read_text(encoding="utf-8"))
        assert "channel" not in saved_tty["projects"][str(proj)]
        assert "alias" not in saved_tty["projects"][str(proj)]

        # Updating repo forge.toml channel/alias updates inherited values live without re-running setup.
        forge_toml.write_text(
            'version = "v1.2.64"\n\n'
            '[slack]\n'
            'channel = "C888"\n'
            'alias = "ukti2"\n',
            encoding="utf-8",
        )
        for check_env in (env, env_tty):
            status_updated = _run_slack(proj, check_env, "status", "--json")
            assert status_updated.returncode == 0, status_updated.stderr
            updated_proj = json.loads(status_updated.stdout)["projects"][0]
            assert updated_proj["channel"] == "C888"
            assert updated_proj["alias"] == "ukti2"


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_3_listen_hot_reloads_slack_and_forge_toml_and_ignores_invalid_edits():
    """forge-slack listen scopes repo rosters, obeys private bot overrides, hot-reloads both files independently, and ignores invalid edits."""
    with tempfile.TemporaryDirectory(prefix="srr3-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        xdg = root / "config"
        acks = root / "acks.log"
        closed = root / "closed.flag"
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_SOCKET_MODE, encoding="utf-8")

        proj_a = _init_git_repo(root / "proj-a")
        proj_b = _init_git_repo(root / "proj-b")
        forge_a = proj_a / "forge.toml"
        forge_b = proj_b / "forge.toml"
        forge_a.write_text(
            'version = "v1.2.64"\n\n'
            '[slack]\n'
            'channel = "C1"\n'
            '[slack.bots]\n'
            'B1 = "U1"\n'
            'B_SHARED = "U2"\n',
            encoding="utf-8",
        )
        forge_b.write_text(
            'version = "v1.2.64"\n\n'
            '[slack]\n'
            'channel = "C200"\n'
            '[slack.bots]\n'
            'B1 = "U1"\n',
            encoding="utf-8",
        )
        slack_toml = _write_private_toml(
            xdg,
            'app_token = "xapp-hot-reload"\n'
            'bot_token = "xoxb-hot-reload"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n\n'
            '[bots]\n'
            'B1 = "U1"\n'
            'B_SHARED = "U1"\n\n'
            f'[projects.{json.dumps(str(proj_a))}]\n'
            'sessions = ["main"]\n\n'
            f'[projects.{json.dumps(str(proj_b))}]\n'
            'sessions = ["main"]\n',
        )
        env = _slack_env(
            home, xdg, fake_modules,
            extra={
                "FORGE_TEST_APP_TOKEN": "xapp-hot-reload",
                "FORGE_TEST_ACKS": str(acks),
                "FORGE_TEST_CLOSED": str(closed),
            },
        )
        listener = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "listen"],
            cwd=proj_a,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        wait_procs: list[subprocess.Popen[str]] = []
        stderr_lines: list[str] = []

        def _drain_stderr():
            assert listener.stderr is not None
            for line in listener.stderr:
                stderr_lines.append(line)

        err_thread = threading.Thread(target=_drain_stderr, daemon=True)
        err_thread.start()

        def _send_event(envelope_id: str, event_id: str, event: dict) -> None:
            assert listener.stdin is not None
            payload = {"team_id": "T1", "event_id": event_id, "event": event}
            listener.stdin.write(json.dumps({"envelope_id": envelope_id, "payload": payload}) + "\n")
            listener.stdin.flush()
            _wait_until(
                lambda: acks.exists() and envelope_id in acks.read_text(encoding="utf-8").splitlines(),
                timeout=5.0,
                message=f"listener did not ack {envelope_id}",
            )

        def _start_wait(cwd: Path, session: str) -> subprocess.Popen[str]:
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", session],
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            wait_procs.append(proc)
            assert proc.stderr is not None
            armed = proc.stderr.readline()
            assert f"Waiting for Slack messages on session {session}." in armed, armed
            return proc

        try:
            assert listener.stdout is not None
            assert listener.stdout.readline().strip() == "READY"
            initial_pid = listener.pid

            # 1. Conflicting bot ownership: proj_a forge.toml maps B_SHARED = "U2", private slack.toml overrides
            #    B_SHARED = "U1". A post claiming From U2 must be rejected; From U1 ui must wake main.
            w_override = _start_wait(proj_a, "main")
            _send_event("env-ov-1", "ev-ov-1", {
                "type": "message", "subtype": "bot_message", "bot_id": "B_SHARED",
                "channel": "C1", "ts": "1700000100.000050",
                "text": "<@U1>\nFrom U2 ui\n[ask] Repo bot owner should lose to private override",
            })
            assert w_override.poll() is None
            _send_event("env-ov-2", "ev-ov-2", {
                "type": "message", "subtype": "bot_message", "bot_id": "B_SHARED",
                "channel": "C1", "ts": "1700000100.000060",
                "text": "<@U1>\nFrom U1 ui\n[ask] Private bot override wins",
            })
            out_ov, _ = w_override.communicate(timeout=5)
            assert w_override.returncode == 0
            assert "Private bot override wins" in json.loads(out_ov)["text"]

            # 2. Edit ONLY proj_a's forge.toml to add B2 (U2) and alex (U3) — wakes proj_a on C1,
            #    but NEVER grants access on unrelated proj_b's channel C200.
            w_a1 = _start_wait(proj_a, "main")
            w_b1 = _start_wait(proj_b, "main")
            forge_a.write_text(
                'version = "v1.2.64"\n\n'
                '[slack]\n'
                'channel = "C1"\n'
                '[slack.bots]\n'
                'B1 = "U1"\n'
                'B2 = "U2"\n'
                '[slack.people]\n'
                'alex = "U3"\n',
                encoding="utf-8",
            )
            # Send B2 and U3 to proj_b's channel C200 first — must NOT wake proj_b.
            _send_event("env-scope-1", "ev-scope-1", {
                "type": "message", "subtype": "bot_message", "bot_id": "B2",
                "channel": "C200", "ts": "1700000100.000100",
                "text": "<@U1>\nFrom U2 main\n[ask] Cross-repo bot must be ignored",
            })
            _send_event("env-scope-2", "ev-scope-2", {
                "type": "message", "user": "U3",
                "channel": "C200", "ts": "1700000100.000110",
                "text": "<@U1> Cross-repo person must be ignored",
            })
            assert w_b1.poll() is None

            # Same B2 and U3 on proj_a's channel C1 wake proj_a.
            _send_event("env-3", "ev-3", {
                "type": "message", "subtype": "bot_message", "bot_id": "B2",
                "channel": "C1", "ts": "1700000100.000300",
                "text": "<@U1>\nFrom U2 main\n[ask] After forge.toml reload",
            })
            out1, _ = w_a1.communicate(timeout=5)
            assert w_a1.returncode == 0
            assert "After forge.toml reload" in json.loads(out1)["text"]

            w_a2 = _start_wait(proj_a, "main")
            _send_event("env-4", "ev-4", {
                "type": "message", "user": "U3",
                "channel": "C1", "ts": "1700000100.000400",
                "text": "<@U1> Hello from alex",
            })
            out2, _ = w_a2.communicate(timeout=5)
            assert w_a2.returncode == 0
            assert "Hello from alex" in json.loads(out2)["text"]
            assert w_b1.poll() is None

            # 3. Write an invalid edit (app_token in forge.toml) — listener warns, stays alive, keeps routing!
            w_a3 = _start_wait(proj_a, "main")
            forge_a.write_text(
                'version = "v1.2.64"\n\n'
                '[slack]\n'
                'app_token = "xapp-should-be-ignored"\n'
                'channel = "C1"\n',
                encoding="utf-8",
            )
            _wait_until(
                lambda: any("Ignoring invalid Slack config reload" in line for line in stderr_lines),
                timeout=5.0,
                message="listener did not warn on invalid forge.toml edit",
            )
            assert listener.poll() is None and listener.pid == initial_pid
            _send_event("env-5", "ev-5", {
                "type": "message", "subtype": "bot_message", "bot_id": "B2",
                "channel": "C1", "ts": "1700000100.000500",
                "text": "<@U1>\nFrom U2 main\n[ask] Still healthy after bad edit",
            })
            out3, _ = w_a3.communicate(timeout=5)
            assert w_a3.returncode == 0
            assert "Still healthy after bad edit" in json.loads(out3)["text"]

            # 4. Fix forge_a ONLY to switch channel to C2 and confirm it routes on C2 while slack.toml is untouched.
            forge_a.write_text(
                'version = "v1.2.64"\n\n'
                '[slack]\n'
                'channel = "C2"\n'
                '[slack.bots]\n'
                'B1 = "U1"\n'
                'B2 = "U2"\n',
                encoding="utf-8",
            )
            w_c2 = _start_wait(proj_a, "main")
            _send_event("env-c2", "ev-c2", {
                "type": "message", "user": "U1",
                "channel": "C2", "ts": "1700000100.000550",
                "text": "<@U1> Routed on C2 after forge.toml-only edit",
            })
            out_c2, _ = w_c2.communicate(timeout=5)
            assert w_c2.returncode == 0
            assert "Routed on C2 after forge.toml-only edit" in json.loads(out_c2)["text"]

            # 5. Now with forge.toml completely untouched and stable, edit ONLY private slack.toml to add
            #    session "ui" and private bot B_PRIV (U4), and prove live reload triggers independently.
            slack_toml.write_text(
                'app_token = "xapp-hot-reload"\n'
                'bot_token = "xoxb-hot-reload"\n'
                'team_id = "T1"\n'
                'user_id = "U1"\n\n'
                '[bots]\n'
                'B1 = "U1"\n'
                'B_PRIV = "U4"\n\n'
                f'[projects.{json.dumps(str(proj_a))}]\n'
                'sessions = ["main", "ui"]\n\n'
                f'[projects.{json.dumps(str(proj_b))}]\n'
                'sessions = ["main"]\n',
                encoding="utf-8",
            )
            slack_toml.chmod(0o600)

            status_after = _run_slack(proj_a, env, "status", "--json")
            assert status_after.returncode == 0, status_after.stderr
            report_after = json.loads(status_after.stdout)
            assert report_after["pid"] == initial_pid
            proj_a_status = next(p for p in report_after["projects"] if p["path"] == str(proj_a))
            assert proj_a_status["channel"] == "C2"
            assert proj_a_status["sessions"] == ["main", "ui"]

            w_ui = _start_wait(proj_a, "ui")
            _send_event("env-6", "ev-6", {
                "type": "message", "subtype": "bot_message", "bot_id": "B_PRIV",
                "channel": "C2", "ts": "1700000100.000600",
                "text": "<@U1> ui:\nFrom U4 main\n[ask] Private-only slack.toml reload works",
            })
            out_ui, _ = w_ui.communicate(timeout=5)
            assert w_ui.returncode == 0
            assert "Private-only slack.toml reload works" in json.loads(out_ui)["text"]
            assert listener.pid == initial_pid
        finally:
            for proc in wait_procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
            _stop_listener(listener, [err_thread])


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_4_hot_reload_invalidates_stale_checkout_subscriptions():
    """Hot-reload disconnects armed waiters and drops Codex bindings when a session's checkout ownership changes."""
    with tempfile.TemporaryDirectory(prefix="srr4-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        xdg = root / "config"
        acks = root / "acks.log"
        closed = root / "closed.flag"
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_SOCKET_MODE, encoding="utf-8")

        proj_a = _init_git_repo(root / "proj-old")
        proj_b = _init_git_repo(root / "proj-new")
        slack_toml = _write_private_toml(
            xdg,
            'app_token = "xapp-reassign"\n'
            'bot_token = "xoxb-reassign"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n\n'
            '[bots]\n'
            'B1 = "U1"\n\n'
            f'[projects.{json.dumps(str(proj_a))}]\n'
            'channel = "C1"\n'
            'alias = "alpha"\n'
            'sessions = ["main", "api"]\n\n'
            f'[projects.{json.dumps(str(proj_b))}]\n'
            'channel = "C2"\n'
            'alias = "beta"\n'
            'sessions = ["beta"]\n',
        )
        env = _slack_env(
            home, xdg, fake_modules,
            extra={
                "FORGE_TEST_APP_TOKEN": "xapp-reassign",
                "FORGE_TEST_ACKS": str(acks),
                "FORGE_TEST_CLOSED": str(closed),
            },
        )
        listener = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "listen"],
            cwd=proj_a,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        wait_procs: list[subprocess.Popen[str]] = []

        def _send_event(envelope_id: str, event_id: str, event: dict) -> None:
            assert listener.stdin is not None
            payload = {"team_id": "T1", "event_id": event_id, "event": event}
            listener.stdin.write(json.dumps({"envelope_id": envelope_id, "payload": payload}) + "\n")
            listener.stdin.flush()
            _wait_until(
                lambda: acks.exists() and envelope_id in acks.read_text(encoding="utf-8").splitlines(),
                timeout=5.0,
                message=f"listener did not ack {envelope_id}",
            )

        def _start_wait(cwd: Path, session: str) -> subprocess.Popen[str]:
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", session],
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            wait_procs.append(proc)
            assert proc.stderr is not None
            armed = proc.stderr.readline()
            assert f"Waiting for Slack messages on session {session}." in armed, armed
            return proc

        try:
            assert listener.stdout is not None
            assert listener.stdout.readline().strip() == "READY"
            initial_pid = listener.pid

            # Arm wait on (C1, main) and bind Codex on (C1, api) for proj_a.
            old_wait = _start_wait(proj_a, "main")
            bind_res = _run_slack(proj_a, env, "bind", "api", "--thread", UUID_API)
            assert bind_res.returncode == 0, bind_res.stderr

            # Reassign (C1, main) and (C1, api) from proj_a to proj_b while listener stays running.
            slack_toml.write_text(
                'app_token = "xapp-reassign"\n'
                'bot_token = "xoxb-reassign"\n'
                'team_id = "T1"\n'
                'user_id = "U1"\n\n'
                '[bots]\n'
                'B1 = "U1"\n\n'
                f'[projects.{json.dumps(str(proj_a))}]\n'
                'channel = "C2"\n'
                'alias = "alpha"\n'
                'sessions = ["alpha"]\n\n'
                f'[projects.{json.dumps(str(proj_b))}]\n'
                'channel = "C1"\n'
                'alias = "beta"\n'
                'sessions = ["main", "api"]\n',
                encoding="utf-8",
            )
            slack_toml.chmod(0o600)

            # Previously armed proj_a wait must be disconnected without receiving any message.
            old_out, _ = old_wait.communicate(timeout=5)
            assert old_wait.returncode != 0
            assert old_out == ""

            # Previously persisted proj_a Codex binding on (C1, api) must be invalidated too.
            status_res = _run_slack(proj_b, env, "status", "--json")
            assert status_res.returncode == 0, status_res.stderr
            report = json.loads(status_res.stdout)
            assert report["pid"] == initial_pid
            api_status = next(s for s in report["sessions"] if s["channel"] == "C1" and s["session"] == "api")
            assert api_status["mode"] == "unarmed"

            # New owner proj_b can arm (C1, main) and receive messages exclusively.
            new_wait = _start_wait(proj_b, "main")
            _send_event("env-new-owner", "ev-new-owner", {
                "type": "message", "user": "U1",
                "channel": "C1", "ts": "1700000200.000100",
                "text": "<@U1> Delivered only to proj_b",
            })
            new_out, _ = new_wait.communicate(timeout=5)
            assert new_wait.returncode == 0
            assert "Delivered only to proj_b" in json.loads(new_out)["text"]
            assert listener.pid == initial_pid
        finally:
            for proc in wait_procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
            _stop_listener(listener, [])
