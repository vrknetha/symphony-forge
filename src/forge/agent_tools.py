"""The operations Forge can run through each agent route."""
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from forge import antigravity, claude_sdk, codex, native

CODEX_BUILD = "full-access"
CODEX_READ = "read-only"

Route = Literal["native", "sdk", "cli"]
Operation = Literal["start", "resume", "read_only", "health"]
BUILD: frozenset[Operation] = frozenset({"start", "resume", "health"})
READ_WRITE: frozenset[Operation] = BUILD | {"read_only"}


@dataclass(frozen=True)
class AgentTool:
    family: str
    route: Route
    operations: frozenset[Operation]
    private_sdk: str | None = None

    def _require(self, operation: Operation) -> None:
        if operation not in self.operations:
            raise ValueError(f"{self.family}'s {self.route} route does not support {operation}.")

    def health(self) -> str:
        """Return the selected route's installation problem, or an empty string."""
        self._require("health")
        if self.route == "cli":
            return antigravity.problem()
        if self.route == "native":
            return ""
        return codex.sdk_problem(reuse=True) if self.family == "codex" else claude_sdk.sdk_problem()

    def start(self, top: Path, item: str, prompt: str, **options):
        self._require("start")
        return self._write(top, item, prompt, None, **options)

    def resume(self, top: Path, item: str, prompt: str, session: str, **options):
        self._require("resume")
        return self._write(top, item, prompt, session, **options)

    def _write(self, top: Path, item: str, prompt: str, resume: str | None, **options):
        from forge import worker

        if self.route == "native":
            return native.hand_out(top, item, brief=prompt, resume=resume, family=self.family, **options)
        if self.family == "codex":
            return codex.run(top, item, prompt=prompt, sandbox=CODEX_BUILD, thread=resume, **options)
        if self.family == "claude":
            return worker._run(item, top, prompt, resume=resume, **options)
        return worker._agy_turn(item, top, prompt, resume=resume, **options)

    def read_only(self, top: Path, item: str, prompt: str, **options):
        self._require("read_only")
        if self.family == "codex":
            return codex.run(top, item, prompt=prompt, sandbox=CODEX_READ, **options)
        if self.family == "claude":
            from forge import story

            return story._sdk_read(top, item, prompt=prompt, **options)
        return antigravity.read(top, item, prompt=prompt, **options)


TOOLS = {
    ("codex", "native"): AgentTool("codex", "native", BUILD),
    ("claude", "native"): AgentTool("claude", "native", BUILD),
    ("codex", "sdk"): AgentTool("codex", "sdk", READ_WRITE, "Codex SDK"),
    ("claude", "sdk"): AgentTool("claude", "sdk", READ_WRITE, "Claude Agent SDK"),
    ("antigravity", "cli"): AgentTool("antigravity", "cli", READ_WRITE),
}


def tool(family: str, *, native: bool = False) -> AgentTool:
    route = "native" if native else "cli" if family == "antigravity" else "sdk"
    return TOOLS[family, route]


def access(family: str, *, build: bool) -> str:
    """Access for a background turn, using the same profiles as the launchers above."""
    if family == "codex":
        sandbox = CODEX_BUILD if build else CODEX_READ
        reach = {
            "full-access": "It can read and write files beyond the checkout and use the network from the shell. "
                           "Forge accepts permission requests.",
            "read-only": "It can read host files beyond the checkout. The sandbox blocks file writes "
                         "and normally blocks shell network access. Forge declines permission requests.",
        }
        return (f"The Codex app server uses the {sandbox} sandbox. {reach[sandbox]} "
                "Built-in web and connected tools follow Codex settings.")
    if family == "claude":
        if build:
            return ("The Claude Agent SDK bypasses permission prompts. It can read and write host files "
                    "beyond the checkout and use the network from the shell. Claude settings control "
                    "built-in web and connected tools.")
        return ("The Claude Agent SDK uses plan mode. File reads can reach beyond the checkout. "
                "Shell commands, file writes and connected tool servers are disabled. Built-in web "
                "tools follow plan permissions.")
    return antigravity.access("full" if build else "read")
