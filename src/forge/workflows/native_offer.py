"""Session-owned reads use the existing item record, lock and machine lane."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from forge import native_usage, run_usage
from forge.workflows import repo_runtime as repo
from forge.workflows import ask_tool, codex, contextsize, lane_state as machine, round_notes

UNKNOWN_USAGE = dict.fromkeys(codex.TOKENS)



from forge.workflows import native_session
from forge.workflows.native_session import (
    offer_json as offer_json,
    parent_ids as parent_ids,
    session as session,
    session_id as session_id,
)


def _coordinator_directory(chat: str) -> Path:
    return machine._repos_file().parent / "coordinators" / hashlib.sha256(chat.encode()).hexdigest()


def coordinator_hook(payload: dict[str, Any]) -> bool:
    """Keep main-chat admission and exit separate from a shared host's lifetime."""
    event, chat = payload.get("hook_event_name"), payload.get("session_id")
    if isinstance(chat, str) and chat and not os.environ.get("FORGE_WORKER"):
        directory = _coordinator_directory(chat)
        try:
            if event == "SessionStart":
                if payload.get("source") == "compact" and not payload.get("agent_id"):
                    contextsize.update_warning(chat, None)
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "started").touch()
            elif event == "SessionEnd":
                # shortcut: Codex retains detached chats until SessionEnd, use client presence if the host exposes it.
                (directory / "started").unlink(missing_ok=True)
                for path in directory.glob("*.json"):
                    path.unlink(missing_ok=True)
                if directory.is_dir():
                    directory.rmdir()
        except OSError:
            pass  # A local warning must not break the host hook.
    return event == "SessionEnd"


def _coordinator_repo(top: Path) -> str:
    origin = repo.run("git", "remote", "get-url", "origin", cwd=top).stdout.strip()
    if not origin:
        return str(repo._common_path(top))
    if Path(origin).is_absolute():
        return str(Path(origin).resolve())
    if "://" not in origin:
        host, colon, path = origin.partition(":")
        if not colon:
            return str((machine.main_checkout(top) / origin).resolve())
        origin = f"ssh://{host}/{path}"
    remote = urlsplit(origin)
    if remote.scheme == "file":
        from urllib.request import url2pathname

        return str(Path(url2pathname(remote.path)).resolve())
    port = remote.port
    if port == {"ssh": 22, "https": 443, "http": 80, "git": 9418}.get(remote.scheme):
        port = None
    host = remote.hostname or ""
    path = remote.path.strip("/").removesuffix(".git")
    return f"{host}:{port or ''}/{path.lower() if host == 'github.com' else path}"


def _saved_codex_coordinator(chat: str) -> bool:
    """Recognize an open Codex chat whose start hook ran before this Forge release."""
    try:
        thread = uuid.UUID(chat)
    except ValueError:
        return False
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    # shortcut: read Codex's local metadata header until the host exposes the thread role to tools.
    for path in (home / "sessions").glob(f"*/*/*/rollout-*-{thread}*.jsonl"):
        try:
            with path.open(encoding="utf-8") as transcript:
                record = json.loads(transcript.readline())
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or record.get("type") != "session_meta":
            continue
        meta = record.get("payload")
        if not isinstance(meta, dict) or meta.get("id") != chat:
            continue
        if meta.get("parent_thread_id") or meta.get("session_id", chat) != chat:
            continue
        source = meta.get("source")
        if source in ("cli", "vscode") or (isinstance(source, dict) and isinstance(source.get("custom"), str)):
            return True
    return False


