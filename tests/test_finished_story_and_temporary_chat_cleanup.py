"""Finished stories and interrupted syncs can leave complete worktrees behind."""
import os
import time

import pytest

from test_doctor_fix import _client, _gone, _kept, _prs, _work

pytestmark = pytest.mark.platform
STORY = "FIX-FORGE-ALREADY-SWEEPS-FINISHED-WORKTREES"


def test_1_doctor_removes_saved_completed_and_merged_stories(repo, gh, tmp_path):
    _client(repo)
    folders = {}
    prs = []
    for key in ("DONE", "MERGED", "LOCAL", "DIRTY", "OPEN"):
        branch = f"story/{key}"
        folder, base = _work(repo, tmp_path, branch, commit=False)
        folders[key] = folder
        rel = f".factory/stories/{key}/story.json"
        state = folder / rel
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text('{"status":"approved"}\n', encoding="utf-8")
        repo.git("add", rel, cwd=folder)
        repo.git("commit", "-qm", "Approve the plan", cwd=folder)
        if key != "LOCAL":
            repo.git("push", "-q", "origin", branch)
        if key != "MERGED":
            # The final part records a different outcome on main.
            repo.write(rel, '{"status":"done"}\n')
        head = repo.git("rev-parse", branch)
        prs.append((branch, head if key == "MERGED" else base, "OPEN" if key == "OPEN" else "MERGED"))
    repo.git("add", ".factory")
    repo.git("commit", "-qm", "Record completed stories")
    repo.git("push", "-q", "origin", "main")
    (folders["DIRTY"] / "notes").write_text("Keep me", encoding="utf-8")
    _prs(gh, *prs)

    done = repo.forge("doctor", "--fix")

    assert _gone(repo, folders["DONE"], "story/DONE"), done.stdout + done.stderr
    assert f"- Fixed: removed {folders['DONE'].resolve()}. The story is complete and its commits are saved." in done.stdout
    assert _gone(repo, folders["MERGED"], "story/MERGED")
    for key in ("LOCAL", "DIRTY", "OPEN"):
        assert _kept(repo, folders[key], f"story/{key}")


def test_2_next_recovers_only_stale_saved_chat_checkouts(repo, tmp_path, monkeypatch):
    for name in ("TMPDIR", "TEMP", "TMP", "HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    _client(repo)
    repo.git("push", "-q", "origin", "main")
    folders = {}
    old = time.time() - 3600
    for case in ("stale", "fresh", "dirty", "local", "locked"):
        folder = tmp_path / f"forge-chats-{case}" / "item"
        folders[case] = folder
        repo.git("worktree", "add", "-qb", f"fix/{case}", folder.as_posix())
        if case != "fresh":
            os.utime(folder / ".git", (old, old))
    repo.git("worktree", "lock", folders["locked"].as_posix())
    repo.git("commit", "--allow-empty", "-qm", "Local work", cwd=folders["local"])
    (folders["dirty"] / "notes").write_text("Keep me", encoding="utf-8")

    done = repo.forge("next")

    assert done.returncode == 0, done.stdout + done.stderr
    assert not folders["stale"].parent.exists()
    assert "fix/stale" in repo.git("branch", "--list", "fix/stale")
    assert "refs/heads/fix/stale" not in repo.git("worktree", "list", "--porcelain")
    for case in ("fresh", "dirty", "local", "locked"):
        assert _kept(repo, folders[case], f"fix/{case}")
