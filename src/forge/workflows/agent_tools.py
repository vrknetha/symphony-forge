"""The operations Forge can run through each agent route."""
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
from typing import Any, Literal

from forge.adapters import claude_sdk
from forge.workflows import antigravity, codex, native

CODEX_BUILD = "full-access"
CODEX_READ = "read-only"

Route = Literal["native", "sdk", "cli"]
Operation = Literal["start", "resume", "read_only", "health"]
BUILD: frozenset[Operation] = frozenset({"start", "resume", "health"})
REVIEW: frozenset[Operation] = frozenset({"read_only", "health"})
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

    def health(self, *, reuse: bool = True) -> str:
        """Return the selected route's installation problem, or an empty string."""
        self._require("health")
        if self.route == "native":
            return ""
        if self.route == "cli":
            if self.family == "antigravity":
                return antigravity.problem()
            executable = os.environ.get(f"{self.family.upper()}_BIN") or self.family
            if not shutil.which(executable):
                return f"{'Codex' if self.family == 'codex' else 'Claude Code'} is not installed."
            return ""
        return codex.sdk_problem(reuse=reuse) if self.family == "codex" else claude_sdk.sdk_problem()

    def install_sdk(self) -> None:
        """Install this route's private SDK when the route requires one."""
        if not self.private_sdk:
            return
        (codex if self.family == "codex" else claude_sdk).install()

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
        if self.route == "native":
            return native.offer(top, item, prompt=prompt, **options)
        if options.pop("review", False):
            if self.route != "cli":
                raise ValueError(f"{self.family}'s {self.route} route does not support reviews.")
            from forge import autoreview

            return autoreview.findings(*autoreview.capture(
                options["argv"], options["tree"], options["out"], options["selected"],
                top, item, options["run_id"],
                env={**os.environ, **options["env"]} if options.get("env") else None,
            ), options["signoff"])
        if self.route == "cli" and self.family != "antigravity":
            raise ValueError(f"{self.family}'s {self.route} route supports reviews only.")
        if self.family == "codex":
            return codex.run(top, item, prompt=prompt, sandbox=CODEX_READ, **options)
        if self.family == "claude":
            from forge.workflows import story

            return story._sdk_read(top, item, prompt=prompt, **options)
        return antigravity.read(top, item, prompt=prompt, **options)


TOOLS = {
    ("codex", "native"): AgentTool("codex", "native", READ_WRITE),
    ("claude", "native"): AgentTool("claude", "native", READ_WRITE),
    ("codex", "sdk"): AgentTool("codex", "sdk", READ_WRITE, "Codex SDK"),
    ("claude", "sdk"): AgentTool("claude", "sdk", READ_WRITE, "Claude Agent SDK"),
    ("codex", "cli"): AgentTool("codex", "cli", REVIEW),
    ("claude", "cli"): AgentTool("claude", "cli", REVIEW),
    ("antigravity", "cli"): AgentTool("antigravity", "cli", READ_WRITE),
}


def tool(family: str, *, native: bool = False, cli: bool = False) -> AgentTool:
    if native and cli:
        raise ValueError("Choose either the native or cli route.")
    route = "native" if native else "cli" if cli or family == "antigravity" else "sdk"
    return TOOLS[family, route]


def setup_routes(
    cfg: dict[str, Any],
    *,
    workers: str | None = None,
    coordinator: str | None = None,
    background: bool | None = None,
) -> tuple[AgentTool, ...]:
    """Return the unique agent routes whose health setup and doctor must check."""
    from forge import repo

    tools = cfg["tools"]
    if workers is None:
        workers = cfg["workers"] if tools == "both" else repo.worker_family(cfg, False)
    if coordinator is None:
        coordinator = repo.coordinator()
    if background is None:
        background = os.environ.get("FORGE_RUNNER") == "1" or not os.environ.get("FORGE_NO_RUNNER")
    reviews = cfg.get("reviews")
    antigravity_selected = workers == "antigravity" or reviews == "antigravity"

    def can_be_native(family: str) -> bool:
        if background or (coordinator is not None and coordinator != family):
            return False
        return cfg.get("codex_fast", "off") != "off" if family == "codex" else family == "claude"

    routes: list[AgentTool] = []
    if tools == "both" and not antigravity_selected:
        routes.extend((tool("codex"), tool("claude")))
    else:
        builder_families = ("claude", "codex") if workers == "split" else (workers,)
        for family in builder_families:
            routes.append(tool(family, native=tools != "both" and can_be_native(family)))
        reader = reviews or ("codex" if tools == "both" else tools if tools == "antigravity" else None)
        if reader:
            routes.append(tool(reader))
    return tuple(dict.fromkeys(routes))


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
