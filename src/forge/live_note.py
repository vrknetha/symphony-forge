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
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener
from pathlib import Path
from typing import Any

from forge import repo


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
        return {"steered": None, "reason": "This run has no live connection."}
    with connection:
        try:
            connection.send_bytes(json.dumps({"note": note}).encode())
            return json.loads(connection.recv_bytes())
        except (OSError, EOFError, ValueError):
            return {}
