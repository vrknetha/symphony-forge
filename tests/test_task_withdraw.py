"""Withdrawing a started task saves its work and releases its claim."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_close import env  # noqa: F401 # pytest discovers the imported fixture.
from test_fix_new_repos_get_claude_as_their_worker_by import _new_repo
from test_land import land  # noqa: F401 # pytest discovers the imported fixture.
from test_runner_moves_approved_work_to_merge import (
    OVERLAP_ONE,
    TWO_PART_PLAN,
    _approve,
    _human_merge,
    _setup_two_part_story,
)
from test_task import story as make_approved_story

STORY = "FORGE-PARTWITHDRAW-1"
INDEPENDENT_PARTS_PLAN = TWO_PART_PLAN.replace(
    "| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |",
    "| TWO | Second part | Second change | 2 | `two.txt` | none | | no | |",
)
ONE_WAITS_FOR_TWO = INDEPENDENT_PARTS_PLAN.replace(
    "| ONE | First part | First change | 1 | `one.txt` | none | | no | |",
    "| ONE | First part | First change | 1 | `one.txt` | none | TWO | no | |",
)


def _saved_ref(result) -> str:
    line = next(line for line in result.stdout.splitlines() if line.startswith("Saved work as "))
    return line.removeprefix("Saved work as ").removesuffix(".")


def _has_remote_branch(repo, branch: str) -> bool:
    return bool(repo.git("ls-remote", "--heads", "origin", f"refs/heads/{branch}"))


def _started_path(result, item: str) -> Path:
    line = next(line for line in result.stdout.splitlines() if line.startswith(f"Started {item} "))
    return Path(line.rsplit(" in ", 1)[1])


@pytest.mark.platform
def test_1_withdraw_saves_local_work_then_removes_the_part(repo, gh, tmp_path):
    client = _new_repo(repo, gh, tmp_path)
    initialized = repo.forge("init", "--actions", "yes", cwd=client)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    client_repo = repo.at(client)
    gh.respond("pr", "list", stdout="[]")
    for host in (".claude", ".codex"):
        guide = client / host / "skills/forge/SKILL.md"
        assert "forge task withdraw" in guide.read_text(encoding="utf-8"), guide

    make_approved_story(client_repo, doc=TWO_PART_PLAN, approved=TWO_PART_PLAN, key=STORY)
    branch = f"task/{STORY}-ONE"
    unstarted_branch = f"task/{STORY}-TWO"
    unstarted_path = client.parent / f"{client.name}-{STORY}-TWO"
    main_before = client_repo.git("rev-parse", "HEAD")
    never_started = client_repo.forge("task", "withdraw", f"{STORY}/TWO", cwd=client)
    assert never_started.returncode == 1, never_started.stdout + never_started.stderr
    assert "has not started" in never_started.stderr
    assert client_repo.git("branch", "--list", unstarted_branch) == ""
    assert not _has_remote_branch(client_repo, unstarted_branch)
    assert not unstarted_path.exists()
    assert client_repo.git("rev-parse", "HEAD") == main_before
    assert client_repo.git("status", "--porcelain") == ""

    started = client_repo.forge("task", "start", f"{STORY}/ONE", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    part = _started_path(started, f"{STORY}/ONE")
    part_repo = client_repo.at(part)
    # A real close holds the worktree lease while it talks to GitHub. Keep it in
    # that command while withdrawal tries to remove the same worktree.
    paused = client_repo.bin / "withdraw-close-paused"
    release = client_repo.bin / "withdraw-release-close"
    gh_stub = client_repo.bin / "gh"
    marker = "args = sys.argv[1:]"
    pause_close = f'''{marker}
import os, time
if os.environ.get("PAUSE_WITHDRAW_CLOSE") and args[:4] == ["pr", "list", "--head", {branch!r}]:
    os.chdir(here)
    (here / {paused.name!r}).touch()
    release = here / {release.name!r}
    deadline = time.monotonic() + 120
    while not release.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    sys.exit("Released close for withdrawal test" if release.exists() else "Timed out waiting to release close")
'''
    original_gh = gh_stub.read_text(encoding="utf-8")
    gh_stub.write_text(original_gh.replace(marker, pause_close, 1), encoding="utf-8")
    close = subprocess.Popen(
        [sys.executable, str(client_repo.bin / "forge"), "close", f"{STORY}/ONE"],
        cwd=client,
        env={**os.environ, "PAUSE_WITHDRAW_CLOSE": "1"},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
    )
    try:
        deadline = time.monotonic() + 30
        while close.poll() is None and not paused.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert paused.exists(), close.stdout.read() if close.poll() is not None else "close did not pause"
        assert close.poll() is None
        held_head = part_repo.git("rev-parse", "HEAD")
        held_status = part_repo.git("status", "--porcelain", "--untracked-files=all")
        held = client_repo.forge("task", "withdraw", f"{STORY}/ONE", cwd=client)
        assert held.returncode == 1, held.stdout + held.stderr
        assert f"A Forge run on this machine holds {STORY}/ONE." in held.stderr
        assert f"forge stop {STORY}/ONE" in held.stderr
        assert part.exists()
        assert part_repo.git("branch", "--show-current") == branch
        assert part_repo.git("rev-parse", "HEAD") == held_head
        assert part_repo.git("status", "--porcelain", "--untracked-files=all") == held_status
        assert _has_remote_branch(client_repo, branch)
    finally:
        release.touch()
        try:
            output, _ = close.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            close.kill()
            close.communicate()
            raise
    assert "Released close for withdrawal test" in output, output

    start_tags = tuple(f"refs/tags/forge-{kind}/{branch}" for kind in ("start", "plan"))
    # Starting directly from the approved plan does not need a plan tag.
    # Add one to exercise withdrawal of a part that has both tags.
    client_repo.git("update-ref", start_tags[1], f"story/{STORY}")
    client_repo.git("push", "-q", "origin", start_tags[1])
    for tag in start_tags:
        assert client_repo.git("rev-parse", "--verify", tag)
        assert client_repo.git("ls-remote", "--tags", "origin", tag)
    part_repo.write("committed.txt", "kept from the local commit\n")
    part_repo.git("add", "committed.txt")
    part_repo.git("commit", "-q", "-m", "Save local work")
    local_commit = part_repo.git("rev-parse", "HEAD")
    plan_path = f"plans/{STORY}.md"
    plan_before = part_repo.git("show", f"HEAD:{plan_path}")
    plan_after = plan_before + "\nLocal uncommitted edit.\n"
    part_repo.write(plan_path, plan_after)
    part_repo.write("untracked.txt", "kept from the untracked file\n")
    local_tip = part_repo.git("rev-parse", "HEAD")
    dirty_before = part_repo.git("status", "--porcelain", "--untracked-files=all")

    peer = tmp_path / "withdraw-remote-peer"
    remote = client_repo.git("remote", "get-url", "origin")
    repo.git("clone", "-q", remote, str(peer), cwd=client)
    peer_repo = client_repo.at(peer)
    peer_repo.git("checkout", "-q", "--track", "-b", branch, f"origin/{branch}")
    peer_repo.write("remote.txt", "kept from the origin commit\n")
    peer_repo.git("add", "remote.txt")
    peer_repo.git("commit", "-q", "-m", "Save a teammate's work")
    peer_repo.git("push", "-q", "origin", branch)
    remote_tip = part_repo.git("ls-remote", "origin", f"refs/heads/{branch}").split()[0]

    diverged = client_repo.forge("task", "withdraw", f"{STORY}/ONE", cwd=client)
    assert diverged.returncode == 1, diverged.stdout + diverged.stderr
    assert "Update the local branch first" in diverged.stderr
    assert part.exists()
    assert part_repo.git("branch", "--show-current") == branch
    assert part_repo.git("rev-parse", "HEAD") == local_tip
    assert part_repo.git("status", "--porcelain", "--untracked-files=all") == dirty_before
    assert part_repo.git("ls-remote", "origin", f"refs/heads/{branch}").split()[0] == remote_tip
    assert part_repo.git("show", f"HEAD:{plan_path}") == plan_before
    assert (part / plan_path).read_text(encoding="utf-8") == plan_after
    assert (part / "untracked.txt").read_text(encoding="utf-8") == "kept from the untracked file\n"

    part_repo.git("fetch", "origin", branch)
    part_repo.git("merge", "--no-edit", f"origin/{branch}")
    withdrawn = client_repo.forge("task", "withdraw", f"{STORY}/ONE", cwd=client)
    assert withdrawn.returncode == 0, withdrawn.stdout + withdrawn.stderr
    saved = _saved_ref(withdrawn)
    recovery = next(line for line in withdrawn.stdout.splitlines()
                    if line.startswith("Recover it with: "))
    recovery_command = shlex.split(recovery.split(": ", 1)[1])
    assert recovery_command[:2] == ["git", "branch"], recovery
    assert recovery_command[-1] == saved, recovery
    client_repo.git(*recovery_command[1:], cwd=client)

    assert not client_repo.git("branch", "--list", branch)
    assert not _has_remote_branch(client_repo, branch)
    assert not part.exists()
    for tag in start_tags:
        assert not client_repo.git("tag", "--list", tag.removeprefix("refs/tags/"))
        assert not client_repo.git("ls-remote", "--tags", "origin", tag)
    assert client_repo.git("merge-base", "--is-ancestor", local_commit, saved) == ""
    assert client_repo.git("show", f"{saved}:committed.txt") == "kept from the local commit"
    assert client_repo.git("show", f"{saved}:{plan_path}") == plan_after.strip()
    assert client_repo.git("show", f"{saved}:untracked.txt") == "kept from the untracked file"
    assert client_repo.git("show", f"{saved}:remote.txt") == "kept from the origin commit"
    assert client_repo.git("rev-parse", recovery_command[2]) == client_repo.git("rev-parse", saved)
    restarted = client_repo.forge("task", "start", f"{STORY}/ONE", cwd=client)
    assert restarted.returncode == 0, restarted.stdout + restarted.stderr


@pytest.mark.platform
def test_2_withdrawn_part_stops_blocking_other_parts(land, monkeypatch, claude_payload):
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    land.gh.respond("pr", "list", stdout="[]")
    first_key, second_key = f"{STORY}-CLAIM-A", f"{STORY}-CLAIM-B"
    first_folder = _setup_two_part_story(land, key=first_key, plan=OVERLAP_ONE)
    second_plan = OVERLAP_ONE.replace(
        "- First part lands, then second part lands.",
        "- The second story releases its shared file after its change lands.",
    )
    second_folder = _setup_two_part_story(land, key=second_key, plan=second_plan)
    land.commit(land.repo.path, "plans/roadmap.json", json.dumps({"items": [
        {"key": first_key, "title": "First overlapping story"},
        {"key": second_key, "title": "Second overlapping story"},
    ]}), "Keep both stories on the roadmap")
    land.repo.git("push", "-q", "origin", "main")
    _approve(land, first_folder, OVERLAP_ONE, claude_payload, monkeypatch)
    _approve(land, second_folder, second_plan, claude_payload, monkeypatch)

    first = land.repo.forge("task", "start", f"{first_key}/ONE")
    assert first.returncode == 0, first.stdout + first.stderr
    blocked = land.repo.forge("task", "start", f"{second_key}/ONE")
    assert blocked.returncode == 1, blocked.stdout + blocked.stderr
    # FORGE-FILEQUEUE-1/ORDER: overlap waits now use "waiting for <item> on <file>".
    blocker = f"{second_key}/ONE is waiting for {first_key}/ONE on shared.txt."
    assert blocker in blocked.stderr

    withdrawn = land.repo.forge("task", "withdraw", f"{first_key}/ONE")
    assert withdrawn.returncode == 0, withdrawn.stdout + withdrawn.stderr
    shown = land.repo.forge("next")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    assert blocker not in shown.stdout
    assert f"Next: forge task start {second_key}/ONE" in shown.stdout
    released = land.repo.forge("task", "start", f"{second_key}/ONE")
    assert released.returncode == 0, released.stdout + released.stderr


@pytest.mark.platform
def test_3_withdrawn_part_waits_for_its_after_entries_then_starts_again(
    land, tmp_path, monkeypatch, claude_payload,
):
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    land.gh.respond("pr", "list", stdout="[]")
    # Exercise an After entry that requires a merge before the dependent part starts.
    settings = (land.repo.path / "forge.toml").read_text(encoding="utf-8")
    land.commit(land.repo.path, "forge.toml", 'stack = "off"\n' + settings, "Wait for merged dependencies")
    folder = _setup_two_part_story(land, key=STORY, plan=INDEPENDENT_PARTS_PLAN)
    _approve(land, folder, INDEPENDENT_PARTS_PLAN, claude_payload, monkeypatch)
    started = land.repo.forge("task", "start", f"{STORY}/ONE")
    assert started.returncode == 0, started.stdout + started.stderr
    part = _started_path(started, f"{STORY}/ONE")
    part_repo = land.repo.at(part)
    part_repo.write("withdrawn-only.txt", "saved work\n")
    part_repo.git("add", "withdrawn-only.txt")
    part_repo.git("commit", "-q", "-m", "Keep the withdrawn part's work")
    withdrawn_commit = part_repo.git("rev-parse", "HEAD")

    plan_path = folder / f"plans/{STORY}.md"
    plan_path.write_text(ONE_WAITS_FOR_TWO, encoding="utf-8")
    digest = land.repo.git("hash-object", str(plan_path.relative_to(folder)), cwd=folder)
    land.commit(folder, f"plans/{STORY}.read.md",
                f"---\nround: 1\nread_hash: {digest}\n---\n\n## Round 1\n\nNo findings.\n",
                "Read the updated task order")
    land.repo.git("push", "-q", "origin", f"story/{STORY}", cwd=folder)

    withdrawn = land.repo.forge("task", "withdraw", f"{STORY}/ONE")
    assert withdrawn.returncode == 0, withdrawn.stdout + withdrawn.stderr
    saved = _saved_ref(withdrawn)
    waiting = land.repo.forge("next")
    assert waiting.returncode == 0, waiting.stdout + waiting.stderr
    assert f"{STORY}/ONE waits for {STORY}/TWO to merge first." in waiting.stdout
    assert f"Next: forge task start {STORY}/ONE" not in waiting.stdout
    refused = land.repo.forge("task", "start", f"{STORY}/ONE")
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert f"{STORY}/ONE waits for {STORY}/TWO to merge first." in refused.stderr

    dependency = land.repo.forge("task", "start", f"{STORY}/TWO")
    assert dependency.returncode == 0, dependency.stdout + dependency.stderr
    _human_merge(land, tmp_path, f"task/{STORY}-TWO")
    restarted = land.repo.forge("task", "start", f"{STORY}/ONE")
    assert restarted.returncode == 0, restarted.stdout + restarted.stderr
    new_branch = f"task/{STORY}-ONE"
    default_tip = land.repo.git("rev-parse", "origin/main")
    assert land.repo.git("rev-parse", f"{new_branch}^") == default_tip
    history = land.repo.git("log", "--format=%H", new_branch).splitlines()
    assert withdrawn_commit not in history
    assert land.repo.git("show", f"{saved}:withdrawn-only.txt") == "saved work"
