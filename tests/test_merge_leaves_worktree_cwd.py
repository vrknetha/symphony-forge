"""forge merge, forge land and cleanup_merged_worktree move cwd out of the merged worktree before moving it."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from test_close import GREEN, env  # noqa: F401 -- pytest fixture import
from test_codex_worker import ROOT
from test_merge_command import _merge_at_github

pytestmark = pytest.mark.platform

STORY = "fix/windows-worktree-cleanup-cwd"

_GUARD_MOVE = '''\
import os as _os, pathlib as _pathlib, subprocess as _subprocess
_real_run = _subprocess.run
_real_popen = _subprocess.Popen
_live_children = []
class _GuardedPopen(_real_popen):
    def __init__(self, args, *a, **kw):
        _cwd = kw.get("cwd")
        self._guard_cwd = _pathlib.Path(_os.path.normcase(_os.path.realpath(_cwd if _cwd is not None else _os.getcwd())))
        super().__init__(args, *a, **kw)
        _live_children.append(self)
def _guarded_run(cmd, *a, **kw):
    if (isinstance(cmd, (list, tuple)) and len(cmd) >= 4
            and _pathlib.Path(str(cmd[0])).stem.lower() == "git"
            and list(cmd[1:3]) == ["worktree", "move"]):
        src = _pathlib.Path(_os.path.normcase(_os.path.realpath(cmd[3])))
        cur = _pathlib.Path(_os.path.normcase(_os.path.realpath(_os.getcwd())))
        child_holds = any(proc.poll() is None and proc._guard_cwd.is_relative_to(src) for proc in _live_children)
        if cur.is_relative_to(src) or child_holds:
            msg = f"fatal: failed to move '{cmd[3]}' to '{cmd[4]}': Permission denied\\n"
            text_mode = bool(kw.get("text") or kw.get("encoding") or kw.get("universal_newlines"))
            return _subprocess.CompletedProcess(
                cmd, 128, "" if text_mode else b"", msg if text_mode else msg.encode("utf-8"),
            )
    return _real_run(cmd, *a, **kw)
_subprocess.Popen = _GuardedPopen
_subprocess.run = _guarded_run
'''


def _short_path(path: Path) -> Path | None:
    if os.name != "nt":
        return None
    import ctypes
    buf = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))  # type: ignore[attr-defined] -- Windows-only kernel32 API
    return Path(buf.value) if length and buf.value != str(path) else None


def _swap_drive_case(path: Path) -> Path:
    raw = str(path)
    if len(raw) >= 2 and raw[1] == ":":
        head = raw[0].lower() if raw[0].isupper() else raw[0].upper()
        return Path(head + raw[1:])
    return path


def _parent_alias(tmp_path_factory, where: Path) -> tuple[Path, Path | None]:
    """Alias where's parent directory via symlink (or Windows short/case path) so Git moves the real directory."""
    alias_dir = tmp_path_factory.mktemp("wt-parent-alias")
    link = alias_dir / "parent"
    try:
        link.symlink_to(where.parent, target_is_directory=True)
        return link / where.name, link
    except OSError:
        return (_short_path(where) or _swap_drive_case(where)), None


def _ready_with_subdir(env):
    env.commit(env.repo.path, "forge.toml", (env.repo.path / "forge.toml").read_text("utf-8") + 'merge = "agent"\n')
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_fix()
    nested = where / "nested" / "sub"
    nested.mkdir(parents=True, exist_ok=True)
    (nested / "note.txt").write_text("inside subdir\n", encoding="utf-8")
    env.repo.git("add", "nested/sub/note.txt", cwd=where)
    env.repo.git("commit", "-qm", "Add nested file", cwd=where)
    env.open_pr("")
    env.checks(GREEN)
    closed = env.close(item)
    assert closed.returncode == 0, closed.stderr
    return item, where, nested


