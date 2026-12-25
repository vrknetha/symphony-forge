"""Verified local-work recovery and unified cleanup for merged worktrees."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.workflows import close_remote, githooks, recovery
from forge.workflows import lane_state as machine
from forge.workflows import plan_records

GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "Forge",
    "GIT_AUTHOR_EMAIL": "forge@local",
    "GIT_COMMITTER_NAME": "Forge",
    "GIT_COMMITTER_EMAIL": "forge@local",
}


@dataclass
class CleanupResult:
    removed: bool
    saved_copy: Path | None = None
    pending_path: Path | None = None
    leftover_path: Path | None = None
    branch_deleted: bool = False
    branch_error: str = ""
    message: str = ""
    fix: str = ""


def _invalidate_cache(top: Path) -> None:
    from forge.git import transport

    if transport._command_cache is not None:
        common = repo._common_path(top)
        transport._command_cache.pop(("pending recovery", common), None)
        transport._command_cache.pop(("worktree listing", common), None)


def _last(done: subprocess.CompletedProcess[str] | Exception) -> str:
    if not isinstance(done, (subprocess.CompletedProcess, subprocess.CalledProcessError)):
        return str(done).partition("\nNext: ")[0]
    return ((done.stderr or "").strip() or (done.stdout or "").strip()
            or f"exit code {done.returncode}").splitlines()[-1]


def _chmod_private(path: Path, mode: int) -> None:
    if os.name != "nt":
        os.chmod(path, mode)


def _mkdir_private(path: Path, *, stop_at: Path) -> None:
    chain: list[Path] = []
    cur = path
    while cur != stop_at and cur.is_relative_to(stop_at):
        chain.append(cur)
        cur = cur.parent
    for folder in reversed(chain):
        folder.mkdir(mode=0o700, exist_ok=True)
        _chmod_private(folder, 0o700)


def _write_private(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
    except Exception:
        with suppress(OSError):
            tmp.unlink()
        raise
    _chmod_private(tmp, 0o600)
    os.replace(tmp, path)
    _chmod_private(path, 0o600)


def _git_bytes(args: list[str], *, cwd: Path, data: bytes | None = None,
               env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([shutil.which("git") or "git", *args], cwd=cwd, input=data, capture_output=True, env=env)


RESTORE_GIT_CFG = (
    ("-c", "core.autocrlf=false", "-c", "core.eol=lf")
    if os.name == "nt"
    else ("-c", "core.autocrlf=false", "-c", "core.eol=lf", "-c", "core.symlinks=true")
)


def restore_commands(copy_dir: Path, branch: str, target_dir: str = "<restore-dir>") -> list[str]:
    """Documented chained Git commands that restore into a newly created private repository."""
    bundle = repo.quote(str(copy_dir / "snapshot.bundle"))
    restore_branch = f"restore/{branch.replace('/', '-')}"
    is_placeholder = target_dir.startswith("<")
    quoted_dir = target_dir if is_placeholder else repo.quote(target_dir)
    quoted_git_dir = f"{target_dir}/.git" if is_placeholder else repo.quote(str(Path(target_dir) / ".git"))
    git_target = f"git --git-dir={quoted_git_dir} --work-tree={quoted_dir}"
    cfg = " ".join(RESTORE_GIT_CFG)
    if os.name == "nt":
        owner = os.environ.get("USERNAME") or "%USERNAME%"
        owner_grant = repo.quote(f"{owner}:(OI)(CI)F")
        setup = [
            f"mkdir {quoted_dir}",
            f"icacls {quoted_dir} /inheritance:r /grant:r {owner_grant}",
        ]
    else:
        setup = [f"mkdir -m 700 {quoted_dir}"]
    steps = [
        *setup,
        f"git clone -q --shared --no-checkout . {quoted_dir}",
        f"{git_target} fetch {bundle} refs/recovery/head:refs/heads/{restore_branch}",
        f"{git_target} {cfg} checkout -q {restore_branch}",
        f"{git_target} fetch {bundle} refs/recovery/worktree",
        f"{git_target} {cfg} read-tree --reset -u FETCH_HEAD",
        f"{git_target} fetch {bundle} refs/recovery/index",
        f"{git_target} read-tree --reset FETCH_HEAD",
    ]
    if os.name == "nt":
        return [" && ".join(steps)]
    return [f"{steps[0]} \\", *(f"&& {step} \\" for step in steps[1:-1]), f"&& {steps[-1]}"]


def item_for_branch(branch: str, worktree: Path | None = None) -> str | None:
    """Resolve the Forge item key for a branch, if it has one."""
    from forge.git import item_records as task

    if worktree is not None and worktree.is_dir():
        with suppress(OSError, ValueError, repo.Refused, subprocess.SubprocessError):
            found = task.branch_item(branch, worktree)
            if found:
                return found[0]
    items = recovery._items(branch)
    return items[0] if len(items) == 1 else None


def _generated_hooks(worktree: Path) -> set[str]:
    hooks: set[str] = set()
    with suppress(repo.Refused, OSError, ValueError):
        for shim, expected in githooks.shims(worktree, repo.config(worktree)).items():
            if not shim.is_symlink() and shim.is_file() and shim.read_bytes() == expected.encode("utf-8"):
                with suppress(ValueError):
                    hooks.add(shim.relative_to(worktree).as_posix())
    return hooks


def _is_known_cache(rel: str, is_dir_entry: bool) -> bool:
    parts = Path(rel).parts
    if not parts:
        return False
    return (is_dir_entry and parts[-1] in repo.CACHES) or any(part in repo.CACHES for part in parts[:-1])


def _is_known_path(rel: str, hooks: set[str] | frozenset[str], caches: set[str] | frozenset[str]) -> bool:
    if rel in hooks:
        return True
    return any(rel == prefix or rel.startswith(prefix + "/") for prefix in caches)


def _is_junction(path: Path) -> bool:
    """Return True for a Windows directory junction (reparse mount point), False on POSIX."""
    if os.name != "nt":
        return False
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        with suppress(OSError):
            return bool(isjunction(path))
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not (getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)):
        return False
    tag = getattr(st, "st_reparse_tag", 0)
    if tag:
        return tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    return not path.is_symlink() and stat.S_ISDIR(st.st_mode)


def _unsafe_tree_reason(worktree: Path, hooks: set[str] | frozenset[str] = frozenset(),
                        caches: set[str] | frozenset[str] = frozenset(), *, check_git: bool = True) -> str | None:
    """Return a plain reason if worktree contains a Windows junction or nested .git outside disposable paths."""
    if os.name != "nt" and not check_git:
        return None
    if _is_junction(worktree):
        return "it contains a directory junction"
    stack = [worktree]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if current == worktree and entry.name == ".git":
                        continue
                    full = Path(entry.path)
                    if _is_junction(full):
                        return "it contains a directory junction"
                    rel = full.relative_to(worktree).as_posix()
                    known = _is_known_path(rel, hooks, caches)
                    if check_git and not known and entry.name == ".git":
                        return "it contains a nested Git repository"
                    if entry.is_dir(follow_symlinks=False) and (os.name == "nt" or not known):
                        stack.append(full)
        except OSError:
            return "Forge could not inspect all folders in it"
    return None


def _list_index_flags(worktree: Path) -> tuple[list[str], list[str]]:
    """Return (all_tracked_paths, assume_unchanged_or_skip_worktree_paths)."""
    listed = repo.run("git", "ls-files", "-v", "-z", cwd=worktree)
    listed.check_returncode()
    all_paths: list[str] = []
    hidden: list[str] = []
    for entry in listed.stdout.split("\0"):
        if len(entry) > 2:
            rel = entry[2:]
            all_paths.append(rel)
            if entry[0] != "H":
                hidden.append(rel)
    return all_paths, hidden


def _hidden_index_paths(worktree: Path) -> list[str]:
    """Return tracked paths flagged assume-unchanged or skip-worktree that git status skips."""
    try:
        return _list_index_flags(worktree)[1]
    except subprocess.SubprocessError:
        return []


def _converted_index_paths(worktree: Path, tracked: list[str]) -> tuple[list[str], list[tuple[str, bool]]]:
    """Return (always_filter_paths, [(text_path, expect_crlf)]) for tracked files with Git conversions."""
    if not tracked:
        return [], []
    done = repo.run(
        "git", "check-attr", "filter", "ident", "text", "eol", "working-tree-encoding", "-z", "--stdin",
        cwd=worktree, input="\0".join(tracked) + "\0",
    )
    if done.returncode:
        return list(tracked), []
    attrs: dict[str, dict[str, str]] = {}
    parts = done.stdout.split("\0")
    for i in range(0, len(parts) - 2, 3):
        attrs.setdefault(parts[i], {})[parts[i + 1]] = parts[i + 2]
    autocrlf = repo.run("git", "config", "--get", "core.autocrlf", cwd=worktree).stdout.strip().lower()
    core_eol = repo.run("git", "config", "--get", "core.eol", cwd=worktree).stdout.strip().lower()
    configured: dict[str, bool] = {}
    always_filter: list[str] = []
    text_targets: list[tuple[str, bool]] = []
    for rel in tracked:
        a = attrs.get(rel, {})
        filt = a.get("filter", "")
        has_filter = False
        if filt not in ("", "unspecified", "unset", "set"):
            active = configured.get(filt)
            if active is None:
                active = any(
                    (cfg := repo.run("git", "config", "--get", f"filter.{filt}.{k}", cwd=worktree)).returncode == 0
                    and bool(cfg.stdout.strip())
                    for k in ("clean", "process")
                )
                configured[filt] = active
            has_filter = active
        if (has_filter or a.get("ident") == "set"
                or a.get("working-tree-encoding", "") not in ("", "unspecified", "unset", "set")):
            always_filter.append(rel)
            continue
        text_attr, eol_attr = a.get("text", "unspecified"), a.get("eol", "unspecified")
        if text_attr != "unset" and (
            text_attr in ("set", "auto") or eol_attr in ("lf", "crlf") or autocrlf in ("true", "input")
        ):
            expect_crlf = eol_attr == "crlf" or (eol_attr != "lf" and (
                autocrlf == "true" or (text_attr in ("set", "auto") and (
                    core_eol == "crlf" or (core_eol in ("", "native") and os.name == "nt")
                ))
            ))
            text_targets.append((rel, expect_crlf))
    return always_filter, text_targets


def _path_matches_index(worktree: Path, rel: str, mode: str, oid: str, *, apply_filters: bool = False) -> bool:
    path = worktree / rel
    if not path.exists() and not path.is_symlink():
        return False
    cmd = ["cat-file", "--filters", f"--path={rel}", oid] if apply_filters and mode != "120000" else ["cat-file", "blob", oid]
    blob = _git_bytes(cmd, cwd=worktree)
    if blob.returncode:
        return False
    if mode == "120000":
        return path.is_symlink() and os.fsencode(os.readlink(path)) == blob.stdout
    if path.is_symlink() or not path.is_file():
        return False
    if os.name != "nt" and bool(path.lstat().st_mode & 0o111) != (mode == "100755"):
        return False
    return path.read_bytes() == blob.stdout


def _text_path_matches(worktree: Path, rel: str, mode: str, oid: str, blob: bytes | None, expect_crlf: bool) -> bool:
    path = worktree / rel
    if path.is_symlink() or not path.is_file():
        return False
    if os.name != "nt" and bool(path.lstat().st_mode & 0o111) != (mode == "100755"):
        return False
    disk = path.read_bytes()
    if blob is not None:
        if not expect_crlf and disk == blob:
            return True
        if expect_crlf and b"\0" not in blob and b"\r" not in blob and disk == blob.replace(b"\n", b"\r\n"):
            return True
    return _path_matches_index(worktree, rel, mode, oid, apply_filters=True)


def inspect_worktree(worktree: Path) -> tuple[set[str], set[str], list[str]]:
    """Return (generated_hooks, cache_prefixes, local_change_paths) without exempting tracked lockfiles."""
    status = repo.run(
        "git", "status", "--porcelain", "-z", "--no-renames",
        "--ignored=matching", "--untracked-files=all", cwd=worktree,
    )
    status.check_returncode()
    generated = _generated_hooks(worktree)
    hooks: set[str] = set()
    caches: set[str] = set()
    local: list[str] = []
    seen: set[str] = set()
    for entry in status.stdout.split("\0"):
        if not entry:
            continue
        code, raw = entry[:2], entry[3:]
        is_dir = raw.endswith("/")
        rel = raw.rstrip("/")
        if code == "??" and not is_dir and rel in generated:
            hooks.add(rel)
        elif code == "!!" and _is_known_cache(rel, is_dir):
            caches.add(rel)
        else:
            local.append(rel)
            seen.add(rel)
    all_tracked, hidden_all = _list_index_flags(worktree)
    hidden = [rel for rel in hidden_all if rel not in seen]
    hidden_set = set(hidden)
    ordinary = [rel for rel in dict.fromkeys(all_tracked) if rel not in seen and rel not in hidden_set]
    ignore_mode = (
        os.name != "nt"
        and repo.run("git", "config", "--type=bool", "--get", "core.fileMode", cwd=worktree).stdout.strip() == "false"
    )
    always_filter, text_targets = _converted_index_paths(worktree, ordinary)
    if hidden or ignore_mode or always_filter or text_targets:
        index = _read_index(worktree)
        if index is None:
            local.extend(dict.fromkeys([
                *hidden, *always_filter, *(r for r, _ in text_targets), *(ordinary if ignore_mode else []),
            ]))
        else:
            checked_mode: set[str] = set()
            for rel in hidden:
                checked_mode.add(rel)
                info = index.get(rel)
                if info is None or not _path_matches_index(worktree, rel, info[0], info[1]):
                    local.append(rel)
            for rel in always_filter:
                checked_mode.add(rel)
                info = index.get(rel)
                if info is None or not _path_matches_index(worktree, rel, info[0], info[1], apply_filters=True):
                    local.append(rel)
            if text_targets:
                main_dir = repo._common_path(worktree).parent
                oids = [index[r][1] for r, _ in text_targets if r in index and index[r][0] != "120000"]
                blobs = repo.blob_bytes(main_dir, oids)
                for rel, expect_crlf in text_targets:
                    checked_mode.add(rel)
                    info = index.get(rel)
                    if info is None:
                        local.append(rel)
                    elif info[0] != "120000" and not _text_path_matches(
                        worktree, rel, info[0], info[1], blobs.get(info[1]), expect_crlf,
                    ):
                        local.append(rel)
            if ignore_mode:
                for rel in ordinary:
                    if rel in checked_mode:
                        continue
                    info = index.get(rel)
                    if info is None:
                        local.append(rel)
                    elif info[0] in ("100644", "100755"):
                        path = worktree / rel
                        if path.is_symlink() or not path.is_file() or bool(path.lstat().st_mode & 0o111) != (info[0] == "100755"):
                            local.append(rel)
    return hooks, caches, local


def _read_index(worktree: Path, *, env: dict[str, str] | None = None) -> dict[str, tuple[str, str]] | None:
    """Return {rel: (mode, oid)} for the worktree index, or None if unmerged entries exist."""
    done = repo.run("git", "ls-files", "--stage", "-z", cwd=worktree, env=env)
    if done.returncode:
        return None
    entries: dict[str, tuple[str, str]] = {}
    for line in done.stdout.split("\0"):
        if not line:
            continue
        meta, _, rel = line.partition("\t")
        parts = meta.split()
        if len(parts) != 3 or parts[2] != "0":
            return None
        entries[rel] = (parts[0], parts[1])
    return entries


def _scan_worktree(worktree: Path, hooks: set[str], caches: set[str]) -> dict[str, tuple[str, bytes]]:
    """Collect every non-generated file and symlink in worktree as {rel: (mode, bytes_or_target)}."""
    if _is_junction(worktree):
        raise ValueError("Directory junction at worktree root")
    found: dict[str, tuple[str, bytes]] = {}
    for dirpath, dirnames, filenames in os.walk(worktree, followlinks=False):
        current = Path(dirpath)
        keep_dirs: list[str] = []
        for name in sorted(dirnames):
            full = current / name
            if current == worktree and name == ".git":
                continue
            rel = full.relative_to(worktree).as_posix()
            if _is_junction(full):
                raise ValueError(f"Directory junction at {rel}")
            if _is_known_path(rel, hooks, caches):
                continue
            if name == ".git":
                raise ValueError(f"Nested Git directory at {rel}")
            if full.is_symlink():
                found[rel] = ("120000", os.fsencode(os.readlink(full)))
            else:
                keep_dirs.append(name)
        dirnames[:] = keep_dirs
        for name in sorted(filenames):
            full = current / name
            if current == worktree and name == ".git":
                continue
            rel = full.relative_to(worktree).as_posix()
            if _is_junction(full):
                raise ValueError(f"Directory junction at {rel}")
            if _is_known_path(rel, hooks, caches):
                continue
            if name == ".git":
                raise ValueError(f"Nested Git file at {rel}")
            if full.is_symlink():
                found[rel] = ("120000", os.fsencode(os.readlink(full)))
            elif full.is_file():
                st = full.lstat()
                mode = "100755" if (os.name != "nt" and bool(st.st_mode & 0o111)) else "100644"
                found[rel] = (mode, full.read_bytes())
            else:
                raise ValueError(f"Unsupported special file at {rel}")
    return found


def _blob_oid(stage: Path, data: bytes) -> str:
    done = _git_bytes(["hash-object", "-w", "--no-filters", "--stdin"], cwd=stage, data=data)
    if done.returncode:
        raise ValueError(done.stderr.decode("utf-8", errors="replace").strip() or "git hash-object failed")
    return done.stdout.decode("ascii").strip()


def _fast_sha1(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def _init_with_alternates(target: Path, common_objects: Path, *, bare: bool = False) -> bool:
    cmd = ["git", "init", "--bare", "-q"] if bare else ["git", "init", "-q"]
    if repo.run(*cmd, cwd=target).returncode:
        return False
    alt = (target if bare else target / ".git") / "objects" / "info" / "alternates"
    alt.parent.mkdir(parents=True, exist_ok=True)
    # Git splits alternates only on LF; CRLF on Windows makes Git append CR to the object path.
    alt.write_bytes((common_objects.as_posix() + "\n").encode("utf-8"))
    return True


def _write_worktree_tree(stage: Path, worktree: Path, head: str, entries: dict[str, tuple[str, bytes]],
                         index_modes: dict[str, str]) -> str:
    with tempfile.TemporaryDirectory(prefix="forge-idx-") as td:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(td) / "index")}
        read = repo.run("git", "read-tree", head, cwd=stage, env=env)
        if read.returncode:
            raise ValueError(_last(read))
        head_entries = _read_index(stage, env=env)
        if head_entries is None:
            raise ValueError("git ls-files failed")
        use_sha1 = len(head) == 40
        updates: list[bytes] = []
        for rel in sorted(head_entries.keys() - entries.keys()):
            updates.append(f"0 {'0' * len(head)}\t{rel}\0".encode("utf-8"))
        for rel, (mode, data) in sorted(entries.items()):
            effective_mode = index_modes.get(rel, mode) if os.name == "nt" and mode != "120000" else mode
            existing = head_entries.get(rel)
            if use_sha1 and existing and existing == (effective_mode, _fast_sha1(data)):
                continue
            if existing and existing[0] == effective_mode and b"$Id:" in data:
                filtered = _git_bytes(["cat-file", "--filters", f"--path={rel}", existing[1]], cwd=worktree)
                if filtered.returncode == 0 and filtered.stdout == data:
                    continue
            oid = _blob_oid(stage, data)
            if existing == (effective_mode, oid):
                continue
            updates.append(f"{effective_mode} {oid}\t{rel}\0".encode("utf-8"))
        if updates:
            upd = _git_bytes(["update-index", "-z", "--index-info"], cwd=stage, data=b"".join(updates), env=env)
            if upd.returncode:
                raise ValueError(upd.stderr.decode("utf-8", errors="replace").strip() or "git update-index failed")
        tree = repo.run("git", "write-tree", cwd=stage, env=env)
        if tree.returncode:
            raise ValueError(_last(tree))
        return tree.stdout.strip()


def _next_copy_dir(main: Path, item: str) -> Path:
    forge_dir = repo.forge_dir(main)
    base = recovery.pending_path(main, item).parent
    _mkdir_private(base, stop_at=forge_dir)
    stamp = repo.now()[:19].replace("-", "").replace(":", "").replace("T", "-")
    for suffix in ("", *(f"-{n}" for n in range(2, 1000))):
        candidate = base / f"saved-{stamp}{suffix}"
        if not candidate.exists():
            candidate.mkdir(mode=0o700, parents=False, exist_ok=False)
            _chmod_private(candidate, 0o700)
            return candidate
    raise OSError(f"Could not allocate recovery directory under {base}")


def _save_copy(main: Path, item: str, branch: str, head: str, worktree: Path,
               merged_head: str | None) -> Path:
    hooks, caches, _ = inspect_worktree(worktree)
    real_index = _read_index(worktree)
    if real_index is None:
        raise ValueError("Worktree has unmerged or unreadable index entries.")
    wt_entries = _scan_worktree(worktree, hooks, caches)

    common = repo._common_path(main)
    common_objects = (common / "objects").resolve()
    wt_git_dir = repo.git("rev-parse", "--path-format=absolute", "--git-dir", cwd=worktree)

    copy_dir = _next_copy_dir(main, item)
    bundle = copy_dir / "snapshot.bundle"
    try:
        # Build all new recovery blobs, trees and commits in an isolated 0700 bare repo so
        # private files never enter the shared Git object database.
        with tempfile.TemporaryDirectory(prefix="forge-bundle-") as td:
            stage = Path(td) / "stage"
            stage.mkdir(mode=0o700)
            if not _init_with_alternates(stage, common_objects, bare=True):
                raise ValueError("git init failed")

            idx_env = {
                **os.environ,
                "GIT_DIR": wt_git_dir,
                "GIT_WORK_TREE": str(worktree),
                "GIT_OBJECT_DIRECTORY": str(stage / "objects"),
                "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(common_objects),
            }
            idx_tree_run = repo.run("git", "write-tree", cwd=worktree, env=idx_env)
            if idx_tree_run.returncode:
                raise ValueError(_last(idx_tree_run))
            index_tree = idx_tree_run.stdout.strip()
            wt_tree = _write_worktree_tree(stage, worktree, head, wt_entries, {k: v[0] for k, v in real_index.items()})

            commit_env = {**os.environ, **GIT_IDENTITY}
            idx_commit_run = repo.run("git", "commit-tree", index_tree, "-p", head,
                                      "-m", f"Saved staged index for {item}", cwd=stage, env=commit_env)
            if idx_commit_run.returncode:
                raise ValueError(_last(idx_commit_run))
            index_commit = idx_commit_run.stdout.strip()
            wt_commit_run = repo.run("git", "commit-tree", wt_tree, "-p", index_commit,
                                     "-m", f"Saved working tree for {item}", cwd=stage, env=commit_env)
            if wt_commit_run.returncode:
                raise ValueError(_last(wt_commit_run))
            worktree_commit = wt_commit_run.stdout.strip()

            repo.git("update-ref", "refs/recovery/head", head, cwd=stage)
            repo.git("update-ref", "refs/recovery/index", index_commit, cwd=stage)
            repo.git("update-ref", "refs/recovery/worktree", worktree_commit, cwd=stage)

            prereqs: list[str] = []
            landed = plan_records.landed_ref(main)
            mb = repo.run("git", "merge-base", head, landed, cwd=main)
            if mb.returncode == 0 and mb.stdout.strip() and mb.stdout.strip() != head:
                prereqs = [f"^{mb.stdout.strip()}"]
            else:
                parent = repo.run("git", "rev-parse", "--verify", "-q", f"{head}^", cwd=main)
                if parent.returncode == 0 and parent.stdout.strip():
                    prereqs = [f"^{parent.stdout.strip()}"]

            staged_bundle = Path(td) / "snapshot.bundle"
            bundled = repo.run(
                "git", "bundle", "create", str(staged_bundle),
                "refs/recovery/head", "refs/recovery/index", "refs/recovery/worktree",
                *prereqs, cwd=stage,
            )
            if bundled.returncode:
                raise ValueError(_last(bundled))
            _chmod_private(staged_bundle, 0o600)
            shutil.move(str(staged_bundle), str(bundle))
            _chmod_private(bundle, 0o600)

        manifest = {
            "item": item,
            "branch": branch,
            "head": head,
            "merged_head": merged_head,
            "index_commit": index_commit,
            "worktree_commit": worktree_commit,
            "saved_at": repo.now(),
            "original_path": worktree.resolve().as_posix(),
            "bundle": "snapshot.bundle",
        }
        _write_private(copy_dir / "manifest.json", json.dumps(manifest, indent=2) + "\n")
    except Exception:
        shutil.rmtree(copy_dir, ignore_errors=True)
        raise
    return copy_dir


def _bundle_prereqs(bundle: Path) -> list[str] | None:
    """Parse prerequisite commit OIDs from a v2/v3 Git bundle header."""
    prereqs: list[str] = []
    try:
        with bundle.open("rb") as handle:
            first = handle.readline()
            if first not in (b"# v2 git bundle\n", b"# v3 git bundle\n"):
                return None
            while True:
                line = handle.readline()
                if not line:
                    return None
                if line == b"\n":
                    break
                if line.startswith(b"-"):
                    oid = line[1:].split(None, 1)[0].decode("ascii")
                    if not recovery.OID.fullmatch(oid):
                        return None
                    prereqs.append(oid)
    except (OSError, UnicodeDecodeError):
        return None
    return prereqs


def _pack_oids(target: Path) -> set[str] | None:
    """Return every object OID physically stored in the packfiles unpacked into target."""
    idxs = list((target / ".git" / "objects" / "pack").glob("*.idx"))
    if not idxs:
        return None
    oids: set[str] = set()
    for idx in idxs:
        with idx.open("rb") as handle:
            shown = subprocess.run(
                [shutil.which("git") or "git", "show-index"],
                cwd=target, stdin=handle, capture_output=True, text=True,
            )
        if shown.returncode:
            return None
        for line in shown.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                oids.add(parts[1])
    return oids


def _reconstruct_to(main: Path, copy_dir: Path, target: Path) -> tuple[dict[str, Any], dict[str, tuple[str, str]], dict[str, tuple[str, bytes]]] | None:
    """Verify the bundle's pack and prerequisites, then reconstruct into target with documented settings."""
    manifest_path = copy_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        bundle = copy_dir / manifest["bundle"]
        head = manifest["head"]
        index_commit = manifest["index_commit"]
        worktree_commit = manifest["worktree_commit"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not bundle.is_file() or not all(isinstance(v, str) and recovery.OID.fullmatch(v)
                                       for v in (head, index_commit, worktree_commit)):
        return None
    prereqs = _bundle_prereqs(bundle)
    if prereqs is None:
        return None
    landed = plan_records.landed_ref(main)
    for prereq in prereqs:
        if repo.run("git", "merge-base", "--is-ancestor", prereq, landed, cwd=main).returncode:
            return None
    if repo.run("git", "bundle", "verify", str(bundle), cwd=main).returncode:
        return None

    common = repo._common_path(main)
    if not _init_with_alternates(target, (common / "objects").resolve()):
        return None

    # Unbundle runs index-pack --fix-thin so a damaged or truncated pack always fails even when
    # the bundle header is intact or main still holds some objects.
    unbundled = repo.run("git", "bundle", "unbundle", str(bundle), cwd=target)
    if unbundled.returncode:
        return None
    heads = {ref: oid for line in unbundled.stdout.splitlines() if len(pair := line.split()) == 2
             for oid, ref in [pair]}
    if (heads.get("refs/recovery/head") != head
            or heads.get("refs/recovery/index") != index_commit
            or heads.get("refs/recovery/worktree") != worktree_commit):
        return None

    pack_oids = _pack_oids(target)
    if pack_oids is None:
        return None
    needed_run = repo.run(
        "git", "rev-list", "--objects", head, index_commit, worktree_commit,
        *(f"^{oid}" for oid in prereqs), cwd=target,
    )
    if needed_run.returncode:
        return None
    needed_oids = {line.split()[0] for line in needed_run.stdout.splitlines() if line}
    if not needed_oids <= pack_oids:
        return None

    git_cfg = list(RESTORE_GIT_CFG)
    steps = [
        ["git", "update-ref", "refs/heads/recovered", head],
        ["git", *git_cfg, "checkout", "-q", "refs/heads/recovered"],
        ["git", *git_cfg, "read-tree", "--reset", "-u", worktree_commit],
        ["git", "read-tree", "--reset", index_commit],
    ]
    for cmd in steps:
        if repo.run(*cmd, cwd=target).returncode:
            return None
    if repo.run("git", "rev-parse", "HEAD", cwd=target).stdout.strip() != head:
        return None
    idx = _read_index(target)
    if idx is None:
        return None
    wt = _scan_worktree(target, set(), set())
    return manifest, idx, wt


def verify_saved_copy(main: Path, copy_dir: Path, *, source: Path | None = None,
                      expected_head: str | None = None) -> bool:
    """Verify Git history and full index/working-tree reconstruction of a saved copy."""
    if not copy_dir.is_dir():
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="forge-verify-") as td:
            reconstructed = _reconstruct_to(main, copy_dir, Path(td))
            if reconstructed is None:
                return False
            manifest, saved_idx, saved_wt = reconstructed
            if expected_head is not None and manifest["head"] != expected_head:
                return False
            if source is not None:
                hooks, caches, _ = inspect_worktree(source)
                src_idx = _read_index(source)
                if src_idx is None or src_idx != saved_idx:
                    return False
                src_wt = _scan_worktree(source, hooks, caches)
                if src_wt != saved_wt:
                    return False
            return True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _checkout_config_args(main: Path) -> list[str]:
    """Match main's effective checkout settings so clean-head comparison agrees with git reset."""
    args: list[str] = []
    for key in ("core.autocrlf", "core.eol", "core.symlinks", "core.filemode"):
        val = repo.run("git", "config", "--get", key, cwd=main)
        if val.returncode == 0 and val.stdout.strip():
            args.extend(["-c", f"{key}={val.stdout.strip()}"])
    return args


