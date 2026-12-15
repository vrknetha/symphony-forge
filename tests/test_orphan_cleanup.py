"""Verified save, restore, failure handling and pending-cleanup retry for FORGE-ORPHAN-1 Done-when 3."""
from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from pathlib import Path

import pytest

from conftest import _install
from test_doctor_fix import _client, _gone, _kept, _prs, _work

STORY = "FORGE-ORPHAN-1"
pytestmark = pytest.mark.platform


def _setup_dirty_advanced(repo, tmp_path: Path, branch: str = "fix/recover-me") -> tuple[Path, str, str]:
    _client(repo)
    repo.write(".gitignore", "report.txt\nnode_modules/\n.pytest_cache/\n")
    repo.write("app.py", "print('v1')\n")
    repo.write("staged.txt", "before\n")
    repo.write("uv.lock", "version = 1\n")
    repo.git("add", ".gitignore", "app.py", "staged.txt", "uv.lock")
    repo.git("commit", "--allow-empty", "-qm", "Track files and ignore caches")
    repo.git("push", "-q", "origin", "main")

    folder, merged_head = _work(repo, tmp_path, branch)
    # Advance locally past the merged pull request head.
    (folder / "extra.txt").write_text("local commit\n", encoding="utf-8")
    repo.git("add", "extra.txt", cwd=folder)
    repo.git("commit", "-qm", "Local commit ahead of merged PR", cwd=folder)
    advanced_head = repo.git("rev-parse", "HEAD", cwd=folder)

    # Staged + unstaged changes, including staged and unstaged edits to tracked uv.lock.
    (folder / "staged.txt").write_text("staged edit\n", encoding="utf-8")
    (folder / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    repo.git("add", "staged.txt", "uv.lock", cwd=folder)
    (folder / "uv.lock").write_text("version = 3\n", encoding="utf-8")
    (folder / "app.py").write_text("print('v2')\n", encoding="utf-8")

    # Ignored report, untracked file, executable script, symlink, and known caches.
    (folder / "report.txt").write_text("ignored report bytes\n", encoding="utf-8")
    (folder / "notes.txt").write_text("untracked notes\n", encoding="utf-8")
    if os.name != "nt":
        script = folder / "run.sh"
        script.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        (folder / "link.txt").symlink_to("notes.txt")
    (folder / "node_modules" / "pkg").mkdir(parents=True)
    (folder / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
    (folder / ".pytest_cache" / "v").mkdir(parents=True)
    (folder / ".pytest_cache" / "v" / "lastfailed").write_text("{}\n", encoding="utf-8")
    return folder, merged_head, advanced_head


@pytest.mark.parametrize("case", [
    "restore_advanced_and_dirty",
    "save_or_verify_failure",
    "git_remove_failure_and_retry_registered",
    "unregistered_leftover_keeps_pending_and_copy",
])
def test_3_merged_cleanup_saves_verifies_and_retries(repo, gh, tmp_path, case):
    folder, merged_head, advanced_head = _setup_dirty_advanced(repo, tmp_path)
    _prs(gh, ("fix/recover-me", merged_head, "MERGED"))
    recovery_dir = repo.path / ".git" / "forge" / "recovery" / "recover-me"
    pending_file = recovery_dir / "pending.json"

    if case == "restore_advanced_and_dirty":
        # Plain doctor inspects and reports without saving, moving or removing.
        inspected = repo.forge("doctor")
        assert f"- 1 folders hold finished work: {folder}.\n  Fix: forge doctor --fix\n" in inspected.stdout
        assert _kept(repo, folder, "fix/recover-me")
        assert not recovery_dir.exists()

        done = repo.forge("doctor", "--fix")
        assert _gone(repo, folder, "fix/recover-me"), done.stdout + done.stderr
        assert not pending_file.exists()
        copies = list(recovery_dir.glob("saved-*"))
        assert len(copies) == 1 and f"Saved local work to {copies[0]}." in done.stdout, done.stdout
        bundle = copies[0] / "snapshot.bundle"
        assert bundle.is_file()

        # Run the exact documented 4-step restore commands into a new worktree after branch deletion.
        restored = tmp_path / "restored-checkout"
        repo.git("fetch", str(bundle), "refs/recovery/head:refs/heads/restore/fix-recover-me")
        repo.git("worktree", "add", str(restored), "restore/fix-recover-me")
        repo.git("fetch", str(bundle), "refs/recovery/worktree", cwd=restored)
        repo.git("read-tree", "--reset", "-u", "FETCH_HEAD", cwd=restored)
        repo.git("fetch", str(bundle), "refs/recovery/index", cwd=restored)
        repo.git("read-tree", "--reset", "FETCH_HEAD", cwd=restored)

        assert repo.git("rev-parse", "HEAD", cwd=restored) == advanced_head
        assert repo.git("show", ":staged.txt", cwd=restored) == "staged edit"
        assert repo.git("show", ":uv.lock", cwd=restored) == "version = 2"
        assert (restored / "uv.lock").read_text(encoding="utf-8") == "version = 3\n"
        assert (restored / "app.py").read_text(encoding="utf-8") == "print('v2')\n"
        assert (restored / "report.txt").read_text(encoding="utf-8") == "ignored report bytes\n"
        assert (restored / "notes.txt").read_text(encoding="utf-8") == "untracked notes\n"
        assert not (restored / "node_modules").exists()
        assert not (restored / ".pytest_cache").exists()
        if os.name != "nt":
            assert bool((restored / "run.sh").lstat().st_mode & stat.S_IXUSR)
            assert (restored / "link.txt").is_symlink()
            assert os.readlink(restored / "link.txt") == "notes.txt"
        return

    real_git = shutil.which("git")
    assert real_git

    if case == "save_or_verify_failure":
        # Corrupt the bundle right after creation so verification fails before anything moves or clears.
        _install(repo.bin, "git", f"""#!{sys.executable}
from pathlib import Path
import subprocess, sys
args = sys.argv[1:]
rc = subprocess.call([{real_git!r}, *args])
if rc == 0 and args[:2] == ["bundle", "create"]:
    Path(args[2]).write_bytes(b"corrupted-bundle")
sys.exit(rc)
""")
        done = repo.forge("doctor", "--fix")
        assert _kept(repo, folder, "fix/recover-me"), done.stdout + done.stderr
        assert "could not verify the saved copy" in done.stdout.lower(), done.stdout
        assert not pending_file.exists()
        assert not list(recovery_dir.glob("saved-*"))
        assert (folder / "uv.lock").read_text(encoding="utf-8") == "version = 3\n"
        assert (folder / "report.txt").read_text(encoding="utf-8") == "ignored report bytes\n"
        return

    if case == "git_remove_failure_and_retry_registered":
        fail_flag = tmp_path / "fail-remove"
        fail_flag.write_text("1", encoding="utf-8")
        _install(repo.bin, "git", f"""#!{sys.executable}
from pathlib import Path
import subprocess, sys
args = sys.argv[1:]
flag = Path({fail_flag.as_posix()!r})
if "worktree" in args and "remove" in args and flag.exists():
    sys.stderr.write("fatal: simulated worktree remove failure\\n")
    sys.exit(1)
sys.exit(subprocess.call([{real_git!r}, *args]))
""")
        first = repo.forge("next")
        assert first.returncode == 0, first.stdout + first.stderr
        assert pending_file.is_file(), first.stdout + first.stderr
        assert "The fix recover-me is merged. Its cleanup is still pending." in first.stdout, first.stdout
        copies = list(recovery_dir.glob("saved-*"))
        assert len(copies) == 1
        assert folder.exists()

        # Unfamiliar state added to the registered checkout prevents automatic retry from removing it.
        fail_flag.unlink()
        (folder / "unfamiliar.txt").write_text("new work after save\n", encoding="utf-8")
        blocked = repo.forge("next")
        assert blocked.returncode == 0, blocked.stdout + blocked.stderr
        assert folder.exists() and pending_file.is_file()
        assert (folder / "unfamiliar.txt").read_text(encoding="utf-8") == "new work after save\n"

        # Once unfamiliar state is gone, retry finishes removing the registered checkout and clears pending.json.
        (folder / "unfamiliar.txt").unlink()
        retried = repo.forge("next")
        assert retried.returncode == 0, retried.stdout + retried.stderr
        assert _gone(repo, folder, "fix/recover-me"), retried.stdout + retried.stderr
        assert not pending_file.exists()
        assert (copies[0] / "snapshot.bundle").is_file()
        return

    # case == "unregistered_leftover_keeps_pending_and_copy"
    leftover_flag = tmp_path / "leave-unregistered"
    leftover_flag.write_text("1", encoding="utf-8")
    _install(repo.bin, "git", f"""#!{sys.executable}
from pathlib import Path
import subprocess, sys
args = sys.argv[1:]
flag = Path({leftover_flag.as_posix()!r})
if "worktree" in args and "remove" in args and flag.exists():
    target = Path(args[-1])
    rc = subprocess.call([{real_git!r}, *args])
    if rc == 0:
        target.mkdir(parents=True, exist_ok=True)
        (target / "leftover.txt").write_text("locked file\\n", encoding="utf-8")
        flag.unlink()
        sys.stderr.write("error: failed to delete leftover folder\\n")
        sys.exit(1)
    sys.exit(rc)
sys.exit(subprocess.call([{real_git!r}, *args]))
""")
    first = repo.forge("next")
    assert first.returncode == 0, first.stdout + first.stderr
    assert pending_file.is_file(), first.stdout + first.stderr
    record = json.loads(pending_file.read_text(encoding="utf-8"))
    leftover = Path(record["moved_path"])
    assert leftover.is_dir()
    copies = list(recovery_dir.glob("saved-*"))
    assert len(copies) == 1
    bundle_bytes = (copies[0] / "snapshot.bundle").read_bytes()

    # Retry through next and doctor --fix keeps the unregistered leftover, pending row, and original copy.
    again = repo.forge("next")
    assert again.returncode == 0, again.stdout + again.stderr
    assert again.stdout.count("The fix recover-me is merged. Its cleanup is still pending.") == 1, again.stdout
    assert leftover.is_dir() and pending_file.is_file()
    doc_fix = repo.forge("doctor", "--fix")
    assert str(leftover) in doc_fix.stdout, doc_fix.stdout
    assert leftover.is_dir() and pending_file.is_file()
    assert (copies[0] / "snapshot.bundle").read_bytes() == bundle_bytes

    # Once the leftover folder is removed manually, retry clears pending.json and keeps the verified copy.
    shutil.rmtree(leftover)
    cleared = repo.forge("next")
    assert cleared.returncode == 0, cleared.stdout + cleared.stderr
    assert not pending_file.exists()
    assert (copies[0] / "snapshot.bundle").read_bytes() == bundle_bytes
