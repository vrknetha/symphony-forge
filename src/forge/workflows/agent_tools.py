"""The operations Forge can run through each agent route."""
from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Literal
import uuid

from forge import repo, run_usage
from forge.adapters import claude_sdk
from forge.adapters.process_control import GROUP
from forge.git.item_records import _item_file
from forge.repo import git, refuse
from forge.state.run_files import read_record as _json, write_record as _record
from forge.workflows import antigravity, codex, lane_state as machine, roles, round_notes
from forge.workflows import native_offer as native

HERE = Path(__file__).resolve().parent.parent
CONVENTIONS = (HERE / "templates" / "conventions").resolve()
WORKER_REFUSALS = {
    "merged": ("The pull request for {item} is already merged. Start a new fix for follow-up work.",
               'forge fix start "<why>" --done "<done when>"'),
    "no_checkout": ("{item} has no checkout here, so it hasn't been started.", "forge next"),
    "failed": ("The worker stopped with exit code {status}; its log is {log}.", "forge work {item}"),
    "claude_buffer": ("A Claude message exceeded the {limit} MiB buffer limit. "
                      "If the message contains an image, reduce the image size before you retry.",
                      "forge work {item}"),
    "no_turn": ("Claude ended without running a turn, so no worker ran; it may be waiting on a "
                "prompt such as a hooks review. Its log is {log}.",
                "forge doctor --fix, then forge work {item}"),
    "sdk": ("{problem}", "forge doctor --fix"),
    "claude_sdk": ("{problem}", "cd {top} && forge doctor --fix"),
    "turn": ("The Codex turn didn't complete: {why}; its log is {log}.", "forge work {item}"),
    "brief": ('"What changes for you" or "Done when" in the story doc of {item}\'s checkout isn\'t '
              "what story {key} approved, so Forge sends no brief from it.",
              "git -C {top} checkout {base} -- {doc}, commit it, then forge work {item}"),
    "empty_note": round_notes.EMPTY_NOTE,
    "question": ("The worker is waiting for an answer:\n{question}",
                 'forge work {item} --note "<answer>"'),
}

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
        if self.route == "native":
            return native.hand_out(top, item, brief=prompt, resume=resume, family=self.family, **options)
        if self.family == "codex":
            return codex.run(top, item, prompt=prompt, sandbox=CODEX_BUILD, thread=resume, **options)
        if self.family == "claude":
            return _run(item, top, prompt, resume=resume, **options)
        return antigravity._agy_turn(item, top, prompt, resume=resume, **options)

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
            from forge.workflows import sdk_read as story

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


def check_tool(top: Path, item: str, family: str, *, ref: str = "HEAD",
               allow_native: bool = True) -> None:
    """Check the selected builder before changing the item. Starts need the runner's SDK."""
    from forge.workflows import routing

    config = repo.config(top) if ref == "HEAD" else repo._with_local(repo.default_config(top, ref), top)
    config = routing.routed(top, config, ref)
    tools = config["tools"]
    if family != "antigravity" and tools not in ("both", family):
        source = repo.LOCAL if "tools" in config.get("local", {}) else "forge.toml"
        raise repo.Refused(f"{source}'s tools is {tools}, so this can't be built on {family}.",
                           f"run it again with --tool {tools}, or without --tool")
    if config["boxes"] == "ssh":
        return
    is_native = (allow_native and family != "antigravity" and repo.coordinator() == family
                 and os.environ.get("FORGE_RUNNER") != "1"
                 and (family != "codex" or config["codex_fast"] != "off"))
    driver = tool(family, native=is_native)
    if problem := driver.health():
        raise repo.Refused(problem, antigravity.INSTALL if driver.route == "cli" else "forge doctor --fix")


