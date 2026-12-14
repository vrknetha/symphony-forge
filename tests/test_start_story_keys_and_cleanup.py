"""forge start avoids remote story key collisions, cleans up mid-way failures, and protects approved plans."""
import json

import pytest

from test_start_sorts_ideas import (  # noqa: F401 -- pytest fixtures imported for injection
    intake, land, env, _signed_off, _started, _plan, _offer, _back, _checkout,
)
from test_story import approved_constitution

STORY = "fix-story-key-remote-collision"


def _remote_dir(repo, top):
    return repo.git("remote", "get-url", "origin", cwd=top)


@pytest.mark.platform
def test_1_start_skips_remote_story_branches_and_start_tags(intake):
    repo, top, *_ = intake
    _signed_off(intake)
    approved_constitution(repo, where=top)

    remote = _remote_dir(repo, top)
    main_sha = repo.git("rev-parse", "main", cwd=top)
    # Create a remote story branch and a remote start tag directly on origin,
    # without fetching them locally, to simulate another teammate's stories.
    repo.git("update-ref", "refs/heads/story/AUTH-1", main_sha, cwd=remote)
    repo.git("update-ref", "refs/tags/forge-start/story/AUTH-2", main_sha, cwd=remote)

    offered = _offer(intake, "Add two-factor sign-in")
    reply = (
        "Lane: plan\nReason: People need stronger sign-in.\nKey: AUTH-1\n"
        "Title: Add two-factor sign-in\nChange: Users can turn on two-factor sign-in.\n"
        "Problem: Passwords alone are not enough.\n"
        "Done: A user can enable two-factor sign-in."
    )
    done = _back(intake, offered, reply)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Started the story AUTH-3 in " in done.stdout
    assert repo.git("branch", "--list", "story/AUTH-1", cwd=top) == ""
    assert repo.git("branch", "--list", "story/AUTH-2", cwd=top) == ""
    assert repo.git("branch", "--list", "story/AUTH-3", cwd=top) != ""
    assert repo.git("rev-parse", "refs/heads/story/AUTH-1", cwd=remote) == main_sha
    assert repo.git("rev-parse", "refs/tags/forge-start/story/AUTH-2", cwd=remote) == main_sha
    assert repo.git("rev-parse", "refs/heads/story/AUTH-3", cwd=remote) != ""
    assert repo.git("rev-parse", "refs/tags/forge-start/story/AUTH-3", cwd=remote) != ""


@pytest.mark.platform
def test_2_failed_story_creation_cleans_up_half_created_branch_and_worktree(intake):
    repo, top, *_ = intake
    _signed_off(intake)
    approved_constitution(repo, where=top)

    # Pre-create a local start tag so story.new writes and commits the plan,
    # then fails mid-way during publish_start's git update-ref.
    main_sha = repo.git("rev-parse", "main", cwd=top)
    repo.git("update-ref", "refs/tags/forge-start/story/BROKEN", main_sha, cwd=top)
    before = repo.git("worktree", "list", "--porcelain", cwd=top)

    failed = repo.forge("story", "new", "BROKEN", "Half-created story", cwd=top)
    assert failed.returncode != 0
    assert repo.git("branch", "--list", "story/BROKEN", cwd=top) == ""
    assert repo.git("worktree", "list", "--porcelain", cwd=top) == before
    assert repo.git("rev-parse", "refs/tags/forge-start/story/BROKEN", cwd=top) == main_sha


@pytest.mark.platform
def test_3_start_does_not_append_to_an_already_approved_story(intake):
    repo, top, *_ = intake
    _signed_off(intake)
    approved_constitution(repo, where=top)
    _started(intake, "Save baskets", _plan("SAVE"))
    checkout = _checkout(repo, top, "story/SAVE")
    doc = checkout / "plans/SAVE.md"
    state_path = checkout / ".factory/stories/SAVE/story.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["status"] = "approved"
    state["approval"] = {"hash": "approved-digest", "by": "Owner", "at": "2026-10-14T10:00:00Z"}
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    repo.git("add", ".factory/stories/SAVE/story.json", cwd=checkout)
    repo.git("commit", "-q", "-m", "Approve SAVE", cwd=checkout)
    approved_doc = doc.read_text(encoding="utf-8")
    approved_head = repo.git("rev-parse", "HEAD", cwd=checkout)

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
    assert doc.read_text(encoding="utf-8") == approved_doc
    assert repo.git("rev-parse", "HEAD", cwd=checkout) == approved_head
    new_checkout = _checkout(repo, top, "story/SAVE-2")
    assert "Shoppers share a saved basket." in (new_checkout / "plans/SAVE-2.md").read_text(encoding="utf-8")
