"""Machine provider discovery and the shared record for a clone."""
import json
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, cast

from forge.git.transport import forge_dir
from forge.state.settings import PROVIDERS


class ProviderError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def provider(name: str, load: Callable[[str], ModuleType | None], builtin: Callable[[str], ModuleType]) -> ModuleType:
    if name == "aws":
        return cast(ModuleType, load(name))
    return builtin(PROVIDERS[name][1])


def _file(top: Path) -> Path:
    return forge_dir(top) / "box.json"  # shared by every worktree of one clone, never committed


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
