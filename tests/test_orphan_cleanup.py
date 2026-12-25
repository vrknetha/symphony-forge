"""Verified save, restore, failure handling and pending-cleanup retry for FORGE-ORPHAN-1 Done-when 3."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import _install
from test_doctor_fix import _client, _gone, _kept, _prs, _work

STORY = "FORGE-ORPHAN-1"
pytestmark = pytest.mark.platform


def _corrupt_bundle_pack(bundle: Path) -> None:
    """Keep the bundle header intact and corrupt only the pack payload after the blank line."""
    raw = bundle.read_bytes()
    hdr_end = raw.index(b"\n\n") + 2
    damaged = bytearray(raw[:hdr_end + max(12, (len(raw) - hdr_end) // 2)])
    damaged[-1] ^= 0xFF
    bundle.write_bytes(bytes(damaged))


def _setup_dirty_advanced(repo, tmp_path: Path, branch: str = "fix/recover-me",
                          *, with_state: bool = True) -> tuple[Path, str, str]:
    _client(repo)
    repo.write(".gitattributes", "*.txt text\n")
    repo.write(".gitignore", ".env\nreport.txt\nnode_modules/\n.pytest_cache/\n")
    repo.write("app.py", "print('v1')\n")
    repo.write("staged.txt", "before\n")
    repo.write("uv.lock", "version = 1\n")
    repo.git("add", ".gitattributes", ".gitignore", "app.py", "staged.txt", "uv.lock")
    repo.git("commit", "--allow-empty", "-qm", "Track files and ignore caches")
    repo.git("push", "-q", "origin", "main")

    folder, _ = _work(repo, tmp_path, branch)
    if with_state:
        item = branch.split("/", 1)[1]
        state_file = folder / ".factory" / "fixes" / f"{item}.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({
            "kind": "fix", "branch": branch, "status": "waiting for checks",
            "why": "Recover local work", "done_when": "Saved and cleaned",
        }) + "\n", encoding="utf-8")
        repo.git("add", str(state_file.relative_to(folder)), cwd=folder)
        repo.git("commit", "-qm", "Record fix state", cwd=folder)
    merged_head = repo.git("rev-parse", "HEAD", cwd=folder)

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

    # Ignored private secret, LF-only ignored report, untracked file, exec script, symlink, caches.
    secret_file = folder / ".env"
    secret_file.write_bytes(b"PRIVATE_SECRET=topsecret\n")
    if os.name != "nt":
        os.chmod(secret_file, 0o600)
    (folder / "report.txt").write_bytes(b"ignored report bytes\n")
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
    "replaced_symlink_and_assume_unchanged",
    "clean_filter_and_windows_junction",
    "nested_git_filemode_and_builtin_conversions",
    "older_merged_pr_does_not_override_newer_closed_pr",
])
def test_3_merged_cleanup_saves_verifies_and_retries(repo, gh, tmp_path, case):
    if case == "nested_git_filemode_and_builtin_conversions":
        _client(repo)
        repo.write(".gitignore", "node_modules/\n")
        repo.write(".gitattributes", "*.txt text eol=lf\n*.id ident\n")
        repo.write("pkg/mod.py", "x = 1\n")
        repo.write("doc.txt", "hello\nworld\n")
        repo.write("ver.id", "$Id$\n")
        repo.write("tool.sh", "#!/bin/sh\necho hi\n")
        repo.git("add", ".gitignore", ".gitattributes", "pkg/mod.py", "doc.txt", "ver.id", "tool.sh")
        repo.git("commit", "--allow-empty", "-qm", "Track files with built-in attributes")
        repo.git("push", "-q", "origin", "main")

        # 1) Clean outer checkout containing a nested Git repo inside a tracked folder.
        nested_dir, nested_head = _work(repo, tmp_path, "fix/nested-repo")
        nested_pkg = nested_dir / "pkg"
        repo.git("init", "-q", cwd=nested_pkg)
        repo.git("config", "user.name", "Dev", cwd=nested_pkg)
        repo.git("config", "user.email", "dev@example.com", cwd=nested_pkg)
        repo.git("add", "mod.py", cwd=nested_pkg)
        repo.git("commit", "-qm", "Nested local commit", cwd=nested_pkg)
        nested_commit = repo.git("rev-parse", "HEAD", cwd=nested_pkg)
        assert repo.git("status", "--porcelain", cwd=nested_dir) == ""

        # 2) Clean checkout with .git only inside disposable node_modules still cleans up without saving.
        cache_git_dir, cache_git_head = _work(repo, tmp_path, "fix/cache-git")
        cache_dep = cache_git_dir / "node_modules" / "dep"
        cache_dep.mkdir(parents=True)
        (cache_dep / ".git").mkdir()
        (cache_dep / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        assert repo.git("status", "--porcelain", cwd=cache_git_dir) == ""

        # 3) Built-in text + ident edits hidden from git status.
        attr_dir, attr_head = _work(repo, tmp_path, "fix/builtin-attr")
        (attr_dir / "doc.txt").write_bytes(b"hello\r\nworld\r\n")
        (attr_dir / "ver.id").write_bytes(b"$Id: local build note$\n")
        repo.git("add", "doc.txt", "ver.id", cwd=attr_dir)
        assert repo.git("status", "--porcelain", cwd=attr_dir) == ""

        prs = [
            ("fix/nested-repo", nested_head, "MERGED"),
            ("fix/cache-git", cache_git_head, "MERGED"),
            ("fix/builtin-attr", attr_head, "MERGED"),
        ]
        # 4) POSIX executable-bit edit hidden by core.fileMode=false.
        mode_dir: Path | None = None
        if os.name != "nt":
            mode_dir, mode_head = _work(repo, tmp_path, "fix/filemode-edit")
            repo.git("config", "core.fileMode", "false", cwd=mode_dir)
            (mode_dir / "tool.sh").chmod(0o755)
            assert repo.git("status", "--porcelain", cwd=mode_dir) == ""
            prs.append(("fix/filemode-edit", mode_head, "MERGED"))

        _prs(gh, *prs)
        inspected = repo.forge("doctor")
        assert _kept(repo, nested_dir, "fix/nested-repo"), inspected.stdout + inspected.stderr
        assert repo.git("rev-parse", "HEAD", cwd=nested_pkg) == nested_commit
        assert _gone(repo, cache_git_dir, "fix/cache-git"), inspected.stdout + inspected.stderr
        assert not list((repo.path / ".git" / "forge" / "recovery" / "cache-git").glob("saved-*"))
        assert str(attr_dir) in inspected.stdout and _kept(repo, attr_dir, "fix/builtin-attr"), inspected.stdout
        if mode_dir is not None:
            assert str(mode_dir) in inspected.stdout and _kept(repo, mode_dir, "fix/filemode-edit"), inspected.stdout

        done = repo.forge("doctor", "--fix")
        assert _kept(repo, nested_dir, "fix/nested-repo"), done.stdout + done.stderr
        assert "nested Git repository" in done.stdout, done.stdout
        assert repo.git("rev-parse", "HEAD", cwd=nested_pkg) == nested_commit
        nxt = repo.forge("next")
        assert nxt.returncode == 0 and _kept(repo, nested_dir, "fix/nested-repo")

        assert _gone(repo, attr_dir, "fix/builtin-attr"), done.stdout + done.stderr
        attr_copy = next((repo.path / ".git" / "forge" / "recovery" / "builtin-attr").glob("saved-*"))
        repo.git("fetch", "-q", str(attr_copy / "snapshot.bundle"), "refs/recovery/worktree")
        assert subprocess.check_output(["git", "show", "FETCH_HEAD:doc.txt"], cwd=repo.path) == b"hello\r\nworld\r\n"
        assert subprocess.check_output(["git", "show", "FETCH_HEAD:ver.id"], cwd=repo.path) == b"$Id: local build note$\n"

        if mode_dir is not None:
            assert _gone(repo, mode_dir, "fix/filemode-edit"), done.stdout + done.stderr
            mode_copy = next((repo.path / ".git" / "forge" / "recovery" / "filemode-edit").glob("saved-*"))
            repo.git("fetch", "-q", str(mode_copy / "snapshot.bundle"), "refs/recovery/worktree")
            assert repo.git("ls-tree", "FETCH_HEAD", "tool.sh").startswith("100755 ")
        return

    if case == "clean_filter_and_windows_junction":
        _client(repo)
        flt = (tmp_path / "nbstrip.py").resolve()
        flt.write_text(
            "import sys\n"
            "for line in sys.stdin:\n"
            "    if not line.startswith('OUTPUT:'):\n"
            "        sys.stdout.write(line)\n",
            encoding="utf-8",
        )
        py = Path(sys.executable).as_posix()
        repo.git("config", "filter.nbstrip.clean", f'"{py}" "{flt.as_posix()}"')
        repo.write(".gitattributes", "*.nb filter=nbstrip\n")
        repo.write("work.nb", "CELL: 1+1\n")
        repo.git("add", ".gitattributes", "work.nb")
        repo.git("commit", "--allow-empty", "-qm", "Track clean-filtered notebook")
        repo.git("push", "-q", "origin", "main")

        # 1) Clean-filtered notebook with local unstripped output while git status reports clean.
        dirty_nb, dirty_head = _work(repo, tmp_path, "fix/nb-results")
        (dirty_nb / "work.nb").write_text("CELL: 1+1\nOUTPUT: 42\n", encoding="utf-8")
        repo.git("add", "work.nb", cwd=dirty_nb)
        assert repo.git("status", "--porcelain", cwd=dirty_nb) == ""

        # 2) Clean-filtered notebook with no local output stays clean and needs no recovery copy.
        clean_nb, clean_head = _work(repo, tmp_path, "fix/nb-clean")
        assert repo.git("status", "--porcelain", cwd=clean_nb) == ""

        prs = [("fix/nb-results", dirty_head, "MERGED"), ("fix/nb-clean", clean_head, "MERGED")]
        outside = tmp_path / "outside-junc"
        outside.mkdir()
        precious = outside / "precious.txt"
        precious.write_text("outside data\n", encoding="utf-8")
        junc_dir: Path | None = None
        if os.name == "nt":
            junc_dir, junc_head = _work(repo, tmp_path, "fix/junc-work")
            subprocess.run(["cmd", "/c", "mklink", "/J", str(junc_dir / "ext_junc"), str(outside)],
                           check=True, capture_output=True, text=True)
            prs.append(("fix/junc-work", junc_head, "MERGED"))

        _prs(gh, *prs)
        inspected = repo.forge("doctor")
        assert str(dirty_nb) in inspected.stdout, inspected.stdout
        assert _kept(repo, dirty_nb, "fix/nb-results")
        assert _gone(repo, clean_nb, "fix/nb-clean"), inspected.stdout + inspected.stderr
        assert not list((repo.path / ".git" / "forge" / "recovery" / "nb-clean").glob("saved-*"))
        assert not (repo.path / ".git" / "forge" / "recovery" / "nb-clean" / "pending.json").exists()

        done = repo.forge("doctor", "--fix")
        assert _gone(repo, dirty_nb, "fix/nb-results"), done.stdout + done.stderr
        nb_copy = next((repo.path / ".git" / "forge" / "recovery" / "nb-results").glob("saved-*"))
        repo.git("fetch", "-q", str(nb_copy / "snapshot.bundle"), "refs/recovery/worktree")
        assert repo.git("show", "FETCH_HEAD:work.nb") == "CELL: 1+1\nOUTPUT: 42"

        if os.name == "nt" and junc_dir is not None:
            assert _kept(repo, junc_dir, "fix/junc-work"), done.stdout + done.stderr
            assert precious.read_text(encoding="utf-8") == "outside data\n"
            assert not (repo.path / ".git" / "forge" / "recovery" / "junc-work").exists()
            nxt = repo.forge("next")
            assert nxt.returncode == 0, nxt.stdout + nxt.stderr
            assert _kept(repo, junc_dir, "fix/junc-work")
            assert precious.read_text(encoding="utf-8") == "outside data\n"
            subprocess.run(["cmd", "/c", "rmdir", str(junc_dir / "ext_junc")], check=True, capture_output=True)
        return

    if case == "replaced_symlink_and_assume_unchanged":
        _client(repo)
        outside = tmp_path / "outside-dir"
        outside.mkdir()
        precious = outside / "precious.txt"
        precious.write_text("outside data\n", encoding="utf-8")
        repo.write("cfg.ini", "mode=prod\n")
        if os.name != "nt":
            (repo.path / "ext_link").symlink_to(outside)
        repo.git("add", "-A")
        repo.git("commit", "--allow-empty", "-qm", "Track config and symlink")
        repo.git("push", "-q", "origin", "main")

        # 1) Assume-unchanged only: clean-checkout shortcut must not discard hidden tracked edit.
        hidden_dir, hidden_head = _work(repo, tmp_path, "fix/hidden-edit")
        repo.git("update-index", "--assume-unchanged", "cfg.ini", cwd=hidden_dir)
        (hidden_dir / "cfg.ini").write_text("mode=local-hidden\n", encoding="utf-8")
        assert repo.git("status", "--porcelain", cwd=hidden_dir) == ""

        # 2) Replaced directory symlink + assume-unchanged edit: cleanup must never follow restored symlink.
        sym_dir, sym_head = _work(repo, tmp_path, "fix/replaced-sym")
        repo.git("update-index", "--assume-unchanged", "cfg.ini", cwd=sym_dir)
        (sym_dir / "cfg.ini").write_text("mode=sym-hidden\n", encoding="utf-8")
        if os.name != "nt":
            (sym_dir / "ext_link").unlink()
            (sym_dir / "ext_link").mkdir()
            (sym_dir / "ext_link" / "precious.txt").write_text("worktree local\n", encoding="utf-8")

        _prs(gh, ("fix/hidden-edit", hidden_head, "MERGED"), ("fix/replaced-sym", sym_head, "MERGED"))
        inspected = repo.forge("doctor")
        assert str(hidden_dir) in inspected.stdout and str(sym_dir) in inspected.stdout, inspected.stdout
        assert _kept(repo, hidden_dir, "fix/hidden-edit") and _kept(repo, sym_dir, "fix/replaced-sym")

        done = repo.forge("doctor", "--fix")
        assert _gone(repo, hidden_dir, "fix/hidden-edit"), done.stdout + done.stderr
        assert _gone(repo, sym_dir, "fix/replaced-sym"), done.stdout + done.stderr
        assert precious.read_text(encoding="utf-8") == "outside data\n"

        hidden_copy = next((repo.path / ".git" / "forge" / "recovery" / "hidden-edit").glob("saved-*"))
        repo.git("fetch", "-q", str(hidden_copy / "snapshot.bundle"), "refs/recovery/worktree")
        assert repo.git("show", "FETCH_HEAD:cfg.ini") == "mode=local-hidden"

        sym_copy = next((repo.path / ".git" / "forge" / "recovery" / "replaced-sym").glob("saved-*"))
        repo.git("fetch", "-q", str(sym_copy / "snapshot.bundle"), "refs/recovery/worktree")
        assert repo.git("show", "FETCH_HEAD:cfg.ini") == "mode=sym-hidden"
        if os.name != "nt":
            assert repo.git("show", "FETCH_HEAD:ext_link/precious.txt") == "worktree local"
        return

    folder, merged_head, advanced_head = _setup_dirty_advanced(repo, tmp_path)
    recovery_dir = repo.path / ".git" / "forge" / "recovery" / "recover-me"
    pending_file = recovery_dir / "pending.json"

    if case == "older_merged_pr_does_not_override_newer_closed_pr":
        _prs(gh, ("fix/recover-me", merged_head, "MERGED"), ("fix/recover-me", advanced_head, "CLOSED"))
        doc = repo.forge("doctor", "--fix")
        assert _kept(repo, folder, "fix/recover-me"), doc.stdout + doc.stderr
        assert not recovery_dir.exists()
        nxt = repo.forge("next")
        assert nxt.returncode == 0, nxt.stdout + nxt.stderr
        assert _kept(repo, folder, "fix/recover-me")
        assert not recovery_dir.exists()
        return

    _prs(gh, ("fix/recover-me", merged_head, "MERGED"))
    gh.respond("pr", "list", "--state", "merged", stdout=json.dumps([{"headRefName": "fix/recover-me"}]))

    if case == "restore_advanced_and_dirty":
        # Enable repo-local autocrlf=true and core.eol=crlf with *.txt text in .gitattributes to
        # verify both verification and documented restore preserve exact LF-only bytes.
        repo.git("config", "core.autocrlf", "true")
        repo.git("config", "core.eol", "crlf")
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

        # Ignored private secret must never leak into the shared main Git object store.
        secret_bytes = b"PRIVATE_SECRET=topsecret\n"
        secret_oid = hashlib.sha1(f"blob {len(secret_bytes)}\0".encode("ascii") + secret_bytes).hexdigest()
        assert subprocess.run(["git", "cat-file", "-e", secret_oid], cwd=repo.path).returncode != 0
        if os.name != "nt":
            for private_dir in (recovery_dir.parent, recovery_dir, copies[0]):
                assert stat.S_IMODE(private_dir.stat().st_mode) & 0o077 == 0
            for private_file in (bundle, copies[0] / "manifest.json"):
                assert stat.S_IMODE(private_file.stat().st_mode) & 0o077 == 0

        # Exercise the documented chained restore commands against an existing subdirectory inside
        # the shared repository: creation must fail without importing secrets or overwriting files.
        def _documented_restore(target: Path) -> str:
            t = f'"{target}"' if os.name == "nt" else f"'{target}'"
            gd = f'"{target / ".git"}"' if os.name == "nt" else f"'{target / '.git'}'"
            b = f'"{bundle}"' if os.name == "nt" else f"'{bundle}'"
            git_target = f"git --git-dir={gd} --work-tree={t}"
            cfg = ("-c core.autocrlf=false -c core.eol=lf"
                   if os.name == "nt"
                   else "-c core.autocrlf=false -c core.eol=lf -c core.symlinks=true")
            setup = ([f"mkdir {t}", f'icacls {t} /inheritance:r /grant:r "%USERNAME%:(OI)(CI)F"']
                     if os.name == "nt" else [f"mkdir -m 700 {t}"])
            steps = [
                *setup,
                f"git clone -q --shared --no-checkout . {t}",
                f"{git_target} fetch {b} refs/recovery/head:refs/heads/restore/fix-recover-me",
                f"{git_target} {cfg} checkout -q restore/fix-recover-me",
                f"{git_target} fetch {b} refs/recovery/worktree",
                f"{git_target} {cfg} read-tree --reset -u FETCH_HEAD",
                f"{git_target} fetch {b} refs/recovery/index",
                f"{git_target} read-tree --reset FETCH_HEAD",
            ]
            return " && ".join(steps) if os.name == "nt" else " \\\n  && ".join(steps)

        shell_cmd = (lambda script: ["cmd", "/c", script]) if os.name == "nt" else (lambda script: ["sh", "-c", script])
        global_cfg = tmp_path / "global.gitconfig"
        global_cfg.write_text("[core]\n\tsymlinks = false\n\tautocrlf = true\n\teol = crlf\n", encoding="utf-8")
        restore_env = {**os.environ, "GIT_CONFIG_GLOBAL": str(global_cfg)}
        existing = repo.path / "existing-subdir"
        existing.mkdir()
        (existing / "keep.txt").write_text("keep subdir\n", encoding="utf-8")
        orig_app = (repo.path / "app.py").read_bytes()
        (repo.path / "app.py").write_text("unrelated main edit\n", encoding="utf-8")
        failed_restore = subprocess.run(shell_cmd(_documented_restore(existing)), cwd=repo.path,
                                        env=restore_env, text=True, capture_output=True)
        assert failed_restore.returncode != 0, failed_restore.stdout + failed_restore.stderr
        assert subprocess.run(["git", "cat-file", "-e", secret_oid], cwd=repo.path).returncode != 0
        assert (existing / "keep.txt").read_text(encoding="utf-8") == "keep subdir\n"
        assert (repo.path / "app.py").read_text(encoding="utf-8") == "unrelated main edit\n"
        (repo.path / "app.py").write_bytes(orig_app)
        shutil.rmtree(existing)

        # Run the exact documented chained restore commands into a fresh destination outside the repo.
        restored = tmp_path / "restored-checkout"
        restored_run = subprocess.run(shell_cmd(_documented_restore(restored)), cwd=repo.path,
                                      env=restore_env, text=True, capture_output=True)
        assert restored_run.returncode == 0, restored_run.stdout + restored_run.stderr

        # Restoring into the private isolated clone must still keep private blobs out of main's store.
        assert subprocess.run(["git", "cat-file", "-e", secret_oid], cwd=repo.path).returncode != 0
        if os.name != "nt":
            assert stat.S_IMODE(restored.stat().st_mode) & 0o077 == 0

        assert repo.git("rev-parse", "HEAD", cwd=restored) == advanced_head
        assert repo.git("show", ":staged.txt", cwd=restored) == "staged edit"
        assert repo.git("show", ":uv.lock", cwd=restored) == "version = 2"
        assert (restored / "uv.lock").read_bytes() == b"version = 3\n"
        assert (restored / "app.py").read_bytes() == b"print('v2')\n"
        assert (restored / "report.txt").read_bytes() == b"ignored report bytes\n"
        assert (restored / ".env").read_bytes() == secret_bytes
        assert (restored / "notes.txt").read_bytes() == b"untracked notes\n"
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
        # Keep the bundle header intact and corrupt only the pack payload so header-only verify would miss it.
        _install(repo.bin, "git", f"""#!{sys.executable}
