"""A version tag uses the tagged mainline commit's own full run."""
import pytest

from test_testplace_fullrun import _set_status

STORY = "forge-s-pre-push-hook-refuses-a-release"


@pytest.mark.platform
def test_1_version_tag_uses_its_own_mainline_commit(repo, gh):
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n')
    repo.write("src/forge/release-notes/v9.9.9.md", "# Forge v9.9.9\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Cut the release")
    cut = repo.git("rev-parse", "HEAD")

    repo.git("checkout", "-qb", "later")
    repo.write("src/forge/later.py", "value = 1\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Later change")
    side = repo.git("rev-parse", "HEAD")
    repo.git("checkout", "-q", "main")
    repo.git("merge", "--no-ff", "-qm", "Merge later change", "later")
    repo.git("push", "-q", "origin", "main")
    main = repo.git("rev-parse", "HEAD")

    def push_tag(commit):
        ref = "refs/tags/v9.9.9"
        return repo.forge("hook", "pre-push", input=f"{ref} {commit} {ref} {'0' * 40}\n")

    _set_status(gh, main, "success")
    _set_status(gh, cut, "failure")
    failed = push_tag(cut)
    assert failed.returncode != 0
    assert "The full test run on the release commit failed." in failed.stderr

    _set_status(gh, main, None)
    _set_status(gh, cut, "success")
    accepted = push_tag(cut)
    assert accepted.returncode == 0, accepted.stderr

    _set_status(gh, side, "success")
    refused = push_tag(side)
    assert refused.returncode != 0
    assert "must point to a commit in the first-parent history of main" in refused.stderr
