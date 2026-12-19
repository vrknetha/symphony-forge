"""Runner history and the current notices that must outlive it."""

import json
from contextlib import suppress
from pathlib import Path
from typing import Any

from forge.state.locks import _one_at_a_time
from forge.state.retention import THREAD_LIMIT, trim_thread


def messages(folder: Path, data: dict[str, Any]) -> dict[str, str]:
    """Later valid log entries supersede messages saved at the last rotation."""
    told = data["told"]
    saved = data.get("stop_messages", {})
    result = {item: saved[item][1] for item, sig in told.items()
              if item in saved and saved[item][0] == sig}
    if not told:
        return result
    prefixes = {f"[stop {item} {sig}".encode(): item for item, sig in told.items()}
    path = folder / "runner.log"
    if not path.is_file():
        return result
    with path.open("rb") as log:
        # Only read past the buffer for a matching notice. Other output can
        # contain a single line as large as the entire log.
        while chunk := log.readline(65536):
            prefix, sep, value = chunk.partition(b"] ")
            item = prefixes.get(prefix) if sep else None
            if item is not None and value.lstrip().startswith(b'"'):
                if not chunk.endswith(b"\n"):
                    value += log.readline()
                with suppress(ValueError):
                    message = json.loads(value)
                    if isinstance(message, str):
                        result[item] = message
            else:
                while chunk and not chunk.endswith(b"\n"):
                    chunk = log.readline(65536)
    return result


def retain(folder: Path) -> None:
    from forge.workflows import stops

    path = folder / "runner.log"
    state = folder / "runner.json"
    if not path.is_file() or path.stat().st_size <= THREAD_LIMIT:
        return
    with _one_at_a_time(state), _one_at_a_time(folder / "runner-log.lock"):
        if path.stat().st_size <= THREAD_LIMIT:
            return
        data = stops._read(state)
        current = {item: [data["told"][item], message] for item, message in messages(folder, data).items()}
        if current != data.get("stop_messages", {}):
            data["stop_messages"] = current
            stops._write(state, data)
        trim_thread(path)


def append(folder: Path, text: str) -> None:
    with _one_at_a_time(folder / "runner-log.lock"):
        with (folder / "runner.log").open("a", encoding="utf-8") as log:
            log.write(text)