def _head_snapshot(main: Path, head: str) -> tuple[dict[str, tuple[str, str]], dict[str, tuple[str, bytes]]] | None:
    """Reconstruct the clean checkout at head into a temp dir for exact per-path comparison."""
    common = repo._common_path(main)
    with tempfile.TemporaryDirectory(prefix="forge-head-") as td:
        target = Path(td)
        if not _init_with_alternates(target, (common / "objects").resolve()):
            return None
        git_cfg = _checkout_config_args(main)
        if repo.run("git", *git_cfg, "read-tree", "--reset", "-u", head, cwd=target).returncode:
            return None
        idx = _read_index(target)
        if idx is None:
            return None
        return idx, _scan_worktree(target, set(), set())


def _matches_verified_or_head(main: Path, target: Path, head: str,
                              copy_dir: Path | None) -> tuple[bool, set[str], set[str]]:
    """Verify every index and working-tree path matches the verified copy or clean head."""
    try:
        hooks, caches, _ = inspect_worktree(target)
        actual_idx = _read_index(target)
        if actual_idx is None:
            return False, set(), set()
        actual_wt = _scan_worktree(target, hooks, caches)
        head_snap = _head_snapshot(main, head)
        if head_snap is None:
            return False, set(), set()
        head_idx, head_wt = head_snap
        saved_idx: dict[str, tuple[str, str]] | None = None
        saved_wt: dict[str, tuple[str, bytes]] | None = None
        if copy_dir is not None:
            with tempfile.TemporaryDirectory(prefix="forge-cmp-") as td:
                reconstructed = _reconstruct_to(main, copy_dir, Path(td))
                if reconstructed is None or reconstructed[0]["head"] != head:
                    return False, set(), set()
                _, saved_idx, saved_wt = reconstructed
        for actual, head_map, saved_map in ((actual_idx, head_idx, saved_idx), (actual_wt, head_wt, saved_wt)):
            for path in actual.keys() | head_map.keys() | (saved_map.keys() if saved_map is not None else set()):
                allowed = {head_map.get(path)} if saved_map is None else {head_map.get(path), saved_map.get(path)}
                if actual.get(path) not in allowed:
                    return False, set(), set()
        verified_extra = {path for path in actual_wt if path not in head_wt}
        return True, hooks, verified_extra
    except (OSError, ValueError, subprocess.SubprocessError):
        return False, set(), set()


