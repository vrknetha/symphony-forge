"""Plain next keeps its queue as released fix history grows."""
import json
import shutil
import sys

import pytest

from conftest import _install
from test_machine_views_recent_finished_items import client, finished_fix, landed

STORY = "FORGE-PRUNE-1"
OLD = "2026-10-01T12:00:00+00:00"
NOW = "2026-11-10T12:00:00+00:00"


@pytest.mark.platform
def test_2_next_skips_released_fix_bodies_and_landed_migration_peers(repo, gh, monkeypatch):
    client(repo, gh, "new")
    monkeypatch.setenv("FORGE_NOW", NOW)
    base = repo.git("rev-parse", "HEAD")
    migration = "app/migrations/001_create.sql"
    peer = ".factory/fixes/retained-peer.json"
    repo.git("switch", "-qc", "fix/retained-peer")
    repo.write(peer, json.dumps(finished_fix("retained-peer")))
    repo.write(migration, "-- creates a table\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Prepare the migration")
    repo.git("push", "-q", "origin", "fix/retained-peer")
    retained_tip = repo.git("rev-parse", "HEAD")
    repo.git("switch", "-q", "main")
    landed(repo, monkeypatch, OLD, {peer: finished_fix("retained-peer"), migration: "-- creates a table\n"})
    repo.git("tag", "v1.0.0")
    repo.git("switch", "-qc", "fix/active-peer", base)
    repo.write(".factory/fixes/active-peer.json", json.dumps(finished_fix("active-peer")))
    repo.write("app/migrations/001_add.sql", "-- adds a table\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Prepare another migration")
    repo.git("push", "-q", "origin", "fix/active-peer")
    repo.git("switch", "-q", "main")

    real_git = shutil.which("git")
    log = repo.bin / "git-requests.jsonl"
    _install(repo.bin, "git", f'''#!{sys.executable}
import json, subprocess, sys
from pathlib import Path
from json_log import append_json

log = Path({json.dumps(log.as_posix())})
args = sys.argv[1:]
append_json(log, args)
command = [{json.dumps(real_git)}, *args]
if args == ["cat-file", "--batch"]:
    with subprocess.Popen(command, stdin=subprocess.PIPE) as git:
        for line in sys.stdin.buffer:
            append_json(log, ["blob", line.decode().strip()])
            git.stdin.write(line)
            git.stdin.flush()
        git.stdin.close()
        sys.exit(git.wait())
sys.exit(subprocess.run(command).returncode)
''')

    def queue():
        log.unlink(missing_ok=True)
        result = repo.forge("next")
        assert result.returncode == 0, result.stderr
        calls = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
        assert not any(call[:1] == ["diff"] and any(
            arg.endswith(retained_tip) for arg in call) for call in calls)
        return result.stdout, [call[1] for call in calls if call[:1] == ["blob"]]

    small, small_requests = queue()
    repo.git("switch", "-qc", "archive")
    for number in range(20):
        slug = f"archive-{number}"
        repo.write(f".factory/fixes/{slug}.json", json.dumps(finished_fix(slug)))
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Prepare the finished records")
    repo.git("switch", "-q", "main")
    with monkeypatch.context() as old:
        old.setenv("GIT_COMMITTER_DATE", OLD)
        repo.git("merge", "--no-ff", "-qm", "Merge the finished records", "archive")
    repo.git("push", "-q", "origin", "main")
    repo.git("tag", "v1.0.1")
    grown, grown_requests = queue()
    assert "The fix active-peer" in small
    assert "retained-peer" not in small
    assert grown == small
    assert 0 < len(small_requests)
    assert len(grown_requests) <= len(small_requests), "Released fix history added blob requests"

    landed(repo, monkeypatch, OLD, {".factory/fixes/unreleased.json": finished_fix("unreleased")})
    unreleased, _ = queue()
    assert "Merged and waiting for a release: Finished fix unreleased." in unreleased