def read_family(cfg: dict[str, Any], here: str, recorded: str,
                available: Callable[[str], bool] | None = None) -> tuple[str, bool]:
    from forge.workflows import roles

    configured = cfg.get("reviews")
    if configured == here:
        name = roles.FAMILY_NAMES[here]
        repo.refuse((f"{name} wrote this plan, so Forge will not let {name} read it.",
                     "set reviews in forge.local.toml to another family"))
    if available is not None:
        selected = configured or cfg["tools"]
        order = ((selected,) if selected != "both" else tuple(dict.fromkeys(
            family for family in (recorded, "codex", "claude")
            if family in ("codex", "claude") and (family != here or family == recorded))))
        host_reader = next((family for family in order if available(family)), "")
        if host_reader or selected != "both" or here != "antigravity":
            return host_reader, False
    if configured == "antigravity":
        return configured, False
    installed = {family: not tool(family, native=here == family).health()
                 for family in ("claude", "codex")}
    gone = recorded in installed and not installed[recorded]
    other = "claude" if here == "codex" else "codex"
    if here == "antigravity" and not installed["codex"]:
        other = "claude"
    if configured or cfg["tools"] != "both":
        return configured or cfg["tools"], gone
    if here == "antigravity" and not any(installed.values()):
        return ("antigravity" if available is None or available("antigravity") else ""), False
    if available is not None:
        return "", False
    if recorded in installed and not gone:
        return recorded, gone
    if not installed[other]:
        repo.refuse(repo.REFUSALS["tool_missing"], tool="both",
                    name=tool(other).private_sdk)
    return other, gone


def _ready(top: Path, config: dict[str, Any], kind: str, family: str,
           design: bool, native: bool) -> list[str]:
    from forge.state import refuse

    driver = tool(family, native=native)
    if problem := driver.health():
        if driver.route == "cli":
            refuse((problem, antigravity.INSTALL))
        if config["tools"] != "both":
            refuse(repo.REFUSALS["tool_missing"], tool=config["tools"], name=driver.private_sdk)
        refusal = "sdk" if family == "codex" else "claude_sdk"
        refuse(WORKER_REFUSALS[refusal], problem=problem, top=repo.quote(top))
    if family == "antigravity":
        if not design:
            repo.worker_models(config, kind.lower(), family)
        return []
    if family == "claude":
        # A worker always names its models; a cold read with no entry runs on Claude's own.
        chosen = (repo.design_models(config, "claude") if design else
                  (repo.models if kind == "Grill" else repo.worker_models)(config, kind.lower(),
                                                                          "claude"))
        return ["--model", chosen["model"], "--effort", chosen["effort"]] if chosen else []
    if not design:  # a design round's Codex models are design_models', which never refuse
        codex.settings(config, kind)
    codex.require_trust(top)  # before the status commit, so a refusal changes nothing
    return []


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


def _session_round(item: str, top: Path, brief: str, fresh_brief: str | None, models: list[str],
                   session: dict[str, Any] | None, resume: str | None, why: str | None,
                   budget: dict[str, str],
                   before_turn: Callable[[str], str] | None, *, family: str,
                   chosen: dict[str, str], kind: str) -> str:
    """Resume with the short brief, or start again with the whole brief if the session is gone."""
    path = _item_file(top, item, ".json", "Fix")
    log = repo.work_log(top, item)
    rounds = session["rounds"] if session else 0
    on_agy = family == "antigravity"
    driver = tool(family)
    options = (dict(chosen=chosen, kind=kind) if on_agy else dict(models=models, budget=budget))
    try:
        if resume:
            codex.remember(top, item)
            if before_turn is not None:
                brief = before_turn(brief)
            size = log.stat().st_size if log.exists() else 0
            try:
                return driver.resume(top, item, brief, resume, **options)
            except antigravity.NoSession:
                pass
            except repo.Refused:
                output = log.read_bytes()[size:].decode("utf-8", "replace")
                if on_agy or "No conversation found" not in output:
                    raise
            why = f"{family.title()} no longer has session {resume}"
        if why:
            message = f"Starting a new {family.title()} session with the whole brief, because {why}."
            print(message, flush=True)
            with log.open("a", encoding="utf-8") as out:
                out.write(message + "\n")
        fresh_session = {"checkout": str(top), "start": git("rev-parse", "HEAD", cwd=top),
                         "rounds": rounds}
        if not on_agy:
            session = {**fresh_session, "id": str(uuid.uuid4())}
            _record(path, **{family: session})
            if os.environ.get("FORGE_BOX_GUEST") != "1":
                codex.remember(top, item, _json(path))
        prompt = fresh_brief or brief
        if before_turn is not None:
            prompt = before_turn(prompt)
        if on_agy:
            try:
                return driver.start(top, item, prompt, session=fresh_session, **options)
            finally:
                if "id" in fresh_session:
                    session = fresh_session
        return driver.start(top, item, prompt, session_id=session["id"], **options)
    finally:
        if session:
            _record(path, **{family: {**session, "rounds": rounds + 1,
                                      "head": git("rev-parse", "HEAD", cwd=top)}})


