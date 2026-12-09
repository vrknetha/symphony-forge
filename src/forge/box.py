"""Machines that run a repo's work besides this laptop: providers, and the record of the box this clone uses."""
import importlib
import json
from pathlib import Path
from types import ModuleType
from typing import Any

from forge import repo


class ProviderError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# Each provider's name: the use it supports (forge.toml's boxes or runners) and its module.
PROVIDERS = {"ssh": ("boxes", "box_ssh"), "aws": ("runners", "aws")}
RUNNERS_OFF = ('This repo\'s forge.toml has runners = "off", so Forge manages no CI runners.',
               'ask the owner, then choose a provider in a settings fix: runners = "aws" and '
               'aws_account = "<12-digit account>/<region>"')


def provider(name: str) -> ModuleType:
    return importlib.import_module(f"forge.{PROVIDERS[name][1]}")


def config_problem(use: str, name: Any) -> str:
    """forge.toml's problem with a boxes or runners value, or "" for off or a provider of that use."""
    if use == "aws_runners":
        from forge import aws
        repo.refuse(aws.REFUSALS["retired"])
    names = ["off", *(key for key, (supports, _) in PROVIDERS.items() if supports == use)]
    if isinstance(name, str) and name in PROVIDERS and name not in names:
        raise repo.Refused(f'Provider "{name}" does not support {use}.',
                           f'in a settings fix, set {use} = "{names[1]}" or {use} = "off".')
    return "" if name in names else f"{use} must be one of {', '.join(names)}"


def _file(top: Path) -> Path:
    return repo.forge_dir(top) / "box.json"  # shared by every worktree of one clone, never committed


def record(top: Path) -> dict[str, Any] | None:
    try:
        return json.loads(_file(top).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save(top: Path, saved: dict[str, Any] | None) -> None:
    if saved is None:
        _file(top).unlink(missing_ok=True)
    else:
        _file(top).write_text(json.dumps(saved), encoding="utf-8")


def runners(top: Path, args: Any) -> int:
    """`forge lanes --runners setup|status|off`, run by the provider forge.toml's runners names."""
    repo.check_pin(top, words="lanes")
    cfg = repo.config(top)
    if cfg["runners"] == "off":
        repo.refuse(RUNNERS_OFF)
    return provider(cfg["runners"]).runners(top, args, cfg)


def command(top: Path, args: Any) -> int:
    """`forge lanes --box setup|off`."""
    if args.box == "setup":
        repo.check_pin(top, words="lanes")
        cfg = repo.config(top)
        if cfg["boxes"] == "off":
            raise repo.Refused("This repo's forge.toml has boxes = \"off\", so Forge runs no work on another machine.",
                               "ask the owner, then turn it on in a settings fix: boxes = \"ssh\" for a machine you own")
        return provider(cfg["boxes"]).setup(top, args)
    saved = record(top)
    if saved is None:
        print("This clone has nothing set up on another machine, so there is nothing to delete.")
        return 0
    return provider(saved["provider"]).off(top, saved, args.yes)
