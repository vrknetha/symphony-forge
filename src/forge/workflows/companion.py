"""Load the companion that matches this Forge release."""
import importlib
import os
import sys
from importlib import metadata
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType

from forge import __version__
from forge.adapters import sdk_env
from forge.git import transport
from forge.state import Refused
from forge.state.settings import PACKAGE

GROUP = "symphony_forge.companions"
MODULES = {"starters": ("feature_build", "templates/starter/package.json"),
           "ui": ("design_payload", "templates/skills/impeccable/SKILL.md"),
           "aws": ("aws", "templates/aws")}


def _load(target: Path, name: str, *, probe: bool = False) -> ModuleType:
    distribution = f"{PACKAGE}-{name}"
    [installed] = [item for item in metadata.distributions(path=[str(target)])
                   if item.metadata["Name"] == distribution]
    if installed.version != __version__:
        raise ValueError(f"expected version {__version__}, found {installed.version}")
    [entry] = [entry for entry in installed.entry_points if entry.group == GROUP and entry.name == name]
    package = f"symphony_forge_{name}"
    if entry.value != f"{package}.{MODULES[name][0]}":
        raise ValueError("the companion entry point is invalid")
    added = str(target) not in sys.path
    if added:
        sys.path.insert(0, str(target))
        importlib.invalidate_caches()
    loaded = False
    try:
        module = entry.load()
        if not Path(module.__file__).resolve().is_relative_to(target.resolve()):
            raise ImportError("the companion was loaded from another installation")
        loaded = True
        return module
    finally:
        if probe or not loaded:
            if added:
                sys.path.remove(str(target))
            for key in tuple(sys.modules):
                if key == package or key.startswith(package + "."):
                    del sys.modules[key]


def load(name: str, *, install: bool = True) -> ModuleType | None:
    module, payload = MODULES[name]
    root = Path(__file__).parents[1]
    owner = {"starters": "workflows.feature_build", "ui": "state.design_payload", "aws": "adapters.aws"}.get(name, module)
    if (root / payload).exists() and root.joinpath(*owner.split(".")).with_suffix(".py").is_file():
        return importlib.import_module(f"forge.{owner}")
    target = sdk_env.data_root() / "companions" / name / __version__
    requirement = f"{PACKAGE}-{name}=={__version__}"
    try:
        if not target.exists():
            if not install:
                return None
            target.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=target.parent) as scratch:
                staging = Path(scratch) / "wheel"
                result = transport.run("uv", "pip", "install", "--python", sys.executable,
                                  "--target", str(staging), "--no-deps", "--only-binary", ":all:", requirement)
                if result.returncode:
                    raise ValueError("uv could not install the matching wheel")
                _load(staging, name, probe=True)
                try:
                    os.rename(staging, target)
                except OSError:
                    if not target.is_dir():
                        raise
        return _load(target, name)
    except Exception as error:
        if not install:
            return None
        raise Refused(
            f"Forge could not load {requirement}. {error}.",
            "Check that uv can reach a package index with this version, then run the command again."
            if not target.exists() else f"Move the cached copy at {target} aside, then run the command again.",
        ) from error