def coordinator_warnings(top: Path) -> list[str]:
    """Name other local chats that ran next for this repository and are still live."""
    tool = repo.coordinator()
    if tool is None or os.environ.get("FORGE_WORKER"):
        return []
    chat = os.environ.get("CODEX_THREAD_ID" if tool == "codex" else "CLAUDE_CODE_SESSION_ID")
    if not chat:
        return []
    directory = _coordinator_directory(chat)
    started = directory / "started"
    # When the start hook predates this feature, check the saved role before enrolling a chat.
    recover_start = tool == "codex" and not started.is_file()
    try:
        if recover_start and not _saved_codex_coordinator(chat):
            return []
        owner = session()["process"]
        key = hashlib.sha256(_coordinator_repo(top).encode()).hexdigest() + ".json"
    except (repo.Refused, OSError, ValueError, subprocess.CalledProcessError):
        return []
    app = "Codex" if tool == "codex" else "Claude Code"
    name = f"{app} session {' '.join(chat.split())}"
    process = {field: owner[field] for field in ("pid", "started")}
    current = directory / key
    warnings = []
    try:
        if tool == "claude" or recover_start:
            directory.mkdir(parents=True, exist_ok=True)
        if recover_start:
            started.touch()
        pending = tempfile.NamedTemporaryFile(dir=directory, delete=False)
        path = Path(pending.name)
        try:
            with pending:
                pending.write(json.dumps({"name": name, "process": process}).encode())
            os.replace(path, current)
        finally:
            path.unlink(missing_ok=True)
        for path in sorted(directory.parent.glob(f"*/{key}")):
            if path == current:
                continue
            peer = codex._json(path)
            if not isinstance(peer.get("process"), dict) or not isinstance(peer.get("name"), str):
                continue
            alive = codex._alive(peer["process"])
            if alive is False:
                path.unlink(missing_ok=True)
            elif alive:
                warnings.append(f"Warning: {peer['name']} also coordinates this repo.")
    except OSError:
        pass  # An unavailable local warning must not stop the next-step report.
    return warnings


@contextmanager
def hold(top: Path, item: str, kind: str, models: dict[str, str]) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """The session takes the item's lock and joins the agent line; both stay held until handback,
    and only a failure before the handout gives them back."""
    owner = session()
    owner["process"]["native_run"] = str(uuid.uuid4())
    command = "read" if kind == "Grill" else "work"
    lock = codex._item_file(top, item, ".lock", kind)
    held = codex._take(lock, owner["process"], notes=kind != "Grill")
    if held:
        process, alive = held
        repo.refuse(codex.REFUSALS["busy" if alive else "unknown"], pid=process.get("pid"),
                    lock=lock, item=item, command=command)
    entry = None
    try:
        _, unknown = codex._stop_leftover(lock.with_suffix(".json"))
        if unknown:
            repo.refuse(codex.REFUSALS["leftover"], pid=unknown, item=item, command=command)
        with redirect_stdout(sys.stderr):
            entry = machine.join(command, top, item, models.get("model"), models.get("effort"))
        entry.update(native=True, session=owner["id"], process=owner["process"], forge=owner["process"])
        yield owner, entry
    except BaseException:
        if entry:
            machine.leave(entry)
        with codex._one_at_a_time(lock):
            if round_notes.owned(lock, owner["process"]):
                lock.unlink(missing_ok=True)
        raise


def _start(top: Path, lock: Path, owner: dict[str, Any], entry: dict[str, Any],
           **pending: Any) -> None:
    """With the item guard held, give the session its place and record the pending round."""
    entry["round"] = pending["result"]["round"]
    machine.started(entry, owner["process"]["pid"])
    codex._record(lock.with_suffix(".json"), native_round=entry["round"],
                  pending={"checkout": top.resolve().as_posix(), "session": owner["id"],
                           "entry": entry, **pending})


