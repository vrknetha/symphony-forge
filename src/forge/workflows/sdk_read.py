"""Claude SDK read-only turn runner and path-rewriting helpers (acyclic leaf)."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from forge import claude_sdk, run_usage
from forge.workflows import repo_runtime as repo
from forge.workflows import codex_records as codex, lane_state as machine, plan_records, read_notes


def _repo_root_paths(said: str, roots: Any) -> str:
    """Rewrite paths under a checkout, with either separator, to repo-root paths GitHub resolves."""
    for root in roots:
        head = r"[\\/]".join(map(re.escape, re.split(r"[\\/]", root)))
        said = re.sub(head + r"[\\/]([^\s`'\")\]>]*)", lambda m: "/" + m[1].replace("\\", "/"), said)
    return said


def _parsed(text: str, rel: str, *, warn: Callable[[str], None] | None = None) -> dict[str, Any]:
    try:
        return plan_records.parse(text, repo.root(), key=Path(rel).stem, warn=warn)
    except ValueError as exc:
        repo.refuse(plan_records.STORY_REFUSALS["bad_doc"], doc=rel, problem=exc)


def _sdk_read(top: Path, target: str, models: list[str], prompt: str, fresh_prompt: str,
              resume: str | None, why: str, round_number: int,
              on_thread: Callable[[str], None], *,
              read_result: dict[str, Any] | None = None,
              on_answer: Callable[[str], None] | None = None, kind: str = "read") -> subprocess.CompletedProcess[str]:
    """Continue session `resume`; else, or when Claude no longer has it, start one with a known id."""
    command = [str(claude_sdk.python()), str(claude_sdk.TURN)]
    log = codex._item_file(top, target, ".sdk.log", "Grill")

    def run(text: str, **session: str) -> subprocess.CompletedProcess[str]:
        selection = {"model": None, "effort": None} | {flag[2:]: value for flag, value in zip(models[::2], models[1::2])}
        request = {"prompt": text, "cwd": str(top), **selection,
                   "permission_mode": "plan", "add_dirs": [], "agents": {}, **session}

        with read_notes.record_run(top, target, kind, read_result, family="claude",
                                   round=round_number, **selection) as ran, \
                run_usage.track(top, target, "read" if kind == "read" else None,
                                family="claude", ran=ran) as tracker:
            with log.open("a", encoding="utf-8", buffering=1) as output, \
                    tempfile.TemporaryFile(mode="w+", encoding="utf-8") as errors, subprocess.Popen(
                                  command,
                                  cwd=top, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=errors, text=True, encoding="utf-8",
                                  errors="replace",
                                  env=machine.worker_env(), **codex.GROUP) as reader, \
                    machine.agent_process(reader, log):
                # communicate's writer handles a provider closing stdin, including Windows EINVAL.
                reader._stdin_write(json.dumps(request))
                lines, final = [], None
                for line in reader.stdout:
                    output.write(line)
                    try:
                        event = json.loads(line)
                    except ValueError:
                        event = None
                    if isinstance(event, dict):
                        line = repo.claude_output(top, target, ran, event, tracker=tracker)
                        if event.get("type") == "result" and not event.get("parent_tool_use_id"):
                            final = line + "\n".join(event.get("errors") or [])
                    lines.append(line)
                    if line and isinstance(event, dict) and event.get("type") == "assistant":
                        print(line, end="", flush=True)
                reader.wait()
                errors.seek(0)
                out, err = final if final is not None else "".join(lines), errors.read()
            ran["outcome"] = "completed" if reader.returncode == 0 else "failed"
        if reader.returncode == 0 and on_answer and ran.get("chat"):
            on_answer(ran["chat"])
        return subprocess.CompletedProcess(reader.args, reader.returncode, out, err)

    if resume:
        on_thread(resume)
        done = run(prompt, resume=resume)
        if not done.returncode or "No conversation found" not in done.stdout + done.stderr:
            return done
        why = f"Claude couldn't continue session {resume}"
    if why:
        print(f"Starting a new Claude session, because {why}.", flush=True)
    session = str(uuid.uuid4())
    codex._record(codex._item_file(top, target, ".json", "Grill"),  # pyright: ignore[reportPrivateUsage] -- shared codex record helper
                  claude={"id": session, "checkout": str(top)})
    codex._append(codex._item_file(top, target, ".log", "Grill"),
                  {"claude": {"id": session}, "status": None})
    on_thread(session)
    return run(fresh_prompt, session_id=session)
