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

from forge import native_usage, repo, run_usage
from forge.workflows import ask_tool, codex, contextsize, machine, round_notes

UNKNOWN_USAGE = dict.fromkeys(codex.TOKENS)

COMMANDS = [{"words": "handback", "run": "handback", "changes_state": True, "position": 36,
             "help": "Record the result of a session subagent",
             "args": [(("item",), {"metavar": "target"}), (("--text",), {}),
                      (("--round",), {"type": int, "required": True}),
                      (("--subagent",), {"required": True})],
             "listing": "| `forge handback <target>` | Records a session subagent result and frees its held place |"}]


def parent_ids() -> dict[int, int]:
    """Each running process's parent, by id."""
    if os.name == "nt":
        listed = repo.run("powershell", "-NoProfile", "-NonInteractive", "-Command",
                          "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId "
                          "| ConvertTo-Json -Compress")
        listed.check_returncode()
        return {row["ProcessId"]: row["ParentProcessId"] for row in json.loads(listed.stdout)}
    listed = repo.run("ps", "-axo", "pid=,ppid=")
    listed.check_returncode()
    return {int(pid): int(parent) for pid, parent in (line.split() for line in listed.stdout.splitlines())}


def session_id() -> str | None:
    """This session's id, or None in a plain terminal."""
    try:
        return session()["id"]
    except repo.Refused:
        return None


def session() -> dict[str, Any]:
    """Find the host above shell/uv wrappers; its identity outlives each forge command."""
    tool = repo.coordinator()
    if tool is None:
        raise repo.Refused("Run this command from the coordinating Claude Code, Codex or Antigravity session.", "")
    parents = parent_ids()
    pid, seen = os.getppid(), set()
    owner = node = None
    while pid > 1 and pid not in seen:
        seen.add(pid)
        candidate = codex.identity(pid)
        command = (candidate or {}).get("command", "").replace("\\", "/")
        executable = Path((command if os.name == "nt" else command.split()[0]).lower()) if command else None
        name = executable.name if executable else ""
        if name.startswith("agy" if tool == "antigravity" else tool) or (
            tool == "claude" and executable is not None
            and ".claude" in executable.parts[:-1] and bool(re.match(r"v?\d+\.\d+", name))
        ):
            owner = candidate
            break
        if tool != "antigravity" and node is None and name in ("node", "node.exe"):
            node = candidate
        pid = parents.get(pid, 0)
    owner = owner or node
    if not owner or "started" not in owner or "command" not in owner:
        app = {"claude": "Claude Code", "antigravity": "Antigravity"}.get(tool, "Codex")
        raise repo.Refused(
            f"Forge cannot find the coordinating {app} session; nothing ran.",
            f"Run the same command from the coordinating {app} session in this repo.",
        )
    return {"id": f"{tool}:{owner['pid']}:{owner['started']}", "process": owner}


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


def pending_offer(top: Path, idea: str | None = None) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """A live intake still owed its handback: its pending record and the offer first printed."""
    for record in sorted((repo.forge_dir(top) / "threads/read").glob("intake-*.json")):
        pending = codex._json(record).get("pending") or {}
        if ("intake" in pending.get("result", {}) and idea in (None, pending["result"]["intake"])
                and lock_alive(record.with_suffix(".lock")) is not False):
            from forge.workflows import intake
            return pending, pending.get("offer") or intake.legacy_offer(top, pending)
    return None


def offer_json(top: Path, target: str, round_number: int, result: dict[str, Any], prompt: str,
                fresh_prompt: str, resume: str | None, reason: str, models: dict[str, str]) -> dict[str, Any]:
    role = "explorer" if "intake" in result else "reader"
    instruction = ("Continue the named reader with the short brief as a background subagent.\n"
                   "Start fresh with the whole brief if this session cannot reach that subagent."
                   if resume else f"Start a {role} as a background subagent with the whole brief.")
    instruction += (f"\nChange no files. Hand its final message and id back with forge handback {target} "
                    f"--round {round_number} --subagent <id> --text <message>.")
    return {"target": target, "role": role, "tool": result["reader"],
            "checkout": top.resolve().as_posix(), **models, "round": round_number,
            "prompt": prompt if resume else fresh_prompt, "fresh_prompt": fresh_prompt,
            "subagent": resume, "reason": reason, "instruction": instruction}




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
        # forge.local.toml can change the model, and role files hold only forge.toml's.
        print(f"Start it on {chosen['model']} at {chosen['effort']} effort, over the role's own model. "
              "This effort is requested.")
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
    from forge import review

    try:
        state = repo.read_state(item, top) or {}
        if review.fingerprint(saved["head"], item, top, state, base, branch_diff=True) != branch_diff:
            return ""
    except subprocess.CalledProcessError:  # A replay can remove the saved commit.
        return ""
    return _builder_summary([saved.get("summary", "")])


