"""Keep complete records in local line-oriented logs."""

import os
from pathlib import Path
from typing import BinaryIO

THREAD_LIMIT = 4 * 1024 * 1024


def complete_end(source: BinaryIO, end: int) -> int:
    """Find the last complete line even if a large write stopped halfway."""
    while end:
        length = min(end, 8192)
        end -= length
        source.seek(end)
        newline = source.read(length).rfind(b"\n")
        if newline >= 0:
            return end + newline + 1
    return 0


def trim_thread(path: Path) -> bool:
    """Keep the newest complete lines that fit, replacing an oversized log atomically."""
    size = path.stat().st_size
    if size <= THREAD_LIMIT:
        return False
    with path.open("rb") as source:
        end = complete_end(source, size)
        start = max(0, end - THREAD_LIMIT)
        source.seek(start)
        data = source.read(end - start)
        if start:
            source.seek(start - 1)
            if source.read(1) != b"\n":
                first = data.find(b"\n")
                data = data[first + 1:] if first >= 0 else b""
    temp = path.with_suffix(path.suffix + ".tmp")
    try:
        with temp.open("wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return True