@pytest.mark.parametrize("command", ["merge", "land"])
def test_1_merge_leaves_worktree_cwd_before_move(env, tmp_path_factory, command):
    item, where, nested = _ready_with_subdir(env)
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    env.gh.respond("pr", "view", stdout=json.dumps({
        "number": 7, "state": "OPEN", "baseRefName": "main", "headRefOid": head,
        "headRefName": f"fix/{item}", "title": "Tidy readme", "isDraft": False, "body": "",
    }))
    _merge_at_github(env, item=item)

    launcher = env.repo.bin / "forge"
    launcher.write_text(
        launcher.read_text("utf-8").replace("from forge.cli import main", _GUARD_MOVE + "from forge.cli import main", 1),
        encoding="utf-8",
    )

    alt_worktree, parent_link = _parent_alias(tmp_path_factory, where)
    gitdir_file = env.repo.path / ".git" / "worktrees" / where.name / "gitdir"
    gitdir_file.write_text((alt_worktree / ".git").as_posix() + "\n", encoding="utf-8")

    merged = env.repo.forge(command, item, cwd=nested)

    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert f"Merged {item} and removed its worktree and local branch." in merged.stdout, merged.stdout
    assert not where.exists()
    assert not alt_worktree.exists()
    if parent_link is not None:
        assert parent_link.is_symlink()


def test_2_cleanup_merged_worktree_leaves_cwd_when_own_merge(env, tmp_path_factory):
    item, where, nested = _ready_with_subdir(env)
    branch = f"fix/{item}"
    head = env.repo.git("rev-parse", "HEAD", cwd=where)

    # Merge the branch into origin/main so cleanup_merged_worktree can safely remove it.
    env.repo.git("merge", "--squash", branch)
    env.repo.git("commit", "-qm", f"Merge {item}")
    env.repo.git("push", "-q", "origin", "main")

    # 1. With own_merge=False from inside the worktree, cleanup keeps the active checkout and cwd.
    keep_code = f"""\
import json, os, sys
from pathlib import Path
sys.path.insert(0, {str(ROOT / 'src')!r})
from forge import worktree_recovery
nested = Path({str(nested)!r})
worktree = Path({str(where)!r})
os.chdir(nested)
res = worktree_recovery.cleanup_merged_worktree(
    worktree, {item!r}, {branch!r}, worktree, merged_head={head!r}, own_merge=False,
)
print(json.dumps({{"removed": res.removed, "cwd": os.path.realpath(os.getcwd())}}))
"""
    kept = subprocess.run([sys.executable, "-c", keep_code], capture_output=True, text=True, check=True)
    kept_data = json.loads(kept.stdout)
    assert kept_data["removed"] is False
    assert Path(kept_data["cwd"]) == nested.resolve()
    assert where.exists()

    # 2. With own_merge=True and top=worktree from a subdirectory (via parent symlink or Windows short/case path),
    # cleanup_merged_worktree moves cwd out of the worktree before git worktree move and removes it.
    alt_worktree, parent_link = _parent_alias(tmp_path_factory, where)
    start_dir = alt_worktree / "nested" / "sub"

    clean_code = f"""\
import json, os, sys
from pathlib import Path
sys.path.insert(0, {str(ROOT / 'src')!r})
{_GUARD_MOVE}
from forge import worktree_recovery
worktree = Path({str(where)!r})
os.chdir(Path({str(start_dir)!r}))
res = worktree_recovery.cleanup_merged_worktree(
    worktree, {item!r}, {branch!r}, worktree, merged_head={head!r}, own_merge=True,
)
print(json.dumps({{"removed": res.removed, "message": res.message, "cwd": os.path.realpath(os.getcwd())}}))
"""
    cleaned = subprocess.run([sys.executable, "-c", clean_code], capture_output=True, text=True, check=True)
    cleaned_data = json.loads(cleaned.stdout)
    assert cleaned_data["removed"] is True, cleaned_data
    assert Path(cleaned_data["cwd"]) == env.repo.path.resolve()
    assert not where.exists()
    assert not alt_worktree.exists()
    if parent_link is not None:
        assert parent_link.is_symlink()