def _write_pending(main: Path, item: str, branch: str, head: str,
                   original: Path, moved: Path, copy_dir: Path | None) -> Path:
    forge_dir = repo.forge_dir(main)
    pending = recovery.pending_path(main, item)
    _mkdir_private(pending.parent, stop_at=forge_dir)
    record = {
        "item": item,
        "branch": branch,
        "head": head,
        "original_path": original.resolve().as_posix(),
        "moved_path": moved.resolve().as_posix(),
        "saved_copy": copy_dir.relative_to(pending.parent).as_posix() if copy_dir is not None else None,
    }
    _write_private(pending, json.dumps(record, indent=2) + "\n")
    _invalidate_cache(main)
    return pending


def _has_symlink_ancestor(root: Path, path: Path) -> bool:
    if _is_junction(root):
        return True
    parent = path.parent
    while parent != root and parent.is_relative_to(root):
        if parent.is_symlink() or _is_junction(parent):
            return True
        parent = parent.parent
    return False


def _clear_verified(target: Path, head: str, hooks: set[str], verified_extra: set[str],
                    *, reset_tracked: bool) -> bool:
    for rel in sorted(hooks):
        path = target / rel
        if _has_symlink_ancestor(target, path) or _is_junction(path):
            return False
        if path.is_file() and not path.is_symlink():
            path.unlink(missing_ok=True)
    # Remove verified extra files BEFORE git reset --hard so restoring a tracked directory
    # symlink can never cause subsequent unlinks to follow it outside the worktree.
    for rel in sorted(verified_extra, key=lambda name: (-len(Path(name).parts), name)):
        path = target / rel
        if _has_symlink_ancestor(target, path) or _is_junction(path):
            return False
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
        parent = path.parent
        while parent != target and parent.is_relative_to(target):
            if parent.is_symlink() or _is_junction(parent):
                break
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    if reset_tracked:
        hidden = _hidden_index_paths(target)
        if hidden:
            unflag = repo.run("git", "update-index", "--no-assume-unchanged", "--no-skip-worktree",
                              "--", *hidden, cwd=target)
            if unflag.returncode:
                return False
        reset = repo.run("git", "reset", "--hard", "-q", head, cwd=target)
        if reset.returncode:
            return False
    return True