def lock_alive(lock: Path) -> bool | None:
    """A completed native round frees its lock even while its host session survives."""
    owner, saved = codex._json(lock), codex._json(lock.with_suffix(".json"))
    native = saved.get("native") or {}
    completed = not saved.get("pending") and (
            owner.get("native_run") and owner["native_run"] == native.get("native_run")
            or not owner.get("native_run") and not owner.get("saves_chat")
            and native.get("rounds") is not None and not saved.get("native_round")
            and native.get("session", "").endswith(f":{owner.get('pid')}:{owner.get('started')}"))
    return False if completed or not lock.is_file() else codex._alive(owner)


def worker_alive(top: Path, item: str, kind: str, round_number: int | None) -> bool:
    """A worker keeps its round while either its item lock or its machine place is live."""
    lock = codex._item_file(top, item, ".lock", "Grill" if kind == "read" else "Build")
    live = repo.command_fact("live worker processes", top, machine.entries)
    root = repo.command_fact("main checkout", top, lambda: machine.main_checkout(top).as_posix())
    return lock_alive(lock) is not False or any(
        run.get("repo_root") == root and run.get("item") == item
        and run.get("kind") in (("read",) if kind == "read" else ("work", "worker"))
        and run.get("round") == round_number for run in live)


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


def opening_pin(top: Path, item: str) -> str:
    """Read the build round's pin before handback restores any settings it changed."""
    pending = codex._json(codex._item_file(top, item, ".json", "Build")).get("pending") or {}
    if pending.get("merge_recovery"):
        return pending["merge_recovery"]
    if not pending.get("head"):
        return ""
    handed = repo.run("git", "show", f"{pending['head']}:forge.toml", cwd=pending["checkout"])
    return repo._pin(handed.stdout)


def handback(args: Any) -> int:
    from forge.workflows import story

    owner, top = session(), repo.root()
    path = codex._item_file(top, args.item, ".json", "Build")
    if not codex._json(path).get("pending"):
        path = codex._item_file(top, args.item, ".json", "Grill")
    lock = path.with_suffix(".lock")
    kept = False
    with codex._one_at_a_time(lock):
        pending = codex._json(path).get("pending")
        held = codex._json(lock)
        owned = pending and pending["session"] == owner["id"] and round_notes.owned(
            lock, pending["entry"]["process"])
        if not pending or args.round != pending["result"]["round"]:
            root = machine.main_checkout(top).as_posix()
            for entry in machine.entries():
                if (entry.get("native") and entry.get("session") == owner["id"]
                        and entry.get("repo_root") == root and entry.get("item") == args.item
                        and entry.get("round") == args.round):
                    machine.leave(entry)
            message = "That round was stopped or replaced, so Forge recorded nothing."
            if owned:
                number = pending["result"]["round"]
                subagent = pending.get("subagent") or "<id>"
                raise repo.Refused(f"{message} Round {number} is open in this session.",
                                   f"forge handback {args.item} --round {number} "
                                   f'--subagent {subagent} --text "<its final report>"')
            raise repo.Refused(message, "")
        if not owned:
            what, command = ("build round", "work") if "role" in pending else ("read", "read")
            raise repo.Refused(f"This session has no pending {what} for that target.",
                               f"forge {command} {args.item}")
        if not args.subagent.strip():
            raise repo.Refused("Give the subagent's id with its result.", "")
        if pending.get("subagent") and args.subagent != pending["subagent"]:
            raise repo.Refused(f"This round is waiting for subagent {pending['subagent']}.",
                               f"forge handback {args.item} --round {args.round} "
                               f'--subagent {pending["subagent"]} --text "<its last message>"')
        said = (args.text if args.text is not None else sys.stdin.read()).strip()
        if not said and "role" in pending:
            raise repo.Refused("No message reached Forge. Give the subagent's last message with "
                               "--text or pipe it on stdin.",
                               f"forge handback {args.item} --round {args.round} "
                               f'--subagent {args.subagent} --text "<its last message>"')
        if "role" in pending and not (said.startswith("Report:") and said[7:].strip()):
            raise repo.Refused("The build round stays open. Wait for the subagent to finish. "
                               "Submit its final message starting with Report:.",
                               f"forge handback {args.item} --round {args.round} "
                               f'--subagent {args.subagent} --text "<its final report>"')
        try:
            if "intake" in pending["result"]:
                from forge.workflows import intake
                kept = intake.result(path, pending, said, args.subagent)
                return 0
            if "role" in pending:
                notes = round_notes.drain(lock, finish=True)
                if notes:
                    replies = [*pending.get("replies", []), said]
                    codex._record(path, pending={**pending, "replies": replies,
                                                  "subagent": args.subagent})
                    print(f"Send this to subagent {args.subagent}, then hand back again:\n"
                          f"{round_notes.text(notes).strip()}")
                    kept = True
                    return 0
                kept = _work_result(path, args.item, pending, said, owner, args.subagent)
                if kept and held.get("note_round"):
                    codex._record(lock, note_phase="running")
                return 0
            checkout = Path(pending["checkout"])
            outcome = "failed"
            pending["result"]["run_ended_at"] = repo.now()
            try:
                result = story.read_result(checkout, args.item, pending["result"], said)
                outcome = "completed" if result == 0 else "failed"
                return result
            finally:
                offer_model = (pending.get("offer") or {}).get("model")
                usage_meta = native_usage.record_handback_usage(
                    checkout, path, args.item, "read", pending,
                    subagent=args.subagent, outcome=outcome, model_hint=offer_model,
                    started_at=pending["result"].get("run_started_at"),
                    ended_at=pending["result"]["run_ended_at"],
                )
                codex._record(path, native={"session": owner["id"], "subagent": args.subagent,
                                            "native_run": held.get("native_run"), **usage_meta})
                if run_id := pending.get("run_id"):
                    repo.record_event(checkout, args.item, "run end", kind="read", round=args.round,
                                      run_id=run_id, at=pending["result"]["run_ended_at"], outcome=outcome, **UNKNOWN_USAGE)
        finally:
            if not kept:
                codex._record(path, pending=None)
                machine.leave(pending["entry"])
                if round_notes.owned(lock, pending["entry"]["process"]):
                    lock.unlink(missing_ok=True)


