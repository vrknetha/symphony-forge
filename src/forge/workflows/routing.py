"""Which forge.toml supplies the routing settings: the default branch's, unless a branch changed them."""
from __future__ import annotations

import os
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.git.transport import landed_ref
from forge.workflows import plan_records

ROUTING = ("tools", "workers", "models")
REVIEW_REFRESH_REFUSAL = ("Forge could not check the latest reader settings.",
                          "check origin, then forge read {target}")


def _default_config(top: Path, default_ref: str | None):
    try:
        return repo.default_config(top, default_ref)
    except (repo.Refused, subprocess.CalledProcessError):
        return None


def _fork_config(top: Path, ref: str) -> dict[str, Any] | None:
    """The settings at the fork point of ref and the default branch, or None when unreadable."""
    try:
        fork = repo.git("merge-base", ref, f"origin/{repo.default_branch(top)}", cwd=top)
        text = repo.read_blob(top, f"{fork}:forge.toml")
        return repo._config_text(text) if text is not None else None
    except (repo.Refused, subprocess.CalledProcessError):
        return None


def _review_selector(top: Path, keys: tuple[str, ...]) -> dict[str, Any]:
    """Read landed review settings without rejecting unrelated keys."""
    text = plan_records.show(top, landed_ref(top), "forge.toml")
    if text is None:
        return {}
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        repo.refuse(repo.REFUSALS["bad_config"], problem=exc)
    selected = {key: data[key] for key in ("version", *keys) if key in data}
    if problem := repo._config_problem(selected):
        repo.refuse(repo.REFUSALS["bad_config"], problem=problem)
    return selected


def routed(top: Path, cfg: dict[str, Any], ref: str = "HEAD", *,
           default_ref: str | None = None) -> dict[str, Any]:
    """cfg with each of tools, workers and models taken from the default branch's forge.toml, then
    this clone's forge.local.toml, unless the branch at ref changed that key itself since it left
    the default branch. So a change on main reaches open stories and tasks before they merge main."""
    # Fetched once per command, even when it fails, whatever the worktree.
    main = repo.command_fact(("routing main", default_ref), top,
                             lambda: _default_config(top, default_ref))
    shared = cfg.get("shared", cfg)
    if main is None or all(shared[key] == main[key] for key in ROUTING):
        return cfg  # nothing to take from main, so no fork lookup
    fork = repo.command_fact(("routing fork", ref if ref != "HEAD" else str(top)), top, lambda: _fork_config(top, ref))
    if fork is None:
        return cfg
    # Keep what repo.config already adjusted (sample mode clears checks), then lay the local file over.
    base = {**shared, **{key: cfg[key] for key in ("test", "fast_test", "checks", "test_place")}}
    for key in ROUTING:
        if shared[key] == fork[key]:
            base[key] = main[key]
    return repo._with_local(base, top)


def routed_reviews(top: Path, cfg: dict[str, Any], *, backup: bool = False) -> dict[str, Any]:
    """Use last-fetched reviewer settings unless this branch changed them since its fork."""
    local, shared = cfg.get("local", {}), cfg.get("shared", cfg)
    keys = ("reviews", "review_backup") if backup else ("reviews",)
    keys = tuple(key for key in keys if key not in local)
    if not keys:
        return cfg
    main = repo.command_fact(("review routing main", keys), top, lambda: _review_selector(top, keys))
    changed = [key for key in keys if shared.get(key) != main.get(key)]
    if not changed:
        return cfg
    fork = repo.command_fact(("review routing fork", str(top)), top, lambda: _fork_config(top, "HEAD"))
    if fork is None:
        return cfg
    updated = dict(cfg)
    for key in changed:
        if shared.get(key) == fork.get(key):
            if key in main:
                updated[key] = main[key]
            else:
                updated.pop(key, None)
    return updated


def refresh_reviews(top: Path, target: str) -> None:
    """Refresh the default branch before a read, with checkout hooks disabled for this fetch."""
    remotes = repo.run("git", "remote", cwd=top)
    if remotes.returncode:
        repo.refuse(REVIEW_REFRESH_REFUSAL, target=target)
    if "origin" not in remotes.stdout.splitlines():
        return  # Local-only repos use their current default branch.
    default = repo.default_branch(top)
    with TemporaryDirectory() as temp:
        hooks = Path(temp) / "hooks"
        hooks.mkdir()
        try:
            count = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
            env = {**os.environ, "GIT_CONFIG_COUNT": str(count + 1),
                   f"GIT_CONFIG_KEY_{count}": "core.hooksPath",
                   f"GIT_CONFIG_VALUE_{count}": str(hooks)}
            repo.git("fetch", "-q", "--no-recurse-submodules", "origin",
                     f"+refs/heads/{default}:refs/remotes/origin/{default}", cwd=top, env=env)
        except (ValueError, subprocess.CalledProcessError):
            repo.refuse(REVIEW_REFRESH_REFUSAL, target=target)
