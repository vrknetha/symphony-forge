"""Release-pin selection, launch, and handoff across installed and checkout Forge runs."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

from forge import __version__
from forge.git.item_records import _item_file
from forge.git.settings import _pin
from forge.git.transport import command_fact, fetch_tags, default_branch, forge_dir, resolve_commit, run
from forge.state.locks import _unlock
from forge.state.run_files import read_record
from forge.state.settings import VERSION

_active_lock = None
_worktree_releases: set[Callable[[], None]] = set()


def main_ref() -> str:
    """The default branch as the remote has it, freshly fetched: merged work lives there."""
    fetch_tags(prune=True).check_returncode()
    return f"origin/{default_branch()}"


def release_for_handoff() -> None:
    """Release this process's locks before it waits for the replacement command."""
    _release_lock()
    for release in _worktree_releases:
        release()


def _release_lock() -> None:
    """Release this process's per-item land lock before handing off to another Forge release."""
    global _active_lock
    if _active_lock is not None:
        _unlock(_active_lock)
        _active_lock.close()
        _active_lock = None


def checkout_command(top: Path) -> list[str] | None:
    """Run the Forge source project even before its version is available as a package."""
    if not all((top / name).is_file() for name in ("src/forge/cli.py", "uv.lock", "forge.toml")):
        return None
    try:
        if tomllib.loads((top / "forge.toml").read_text("utf-8")).get("repo") == "forge-source":
            return [shutil.which("uv") or "uv", "run", "--frozen", "--project", str(top), "forge"]
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        pass  # Let the normal config check report malformed settings.
    return None


def opening_pin(top: Path, item: str) -> str:
    """Read the build round's pin before handback restores any settings it changed."""
    pending = read_record(_item_file(top, item, ".json", "Build")).get("pending") or {}
    if pending.get("merge_recovery"):
        return pending["merge_recovery"]
    if not pending.get("head"):
        return ""
    handed = run("git", "show", f"{pending['head']}:forge.toml", cwd=pending["checkout"])
    return _pin(handed.stdout)


def start_base(top: Path) -> str:
    """Keep runtime selection and branch creation on the same fetched commit."""
    def fetch() -> str:
        if base := os.environ.pop("FORGE_START_BASE", ""):
            return resolve_commit(top, base)
        return resolve_commit(top, main_ref())

    return command_fact("start base", top, fetch)


def _starts_work(words: str, item: str, top: Path) -> bool:
    if words == "fix start":
        return not any(arg.partition("=")[0] == "--parent" for arg in sys.argv[3:])
    if words == "handback" and re.fullmatch(r"intake-[0-9a-f]{64}", item):
        pending = read_record(_item_file(top, item, ".json", "Grill")).get("pending") or {}
        return "intake" in pending.get("result", {})
    return words in ("story new", "start")


def run_release(release: str, args: list[str], cwd: str | os.PathLike[str] | None,
                *, start_base: str = "") -> int:
    """Run through uv. A pending handback uses the package for its opening release."""
    handback = args[:1] == ["handback"]
    _release_lock()  # A note command may already hold the land lock before pin selection.
    source = None if handback or start_base else checkout_command(Path(cwd or ".").resolve())
    env = {**uv_env(), "FORGE_PINNED_RUN": release}
    if start_base:
        env["FORGE_START_BASE"] = start_base
    if handback or start_base:
        env.pop("PYTHONPATH", None)  # Keep the invoking checkout out of the released package's imports.
    return subprocess.run(
        [*(source or [shutil.which("uv") or "uv", "tool", "run", "--from",
                      f"symphony-forge=={release.removeprefix('v')}", "forge"]), *args],
        cwd=cwd, env=env).returncode


def uv_env() -> dict[str, str]:
    """Keep a git hook's repository variables out of uv and the Forge it starts."""
    return {key: value for key, value in os.environ.items()
            if key not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")}


def _older(version: str, target: str = __version__) -> bool:
    """The version is a release older than the target (the installed Forge by default)."""
    release, installed = (re.match(r"(\d+)\.(\d+)\.(\d+)", v) for v in (version, target))
    return bool(release and installed and
                tuple(map(int, release.groups())) < tuple(map(int, installed.groups())))


def resume_pin(top: Path, previous: str, rounds: int | None = None, *, accepted: bool = False,
               before: list[str] | None = None) -> None:
    """Hand a running command to a changed pin, finishing its nested close when needed."""
    release = "v" + _pin((top / "forge.toml").read_text(encoding="utf-8"))
    if release == previous or release == f"v{__version__}" or not VERSION.fullmatch(release):
        return
    print(f"Forge pin changed from {previous} to {release}; "
          f"continuing forge {sys.argv[1]} with {release}.", flush=True)
    if rounds is not None:
        os.environ["FORGE_LAND_ROUNDS"] = str(rounds)
    if accepted:
        os.environ["FORGE_CLOSE_ACCEPTED"] = "1"
    # The selected release can remove this checkout. A waiting parent must not
    # hold its current directory open on Windows; children still start in top.
    os.chdir(forge_dir(top).parent.parent)
    release_for_handoff()
    if before and (status := run_release(release, before, top)):
        sys.exit(status)
    sys.exit(run_release(release, sys.argv[1:], top))