def _delete_branch(main: Path, branch: str, head: str) -> tuple[bool, str]:
    ref = f"refs/heads/{branch}"
    shown = repo.run("git", "show-ref", "--hash", "--verify", ref, cwd=main)
    if shown.returncode != 0 or shown.stdout.strip() != head:
        return True, ""
    deleted = repo.run("git", "branch", "-D", branch, cwd=main)
    if deleted.returncode:
        return False, _last(deleted)
    return True, ""


def _move_worktree(main: Path, src: Path, dst: Path) -> subprocess.CompletedProcess[str]:
    done = repo.run("git", "worktree", "move", str(src), str(dst), cwd=main)
    _invalidate_cache(main)
    return done


def _clear_pending(main: Path, pending: Path) -> None:
    pending.unlink(missing_ok=True)
    _invalidate_cache(main)


def _restore_moved(main: Path, moved: Path, original: Path, scratch: Path,
                   pending: Path | None, *, needs_save: bool) -> tuple[subprocess.CompletedProcess[str], Path | None]:
    restored = _move_worktree(main, moved, original)
    if not restored.returncode:
        with suppress(OSError):
            scratch.rmdir()
        if pending is not None and not needs_save:
            _clear_pending(main, pending)
            pending = None
    return restored, pending


def _registered_entry(main: Path, target: Path) -> dict[str, str] | None:
    resolved = target.resolve()
    for entry in plan_records.live_worktree_entries(main):
        if Path(entry["worktree"]).resolve() == resolved:
            return entry
    return None


