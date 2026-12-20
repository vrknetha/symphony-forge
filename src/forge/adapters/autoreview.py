"""Launch Autoreview and capture its output."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

from forge.adapters import review_process
from forge.adapters.codex import QUIET
from forge.adapters.review_process import UNREADABLE_ANTIGRAVITY_REPLY
from forge.git.transport import NETWORK, forge_dir
from forge.state import Refused
from forge.state.event_log import record_progress

SPENT = "spent"
STANDARDS = "forge-standards.md"
CODEX_DOTTED_TRUST_FAILURE = "Codex rejected the review folder's trust setting because the folder path contains a dot"


def command(helper: Path, tmp: Path, tree: Path, out: Path, review_base: str, top: Path,
            item: str, engine: str, model: dict[str, str], signoff: bool, *,
            antigravity_script: Path) -> tuple[list[str], dict[str, str] | None]:
    argv = [sys.executable, str(helper), "--mode", "branch", "--base", review_base,
            "--engine", "claude" if engine == "antigravity" else engine,
            "--max-priority", "P3",  # the P0-only level applies after scoring
            "--prompt-file", STANDARDS,
            "--json-output", str(out)]
    env = launcher = None
    if engine == "antigravity":
        argv += ["--claude-bin", sys.executable]
        env = {"FORGE_REVIEW_ENGINE": engine,
               "FORGE_REVIEW_CONTEXT": json.dumps({
                   "top": str(top), "item": item, "spent": str(tmp / SPENT),
                   "model": model.get("model") or "default", "effort": model.get("effort") or "",
               })}
    else:
        if model.get("model"):
            argv += ["--model", f"{engine}={model['model']}"]
        if effort := model.get("effort"):
            argv += ["--thinking", f"{engine}={effort}"]
        launcher = _launcher(tmp / "bin", tree, engine)
        if launcher:
            argv += [f"--{engine}-bin", str(launcher)]
    script = antigravity_script if engine == "antigravity" else review_process.__file__
    argv[1:1] = [str(script),
                 str(tree),
                 str(top),
                 str(launcher) if os.name == "nt" and launcher else "",
                 "parallel" if signoff else "serial"]
    return argv, env


def _launcher(folder: Path, tree: Path, engine: str) -> Path | None:
    """A `codex` or `claude` for the helper that runs the real one inside the reviewed checkout."""
    real = shutil.which(os.environ.get(f"{engine.upper()}_BIN") or engine)
    if not real:
        return None  # the helper then finds no such engine itself and says so
    command = [real]
    if os.name == "nt" and engine == "codex" and Path(real).suffix.lower() == ".cmd":
        # npm's shim merely runs this entry point with Node. Bypass cmd.exe here too.
        entry = Path(real).parent / "node_modules/@openai/codex/bin/codex.js"
        node = Path(real).with_name("node.exe")
        if entry.is_file():
            command = [str(node) if node.is_file() else shutil.which("node.exe") or "node.exe", str(entry)]
    # ponytail: the old launcher also carried the Windows elevated-sandbox setting through the
    # helper's --ignore-user-config; port it when a Windows review can't run its read-only shell.
    folder.mkdir()
    script = folder / f"{engine}_in_tree.py"
    (folder.parent / SPENT).mkdir()
    quiet = [arg for key, value in QUIET.items() for arg in ("-c", f"{key}={json.dumps(value)}")]
    script.write_text(review_process.LAUNCHER.format(engine=engine, tree=str(tree), real=command, quiet=quiet,
                                                     spent=str(folder.parent / SPENT)), encoding="utf-8")
    if os.name == "nt":
        return script
    launcher = folder / engine
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


def interruption(reason: str, log: Path) -> str:
    if reason.startswith(UNREADABLE_ANTIGRAVITY_REPLY) or re.search(
            r"invalid body|unsupported model|sign.in|permission|configuration", reason, re.I):
        return ""
    detail = reason + ("\n" + log.read_text(encoding="utf-8", errors="replace") if log.is_file() else "")
    if re.search(r"at capacity|overloaded", detail, re.I):
        return "capacity"
    if any(marker.casefold() in detail.casefold() for marker in NETWORK) or re.search(
        r"connection (?:failed|refused|error)|"
        r"network (?:is )?unreachable|temporary failure in name resolution|fetch failed|request timed out|"
        r"ETIMEDOUT|ECONNRESET|ECONNREFUSED|EHOSTUNREACH|ENETUNREACH", detail, re.I):
        return "connection"
    return ""


def capture(argv: list[str], cwd: Path, out: Path, selected: dict[str, str], top: Path,
            item: str, run_id: str | None = None, *,
            agent_process, env: dict[str, str] | None = None) -> tuple[int, str, str | None]:
    """Run Autoreview once and collect its original report for the coordinator."""
    out.unlink(missing_ok=True)
    # The run's output file: what a person sees when they open the run from the pane.
    log = forge_dir(top) / f"review-{run_id}.log" if run_id else None
    antigravity = env is not None and env.get("FORGE_REVIEW_ENGINE") == "antigravity"
    engine_started = not antigravity
    launch_failure = ""
    with (review_process.owned(argv, cwd, env=env) as proc,
          log.open("wb") if log else contextlib.nullcontext() as saved,
          agent_process(proc, log)):
        last = ""
        pending = b""
        for line in proc.stdout or []:  # streamed as bytes: its progress is how a person watches it
            line = line.replace(b"\0", b"")
            # Claude's failure trailer contains its result JSON. Hold it until we
            # can name a sign-in failure without printing the raw result first.
            if not antigravity and "claude" in argv and (pending or line.lstrip().startswith(b"{")
                                                        or b"claude engine failed" in line):
                pending += line
                last = line.decode("utf-8", "replace").strip() or last
                continue
            if not engine_started:
                # The helper's engine label and model describe its placeholder runner.
                if line.startswith((b"engine: ", b"model: ", b"thinking: ", b"fallback_model: ")):
                    continue
                engine_started = line.startswith(b"Antigravity runs ")
            sys.stderr.buffer.write(line)
            sys.stderr.flush()
            if saved:
                saved.write(line)
                saved.flush()
            last = line.decode("utf-8", "replace").strip() or last
            if "codex" in argv and re.match(
                    r"Error: unknown configuration field `projects\.\*\.[^`]+` for -c/--config\.", last):
                launch_failure = CODEX_DOTTED_TRUST_FAILURE
            if match := re.fullmatch(r"(model|thinking): (.*)", last):
                selected[{"model": "model", "thinking": "effort"}[match[1]]] = match[2]
            elif match := re.fullmatch(
                    r"codex model \S+ is unavailable for this account; retrying with (\S+)", last):
                selected["model"] = match[1]
            if run_id and line.strip():
                record_progress(forge_dir(top), item, run_id, step=" ".join(last.split()), **selected)
        code = proc.wait()
    trailer = pending.decode("utf-8", "replace")
    for match in re.finditer(r"(?m)^\s*\{", trailer):
        try:
            result, _ = json.JSONDecoder().raw_decode(trailer[match.end() - 1:])
        except ValueError:
            continue
        if (result.get("is_error") is True and isinstance(result.get("result"), str)
                and result["result"].startswith("Not logged in")):
            raise Refused("Claude is not signed in. Next: run claude and sign in, "
                          f"then forge close {item}.", "")
    if pending:
        sys.stderr.buffer.write(pending)
        sys.stderr.flush()
    try:
        raw = out.read_text(encoding="utf-8")
    except (OSError, ValueError):
        raw = None
    return code, launch_failure if code and raw is None and launch_failure else last, raw
