"""forge ask: one read-only turn on Codex, Claude or Gemini, for a quick second opinion."""
import contextlib
import io
import os
import uuid
from pathlib import Path
from typing import Any

from forge import agent_tools, antigravity, claude_sdk, codex, doctor, machine, repo, roles, routing

COMMANDS = [{"words": "ask", "run": "ask", "changes_state": False,
    "help": "Ask Codex, Claude or Gemini a question in a read-only turn", "position": 25,
    "args": [(("question",), {}), (("--model",), {"metavar": "MODEL"}),
             (("--effort",), {"metavar": "LEVEL", "choices": ["low", "medium", "high", "xhigh", "max"]})],
    "listing": '| `forge ask "<question>" [--model <model>] [--effort <level>]` | Asks Codex, Claude or Gemini one question in a read-only turn that waits for an agent place and prints the answer. The model name picks the family, `--model` wins over `[models.ask]`, and with no model Forge asks the other family of the session. `--effort` sets the thinking level for that question only. Gemini asks default to high. |'}]


def _choose(cfg: dict[str, Any], requested: str | None,
            effort: str | None) -> tuple[str, str | None, str | None]:
    ask_cfg = cfg.get("models", {}).get("ask") or {}
    if requested:
        family = roles.model_family(requested)
    elif "model" in ask_cfg:
        family = roles.model_family(ask_cfg["model"])
    else:
        family = "claude" if repo.coordinator() == "codex" else "codex"
    chosen = repo.models(cfg, "ask", family)
    return family, requested or chosen.get("model"), effort or chosen.get("effort")


def ask(args: Any) -> int:
    print(read_answer(repo.root(), args.question, args.model, effort=args.effort))
    return 0


def read_answer(top: Path, question: str, requested: str | None = None, *,
                effort: str | None = None, install_missing: bool = True) -> str:
    """Run one read-only turn and return the model's reply apart from queue output."""
    cfg = routing.routed(top, repo.config(top))
    family, model, level = _choose(cfg, requested, effort)
    driver = agent_tools.tool(family)
    if problem := driver.health():
        if driver.route == "cli":
            repo.refuse((problem, antigravity.INSTALL))
        if not install_missing:
            raise repo.Refused(problem, "")
        (codex if family == "codex" else claude_sdk).install()
    if driver.route == "cli":
        repo.worker_models(cfg, "ask", family)
        model = "default" if model is None else model
        level = "high" if level is None else level

    item = f"ask-{uuid.uuid4().hex[:8]}"  # each ask is its own run: its log and record meet no other's
    again = ("run forge ask again with the same question"
             + (f" and --model {repo.quote(requested)}" if requested else "")
             + (f" and --effort {effort}" if effort else ""))
    # A worker or reader already holds a place for its whole round, so its question needs no second one.
    place = (contextlib.nullcontext() if os.environ.get("FORGE_WORKER") == "1"
             else machine.agent_slot(top, "ask", None, model, level))
    with place:
        if family == "codex":
            ran = driver.read_only(top, item, question, kind="Ask", name="Ask",
                                   model=model, effort=level, echo=False)
            if ran["status"] != "completed":
                ended = [line for line in repo.work_log(top, item).read_text("utf-8", errors="replace").splitlines()
                         if line.startswith("Codex ended the turn")]
                raise repo.Refused(ended[-1] if ended else "Codex reported no end to the turn.", again)
            text = (ran["text"] or "").strip()
        elif family == "claude":
            flags = [*(["--model", model] if model else []), *(["--effort", level] if level else [])]
            with contextlib.redirect_stdout(io.StringIO()):
                done = driver.read_only(top, item, question, models=flags, fresh_prompt=question,
                                        resume=None, why="", round_number=1, on_thread=lambda _: None)
            if done.returncode:
                raise repo.Refused(doctor._last(done), again)
            text = (done.stdout or "").strip()
        else:
            done = driver.read_only(top, item, question, models={"model": model, "effort": level},
                                    fresh=question, kind="ask", again=again, exact_effort=effort is not None)
            text = (done.stdout or "").strip()
    if family != "codex":
        log = repo.work_log(top, item)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as out:
            out.write(text + "\n")
    return text