def cleanup_merged_worktree(
    top: Path, item: str | None, branch: str, worktree: Path, *,
    merged_head: str | None = None, own_merge: bool = False, locked: bool = False,
) -> CleanupResult:
    """Save and verify local work if present, then safely move and remove a confirmed-merged worktree."""
    from forge.workflows import run_records

    common = repo._common_path(top)
    main = common.parent
    resolved_worktree = worktree.resolve()
    protected = {main.resolve()} if own_merge else {main.resolve(), top.resolve()}
    if not resolved_worktree.exists():
        return CleanupResult(removed=True, message=f"Worktree at {resolved_worktree} was already removed.")
    if resolved_worktree in protected:
        return CleanupResult(removed=False, message=f"Forge kept the active checkout at {resolved_worktree}.")
    if own_merge:
        repo.leave_folder(resolved_worktree, main)
    if (resolved_worktree / ".gitmodules").exists():
        return CleanupResult(removed=False, message=f"Forge kept {resolved_worktree} because it has submodules.")
    if reason := _unsafe_tree_reason(resolved_worktree, check_git=False):
        return CleanupResult(removed=False, message=f"Forge kept {resolved_worktree} because {reason}.")
    ref = f"refs/heads/{branch}"
    if repo.run("git", "rev-parse", "--symbolic-full-name", "HEAD", cwd=resolved_worktree).stdout.strip() != ref:
        return CleanupResult(removed=False, message=f"Forge kept {resolved_worktree} because HEAD moved off {branch}.")
    head = repo.run("git", "show-ref", "--hash", "--verify", "HEAD", cwd=resolved_worktree).stdout.strip()
    if not recovery.OID.fullmatch(head):
        return CleanupResult(removed=False, message=f"Forge could not read HEAD for {resolved_worktree}.")
    if run_records._checkout_in_use(resolved_worktree, ignore_ancestors=own_merge):
        return CleanupResult(removed=False, message=f"Forge kept {resolved_worktree} while a program uses it.")

    hooks, caches, local = inspect_worktree(resolved_worktree)
    if reason := _unsafe_tree_reason(resolved_worktree, hooks, caches):
        return CleanupResult(removed=False, message=f"Forge kept {resolved_worktree} because {reason}.")
    advanced = merged_head is not None and head != merged_head
    needs_save = bool(local) or advanced
    if needs_save and not item:
        return CleanupResult(removed=False, message=f"Forge kept {resolved_worktree} because it has no item record.")

    lock_key = item or branch.partition("/")[2]
    guard = nullcontext(True) if locked else close_remote.worktree_cleanup(main, lock_key, own_merge=own_merge)
    with guard as allowed:
        if not allowed:
            return CleanupResult(removed=False, message=f"Forge kept {resolved_worktree} while another command uses it.")
        copy_dir: Path | None = None
        if needs_save:
            try:
                assert item is not None
                copy_dir = _save_copy(main, item, branch, head, resolved_worktree, merged_head)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                return CleanupResult(
                    removed=False,
                    message=f"Forge could not save local work from {resolved_worktree}: {_last(exc)}",
                    fix="check the worktree and run forge doctor --fix",
                )
            if not verify_saved_copy(main, copy_dir, source=resolved_worktree, expected_head=head):
                shutil.rmtree(copy_dir, ignore_errors=True)
                return CleanupResult(
                    removed=False,
                    message=f"Forge could not verify the saved copy of {resolved_worktree}, so it left the folder in place.",
                    fix="check the worktree and run forge doctor --fix",
                )

        scratch = Path(tempfile.mkdtemp(prefix=".forge-tidy-", dir=resolved_worktree.parent))
        moved = scratch / "worktree"
        pending: Path | None = None
        if item:
            pending = _write_pending(main, item, branch, head, resolved_worktree, moved, copy_dir)

        done_move = _move_worktree(main, resolved_worktree, moved)
        if done_move.returncode:
            with suppress(OSError):
                scratch.rmdir()
            return CleanupResult(
                removed=False, saved_copy=copy_dir, pending_path=pending, leftover_path=resolved_worktree,
                message=f"Forge couldn't remove {resolved_worktree}: {_last(done_move)}",
                fix="unlock it or close programs using it, then forge doctor --fix",
            )

        in_use = run_records._checkout_in_use(moved, ignore_ancestors=own_merge)
        head_ok = (
            not (moved / ".gitmodules").exists()
            and not _unsafe_tree_reason(moved, check_git=False)
            and repo.run("git", "rev-parse", "--symbolic-full-name", "HEAD", cwd=moved).stdout.strip() == ref
            and repo.run("git", "show-ref", "--hash", "--verify", "HEAD", cwd=moved).stdout.strip() == head
        )
        matched = False
        moved_hooks: set[str] = set()
        verified_extra: set[str] = set()
        if not in_use and head_ok:
            if needs_save:
                assert copy_dir is not None
                matched = verify_saved_copy(main, copy_dir, source=moved, expected_head=head)
                if matched:
                    matched, moved_hooks, verified_extra = _matches_verified_or_head(main, moved, head, copy_dir)
            else:
                moved_hooks, moved_caches, moved_local = inspect_worktree(moved)
                matched = not moved_local and not _unsafe_tree_reason(moved, moved_hooks, moved_caches)

        if in_use or not head_ok or not matched:
            restored, pending = _restore_moved(main, moved, resolved_worktree, scratch, pending, needs_save=needs_save)
            if not restored.returncode:
                return CleanupResult(
                    removed=False, saved_copy=copy_dir, pending_path=pending, leftover_path=resolved_worktree,
                    message=f"Forge kept {resolved_worktree} because it changed or is still in use.",
                )
            return CleanupResult(
                removed=False, saved_copy=copy_dir, pending_path=pending, leftover_path=moved,
                message=f"Forge kept the worktree at {moved}: {_last(restored)}",
                fix=f"git worktree move {repo.quote(str(moved))} {repo.quote(str(resolved_worktree))}",
            )

        if not _clear_verified(moved, head, moved_hooks, verified_extra, reset_tracked=needs_save):
            return CleanupResult(
                removed=False, saved_copy=copy_dir, pending_path=pending, leftover_path=moved,
                message=f"Forge could not clear verified changes in {moved}.",
                fix="check the worktree and run forge doctor --fix",
            )

        removed = repo.run("git", "-c", "status.showUntrackedFiles=all", "worktree", "remove", str(moved), cwd=main)
        _invalidate_cache(main)
        if removed.returncode:
            registered = _registered_entry(main, moved)
            if registered is not None and moved.exists() and not resolved_worktree.exists():
                restored, pending = _restore_moved(main, moved, resolved_worktree, scratch, pending, needs_save=needs_save)
                if not restored.returncode:
                    return CleanupResult(
                        removed=False, saved_copy=copy_dir, pending_path=pending, leftover_path=resolved_worktree,
                        message=f"Forge couldn't remove {resolved_worktree}: {_last(removed)}",
                        fix="unlock it or close programs using it, then forge doctor --fix",
                    )
            leftover = moved if moved.exists() else resolved_worktree
            return CleanupResult(
                removed=False, saved_copy=copy_dir, pending_path=pending, leftover_path=leftover,
                message=f"Forge couldn't remove {leftover}: {_last(removed)}",
                fix=f"close any program using {leftover}, then forge doctor --fix",
            )

        with suppress(OSError):
            scratch.rmdir()
        branch_ok, branch_err = _delete_branch(main, branch, head)
        if pending is not None:
            both_gone = not resolved_worktree.exists() and not moved.exists()
            copy_ok = copy_dir is None or verify_saved_copy(main, copy_dir, expected_head=head)
            if both_gone and copy_ok:
                _clear_pending(main, pending)
                pending = None
        return CleanupResult(
            removed=True, saved_copy=copy_dir, pending_path=pending,
            branch_deleted=branch_ok, branch_error=branch_err,
        )


