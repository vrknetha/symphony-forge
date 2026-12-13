"""Command tests for a fix with two hand-written documentation commits."""
import re
import shlex
from pathlib import Path

import pytest

from test_close import env  # noqa: F401
from test_close_replays_followup_after_squash_merge import assert_not_ancestor
from test_setup import _fresh_client
from test_stacked_fixes_count_only_their_own_changes import configured, land_on_default, started
from test_tools_session_hold import Session
from test_worker import install_claude

STORY = "a-fix-can-lose-hand-written-commits-befo"
pytestmark = pytest.mark.platform


def docs_commits(repo, where):
    commits = []
    for path, subject in (("help.md", "Explain setup"), ("tips.md", "Explain retries")):
        (where / path).write_text(f"{subject}\n", encoding="utf-8")
        repo.git("add", path, cwd=where)
        repo.git("commit", "-qm", subject, cwd=where)
        commits.append((repo.git("rev-parse", "HEAD", cwd=where), subject))
    return commits


def test_1_handback_with_a_stale_round_names_the_open_round(repo, gh, tmp_path, claude_session):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    install_claude(repo)
    repo.write("forge.local.toml", 'workers = "claude"\n')
    made = repo.forge("fix", "start", "Correct help words", "--done", "Help reads clearly",
                      "--slug", "help-words", "--kind", "mechanical")
    assert made.returncode == 0, made.stdout + made.stderr
    where = next(Path(line[9:]) for line in repo.git("worktree", "list", "--porcelain").splitlines()
                 if line.startswith("worktree ") and line.endswith("help-words"))
    host = Session(repo, tmp_path / "host", "claude-session")
    try:
        offered = host.forge("work", "help-words")
        assert offered.returncode == 0, offered.stdout + offered.stderr
        assert "background fixer subagent" in offered.stdout
        number = re.search(r"forge handback help-words --round (\d+)", offered.stdout)[1]
        commits = docs_commits(repo, where)
        args = ("--subagent", "worker-chat", "--text", "Report: Updated the help.")
        stale = host.forge("handback", "help-words", "--round", str(int(number) + 1), *args)
        assert stale.returncode == 1
        assert f"forge handback help-words --round {number}" in stale.stderr
        done = host.forge("handback", "help-words", "--round", number, *args)
        assert done.returncode == 0, done.stdout + done.stderr
        for sha, _ in commits:
            repo.git("merge-base", "--is-ancestor", sha, "HEAD", cwd=where)
    finally:
        host.close()


def test_2_land_keeps_two_unpushed_docs_commits_during_replay(env):
    repo = configured(env, False)
    parent, parent_folder = started(repo, "Add setup help")
    env.commit(parent_folder, "help.md", "Setup\n" + "Existing text\n" * 20)
    fix, where = started(repo, "Improve setup help", cwd=parent_folder, parent="fix/" + parent)
    remote = repo.git("ls-remote", "--heads", "origin", f"refs/heads/fix/{fix}")
    commits = docs_commits(repo, where)
    assert repo.git("ls-remote", "--heads", "origin", f"refs/heads/fix/{fix}") == remote
    land_on_default(repo, parent)
    env.gh.respond("pr", "view", f"fix/{fix}", stdout='{"url": "https://github.com/acme/shop/pull/7"}')
    hooks = repo.git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=where)
    hook = Path(hooks) / "post-rewrite"
    saved = env.tmp / "original-refs"
    # Observe Git after it rewrites the branch, while the original commits still have no remote copy.
    hook.write_text("#!/bin/sh\n" + "".join(
        f"git for-each-ref --contains {sha} > {shlex.quote((saved / sha).as_posix())}\n"
        for sha, _ in commits
    ), encoding="utf-8")
    hook.chmod(0o755)
    saved.mkdir()

    landed = repo.forge("land", fix)

    assert landed.returncode == 0, landed.stdout + landed.stderr
    assert repo.git("show", "HEAD:help.md", cwd=where) == "Explain setup"
    assert repo.git("show", "HEAD:tips.md", cwd=where) == "Explain retries"
    for sha, subject in commits:
        assert (saved / sha).read_text("utf-8").strip(), subject
        assert repo.git("for-each-ref", "--contains", sha, cwd=where), subject


def test_3_close_offers_drop_only_after_main_has_both_docs_changes(env):
    repo = configured(env, False)
    fix, where = started(repo, "Correct help and tips")
    commits = docs_commits(repo, where)
    land_on_default(repo)
    # A hand resolution can make the branch look empty when main has neither edit.
    repo.git("merge", "-q", "--no-commit", "origin/main", cwd=where)
    repo.git("rm", "help.md", "tips.md", cwd=where)
    repo.git("commit", "-qm", "Take the default versions during the merge", cwd=where)
    for sha, _ in commits:
        assert_not_ancestor(repo, sha, repo.path)

    stopped = env.close(fix)

    assert stopped.returncode == 1
    assert "Forge could not verify the changes on the default branch" in stopped.stderr
    assert f"forge work {fix}" in stopped.stderr
    assert f"forge fix drop {fix}" not in stopped.stderr

    writer = repo.path.parent / "default-writer"
    # Put the same contents on main by a separate commit, as in a squash merge.
    repo.git("fetch", "-q", repo.path.as_posix(), f"fix/{fix}", cwd=writer)
    repo.git("checkout", commits[-1][0], "--", "help.md", "tips.md", cwd=writer)
    repo.git("commit", "-qm", "Publish the help and tips", cwd=writer)
    repo.git("push", "-q", "origin", "main", cwd=writer)
    repo.git("fetch", "-q", "origin")
    repo.git("merge", "-q", "--no-edit", "origin/main", cwd=where)
    verified = env.close(fix)
    assert verified.returncode == 1
    assert f"forge fix drop {fix}" in verified.stderr