def offer(top: Path, target: str, result: dict[str, Any], prompt: str, fresh_prompt: str,
          why: str, models: dict[str, str]) -> int:
    if "intake" in result and (kept := pending_offer(top, result["intake"])):
        if kept[0]["session"] != session()["id"]:
            repo.refuse(("Session {session} holds this intake, so only it can hand it back.", "forge next"), session=kept[0]["session"])
        print(json.dumps(kept[1]))
        return 0
    with hold(top, target, "Grill", models) as (owner, entry):
        path = codex._item_file(top, target, ".json", "Grill")
        previous = {} if "intake" in result else codex.record(top, target, "Grill").get("native") or {}
        resume = previous.get("subagent") if not why and previous.get("session") == owner["id"] else None
        round_number = (1 if "intake" in result else
                        max(result["round"], codex._json(path).get("native_round", 0) + 1))
        result = {**result, "round": round_number}
        reason = why or ("continue this session's reader" if resume else
                         "because the session that ran its last round has ended" if previous else
                         "start a reader in this session")
        codex._record(path, **({"claude": None} if result["reader"] == "codex" else
                              {"conversation": None, "start": None}))
        shown = offer_json(top, target, round_number, result, prompt, fresh_prompt, resume, reason, models)
        lock = path.with_suffix(".lock")
        with codex._one_at_a_time(lock):
            run_id = None
            if "intake" not in result:
                result["run_started_at"] = repo.now()
                run_id = repo.record_event(
                    top, target, "run start", kind="read", round=round_number, family=result["reader"],
                    at=result["run_started_at"], plan_hash=result["read_hash"],
                    model=models.get("model"), effort=models.get("effort"), requested=True,
                    process={key: owner["process"][key] for key in ("pid", "started")
                             if key in owner["process"]},
                )
            _start(top, lock, owner, entry, result=result, offer=shown, run_id=run_id,
                   attempt_id=run_usage.new_attempt_id(), expected_subagent=resume, is_resumed=bool(resume),
                   previous_attempt_id=previous.get("last_attempt_id") if resume else None,
                   host_session_id=native_usage.claude_host_session_id())
    print(json.dumps(shown))
    return 0


pending_offer = native_session.pending_offer






def resumable(top: Path, item: str, owner: dict[str, Any]) -> tuple[dict[str, Any], str | None, str]:
    """A build round's last subagent record, the subagent to continue, and why it starts fresh."""
    previous = codex.record(top, item).get("native") or {}
    resume = previous.get("subagent") if previous.get("session") == owner["id"] else None
    return previous, resume, ("" if resume or not previous else
                              "because the session that ran its last round has ended")


def hand_out(top: Path, item: str, owner: dict[str, Any], entry: dict[str, Any], round_number: int,
             role: str, brief: str, fresh_brief: str, resume: str | None, why: str,
             chosen: dict[str, str], family: str, head: str, incoming: str) -> None:
    """Write the round's briefs beside the item's record, record it pending and say how to run it."""
    short, whole = (codex._item_file(top, item, suffix, "Build") for suffix in (".brief.md", ".fresh.md"))
    lock = codex._item_file(top, item, ".lock", "Build")
    with codex._one_at_a_time(lock):
        if not round_notes.owned(lock, owner["process"]):
            raise repo.Refused("That round was stopped or replaced, so Forge recorded nothing.", "")
        run_id = repo.record_event(top, item, "run start", kind="work", round=round_number,
                                   family=family, model=chosen.get("model"), effort=chosen.get("effort"),
                                   process={key: owner["process"][key] for key in ("pid", "started")
                                            if key in owner["process"]},
                                   requested=True)
        previous_native = (codex.record(top, item).get("native") or {}) if resume else {}
        _start(top, lock, owner, entry, result={"round": round_number}, role=role, incoming=incoming,
               head=head, started=time.time(), at=repo.now(),
               model=chosen, run_id=run_id, attempt_id=run_usage.new_attempt_id(),
               expected_subagent=resume, is_resumed=bool(resume),
               previous_attempt_id=previous_native.get("last_attempt_id") if resume else None,
               host_session_id=native_usage.claude_host_session_id(),
               merge_recovery=repo.__version__ if repo.merge_open(top) else None)
        notes = round_notes.drain(lock)
        report = ("\n\nWait for all background commands from this round to finish. "
                  "End your turn with the final report. Start that message with `Report:`.\n")
        brief = round_notes.append(brief, notes).rstrip() + report
        fresh_brief = round_notes.append(fresh_brief, notes).rstrip() + report
        whole.write_text(fresh_brief, encoding="utf-8")
        short.write_text(brief, encoding="utf-8")
        place = top.resolve().as_posix()
        print(f"Run this round as a background {role} subagent of this session, working in {place}.")
        print(f"Start it on {chosen['model']} at {chosen['effort']} effort. This effort is requested.")
        if resume:
            print(f"Continue subagent {resume} with: Read {short.as_posix()} and follow it.")
            print(f"If this session can't reach it, start a new {role} subagent with: Read "
                  f"{whole.as_posix()} and follow it.")
        else:
            print(f"Start a new {role} subagent with: Read {whole.as_posix()} and follow it."
                  + (f" ({why})" if why else ""))
        print(f"When it ends: forge handback {item} --round {round_number} --subagent <its id>, "
              "with its last message on stdin.")


