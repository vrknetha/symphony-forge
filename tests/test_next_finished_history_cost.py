"""Plain next keeps its queue as released fix history grows."""
import json
import shutil
import sys

import pytest

from conftest import _install
from test_machine_views_recent_finished_items import client, finished_fix, landed

STORY = "FORGE-PRUNE-1"
OLD = "2026-10-01T12:00:00+00:00"
NOW = "2026-11-16T12:00:00+00:00"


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
        before = len(gh.calls("pr", "list", "--state", "merged"))
        result = repo.forge("next")
        assert result.returncode == 0, result.stderr
        calls = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
        assert not any(call[:1] == ["diff"] and any(
            arg.endswith(retained_tip) for arg in call) for call in calls)
        requests = gh.calls("pr", "list", "--state", "merged")[before:]
        return result.stdout, calls, requests

    small, small_calls, small_lists = queue()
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
    archived_merge = repo.git("rev-parse", "HEAD")
    repo.git("push", "-q", "origin", "main")
    repo.git("tag", "v1.0.1")
    archived_blobs = {line.split()[2] for line in repo.git(
        "ls-tree", "-r", "HEAD", ".factory/fixes").splitlines() if "archive-" in line}
    start_tags = [f"forge-start/fix/archive-{n}" for n in range(20)]
    for tag in start_tags:
        repo.git("tag", "-a", tag, "archive", "-m", "Start the archived fix")
    tag_objects = set(repo.git("rev-parse", *start_tags).splitlines())
    grown, grown_calls, grown_lists = queue()
    assert "The fix active-peer" in small
    assert "retained-peer" not in small
    assert grown == small
    assert "How the factory is doing:" in grown
    assert 0 < sum(call[0] == "blob" for call in small_calls)
    assert sum(call[0] == "blob" for call in grown_calls) <= sum(call[0] == "blob" for call in small_calls)
    for call in grown_calls:
        if call[0] in ("blob", "cat-file", "show"):
            assert archived_blobs.isdisjoint(call) and tag_objects.isdisjoint(call) and archived_merge not in call, call
            assert not any("archive-" in arg for arg in call), call
        if call[0] == "log":
            assert not any("archive-" in arg for arg in call), call
            assert not (any("%B" in arg or "%b" in arg for arg in call)
                        and (archived_merge in call or any(".factory/fixes" in arg for arg in call))), call
        if call[0] in ("for-each-ref", "tag") and (
                all(arg.startswith("-") for arg in call[1:])
                or any("forge-start" in arg or arg.rstrip("/*") in ("refs", "refs/tags") for arg in call[1:])):
            assert not any("%(contents" in arg or "%(body" in arg for arg in call), call
    for requests in (small_lists, grown_lists):
        weeks = [arg for call in requests for arg in call if arg.startswith("merged:")]
        assert len(weeks) == len(set(weeks)) == 7, "The numbers made a second weekly GitHub read"
        assert all("body" not in call[call.index("--json") + 1].split(",") for call in requests)

    landed(repo, monkeypatch, OLD, {".factory/fixes/unreleased.json": finished_fix("unreleased")})
    unreleased, _, _ = queue()
    assert "Merged and waiting for a release: Finished fix unreleased." in unreleased
