import json
import os
import subprocess

import pytest

from test_setup import _fresh_client


STORY = "FORGE-CLI-OFFLINE-1"


@pytest.fixture
def client(repo, gh, tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    repo.path, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    return repo


@pytest.mark.platform
def test_2_offline_reports_saved_status_without_github_or_waking(client, gh, tmp_path, monkeypatch):
    started = client.forge("fix", "start", "Repair the page", "--done", "The page works",
                           "--kind", "mechanical", "--slug", "page")
    assert started.returncode == 0, started.stdout + started.stderr
    stopped = client.forge("stop", "page")
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    tree = client.path.with_name(f"{client.path.name}-fix-page")

    # Every gh call is recorded and fails. Git can use only local files.
    gh.log.unlink(missing_ok=True)
    gh.respond(exit=1, stderr="Network unavailable")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    config = tmp_path / "offline-config"
    monkeypatch.setenv("APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME", str(config))

    linked = client.forge("next", "--offline", cwd=tree)
    assert linked.returncode == 0, linked.stderr
    assert "Offline status\nRunner is stopped." in linked.stdout
    assert "You stopped this item.\nNext: forge land page" in linked.stdout
    assert not (config / "forge").exists(), "Offline status registered the repo or tried to start the runner"

    client.git("update-ref", "refs/remotes/origin/main", "refs/heads/fix/page")
    pid = os.getpid()
    if os.name == "nt":
        started_at = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {pid}).StartTime.ToFileTimeUtc()"],
            text=True, timeout=10).strip()
    else:
        started_at = "UTC " + " ".join(subprocess.check_output(
            ["ps", "-o", "lstart=", "-p", str(pid)], text=True, timeout=10,
            env={**os.environ, "TZ": "UTC", "LC_ALL": "C"}).split())
    record = config / "forge" / "runner.json"
    record.parent.mkdir(parents=True)
    for pause, status in (({}, "running"), ({"paused": []}, "paused")):
        record.write_text(json.dumps({"pid": pid, "started": started_at, "command": "pytest", **pause}),
                          encoding="utf-8")
        report = client.forge("next", "--offline")
        assert report.returncode == 0, report.stderr
        assert report.stdout.splitlines() == ["Offline status", f"Runner is {status}.", "No open stops."]

    refused = client.forge("next", "--offline", "--wait")
    assert refused.returncode != 0
    assert "--offline" in refused.stderr and "--wait" in refused.stderr
    assert set(record.parent.iterdir()) == {record}
    assert gh.calls() == []


def test_4_init_ships_offline_guidance_in_both_guides(client):
    for family in ("claude", "codex"):
        guide = (client.path / f".{family}/skills/forge/SKILL.md").read_text(encoding="utf-8")
        assert "Use `forge next --offline` for local runner status and saved owner stops." in guide
        assert "Use plain `forge next` for current GitHub status." in guide
