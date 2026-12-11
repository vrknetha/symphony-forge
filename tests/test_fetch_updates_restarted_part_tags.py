"""A Forge fetch follows restarted parts and preserves ordinary Git tag protection.

The abandoned-fix name test covers a tag that did not move. This test uses real
Git and the fix-start command to prove that a stale tag cannot block new work.
"""

STORY = "when-a-restarted-story-part-moves-a-tag"


def test_1_fetch_updates_restarted_part_tags(repo):
    remote = repo.git("remote", "get-url", "origin")
    stale = repo.git("rev-parse", "HEAD")
    repo.git("commit", "--allow-empty", "-qm", "Restart the story part")
    restarted = repo.git("rev-parse", "HEAD")
    repo.git("push", "-q", "origin", "main")
    tags = ("forge-start/task/BOARD-PAGE", "forge-plan/task/BOARD-PAGE")
    for tag in tags:
        repo.git("tag", tag, stale)
        repo.git("--git-dir", remote, "tag", tag, restarted)
    local_claim = "forge-start/fix/local-only"
    repo.git("tag", local_claim, stale)

    started = repo.forge("fix", "start", "Repair the greeting", "--done", "Readers see a greeting",
                         "--slug", "greeting")
    assert started.returncode == 0, started.stdout + started.stderr
    for tag in tags:
        assert repo.git("rev-parse", f"refs/tags/{tag}") == restarted
    assert repo.git("rev-parse", f"refs/tags/{local_claim}") == stale

    repo.git("tag", "release", stale)
    repo.git("--git-dir", remote, "tag", "release", restarted)
    # Force the repair path again while an unrelated tag also conflicts.
    repo.git("tag", "-f", tags[0], stale)
    refused = repo.forge("fix", "start", "Repair the title", "--done", "Readers see a title",
                         "--slug", "title")
    assert refused.returncode != 0, refused.stdout + refused.stderr
    assert "fetch failed:" in refused.stderr
    assert repo.git("rev-parse", f"refs/tags/{tags[0]}") == restarted
    assert repo.git("rev-parse", "refs/tags/release") == stale
