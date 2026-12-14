"""forge start avoids remote and local story key collisions, cleans up mid-way failures, and protects approved plans."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import Repo
from test_start_sorts_ideas import (  # noqa: F401 -- pytest fixtures imported for injection
    intake, land, env, _signed_off, _started, _plan, _offer, _back, _checkout,
)
from test_story import DOC, approved_constitution, claude_plan, hook

STORY = "fix-story-key-remote-collision"


def _remote_dir(repo, top):
    return repo.git("remote", "get-url", "origin", cwd=top)


def _install_hook(hooks_dir: Path, name: str, script: str) -> Path:
    hooks_dir.mkdir(parents=True, exist_ok=True)
    helper = hooks_dir / f"{name}.py"
    helper.write_text(script, encoding="utf-8")
    hook_path = hooks_dir / name
    hook_path.write_text(
        f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "{helper.as_posix()}" "$@"\n',
        encoding="utf-8",
    )
    hook_path.chmod(0o755)
    return hook_path


@pytest.mark.platform
def test_1_start_skips_remote_story_branches_and_start_tags(intake):
    repo, top, *_ = intake
    _signed_off(intake)
    approved_constitution(repo, where=top)

    remote = _remote_dir(repo, top)
    main_sha = repo.git("rev-parse", "main", cwd=top)
    # Create remote-only reservations on origin AND local-only reservations on top.
    repo.git("update-ref", "refs/heads/story/AUTH-1", main_sha, cwd=remote)
    repo.git("update-ref", "refs/tags/forge-start/story/AUTH-2", main_sha, cwd=remote)
    local_story = repo.forge("story", "new", "AUTH-3", "Local auth story", cwd=top)
    assert local_story.returncode == 0, local_story.stdout + local_story.stderr
    auth3_tree = _checkout(repo, top, "story/AUTH-3")
    auth3_sha = repo.git("rev-parse", "HEAD", cwd=auth3_tree)
    repo.git("worktree", "remove", str(auth3_tree), cwd=top)
    repo.git("update-ref", "-d", "refs/heads/story/AUTH-3", cwd=remote)
    repo.git("update-ref", "-d", "refs/tags/forge-start/story/AUTH-3", cwd=remote)
    repo.git("update-ref", "-d", "refs/remotes/origin/story/AUTH-3", cwd=top)
    repo.git("update-ref", "-d", "refs/tags/forge-start/story/AUTH-3", cwd=top)
    repo.git("update-ref", "refs/tags/forge-start/story/AUTH-4", main_sha, cwd=top)

    offered = _offer(intake, "Add two-factor sign-in")
    reply = (
        "Lane: plan\nReason: People need stronger sign-in.\nKey: AUTH-1\n"
        "Title: Add two-factor sign-in\nChange: Users can turn on two-factor sign-in.\n"
        "Problem: Passwords alone are not enough.\n"
        "Done: A user can enable two-factor sign-in."
    )
    done = _back(intake, offered, reply)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Started the story AUTH-5 in " in done.stdout
    assert repo.git("branch", "--list", "story/AUTH-1", cwd=top) == ""
    assert repo.git("branch", "--list", "story/AUTH-2", cwd=top) == ""
    assert repo.git("rev-parse", "refs/heads/story/AUTH-3", cwd=top) == auth3_sha
    assert repo.git("rev-parse", "refs/tags/forge-start/story/AUTH-4", cwd=top) == main_sha
    assert repo.git("ls-remote", "origin", "refs/heads/story/AUTH-3", cwd=top) == ""
    assert repo.git("ls-remote", "origin", "refs/tags/forge-start/story/AUTH-4", cwd=top) == ""
    assert repo.git("branch", "--list", "story/AUTH-5", cwd=top) != ""
    assert repo.git("rev-parse", "refs/heads/story/AUTH-1", cwd=remote) == main_sha
    assert repo.git("rev-parse", "refs/tags/forge-start/story/AUTH-2", cwd=remote) == main_sha
    assert repo.git("rev-parse", "refs/heads/story/AUTH-5", cwd=remote) != ""
    assert repo.git("rev-parse", "refs/tags/forge-start/story/AUTH-5", cwd=remote) != ""


@pytest.mark.platform
@pytest.mark.parametrize("stage", ["post-checkout", "pre-commit"])
def test_2_failed_story_creation_cleans_up_half_created_branch_and_worktree(intake, tmp_path, stage):
    repo, top, *_ = intake
    _signed_off(intake)
    approved_constitution(repo, where=top)

    marker = tmp_path / f"{stage}-marker.json"
    hooks_dir = tmp_path / "hooks"
    if stage == "post-checkout":
        script = (
            "import json, sys\n"
            "from pathlib import Path\n"
            "cwd = Path.cwd()\n"
            "if cwd.name.endswith('-story-BROKEN'):\n"
            f"    Path({json.dumps(marker.as_posix())}).write_text("
            "json.dumps({'cwd': cwd.as_posix(), 'has_git': (cwd / '.git').exists()}), encoding='utf-8')\n"
            "    sys.stderr.write('post-checkout hook rejected BROKEN\\n')\n"
            "    sys.exit(1)\n"
        )
    else:
        script = (
            "import json, sys\n"
            "from pathlib import Path\n"
            "cwd = Path.cwd()\n"
            "plan = cwd / 'plans/BROKEN.md'\n"
            "state = cwd / '.factory/stories/BROKEN/story.json'\n"
            "if plan.is_file() and state.is_file():\n"
            f"    Path({json.dumps(marker.as_posix())}).write_text("
            "json.dumps({'cwd': cwd.as_posix(), 'plan': True, 'state': True}), encoding='utf-8')\n"
            "    sys.stderr.write('pre-commit hook rejected BROKEN\\n')\n"
            "    sys.exit(1)\n"
        )

    offered = _offer(intake, "Start a broken story")
    _install_hook(hooks_dir, stage, script)
    previous_hooks = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"],
        cwd=top, capture_output=True, text=True,
    ).stdout.strip()
    repo.git("config", "core.hooksPath", hooks_dir.as_posix(), cwd=top)
    before = repo.git("worktree", "list", "--porcelain", cwd=top)
    expected_worktree = top.parent / f"{top.name}-story-BROKEN"

    failed = _back(intake, offered, _plan("BROKEN"))
    assert failed.returncode != 0
    assert marker.is_file(), "Expected hook to run after story creation had started."
    recorded = json.loads(marker.read_text(encoding="utf-8"))
    assert recorded["cwd"].endswith("-story-BROKEN")
    assert f"{stage} hook rejected BROKEN" in failed.stderr
    assert repo.git("branch", "--list", "story/BROKEN", cwd=top) == ""
    assert repo.git("worktree", "list", "--porcelain", cwd=top) == before
    assert not expected_worktree.exists()

    # Restore hooks and confirm a failed duplicate story new never removes a pre-existing story.
    if previous_hooks:
        repo.git("config", "core.hooksPath", previous_hooks, cwd=top)
    else:
        subprocess.run(["git", "config", "--unset", "core.hooksPath"], cwd=top, capture_output=True)
    if stage == "post-checkout":
        kept = repo.forge("story", "new", "KEEP", "Existing story", cwd=top)
        assert kept.returncode == 0, kept.stdout + kept.stderr
        keep_tree = _checkout(repo, top, "story/KEEP")
        keep_head = repo.git("rev-parse", "HEAD", cwd=keep_tree)
        duplicate = repo.forge("story", "new", "KEEP", "Duplicate story", cwd=top)
        assert duplicate.returncode != 0
        assert repo.git("branch", "--list", "story/KEEP", cwd=top) != ""
        assert keep_tree.is_dir()
        assert repo.git("rev-parse", "HEAD", cwd=keep_tree) == keep_head


@pytest.mark.platform
def test_3_start_does_not_append_to_an_already_approved_story(intake, tmp_path, claude_payload, monkeypatch):
    repo, top, *_ = intake
    _signed_off(intake)
    approved_constitution(repo, where=top)
    _started(intake, "Save baskets", _plan("SAVE"))
    checkout = _checkout(repo, top, "story/SAVE")
    doc = checkout / "plans/SAVE.md"
    local_doc = doc.read_text(encoding="utf-8")
    local_head = repo.git("rev-parse", "HEAD", cwd=checkout)

    # Narrow Developer 1's fetch refspec so routine fetches leave cached origin/story/SAVE stale.
    repo.git("config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main", cwd=top)

    # Developer 2 approves SAVE in a second checkout via the real approval flow and pushes it to origin.
    remote = _remote_dir(repo, top)
    teammate_dir = tmp_path / "teammate"
    repo.git("clone", "-q", remote, str(teammate_dir), cwd=tmp_path)
    teammate = Repo(teammate_dir, repo.bin)
    teammate.git("config", "user.name", "Teammate")
    teammate.git("config", "user.email", "teammate@example.test")
    teammate_story = tmp_path / "teammate-story-SAVE"
    teammate.git("worktree", "add", "-q", "-b", "story/SAVE", str(teammate_story), "origin/story/SAVE")
    approved_text = DOC.replace(
        "Design: docs/design/baskets/ (<design tree>)",
        "Design: none (Small change to basket storage)",
    ).replace("| yes |", "| no |").replace("## Tasks", "## For the builders\n\n## Tasks")
    (teammate_story / "plans/SAVE.md").write_text(approved_text, encoding="utf-8", newline="\n")
    (teammate_story / "DESIGN.md").write_text("# App look\n\nClear basket UI.\n", encoding="utf-8")
    teammate.git("add", "plans/SAVE.md", "DESIGN.md", cwd=teammate_story)
    teammate.git("commit", "-q", "-m", "Finish SAVE plan", cwd=teammate_story)
    with monkeypatch.context() as scoped:
        scoped.delenv("CLAUDECODE", raising=False)
        scoped.setenv("CODEX_THREAD_ID", "teammate-codex")
        scoped.setenv("STUB_CLAUDE_RESULT", "No findings.\n")
        read = teammate.forge("read", "SAVE", cwd=teammate_story)
    assert read.returncode == 0, read.stdout + read.stderr
    approved = hook(teammate, claude_plan(claude_payload, approved_text, cwd=teammate_story))
    assert approved.returncode == 0, approved.stdout + approved.stderr

    remote_state = json.loads(repo.git("show", "refs/heads/story/SAVE:.factory/stories/SAVE/story.json", cwd=remote))
    assert remote_state["status"] == "approved" and remote_state.get("approval")
    remote_approved_head = repo.git("rev-parse", "refs/heads/story/SAVE", cwd=remote)
    cached_state = json.loads(
        repo.git("show", "refs/remotes/origin/story/SAVE:.factory/stories/SAVE/story.json", cwd=top)
    )
    assert cached_state["status"] == "planning" and not cached_state.get("approval")

    offered = _offer(intake, "Share saved baskets")
    reply = _plan("SAVE").replace(
        "Shoppers save their basket.", "Shoppers share a saved basket."
    ).replace(
        "A shopper can save a basket.", "A shopper can share a saved basket."
    ).replace(
        "Shoppers lose baskets when they leave.", "People cannot share a basket."
    )
    started = _back(intake, offered, reply)
    assert started.returncode == 0, started.stdout + started.stderr
    assert "Added the idea to the story SAVE" not in started.stdout
    assert "Started the story SAVE-2 in " in started.stdout
    assert doc.read_text(encoding="utf-8") == local_doc
    assert repo.git("rev-parse", "HEAD", cwd=checkout) == local_head
    assert repo.git("rev-parse", "refs/heads/story/SAVE", cwd=remote) == remote_approved_head
    new_checkout = _checkout(repo, top, "story/SAVE-2")
    assert "Shoppers share a saved basket." in (new_checkout / "plans/SAVE-2.md").read_text(encoding="utf-8")


@pytest.mark.platform
def test_4_start_refuses_when_origin_story_key_lookup_fails(intake, tmp_path):
    repo, top, *_ = intake
    _signed_off(intake)
    approved_constitution(repo, where=top)

    offered = _offer(intake, "Add two-factor sign-in")
    remote = _remote_dir(repo, top)
    main_sha = repo.git("rev-parse", "main", cwd=top)
    repo.git("update-ref", "refs/heads/story/AUTH-1", main_sha, cwd=remote)
    # Fail the second upload-pack call (ls-remote inside _taken_story_keys)
    # after the initial start-base fetch completes, simulating a transient origin outage.
    counter = tmp_path / "uploadpack-count.txt"
    uploadpack = tmp_path / "uploadpack.py"
    real_git = shutil.which("git")
    assert real_git
    uploadpack.write_text(
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        f"counter = Path({json.dumps(counter.as_posix())})\n"
        "count = int(counter.read_text(encoding='utf-8')) if counter.exists() else 0\n"
        "count += 1\n"
        "counter.write_text(str(count), encoding='utf-8')\n"
        "if count >= 2:\n"
        "    sys.stderr.write('fatal: repository access denied.\\n')\n"
        "    sys.exit(128)\n"
        f"sys.exit(subprocess.call([{json.dumps(Path(real_git).as_posix())}, 'upload-pack', *sys.argv[1:]]))\n",
        encoding="utf-8",
    )
    repo.git("config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main", cwd=top)
    repo.git(
        "config", "remote.origin.uploadpack",
        f'"{Path(sys.executable).as_posix()}" "{uploadpack.as_posix()}"',
        cwd=top,
    )
    before = repo.git("worktree", "list", "--porcelain", cwd=top)

    reply = (
        "Lane: plan\nReason: People need stronger sign-in.\nKey: AUTH-1\n"
        "Title: Add two-factor sign-in\nChange: Users can turn on two-factor sign-in.\n"
        "Problem: Passwords alone are not enough.\n"
        "Done: A user can enable two-factor sign-in."
    )
    refused = _back(intake, offered, reply)
    assert refused.returncode != 0
    assert "Forge could not check remote story keys on origin." in refused.stderr
    assert "fatal: repository access denied." in refused.stderr
    assert "Next: check your connection to origin, then run forge start again" in refused.stderr
    assert repo.git("branch", "--list", "story/AUTH-1", cwd=top) == ""
    assert repo.git("worktree", "list", "--porcelain", cwd=top) == before
