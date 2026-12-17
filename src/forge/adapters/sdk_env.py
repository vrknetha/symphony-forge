"""Common setup for the separate pinned SDK environments."""
import os
import shutil
from pathlib import Path

from forge.git.transport import run
from forge.state import refuse

READY = "forge-sdk-ready"


def data_root() -> Path:
    data = (os.environ.get("XDG_DATA_HOME") or os.environ.get("LOCALAPPDATA")
            or Path.home() / ".local" / "share")
    return Path(data) / "forge"


def python(env: Path) -> Path:
    return env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def installed(env: Path, pin: str) -> bool:
    marker = env / READY
    return python(env).is_file() and marker.is_file() and marker.read_text(encoding="utf-8").strip() == pin


def install(env: Path, package: str, pin: str, refusal: tuple[str, str]) -> None:
    (env / READY).unlink(missing_ok=True)
    shutil.rmtree(env, ignore_errors=True)
    env.parent.mkdir(parents=True, exist_ok=True)
    for step in (["venv", "--python", "3.11", str(env)],
                 ["pip", "install", "--python", str(python(env)), f"{package}=={pin}"]):
        done = run("uv", *step)
        if done.returncode:
            said = (done.stderr or done.stdout or f"exit code {done.returncode}").strip()
            refuse(refusal, step=step[0], said=said)
    (env / READY).write_text(pin + "\n", encoding="utf-8")
