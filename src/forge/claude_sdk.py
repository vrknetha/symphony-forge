"""The pinned Claude Agent SDK lives in its own Python environment, never in Forge's."""
from __future__ import annotations

from pathlib import Path

from forge import repo, sync
from forge import sdk_env as sdk

SDK_PIN = "0.2.187"
TURN = Path(__file__).with_name("claude_turn.py")
PROBE = ("import importlib.metadata as m; from claude_agent_sdk import ClaudeAgentOptions, query; "
         "ClaudeAgentOptions(model='sonnet', effort='medium', session_id=None, resume=None); "
         "print(m.version('claude-agent-sdk'))")


def sdk_env() -> Path:
    return sdk.data_root() / "claude-sdk" / f"claude-agent-sdk-{SDK_PIN}"


def python() -> Path:
    return sdk.python(sdk_env())


def sdk_problem() -> str:
    """A single sentence explaining why the pinned environment cannot drive a turn."""
    env = sdk_env()
    if not python().is_file() or sync.read(env / sdk.READY).strip() != SDK_PIN:
        return f"The Claude Agent SDK {SDK_PIN} isn't installed in {env}."
    done = repo.run(str(python()), "-c", PROBE)
    said = (done.stdout.strip() or done.stderr.strip()
            or f"it exited with status {done.returncode} without output").splitlines()[-1]
    if done.returncode or said != SDK_PIN:
        return f"The Claude Agent SDK in {env} should be {SDK_PIN}, but its Python says: {said}"
    return ""


def install() -> None:
    """Write the ready marker only after uv installs the pinned SDK successfully."""
    env = sdk_env()
    print(f"Installing the Claude Agent SDK {SDK_PIN} into {env} with uv.", flush=True)
    sdk.install(env, "claude-agent-sdk", SDK_PIN,
                ("uv {step} failed while installing the Claude Agent SDK: {said}", "forge doctor --fix"))
    print(f"Installed the Claude Agent SDK {SDK_PIN} in {env}.")
