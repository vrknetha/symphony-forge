"""One authenticated, local connection at a time to a running Codex driver."""
from __future__ import annotations

import contextlib
import csv
import json
import os
import secrets
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator
from datetime import datetime
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener
from pathlib import Path
from typing import Any

from forge.adapters import process_control
from forge.git import transport as repo
from forge.state import Refused, event_log as state_event_log
from forge.state.item_records import ITEM, now as utc_now

COMMANDS = [{"words": "note", "run": "note", "changes_state": False,
    "help": "Send a note to a running Codex turn",
    "position": 26,
    "args": [(("item",), {"help": "Task, fix, plan, or 'ask' for this checkout"}), (("text",), {})],
    "listing": '| `forge note <item> "<text>"` | Send a note to a local Codex builder, fixer or plan reader. Use `forge note ask "<text>"` for a question in this checkout. Forge never queues a refused note. |'}]


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except ValueError:
        return None


def note(args: Any) -> None:
    item = args.item
    if not args.text.strip():
        raise Refused("The note text is empty.", 'forge note <item> "<text>"')
    if not ITEM.fullmatch(item):
        raise Refused("Invalid item. Use a task, fix, plan name or ask.", "forge next")

    top = repo.root().resolve()
    folder = repo._common_path(top) / "forge"

    def interrupted(open_runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            start for start in open_runs
            if (process_control.identity(start["process"]["pid"]) is None
                if "started" not in start["process"]
                else process_control._alive(start["process"]) is False)
        ]

    events = state_event_log.read(folder, interrupted) if folder.is_dir() else []
    ended = {e.get("run_id") for e in events if e.get("event") == "run end"}
    runs = [e for e in events if e.get("event") == "run start" and e["id"] not in ended
            and isinstance(e.get("process"), dict) and isinstance(e["process"].get("pid"), int)]
    if item == "ask":
        asks = [e for e in runs if e.get("kind") == "ask"]
        runs = [e for e in asks if e.get("checkout") == top.as_posix()]
        if not runs and any(not e.get("checkout") for e in asks):
            raise Refused("Forge cannot identify an ask from before the upgrade in this checkout.",
                          'forge ask "<text>"')
    else:
        runs = [e for e in runs if e.get("item") == item
                and e.get("kind") in ("work", "worker", "read", "review")]
    if not runs:
        raise Refused(f"No running turn for {item}.", "forge next")
    if len(runs) > 1:
        raise Refused(f"More than one turn matches {item}.", "Wait until only one remains.")

    run = runs[0]
    kind, family = run["kind"], run.get("family")
    if kind == "review":
        raise Refused("The code review tool cannot take a note.", "forge next")
    step = "forge next"
    if kind in ("work", "worker"):
        step = f'forge work {item} --note "<text>"'
    elif kind == "ask":
        step = 'forge ask "<text>"'
    if family != "codex":
        tool = {"antigravity": "Gemini", "claude": "Claude"}.get(family, "This tool")
        raise Refused(f"{tool} cannot take a note during its turn.", step)
    progress = next((e for e in reversed(events) if e.get("event") == "progress"
                     and e.get("run_id") == run["id"]), {})
    retry = _when(progress.get("retry_at"))
    now = _when(utc_now())
    if retry and now and retry > now:
        raise Refused("Codex is at capacity. The turn is between attempts.", step)
    reply = send(top, run["id"], args.text)
    if reply.get("steered"):
        print(f"Codex received the note for {item}.")
    elif "steered" not in reply:
        raise Refused("Forge could not confirm delivery. Forge did not queue the note.",
                      "Check the work log before you send it again.")
    else:
        raise Refused(reply["reason"], step)


def _record(top: Path, run_id: str) -> Path:
    return repo.forge_dir(top) / f"note-{run_id}.json"


@contextlib.contextmanager
def listen(top: Path, run_id: str, steer: Callable[[str], dict[str, Any]]) -> Iterator[None]:
    record = _record(top, run_id)
    key = secrets.token_bytes(32)
    with contextlib.ExitStack() as stack:
        if os.name == "nt":
            address = rf"\\.\pipe\forge-{secrets.token_hex(16)}"
        else:
            # Keep the socket path short even with a long checkout or macOS TMPDIR.
            directory = stack.enter_context(tempfile.TemporaryDirectory(dir="/tmp"))
            address = str(Path(directory) / "note")
        listener = stack.enter_context(Listener(address, authkey=key))

        def serve() -> None:
            while True:
                try:
                    with listener.accept() as connection:
                        request = json.loads(connection.recv_bytes())
                        if request is None:
                            return
                        if not isinstance(request, dict) or not isinstance(request.get("note"), str):
                            continue
                        reply = steer(request["note"])
                        connection.send_bytes(json.dumps(reply).encode())
                except (AuthenticationError, EOFError, OSError, ValueError):
                    continue  # A sender can leave before it reads the answer.

        def stop() -> None:
            with Client(address, authkey=key) as wake:
                wake.send_bytes(b"null")
            thread.join()

        # Publish the key only after the file is private and the listener is ready.
        with tempfile.NamedTemporaryFile(dir=record.parent, delete=False) as pending:
            temp = Path(pending.name)
            stack.callback(temp.unlink, missing_ok=True)
        if os.name == "nt":
            user = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"])
            sid = next(csv.reader([user.decode(errors="replace")]))[1]
            subprocess.check_output(["icacls", str(temp), "/inheritance:r", "/grant:r", f"*{sid}:F"])
        temp.write_text(json.dumps({"address": address, "key": key.hex()}), encoding="utf-8")
        thread = threading.Thread(target=serve)
        thread.start()
        stack.callback(stop)
        temp.replace(record)
        stack.callback(record.unlink, missing_ok=True)
        yield


def send(top: Path, run_id: str, note: str) -> dict[str, Any]:
    """Only a missing channel or an explicit rejection is safe to queue."""
    try:
        channel = json.loads(_record(top, run_id).read_text(encoding="utf-8"))
        connection = Client(channel["address"], authkey=bytes.fromhex(channel["key"]))
    except (OSError, AuthenticationError, EOFError, ValueError, KeyError):
        return {"steered": None, "reason": "This run has no live note channel. "
                "Runs that started before the upgrade cannot receive a note."}
    with connection:
        try:
            connection.send_bytes(json.dumps({"note": note}).encode())
            return json.loads(connection.recv_bytes())
        except (OSError, EOFError, ValueError):
            return {}
