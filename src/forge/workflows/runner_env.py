"""Subprocess, environment, and wake helpers shared below runner, stops, mainred, and land."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from forge import __version__
from forge.workflows import repo_runtime as repo
from forge.workflows import (
    codex_records as codex,
    lane_state as machine,
    pins,
    plan_records as story,
    runner_log,
)

_SKIP_ENV = ("FORGE_NO_RUNNER", "FORGE_WORKER", "FORGE_RUNNER", "FORGE_BOX_GUEST", "CI")
_PREVIOUS_PIN = "FORGE_RUNNER_PREVIOUS_PIN"
BUILD_ONLY = "_FORGE_LAND_BUILD_ONLY"
OUTCOME_REQUEST = "_FORGE_LAND_RESULT"


def _state_dir() -> Path:
    return machine._repos_file().parent


def install_lock() -> Path:
    folder = _state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "install.lock"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def active() -> dict[str, Any]:
    """The live runner's identity, pause status and active polls."""
    info = _read_json(_state_dir() / "runner.json")
    return info if info.get("pid") and codex._alive(info) is not False else {}


def _allowed_repo(top: Path) -> bool:
    """Under pytest, refuse any repo outside the test's temp folder."""
    test_root = os.environ.get("FORGE_TEST_ROOT")
    if os.environ.get("PYTEST_CURRENT_TEST") and not test_root:
        return False
    if not test_root:
        return True
    try:
        return top.resolve().is_relative_to(Path(test_root).resolve())
    except (OSError, ValueError):
        return False


def _child_cmd(args: list[str], module: str = "cli", *, tree: Path | None = None) -> list[str]:
    python = [sys.executable]
    source = Path(__file__).resolve().parents[2]
    if tree is not None:
        if command := pins.checkout_command(tree):
            python = [*command[:-1], "python"]
            source = tree / "src"
        elif (tree / "forge.toml").is_file():
            pin = repo._pin((tree / "forge.toml").read_text(encoding="utf-8"))
            default_pin = repo._pin(story.show(tree, story.landed_ref(tree), "forge.toml") or "")
            if repo.VERSION.fullmatch(pin) and pin != __version__ and not repo._older(pin, default_pin):
                python = ["uv", "run", "--no-project", "--with", f"symphony-forge=={pin}", "python", "-E"]
                source = None
    # Keep uv out of the worktree so it can be removed after a merge on Windows.
    setup = f"import os; os.chdir({str(tree)!r}); " if tree is not None else ""
    if source is not None:
        setup += f"import sys; sys.path.insert(0, {str(source)!r}); "
    code = f"{setup}from forge.{module} import main; raise SystemExit(main())"
    return [*python, "-c", code, *args]


def _runner_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CODEX_THREAD_ID")}
    if extra:
        env.update(extra)
    return env


def signal_wake() -> None:
    """Touch the runner's wake file so a sleeping runner runs a pass."""
    state_dir = _state_dir()
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "runner.wake").touch()
    except OSError:
        pass


def wake(cwd: Path) -> None:
    """Start the background runner, or nudge it if one is already alive."""
    if any(os.environ.get(name) for name in _SKIP_ENV):
        return
    try:
        top = machine.main_checkout(cwd)
    except Exception:
        return
    if not (top / "forge.toml").is_file() or not _allowed_repo(top):
        return
    machine.remember(top)
    if active():
        signal_wake()
        return
    _start_runner(top)


def _start_runner(top: Path) -> None:
    kwargs: dict[str, Any] = (
        {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt" else {"start_new_session": True})
    try:
        with install_lock().open("ab") as gate:
            if codex._try_lock(gate):
                try:
                    subprocess.Popen(_child_cmd([], "runner"), cwd=top, env=_runner_env(),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, **kwargs)
                finally:
                    codex._unlock(gate)
    except OSError:
        pass


def resume_after_install(top: Path) -> None:
    """Wake through the Forge on PATH, which may have replaced this process's release."""
    if any(os.environ.get(name) for name in _SKIP_ENV) or active() or not (forge := shutil.which("forge")):
        return
    try:
        # A read-only command wakes the runner even while the default branch still pins this release.
        subprocess.run([forge, "lanes"], cwd=top, env=_runner_env({_PREVIOUS_PIN: __version__}),
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        wake(top)


def _spawn(top: Path, item: str, *, mode: str = "land",
           tree: Path | None = None, build_only: bool = False, pin: str = "",
           extra_env: dict[str, str] | None = None) -> tuple[subprocess.Popen[bytes], Path]:
    """Redirect the child's output to a file so it survives the runner."""
    env = _runner_env({"FORGE_RUNNER": "1", **(extra_env or {})})
    out_path = repo.forge_dir(top) / f"{mode}-{item.replace('/', '-')}-{os.getpid()}-{time.monotonic_ns()}.log"
    if mode == "land":
        env[OUTCOME_REQUEST] = json.dumps([str(out_path.with_suffix(".result")), item])
        if pin:
            env[runner_log.PIN] = pin
            tree = None  # An older item checkout may not enforce the batch pin.
        if build_only:
            env[BUILD_ONLY] = item
    module = {"plan": "planrun", "answer": "stops", "batch": "runner_batch"}.get(mode)
    mod_args = [item, pin] if mode == "plan" and pin else [pin if mode == "batch" else item]
    command = _child_cmd(mod_args, module, tree=tree) if module else _child_cmd(["land", item], tree=tree)
    with out_path.open("wb") as out:
        proc = subprocess.Popen(
            command, cwd=top, env=env,
            stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
    return proc, out_path