from pathlib import Path
import subprocess, sys
args = sys.argv[1:]
rc = subprocess.call([{real_git!r}, *args])
if rc == 0 and args[:2] == ["bundle", "create"]:
    p = Path(args[2])
    raw = p.read_bytes()
    hdr_end = raw.index(b"\\n\\n") + 2
    damaged = bytearray(raw[:hdr_end + max(12, (len(raw) - hdr_end) // 2)])
    damaged[-1] ^= 0xFF
    p.write_bytes(bytes(damaged))
sys.exit(rc)
""")
        nxt = repo.forge("next")
        assert nxt.returncode == 0, nxt.stdout + nxt.stderr
        assert _kept(repo, folder, "fix/recover-me"), nxt.stdout + nxt.stderr
        assert "The fix recover-me is merged" in nxt.stdout, nxt.stdout
        assert not pending_file.exists()
        assert not list(recovery_dir.glob("saved-*"))
        queue = repo.forge("next", "--queue")
        assert queue.returncode == 0 and "[recover-me]" in queue.stdout, queue.stdout

        done = repo.forge("doctor", "--fix")
        assert _kept(repo, folder, "fix/recover-me"), done.stdout + done.stderr
        assert "could not verify the saved copy" in done.stdout.lower(), done.stdout
        assert not pending_file.exists()
        assert not list(recovery_dir.glob("saved-*"))
        assert (folder / "uv.lock").read_text(encoding="utf-8") == "version = 3\n"
        assert (folder / "report.txt").read_text(encoding="utf-8") == "ignored report bytes\n"
        return

    if case == "git_remove_failure_and_retry_registered":
        repo.git("config", "core.autocrlf", "true")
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
        q_pending = repo.forge("next", "--queue")
        assert q_pending.returncode == 0 and q_pending.stdout.count("[recover-me]") == 1, q_pending.stdout
        copies = list(recovery_dir.glob("saved-*"))
        assert len(copies) == 1
        assert folder.exists()

        # Doctor --fix failure also surfaces both the saved copy path and the recovery fix.
        doc_fail = repo.forge("doctor", "--fix")
        assert str(copies[0]) in doc_fail.stdout and "forge doctor --fix" in doc_fail.stdout, doc_fail.stdout

        # Unfamiliar state added to the registered checkout prevents automatic retry from removing it.
        fail_flag.unlink()
        record = json.loads(pending_file.read_text(encoding="utf-8"))
        active_dir = Path(record["moved_path"]) if Path(record["moved_path"]).exists() else folder
        (active_dir / "unfamiliar.txt").write_text("new work after save\n", encoding="utf-8")
        blocked = repo.forge("next")
        assert blocked.returncode == 0, blocked.stdout + blocked.stderr
        assert active_dir.exists() and pending_file.is_file()
        assert (active_dir / "unfamiliar.txt").read_text(encoding="utf-8") == "new work after save\n"

        # Once unfamiliar state is gone, retry still refuses a Windows directory junction on retry.
        (active_dir / "unfamiliar.txt").unlink()
        if os.name == "nt":
            outside_retry = tmp_path / "outside-retry-junc"
            outside_retry.mkdir()
            precious_retry = outside_retry / "precious.txt"
            precious_retry.write_text("outside retry data\n", encoding="utf-8")
            subprocess.run(["cmd", "/c", "mklink", "/J", str(active_dir / "ext_junc"), str(outside_retry)],
                           check=True, capture_output=True, text=True)
            junc_blocked = repo.forge("next")
            assert junc_blocked.returncode == 0, junc_blocked.stdout + junc_blocked.stderr
            assert active_dir.exists() and pending_file.is_file()
            assert precious_retry.read_text(encoding="utf-8") == "outside retry data\n"
            subprocess.run(["cmd", "/c", "rmdir", str(active_dir / "ext_junc")], check=True, capture_output=True)
        # Simulate Windows default text-mode CRLF on .git/objects/info/alternates: Git rejects
        # trailing CR in alternates, so pending-cleanup retry must write LF-only bytes.
        launcher = repo.bin / "forge"
        crlf_guard = (
            "import io as _io, pathlib as _pathlib\n"
            "_real_io_open = _io.open\n"
            "def _win_alt_open(file, mode='r', buffering=-1, encoding=None, errors=None, newline=None, *a, **kw):\n"
            "    if ('w' in mode or 'a' in mode) and 'b' not in mode and newline is None:\n"
            "        if _pathlib.Path(file).parts[-3:] == ('objects', 'info', 'alternates'):\n"
            "            newline = '\\r\\n'\n"
            "    return _real_io_open(file, mode, buffering, encoding, errors, newline, *a, **kw)\n"
            "_io.open = _win_alt_open\n"
        )
        launcher.write_text(
            launcher.read_text("utf-8").replace("from forge.cli import main", crlf_guard + "from forge.cli import main", 1),
            encoding="utf-8",
        )
        retried = repo.forge("next")
        assert retried.returncode == 0, retried.stdout + retried.stderr
        assert _gone(repo, folder, "fix/recover-me") and not active_dir.exists(), retried.stdout + retried.stderr
        assert not pending_file.exists()
        assert "The fix recover-me " not in retried.stdout, retried.stdout
        q_done = repo.forge("next", "--queue")
        assert q_done.returncode == 0 and "[recover-me]" not in q_done.stdout, q_done.stdout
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
    bundle_path = copies[0] / "snapshot.bundle"
    bundle_bytes = bundle_path.read_bytes()

    # Retry through next and doctor --fix keeps the unregistered leftover, pending row, and original copy.
    again = repo.forge("next")
    assert again.returncode == 0, again.stdout + again.stderr
    assert again.stdout.count("The fix recover-me is merged. Its cleanup is still pending.") == 1, again.stdout
    assert leftover.is_dir() and pending_file.is_file()
    doc_fix = repo.forge("doctor", "--fix")
    assert str(leftover) in doc_fix.stdout and str(copies[0]) in doc_fix.stdout, doc_fix.stdout
    assert leftover.is_dir() and pending_file.is_file()
    assert bundle_path.read_bytes() == bundle_bytes

    # Even after the leftover folder is removed, a damaged pack (header intact) keeps the pending row in the queue.
    shutil.rmtree(leftover)
    _corrupt_bundle_pack(bundle_path)
    damaged_next = repo.forge("next")
    assert damaged_next.returncode == 0, damaged_next.stdout + damaged_next.stderr
    assert pending_file.is_file()
    assert "The fix recover-me is merged. Its cleanup is still pending." in damaged_next.stdout, damaged_next.stdout
    damaged_queue = repo.forge("next", "--queue")
    assert damaged_queue.returncode == 0 and "[recover-me]" in damaged_queue.stdout, damaged_queue.stdout

    # Once a usable bundle is present and both paths are gone, retry clears pending.json and drops the queue row.
    bundle_path.write_bytes(bundle_bytes)
    cleared = repo.forge("next")
    assert cleared.returncode == 0, cleared.stdout + cleared.stderr
    assert not pending_file.exists()
    assert "The fix recover-me " not in cleared.stdout, cleared.stdout
    cleared_queue = repo.forge("next", "--queue")
    assert cleared_queue.returncode == 0 and "[recover-me]" not in cleared_queue.stdout, cleared_queue.stdout
    assert bundle_path.read_bytes() == bundle_bytes