def finish_pending(top: Path, record: dict[str, Any], *, report=None) -> bool:
    """Retry a pending cleanup record under the existing checkout protection and cleanup lock."""
    from forge.workflows import run_records

    item = record.get("item")
    if not isinstance(item, str) or not repo.ITEM.fullmatch(item):
        return False
    valid = recovery.pending_cleanups(top).get(item)
    if valid != record:
        return False
    common = repo._common_path(top)
    main = common.parent
    pending = recovery.pending_path(main, item)
    if not pending.is_file():
        return False

    branch = record["branch"]
    head = record["head"]
    original = Path(record["original_path"])
    moved = Path(record["moved_path"])
    saved_rel = record["saved_copy"]
    copy_dir = (pending.parent / saved_rel) if saved_rel is not None else None
    saved_note = f" Saved local work is at {copy_dir}." if copy_dir is not None else ""
    protected = {main.resolve(), top.resolve()}

    with close_remote.worktree_cleanup(main, item) as allowed:
        if not allowed:
            return False
        if original.resolve() in protected or moved.resolve() in protected:
            return False
        live = {Path(folder).resolve() for run in machine.entries()
                if (folder := run.get("checkout_root") or run.get("repo"))}
        if original.resolve() in live or moved.resolve() in live:
            return False
        if copy_dir is not None and not verify_saved_copy(main, copy_dir, expected_head=head):
            if report is not None:
                report(f"Forge could not verify the saved copy for {item} at {copy_dir}.",
                       "check the saved copy and worktree before removing anything")
            return False

        if not original.exists() and not moved.exists():
            _delete_branch(main, branch, head)
            _clear_pending(main, pending)
            return True

        existing = [path for path in (moved, original) if path.exists()]
        entries = {Path(e["worktree"]).resolve(): e for e in plan_records.live_worktree_entries(main)}
        unregistered = [path for path in existing if path.resolve() not in entries]
        if unregistered:
            leftover = unregistered[0]
            if report is not None:
                report(f"Forge kept an unregistered leftover folder for {item} at {leftover}.{saved_note}",
                       f"check the saved copy and remove {leftover} when ready")
            return False

        ref = f"refs/heads/{branch}"
        for target in existing:
            entry = entries[target.resolve()]
            if entry.get("branch") != ref or entry.get("HEAD") != head:
                return False
            if (target / ".gitmodules").exists() or _unsafe_tree_reason(target, check_git=False) or run_records._checkout_in_use(target):
                return False
            ok, hooks, verified_extra = _matches_verified_or_head(main, target, head, copy_dir)
            if not ok:
                return False
            remove_at = target
            if target.resolve() == original.resolve():
                moved.parent.mkdir(parents=True, exist_ok=True)
                mv = _move_worktree(main, original, moved)
                if mv.returncode:
                    if report is not None:
                        report(f"Forge couldn't remove {original}: {_last(mv)}.{saved_note}",
                               "unlock it or close programs using it, then forge doctor --fix")
                    return False
                ok = False
                if not _unsafe_tree_reason(moved, check_git=False) and not run_records._checkout_in_use(moved):
                    ok, hooks, verified_extra = _matches_verified_or_head(main, moved, head, copy_dir)
                if not ok:
                    _move_worktree(main, moved, original)
                    return False
                remove_at = moved

            if not _clear_verified(remove_at, head, hooks, verified_extra, reset_tracked=copy_dir is not None):
                return False
            removed = repo.run("git", "-c", "status.showUntrackedFiles=all", "worktree", "remove",
                               str(remove_at), cwd=main)
            _invalidate_cache(main)
            if removed.returncode:
                if report is not None:
                    report(f"Forge couldn't remove {remove_at}: {_last(removed)}.{saved_note}",
                           f"close any program using {remove_at}, then forge doctor --fix")
                return False
            if remove_at.parent.name.startswith(".forge-tidy-"):
                with suppress(OSError):
                    remove_at.parent.rmdir()

        if not original.exists() and not moved.exists():
            _delete_branch(main, branch, head)
            if copy_dir is None or verify_saved_copy(main, copy_dir, expected_head=head):
                _clear_pending(main, pending)
                return True
        return False
