"""Exercise idea notices at the runner and release hook boundaries."""
import os
import sys

import pytest

from conftest import GH_STUB, _install
from test_close import env  # noqa: F401
from test_idea_list import _commit, _merged_part, _publish_default, _story, _write
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    TWO_PART_PLAN, _approve, _install_multi_gh, _runner_exited, _runner_lock, _runner_log,
    _setup_two_part_story, _wait_for, runner_cleanup,  # noqa: F401
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices
from test_testplace_fullrun import _set_status

STORY = "FORGE-IDEATRACK-1"
pytestmark = pytest.mark.platform


def test_4_runner_retries_and_sends_one_stale_notice_per_day(land, tmp_path, monkeypatch, claude_payload):
    repo = land.repo
    _agent(land)
    _install_multi_gh(land, tmp_path)
    notice_log = _install_notifier(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_NOW", "2026-11-30T12:00:00+00:00")
    for slug, title, date in [
        ("old-fix", "Old fix", "2026-11-20T12:00:00+00:00"),
        ("fresh-fix", "Fresh fix", "2026-11-30T12:00:00+00:00"),
    ]:
        repo.git("switch", "-q", "-c", f"fix/{slug}")
        _write(repo, repo.path, f".factory/fixes/{slug}.json", f'{{"why": "{title}"}}')
        _commit(repo, repo.path, title, when=date)
        repo.git("switch", "-q", "main")

    roadmap = repo.path / "plans/roadmap.json"
    valid = '{"items": []}'
    roadmap.write_text('{"items": [{}]}', encoding="utf-8")
    _commit(repo, repo.path, "Break the roadmap record")
    _publish_default(repo, repo.path)
    stamp = repo.path / ".git/forge/idea-notice"

    def wake():
        _runner_lock(tmp_path).unlink(missing_ok=True)
        done = repo.forge("lanes")
        assert done.returncode == 0, done.stderr
        _wait_for(lambda: _runner_exited(tmp_path), timeout=60, detail=lambda: _runner_log(land))

    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    wake()
    assert "idea notice failed:" in _runner_log(land)
    assert not stamp.exists()

    roadmap.write_text(valid, encoding="utf-8")
    _commit(repo, repo.path, "Repair the roadmap record")
    _publish_default(repo, repo.path)
    with monkeypatch.context() as approval:
        approval.setenv("FORGE_NO_RUNNER", "1")
        for var in ("FORGE_NOW", "GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"):
            approval.setenv(var, "2026-11-26T12:00:00+00:00")
        folder = _setup_two_part_story(land)
        _approve(land, folder, TWO_PART_PLAN, claude_payload, approval)
    wake()

    message = "2 items have not moved for 3 days: Old fix, Two-part story."
    assert _runner_log(land).count(message) == 1, _runner_log(land)
    assert (repo.bin / "merged-task-SHOP-1-TWO").exists(), _runner_log(land)

    def notices():
        return [args[-1] for args in _notices(notice_log) if "Forge ideas" in args[-2]]

    if os.name != "nt":
        assert len(notices()) == 1 and message in notices()[0]
    wake()
    assert _runner_log(land).count("not moved for 3 days:") == 1
    if os.name != "nt":
        assert len(notices()) == 1

    stamp.write_text("2026-11-29\n", encoding="utf-8")
    wake()
    assert _runner_log(land).count("not moved for 3 days:") == 2
    if os.name != "nt":
        assert len(notices()) == 2 and "Old fix" in notices()[1] and "Fresh fix" not in notices()[1]


def test_5_release_push_lists_open_and_shipping_ideas_and_warns_on_unreadable_list(repo, gh):
    top = repo.path
    version = repo.forge("--version").stdout.split()[-1]
    _write(repo, top, "forge.toml", f'version = "{version}"\n')
    _write(repo, top, ".factory/fixes/before-tag.json", '{"why": "Fix from the previous release"}')
    _commit(repo, top, "Prepare client repo")
    repo.git("tag", "v1.0.0")
    _story(repo, top, "PARTIAL-1", "Partly merged story", ("ONE", "TWO"))
    _story(repo, top, "HELD-1", "Held story", ("ONE",), status="dropped", drop_later=True)
    _merged_part(repo, top, "PARTIAL-1", "ONE")
    _write(repo, top, "plans/roadmap.json", '{"items": [{"key": "LATER-1", "title": "Roadmap idea"}]}')
    _write(repo, top, ".factory/fixes/after-tag.json", '{"why": "Fix merged since the last release"}')
    _commit(repo, top, "Merge work for the release")
    _publish_default(repo, top)
    _set_status(gh, repo.git("rev-parse", "HEAD"), "success")
    repo.git("tag", "-a", "v1.1.0", "-m", "Release")
    _write(repo, top, "plans/roadmap.json", '{"items": [{"key": "DIRTY-1", "title": "Uncommitted idea"}]}')

    def push(tag):
        sha = repo.git("rev-parse", tag)
        return repo.forge("hook", "pre-push", input=f"refs/tags/{tag} {sha} refs/tags/{tag} {'0' * 40}\n")

    accepted = push("v1.1.0")
    assert accepted.returncode == 0, accepted.stderr
    opened, shipped = accepted.stderr.split("Ships in v1.1.0:")
    for line in ("Open ideas at v1.1.0:", "Partly merged story is in progress.",
                 "Held story is held.", "Roadmap idea is on the roadmap, not started."):
        assert line in opened, opened
    assert "Uncommitted idea" not in opened
    assert "Fix from the previous release" not in accepted.stderr
    fix = "Fix merged since the last release"
    assert fix in shipped and fix not in opened

    # Break the ref after the existing fetch gate has read the refs.
    broken = top / ".git/refs/tags/v1.0.1"
    shebang, script = GH_STUB.format(python=sys.executable).split("\n", 1)
    _install(repo.bin, "gh", shebang + "\nfrom pathlib import Path\n"
             f"Path({broken.as_posix()!r}).write_text('broken\\n', encoding='utf-8')\n" + script)
    warned = push("v1.1.0")
    broken.unlink()
    _install(repo.bin, "gh", GH_STUB.format(python=sys.executable))
    assert warned.returncode == 0, warned.stderr
    assert "Warning: the open idea list could not be read" in warned.stdout + warned.stderr
    assert "The release goes ahead." in warned.stdout + warned.stderr

    # The previous tag is on main, but its commit has no full-run proof.
    _set_status(gh, repo.git("rev-parse", "v1.0.0"), None)
    refused = push("v1.0.0")
    assert refused.returncode != 0
    assert "The release commit has no green full test run." in refused.stderr
