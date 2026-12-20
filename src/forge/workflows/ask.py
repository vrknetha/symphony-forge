"""forge ask: read-only conversations with Codex, Claude or Gemini."""
import contextlib
import io
import uuid
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.workflows import run_records as doctor
from forge.adapters import claude_sdk, codex
from forge.git.item_records import _item_file
from forge.state.locks import _one_at_a_time, _try_lock, _unlock
from forge.state.run_files import read_record, write_record
from forge.workflows import agent_tools, antigravity, roles, routing

COMMANDS = [{"words": "ask", "run": "ask", "changes_state": False,
    "help": "Continue the last conversation in this checkout and model family. Every turn is read-only.",
    "position": 25,
    "args": [(("question",), {}), (("--model",), {"metavar": "MODEL"}),
             (("--effort",), {"metavar": "LEVEL", "choices": ["low", "medium", "high", "xhigh", "max"]}),
             (("--new",), {"action": "store_true", "help": "Start a fresh conversation."})],
    "listing": '| `forge ask "<question>" [--model <model>] [--effort <level>] [--new]` | Continues the last conversation in the same checkout and model family. Use `--new` or switch families to start fresh. Every turn is read-only, runs immediately on demand without joining the worker queue, and prints the answer. `--model` overrides `[models.ask]`. Without a model, Forge asks a family other than the session’s. `--effort` sets the thinking level for that question only. Gemini asks default to high. |'}]


def _choose(cfg: dict[str, Any], requested: str | None,
            effort: str | None) -> tuple[str, str | None, str | None]:
    ask_cfg = cfg.get("models", {}).get("ask") or {}
    if requested:
        family = roles.model_family(requested)
    elif "model" in ask_cfg:
        family = roles.model_family(ask_cfg["model"])
    else:
        family = "claude" if repo.coordinator() == "codex" else "codex"
    chosen = repo.models(cfg, "ask", family) or repo.models(cfg, "lite", family)
    return family, requested or chosen.get("model"), effort or chosen.get("effort")


def ask(args: Any) -> int:
    print(read_answer(repo.root(), args.question, args.model, effort=args.effort,
                      keep_context=True, new=args.new))
    return 0


def read_answer(top: Path, question: str, requested: str | None = None, *,
                effort: str | None = None, install_missing: bool = True,
                keep_context: bool = False, new: bool = False) -> str:
    """Run one read-only turn on demand without joining the worker queue and return the model's reply."""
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

    item = f"ask-{uuid.uuid4().hex[:8]}"
    key = antigravity._key(top) if keep_context else None
    path = _item_file(top, key, ".json", "Ask") if key else None
    again = ("run forge ask again with the same question"
             + (f" and --model {repo.quote(requested)}" if requested else "")
             + (f" and --effort {effort}" if effort else "")
             + (" and --new" if new else ""))
    conversation: str | None = None

    def answered(session: str) -> None:
        nonlocal conversation
        conversation = session

    with contextlib.ExitStack() as stack:
        if key and family == "antigravity":
            folder = antigravity.home(top) / "ask"
            folder.mkdir(exist_ok=True)
            lock = stack.enter_context((folder / f"{key}.lock").open("ab"))
            if not _try_lock(lock):
                raise repo.Refused("another forge ask is running in this checkout", again)
            stack.callback(_unlock, lock)
        saved = read_record(path) if path and not new else {}
        resume = saved.get("conversation") if saved.get("family") == family else None
        if family == "codex":
            ran = driver.read_only(top, item, question, kind="Ask", name="Ask",
                                   model=model, effort=level, echo=False, thread=resume,
                                   ephemeral=not keep_context)
            if ran["status"] != "completed":
                ended = [line for line in repo.work_log(top, item).read_text("utf-8", errors="replace").splitlines()
                         if line.startswith("Codex ended the turn")]
                raise repo.Refused(ended[-1] if ended else "Codex reported no end to the turn.", again)
            text = (ran["text"] or "").strip()
            conversation = ran["conversation"]
        elif family == "claude":
            flags = [*(["--model", model] if model else []), *(["--effort", level] if level else [])]
            with contextlib.redirect_stdout(io.StringIO()):
                done = driver.read_only(top, item, question, models=flags, fresh_prompt=question,
                                        resume=resume, why="", round_number=1, on_thread=lambda _: None,
                                        on_answer=answered, kind="ask")
            if done.returncode:
                raise repo.Refused(doctor._last(done), again)
            text = (done.stdout or "").strip()
        else:
            done = driver.read_only(top, item, question, models={"model": model, "effort": level},
                                    fresh=question, kind="ask", again=again, exact_effort=effort is not None,
                                    ask_key=key, resume=resume, on_answer=answered)
            text = (done.stdout or "").strip()
        if family != "codex":
            log = repo.work_log(top, item)
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as out:
                out.write(text + "\n")
        if path and text and conversation:
            with _one_at_a_time(path):
                write_record(path, family=family, conversation=conversation)
    return text
