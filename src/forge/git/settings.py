"""Settings for a checkout and its Git refs."""
import os
import re
import tomllib
from pathlib import Path
from typing import Any

from forge.git.transport import _common_path, command_fact, default_branch, git, landed_ref, read_blob, root, run
from forge.state import settings
from forge.state.settings import DEFAULTS, LOCAL, REFUSALS, refuse


def config(top: Path | None = None, *, ref: str | None = None) -> dict[str, Any]:
    """Read and check forge.toml and apply the clone's settings and sample-mode rules.

    `ref` reads forge.toml at that commit, so an open merge's conflicted file is never parsed."""
    top = top or root()
    if ref:
        return _with_local(default_config(top, ref), top)
    cfg = settings.config(top)
    return _sample_settings(top, _with_local(cfg, top))


def sample_data(top: Path, cfg: dict[str, Any] | None = None, ref: str | None = None) -> bool:
    """Only the current setting enables sample mode in a client prototype."""
    if cfg is None:
        text = read_blob(top, f"{ref}:forge.toml") if ref else (top / "forge.toml").read_text("utf-8")
        if text is None:
            return False
        # A past release can have settings that this release no longer accepts.
        cfg = {**DEFAULTS, **tomllib.loads(text)} if ref else _config_text(text)
    if cfg.get("repo") != "client" or cfg.get("stage") != "prototype":
        return False
    return cfg.get("sample_data") is True


def _sample_settings(top: Path, cfg: dict[str, Any], ref: str | None = None) -> dict[str, Any]:
    """Leave files and branch protection intact while sample prototypes use browser proof."""
    return ({**cfg, "test": "", "fast_test": "", "checks": [], "test_place": "local"}
            if sample_data(top, cfg, ref) else cfg)


def pytest_split(top: Path, command: str) -> bool:
    """Only direct pytest commands in repos listing pytest-split can split automatically."""
    # ponytail: wrappers such as `make pytest` keep their own command semantics.
    direct = r"(?:(?:uv|poetry|pipenv) run(?: -\S+| [\d.]+)* |python3? -m )?pytest\b"
    return bool(re.match(direct, command) and not re.search(r"[;&|]", command)
                and any(path.is_file() and "pytest-split" in path.read_text(encoding="utf-8")
                        for path in [top / "pyproject.toml", *top.glob("requirements*.txt")]))


def grouped(top: Path, command: str) -> str:
    """Fill the CI group's numbers; local runs default to group 1 of 1."""
    if (int(os.environ.get("FORGE_GROUPS", "1")) > 1 and "{group}" not in command
            and pytest_split(top, command)):
        command += " --splits {groups} --group {group} --splitting-algorithm least_duration"
    return command.replace("{group}", os.environ.get("FORGE_GROUP", "1")).replace(
        "{groups}", os.environ.get("FORGE_GROUPS", "1"))


def _with_local(cfg: dict[str, Any], top: Path) -> dict[str, Any]:
    return settings._with_local(cfg, _common_path(top).parent / LOCAL)


def default_config(top: Path, at: str | None = None) -> dict[str, Any]:
    """Fetch, then read the default branch's config; `at` (a fetched ref) makes no network call."""
    default = default_branch(top)
    if not at and not command_fact("fetched origin", top, dict).get("all"):
        command_fact(("fetch default", default), top, lambda: git("fetch", "-q", "origin", default, cwd=top))
    ref = at or f"origin/{default}"
    found = run("git", "show", f"{ref}:forge.toml", cwd=top)
    if found.returncode:
        refuse(REFUSALS["no_config"])
    return _sample_settings(top, _config_text(found.stdout), ref)


def review_settings(top: Path) -> dict[str, Any]:
    """Review settings from the same landed branch as the repository's review rules."""
    text = read_blob(top, f"{landed_ref(top)}:forge.toml")
    return _config_text(text) if text is not None else {}


def merge_setting(top: Path) -> str:
    """Use agent merges for client prototypes until the fetched default branch signs off."""
    cfg = default_config(top)
    return "agent" if is_prototype(top, cfg, (f"origin/{default_branch(top)}",)) else cfg["merge"]


def is_prototype(top: Path, cfg: dict[str, Any] | None = None, refs: tuple[str, ...] = ()) -> bool:
    """Prototype rules apply only to a client repo whose stage is prototype and whose sign-off
    record isn't accepted: exactly the record forge.toml's signoff pins, or, with none pinned, a
    decision whose slug ends in client-signoff. The record is looked for in these refs, or with none
    given, in this checkout and on the default branch."""
    cfg = cfg if cfg is not None else config(top)
    if cfg["repo"] != "client" or cfg["stage"] != "prototype":
        return False
    return not any(re.search(r"^status:\s*[\"']?accepted\b", text.split("---")[1], re.M)
                   for _, text in _signoff_texts(top, cfg, refs or ("", landed_ref(top))) if text.startswith("---"))


def _signoff_texts(top: Path, cfg: dict[str, Any], refs: tuple[str, ...]):
    """Read the pinned sign-off, or matching decisions, from the requested trees or checkout."""
    for ref in refs:
        names = (git("ls-tree", "-r", "--name-only", ref, "--", "docs/decisions", cwd=top).splitlines()
                 if ref else [path.relative_to(top).as_posix() for path in top.glob("docs/decisions/*.md")])
        for name in names:
            if name == cfg["signoff"] or not cfg["signoff"] and name.endswith("client-signoff.md"):
                yield name, (read_blob(top, f"{ref}:{name}") or "" if ref
                             else (top / name).read_text(encoding="utf-8"))


def _config_text(text: str, top: Path | None = None) -> dict[str, Any]:
    cfg = settings._config_text(text)
    return _with_local(cfg, top) if top else cfg


def set_version(text: str, release: str) -> str:
    """forge.toml's text with its version string set to the release, every other byte kept.

    One blunt rule, failing closed: exactly one line in the whole file starts `version =` (lines
    inside strings count), it is a plain `version = "..."` before the first table, and the edit
    parses to the same settings with only the version changed. Otherwise it refuses.
    """
    lines = re.findall(r"^[ \t]*version[ \t]*=", text, re.M)
    plain = re.search(r'^(version[ \t]*=[ \t]*)"[^"\\\r\n]*"([ \t]*(?:#[^\r\n]*)?\r?)$', text, re.M)
    new = ""
    if len(lines) == 1 and plain and not re.search(r"^[ \t]*\[", text[:plain.start()], re.M):
        new = f'{text[:plain.start()]}{plain[1]}"{release}"{plain[2]}{text[plain.end():]}'
        try:
            if tomllib.loads(new) != {**tomllib.loads(text), "version": release}:
                new = ""
        except tomllib.TOMLDecodeError:
            new = ""
    if not new:
        refuse(REFUSALS["bad_config"], problem=f'Forge could not set version = "{release}" in it, '
               "so it left it alone")
    return new


def _pin(text: str) -> str:
    """The version a forge.toml's text pins, without the v, or "" when it can't be read."""
    try:
        version = tomllib.loads(text).get("version")
    except tomllib.TOMLDecodeError:
        return ""
    return version.removeprefix("v") if isinstance(version, str) else ""