def _builder_summary(texts: list[str]) -> str:
    """Keep only a short change summary from the worker's first paragraph."""
    for text in texts:
        if not isinstance(text, str):
            continue
        paragraph = re.sub(r"^(?:Report|Summary|What changed):\s*", "", text.strip(), flags=re.I).partition("\n")[0]
        paragraph = re.split(r"(?<=[.!?])\s+", paragraph, maxsplit=1)[0]
        if (not paragraph or paragraph.startswith(("#", "-", "*", ">", "`"))
                or re.search(r"https?://|`|[<>]|\b[0-9a-fA-F]{7,64}\b|#[0-9]+", paragraph)
                or re.match(r"(?:Question|Proof list|Before coding|Functional check|How it went|"
                            r"Verification|Tests?|Live run|Why|Done when):?\b", paragraph, re.I)):
            continue
        summary = " ".join(paragraph.split())
        if (len(summary) > 280 or len(summary.split()) < 3
                or re.search(r"\b(?:tests?|checks?|CI) (?:passed|failed|ran)|\b(?:private|secret|password)\b", summary, re.I)
                or not re.search(r"\b(?:now|can|adds?|removes?|shows?|keeps?|supports?|fixes|updates?|"
                                 r"prevents?|lets?|[a-z]{3,}ed)\b", summary, re.I)):
            continue
        return summary
    return ""


def builder_report(top: Path, texts: list[str]) -> dict[str, str] | None:
    """Keep the current builder wording in the existing local item record."""
    summary = _builder_summary(texts)
    return {"summary": summary, "head": repo.git("rev-parse", "HEAD", cwd=top)} if summary else None


def current_report(top: Path, item: str, base: str, branch_diff: str) -> str:
    """Return a builder summary only while the report still describes this branch diff."""
    saved = codex._json(codex._item_file(top, item, ".json", "Build", create=False)).get("builder_report")
    if not isinstance(saved, dict) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", str(saved.get("head"))):
        return ""
    from forge.workflows import review_records as review

    try:
        state = repo.read_state(item, top) or {}
        if review.fingerprint(saved["head"], item, top, state, base, branch_diff=True) != branch_diff:
            return ""
    except subprocess.CalledProcessError:  # A replay can remove the saved commit.
        return ""
    return _builder_summary([saved.get("summary", "")])


from forge.workflows.event_log import lock_alive as lock_alive


from forge.workflows.status_facts import worker_alive as worker_alive


def cancel(entry: dict[str, Any]) -> None:
    """Free only this handout; a later round may already hold the same item."""
    top = Path(entry["checkout_root"])
    path = codex._item_file(top, entry["item"], ".json", "Grill" if entry["kind"] == "read" else "Build")
    lock = path.with_suffix(".lock")
    with codex._one_at_a_time(lock):
        pending = codex._json(path).get("pending") or {}
        machine.leave(entry)
        if pending.get("entry", {}).get("id") == entry["id"]:
            if pending.get("run_id"):
                repo.record_event(top, entry["item"], "run end", kind=entry["kind"],
                                  round=entry["round"], run_id=pending["run_id"],
                                  outcome="interrupted", end_known=False, **UNKNOWN_USAGE)
            native_usage.record_cancel_usage(
                top, entry["item"], "read" if entry["kind"] == "read" else "build", pending, path=path,
            )
            codex._record(path, pending=None)
            if round_notes.owned(lock, entry["process"]):
                lock.unlink(missing_ok=True)


from forge.workflows.pins import opening_pin as opening_pin


