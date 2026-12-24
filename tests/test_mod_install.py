"""Real Claude installation from an isolated, local tagged marketplace.

The stub command tests own failure handling and argv. This independently detects
an install Claude rejects, a failed reload or a pane that cannot read either
current or old Forge. Claude's real CLI decides installation and rendering;
the fixture supplies no install receipt, enabled setting or Forge command result.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

import pytest

from conftest import ROOT, _install, patient
from test_setup import _on_a_branch_with_forge_toml

REAL_CLAUDE = shutil.which("claude")


def real_claude_sync_installs_from_local_release_tag(repo, tmp_path, monkeypatch):
    if not REAL_CLAUDE:
        pytest.skip("Real Claude Code is not installed; the plugin CI job installs its pinned version.")
    _on_a_branch_with_forge_toml(repo)
    # Adapter generation is a separate pinned concern. Prepare it before the
    # session so sync's creation of project settings cannot restart the user's
    # settings watcher during its real plugin installation.
    assert repo.forge("sync").returncode == 0
    _install(repo.bin, "claude", f'''#!{sys.executable}
import os, sys
os.execv({json.dumps(REAL_CLAUDE)}, [{json.dumps(REAL_CLAUDE)}, *sys.argv[1:]])
''')
    home = tmp_path / "isolated-home"
    patient(lambda: home.mkdir())
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    scratch = home / "tmp"
    patient(lambda: scratch.mkdir())
    for name in ("TMPDIR", "TMP", "TEMP", "XDG_CACHE_HOME"):
        monkeypatch.setenv(name, str(scratch))
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "")
    # A parent Claude session can inject its own inline plugin even with an
    # isolated home. Keep security configuration; discard only parent identity,
    # messaging and plugin paths so these sessions load their actual install.
    for name in (
        "CLAUDECODE", "CLAUDE_PID", "CLAUDE_CODE_BRIDGE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
        "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH", "CLAUDE_CODE_MESSAGING_SOCKET",
        "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_PLUGIN_DIRS", "CLAUDE_CODE_SESSION_ATTENDED",
        "CLAUDE_CODE_SESSION_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    # No authentication or host settings: installation itself needs no model.
    for name in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    version = re.search(r'__version__ = "([^"]+)"', (ROOT / "src/forge/__init__.py").read_text("utf-8"))[1]
    release = tmp_path / "local release with spaces"
    patient(lambda: release.mkdir())
    # The earlier release published the same mod as symphony-forge; the new tag is this checkout's mod.
    patient(lambda: shutil.copytree(ROOT / "src/forge/mod", release / "src/forge/mod"))
    plugin_json = release / "src/forge/mod/.claude-plugin/plugin.json"
    named = plugin_json.read_text("utf-8")
    plugin_json.write_text(named.replace('"name": "symphonyforge"', '"name": "symphony-forge"')
                           .replace(f'"version": "{version}"', '"version": "1.2.55"'), encoding="utf-8")
    repo.git("init", "-q", "-b", "main", str(release))
    repo.git("add", "-A", cwd=release)
    repo.git("commit", "-q", "-m", "Earlier mod release", cwd=release)
    repo.git("tag", "v1.2.55", cwd=release)
    plugin_json.write_text(named, encoding="utf-8")
    repo.git("commit", "-q", "-am", "Local mod release", cwd=release)
    repo.git("tag", "v" + version, cwd=release)
    # Forge's public marketplace address resolves to a local Git repo, so real Claude registers
    # the same GitHub source as a client machine, with no network.
    market = tmp_path / "marketplace"
    patient(lambda: (market / ".claude-plugin").mkdir(parents=True))
    addresses = (
        "https://github.com/knacklabs/symphonyforge.git",
        "git@github.com:knacklabs/symphonyforge.git",
        "https://github.com/vrknetha/symphony-forge.git",
        "git@github.com:vrknetha/symphony-forge.git",
    )
    monkeypatch.setenv("GIT_CONFIG_COUNT", str(len(addresses)))
    for number, address in enumerate(addresses):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{number}", f"url.{market.as_uri()}.insteadOf")
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{number}", address)
    manifest = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text("utf-8"))
    # Keep the shipped version/path/ref; only replace the remote transport so
    # real Claude installs this checkout's own mod files without the network.
    manifest["plugins"][0]["source"]["url"] = release.as_uri()
    earlier = json.loads(json.dumps(manifest))
    earlier["name"] = earlier["plugins"][0]["name"] = "symphony-forge"
    earlier["plugins"][0]["source"]["ref"] = "v1.2.55"
    (market / ".claude-plugin/marketplace.json").write_text(json.dumps(earlier), encoding="utf-8")
    repo.git("init", "-q", "-b", "main", str(market))
    repo.git("add", "-A", cwd=market)
    repo.git("commit", "-q", "-m", "Earlier marketplace", cwd=market)

    def claude(*args):
        result = subprocess.run([REAL_CLAUDE, *args], cwd=repo.path, env=os.environ.copy(),
                                capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def plugins():
        # Newer Claude Code also lists its own built-in plugins.
        return [row for row in json.loads(claude("plugin", "list", "--json"))
                if not row["id"].endswith("@builtin")]

    # The machine has Forge's earlier symphony-forge@symphony-forge from the GitHub shorthand.
    # The catalog then moves to the new name, as main does before the release. The user settings
    # start empty, before the old install, so sync meets the declarations real Claude wrote for it.
    patient(lambda: (home / ".claude").mkdir())
    (home / ".claude/settings.json").write_text("{}", encoding="utf-8")
    claude("plugin", "marketplace", "add", "vrknetha/symphony-forge")
    assert [(row["name"], row.get("repo")) for row in json.loads(claude("plugin", "marketplace", "list", "--json"))] == [
        ("symphony-forge", "vrknetha/symphony-forge")]
    claude("plugin", "install", "symphony-forge@symphony-forge", "--scope", "user")
    assert [row["id"] for row in plugins()] == ["symphony-forge@symphony-forge"]
    # Until the next release tag, the renamed catalog still delivers the previous release, whose
    # files name the plugin symphony-forge. Sync installs it but keeps the old plugin and warns.
    interval = json.loads(json.dumps(manifest))
    interval["plugins"][0]["version"] = "1.2.55"
    interval["plugins"][0]["source"]["ref"] = "v1.2.55"
    (market / ".claude-plugin/marketplace.json").write_text(json.dumps(interval), encoding="utf-8")
    repo.git("commit", "-q", "-am", "Rename the catalog before the release tag", cwd=market)
    early = repo.forge("sync")
    assert early.returncode == 0, early.stdout + early.stderr
    assert "still carry the old name symphony-forge" in early.stderr, early.stdout + early.stderr
    assert sorted(row["id"] for row in plugins()) == ["symphony-forge@symphony-forge", "symphonyforge@symphonyforge"]
    (market / ".claude-plugin/marketplace.json").write_text(json.dumps(manifest), encoding="utf-8")
    repo.git("commit", "-q", "-am", "Rename the marketplace", cwd=market)
    current_path = os.environ["PATH"]

    def install():
        # The session is already running without the mod. Sync changes only the
        # user install; /reload-plugins must make it live in the native pane.
        with monkeypatch.context() as local:
            local.setenv("PATH", current_path)
            synced = repo.forge("sync")
        assert synced.returncode == 0, synced.stdout + synced.stderr
        assert "Warning:" not in synced.stdout + synced.stderr
        installed = plugins()
        assert [row["id"] for row in installed] == ["symphonyforge@symphonyforge"], installed
        entry = installed[0]
        assert entry["scope"] == "user" and entry["enabled"] is True
        assert entry["version"] == version
        claude("plugin", "validate", "--strict", entry["installPath"])
        names = [row["name"] for row in json.loads(claude("plugin", "marketplace", "list", "--json"))]
        assert names == ["symphonyforge"], names
        # Neither the old enablement nor the old marketplace declaration is left in user settings.
        settings = json.loads((home / ".claude/settings.json").read_text("utf-8"))
        assert "symphony-forge@symphony-forge" not in settings.get("enabledPlugins", {}), settings
        assert "symphony-forge" not in settings.get("extraKnownMarketplaces", {}), settings

    _reload_and_open_installed_mod(repo.path, home, "Nothing is running.", install)
    claude("plugin", "uninstall", "symphonyforge@symphonyforge", "--scope", "user")
    assert not plugins()
    old_bin = tmp_path / "old-bin"
    patient(lambda: old_bin.mkdir())
    _old_forge(old_bin, tmp_path, "forge")
    old_repo = tmp_path / "old repo with spaces"
    patient(lambda: old_repo.mkdir())
    repo.git("init", "-q", "-b", "main", str(old_repo))
    monkeypatch.setenv("PATH", f"{old_bin}{os.pathsep}{current_path}")
    _reload_and_open_installed_mod(old_repo, home, "Forge command failed.", install)


def _reload_and_open_installed_mod(folder, home, expected, install):
    if os.name == "nt":
        pytest.skip("The real interactive PTY lifecycle runs in the pinned Linux plugin job; Windows command transport has separate coverage.")
    import pty
    import select
    import signal
    import struct
    import termios
    import fcntl

    # Ordinary isolated client preferences bypass onboarding, not mod loading.
    (home / ".claude/.claude.json").write_text(json.dumps({
        "hasCompletedOnboarding": True, "lastOnboardingVersion": "2.1.291", "theme": "dark",
        "projects": {str(folder): {"hasTrustDialogAccepted": True, "hasCompletedProjectOnboarding": True}},
    }), encoding="utf-8")
    environment = os.environ.copy()
    environment.update(TERM="xterm-256color", ANTHROPIC_API_KEY="offline-test-key",
                       CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 180, 0, 0))
    process = subprocess.Popen([REAL_CLAUDE, "--setting-sources", "user", "--ax-screen-reader",
                                "--debug-file", "/dev/stderr"], cwd=folder,
                               env=environment, stdin=slave, stdout=slave, stderr=slave,
                               start_new_session=True)
    os.close(slave)
    output = ""

    def until(pattern):
        nonlocal output
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if re.search(pattern, output, re.I) or re.search(pattern, re.sub(r"\s+", "", output), re.I):
                return
            if process.poll() is not None:
                break
            ready, _, _ = select.select([master], [], [], max(0, deadline - time.monotonic()))
            if ready:
                try:
                    chunk = os.read(master, 65536).decode("utf-8", errors="replace")
                except OSError:
                    break
                output += re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", chunk)
        raise AssertionError(f"Claude did not show {pattern!r}: {output[-6000:]}")

    try:
        until("DoyouwanttousethisAPIkey\\?")
        os.write(master, b"y\r")
        until("Notloggedin|APIUsageBilling")
        until("effort:medium.*?/effort")
        until("Watching for changes in setting files.*" + re.escape(str(home / ".claude/settings.json")))
        assert all(text not in output for text in ("Nothing is running.", "Forge did not answer.", "Forge command failed."))
        output = ""
        install()
        # Claude debounces its settings watcher. Wait for the real running
        # client to acknowledge this external write before asking it to reload.
        until("Detected change to " + re.escape(str(home / ".claude/settings.json")))
        output = ""
        os.write(master, b"/reload-plugins")
        until("/reload-plugins")
        output = ""
        os.write(master, b"\r")
        until(r"reload(?:ed|ing).*plugin|plugin.*reload(?:ed|ing)")
        # The person types /forge; the wide terminal then draws the pane itself.
        output = ""
        os.write(master, b"/forge")
        until("/forge")
        output = ""
        os.write(master, b"\r")
        # "Opened the Forge pane." is the reply only when Claude Code placed the pane; the text
        # fallback has the same lines but not this one. Both must show.
        until(re.escape("OpenedtheForgepane."))
        until(re.escape(re.sub(r"\s+", "", expected)))
    finally:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        if process.poll() is None:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)
        os.close(master)


def _old_forge(bin_dir, tmp_path, command):
    old = tmp_path / "old-forge"
    patient(lambda: shutil.copytree(ROOT / "tests/fixtures/forge-v1.2.2", old))
    patient(lambda: (old / "src/forge/cli-py.txt").rename(old / "src/forge/cli.py"))
    _install(bin_dir, command, f'''#!{sys.executable}
import sys
sys.path.insert(0, {json.dumps(str(old / 'src'))})
from forge.cli import main
sys.exit(main())
''')