def _proof_paragraph(text: str) -> str:
    """The report's Proof list: its label through the last proof line, blank lines included."""
    from forge import proof

    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("Proof list:")), None)
    if start is None:
        return ""
    end = start
    for i in range(start + 1, len(lines)):
        if proof.LINE.match(lines[i]) or re.match(r"\s*(?:-\s*)?check:", lines[i], re.I) or (lines[i].startswith((" ", "\t")) and i == end + 1):
            end = i
        elif lines[i].strip() and not lines[i].startswith((" ", "\t")):
            break
    return "\n".join(lines[start:end + 1]) if end > start else ""


def _work_result(path: Path, item: str, pending: dict[str, Any], said: str, owner: dict[str, Any],
                 subagent: str) -> bool:
    """What a build round does once its worker ends; True keeps the place for the commit nudge."""
    from forge import worker
    from forge.workflows import task

    top, head = Path(pending["checkout"]), pending["head"]
    incoming = pending.get("incoming", "")
    replies = [*pending.get("replies", []), said]
    if repo.merge_open(top):
        if pending.get("nudged") or pending.get("merge_recovery"):
            usage_meta = native_usage.record_handback_usage(
                top, path, item, "build", pending,
                subagent=subagent, outcome="failed",
                model_hint=(pending.get("model") or {}).get("model"),
                started_at=pending.get("at"),
            )
            codex._record(path, native_round=None, native={
                "session": owner["id"], "subagent": subagent, "head": head,
                "rounds": pending["result"]["round"], "outcome": "failed",
                **usage_meta,
            })
            repo.record_event(top, item, "run end", kind="work", round=pending["result"]["round"],
                              run_id=pending["run_id"], outcome="failed", **UNKNOWN_USAGE)
            repo.require_finished_merge(top, item)
        codex._record(path, pending={**pending, "nudged": True, "replies": replies, "subagent": subagent})
        print(f"Send this to subagent {subagent}, then hand back again:\n{worker.commit_nudge(top, head, incoming)}")
        return True
    state = repo.read_state(item, top) or {}
    worker._restore_settings(item, top, state)
    # A session subagent has no worker guard in the commit hook, so a committed change comes back too.
    if not task.settings_allowed(item, top, state):
        # Reconstruct the round's inherited settings plus incoming default-branch changes.
        # HEAD may also contain worker edits made before or after that merge.
        base = repo.git("merge-base", f"origin/{repo.default_branch(top)}", "HEAD", cwd=top)
        common = repo.git("merge-base", head, base, cwd=top)
        with tempfile.TemporaryDirectory(prefix="forge-settings-") as folder:
            files = [Path(folder) / name for name in ("inherited", "base", "incoming")]
            for file, ref in zip(files, (head, common, base)):
                # repo.run normalizes command output; settings must retain their exact bytes.
                file.write_bytes(subprocess.check_output(
                    ["git", "show", f"{ref}:forge.toml"], cwd=top, stdin=subprocess.DEVNULL))
            expected = subprocess.run(["git", "merge-file", "-p", *(str(file) for file in files)],
                                      cwd=top, stdin=subprocess.DEVNULL, capture_output=True)
            if expected.returncode < 0 or expected.returncode == 255:
                expected.check_returncode()
            merged = files[-1].read_bytes() if expected.returncode else expected.stdout
        current = subprocess.check_output(
            ["git", "show", "HEAD:forge.toml"], cwd=top, stdin=subprocess.DEVNULL)
        if current != merged:
            (top / "forge.toml").write_bytes(merged)
            repo.git("add", "--", "forge.toml", cwd=top)
            repo.git("commit", "-q", "-m", "Restore forge.toml; settings change in their own fix",
                     "--", "forge.toml", cwd=top)
            print("Restored forge.toml changes committed on this branch; settings change in their own fix.",
                  flush=True)
    left = repo.git("status", "--porcelain", "-uall", cwd=top).splitlines()
    if left and not pending.get("nudged"):
        codex._record(path, pending={**pending, "nudged": True, "replies": replies, "subagent": subagent})
        print(f"Send this to subagent {subagent}, then hand back again:\n"
              f"{worker.commit_nudge(top, head, incoming)}")
        return True
    # Native builders report their proof in text, but close reads only commit messages.
    from forge import proof as proof_list, review
    replies.insert(0, pending.get("said", ""))  # An older pending nudge stores one prior reply.
    report = next((proof for reply in replies if (proof := _proof_paragraph(reply))), "")
    if report:
        found, base = proof_list._proof(top, item, "HEAD")
        if not found:
            check = review.commit_paragraph(top, base, "Functional check:")
            # -o with no paths commits nothing from the index, so staged edits stay uncommitted.
            repo.git("commit", "-q", "-o", "--allow-empty", "-m", "Record the proof list",
                     "-m", "\n\n".join(filter(None, [report, check])), cwd=top)
    outcome = "completed"
    usage_meta = native_usage.record_handback_usage(
        top, path, item, "build", pending,
        subagent=subagent, outcome=outcome,
        model_hint=(pending.get("model") or {}).get("model"),
        started_at=pending.get("at"),
    )
    asked = worker.questions(*replies)
    identity = repo.record_event(top, item, "worker question", question=asked) if asked else None
    codex._record(path, question=asked or None, question_id=identity,
                  builder_report=builder_report(top, replies) if not asked else None,
                  native_round=None,  # finished: next offers close
                  native={"session": owner["id"], "subagent": subagent,
                          "native_run": pending["entry"]["process"].get("native_run"),
                          "head": repo.git("rev-parse", "HEAD", cwd=top),
                          "model": pending["model"],
                          "rounds": pending["result"]["round"], "outcome": outcome,
                          **usage_meta})
    repo.record_event(top, item, "run end", kind="work", round=pending["result"]["round"],
                      run_id=pending["run_id"], outcome=outcome, **UNKNOWN_USAGE)
    receipt = f"Accepted the report for {item}, round {pending['result']['round']}."
    if asked:
        print(f"{ask_tool.format_worker_question(asked, target=item)}\n{receipt} Next: forge work {item} --note \"<answer>\"")
        from forge import close
        close.share_wait(top, item, state)
    else:
        step = f"forge close {item}"
        print(f"{receipt} Next: " + (f"commit the remaining changes, then run {step}" if left else step))
    repo.record_timing(top, item, "worker round", pending["at"],
                       time.monotonic() - (time.time() - pending["started"]), outcome, pending["model"])
    if left:
        print("Warning: the worker ended its round with changes left uncommitted, so the review "
              f"won't see them: {', '.join(line.split(maxsplit=1)[1] for line in left)}.")
    return False