def _run(item: str, top: Path, brief: str, models: list[str], budget: dict[str, str],
         *, resume: str | None = None, session_id: str | None = None, usage_role: str = "primary") -> str:
    """Drive the isolated Claude SDK; stream its messages to the terminal and the log."""
    log = repo.work_log(top, item)
    if problem := tool("claude").health():
        refuse(WORKER_REFUSALS["claude_sdk"], problem=problem, top=repo.quote(top))
    command = [str(claude_sdk.python()), str(claude_sdk.TURN)]
    diagnostic_budget = repo.CLAUDE_GRILL_DEFAULT if budget == repo.SUBAGENT_DEFAULT else budget
    request = {"prompt": brief, "cwd": str(top),
               "model": models[models.index("--model") + 1],
               "effort": models[models.index("--effort") + 1],
               "permission_mode": "bypassPermissions", "add_dirs": [str(CONVENTIONS)],
               "resume": resume, "session_id": session_id,
               "agents": {name: {"description": description, "prompt": instructions,
                                 **(diagnostic_budget if kind == "review" else budget)}
                          for name, (kind, description, instructions) in
                          {**roles.ROLES, "general-purpose": roles.ROLES["worker"]}.items()}}
    final_result = None
    buffer_limit = None
    with repo.record_run(top, item, "worker", family="claude",
                         model=models[models.index("--model") + 1],
                         effort=models[models.index("--effort") + 1]) as ran, \
            run_usage.track(top, item, "build", family="claude", role=usage_role, ran=ran) as tracker, \
            log.open("a", encoding="utf-8", buffering=1) as out, subprocess.Popen(
            command, cwd=top, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            env=machine.worker_env(), **GROUP) as worker_proc, \
            machine.agent_process(worker_proc, log):
        out.write(f"--- forge work {item} at {repo.now()}\n")
        worker_proc._stdin_write(json.dumps(request))
        for line in worker_proc.stdout:
            out.write(line)
            try:
                event = json.loads(line)
            except ValueError:
                event = None
            if isinstance(event, dict):
                if event.get("type") == "buffer_limit":
                    buffer_limit = event["mib"]
                line = repo.claude_output(top, item, ran, event, tracker=tracker)
                if (event.get("type") == "result" and not event.get("parent_tool_use_id")
                        and event.get("num_turns") != 0 and (event.get("result") or event.get("errors"))):
                    final_result = line.rstrip("\n")
            if line and (not isinstance(event, dict) or event.get("type") == "result"
                         or os.environ.get("FORGE_BOX_GUEST") == "1"):
                print(line, end="", flush=True)
        worker_proc.wait()
        ran["outcome"] = "completed" if worker_proc.returncode == 0 and final_result is not None else "failed"
    if worker_proc.returncode:
        if buffer_limit is not None:
            refuse(WORKER_REFUSALS["claude_buffer"], limit=buffer_limit, item=item)
        refuse(WORKER_REFUSALS["failed"], status=worker_proc.returncode, log=log, item=item)
    if final_result is None:
        refuse(WORKER_REFUSALS["no_turn"], log=log, top=top, item=item)
    return final_result
