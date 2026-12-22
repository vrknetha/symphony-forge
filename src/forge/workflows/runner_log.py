"""Runner history and the current notices that must outlive it."""

import json
import os
import re
from contextlib import suppress
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.state.locks import _one_at_a_time
from forge.state.retention import THREAD_LIMIT, trim_thread

_TRANSIENT_HTTP = re.compile(
    r"The requested URL returned error: 5\d\d|\bHTTP 50[234]\b|"
    r"\b502 Bad Gateway\b|\b503 Service Unavailable\b|\b504 Gateway Timeout\b",
    re.I,
)

PIN = "_FORGE_BATCH_PIN"


class Changed(Exception):
    """The runner must check a different combination before continuing."""


def clean_log(text: str) -> str:
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text).replace("\r", "\n")
    return re.sub(r"(?m)^(?:[^\t\n]*\t[^\t\n]*\t)?\d{4}-\d\d-\d\dT\S+[ \t]?", "", text)


def _transient(text: str) -> bool:
    return (any(marker in text for marker in (*repo.NETWORK, repo.REFUSALS["no_github"][0], "cannot lock ref"))
            or bool(_TRANSIENT_HTTP.search(text)))


def _read_runner(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    stopped_list = [x for x in raw.get("stopped", []) if isinstance(x, str)]
    told_raw = raw.get("told", {})
    told_map = {k: v for k, v in told_raw.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(told_raw, dict) else {}
    return {**raw, "stopped": stopped_list, "told": told_map}


def _write_runner(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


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
    path = folder / "runner.log"
    state = folder / "runner.json"
    if not path.is_file() or path.stat().st_size <= THREAD_LIMIT:
        return
    with _one_at_a_time(state), _one_at_a_time(folder / "runner-log.lock"):
        if path.stat().st_size <= THREAD_LIMIT:
            return
        data = _read_runner(state)
        current = {item: [data["told"][item], message] for item, message in messages(folder, data).items()}
        if current != data.get("stop_messages", {}):
            data["stop_messages"] = current
            _write_runner(state, data)
        trim_thread(path)


def append(folder: Path, text: str) -> None:
    with _one_at_a_time(folder / "runner-log.lock"):
        with (folder / "runner.log").open("a", encoding="utf-8") as log:
            log.write(text)
