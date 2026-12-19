"""Machines that run a repo's work besides this laptop: providers, and the record of the box this clone uses."""
import importlib
from pathlib import Path
from types import ModuleType
from typing import Any

from forge import repo
from forge.adapters import box
from forge.adapters.box import ProviderError, _file, record, save
from forge.state.settings import PROVIDERS as PROVIDERS, config_problem as config_problem

RUNNERS_OFF = ('This repo\'s forge.toml has runners = "off", so Forge manages no CI runners.',
               'ask the owner, then choose a provider in a settings fix: runners = "aws" and '
               'aws_account = "<12-digit account>/<region>"')


def provider(name: str) -> ModuleType:
    from forge.companion import load

    return box.provider(name, load, lambda module: importlib.import_module(f"forge.{module}"))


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
            if "boxes" in cfg.get("local", {}):
                raise repo.Refused("This clone's forge.local.toml has boxes = \"off\", so Forge runs no work on another machine.",
                                   "set boxes = \"ssh\" in forge.local.toml, or remove boxes there to use forge.toml")
            raise repo.Refused("This repo's forge.toml has boxes = \"off\", so Forge runs no work on another machine.",
                               "set boxes = \"ssh\" in forge.local.toml for this clone, or ask the owner to turn it on "
                               "in a settings fix: boxes = \"ssh\" for a machine you own")
        return provider(cfg["boxes"]).setup(top, args)
    saved = record(top)
    if saved is None:
        print("This clone has nothing set up on another machine, so there is nothing to delete.")
        return 0
    return provider(saved["provider"]).off(top, saved, args.yes)
