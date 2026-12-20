"""Git blob hashing and cached commit summaries."""
import hashlib
from pathlib import Path

from forge.git import transport as repo


def blob_hash(text: str) -> str:
    """What `git hash-object --stdin` prints for text, without a git process."""
    data = text.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def commit_log(top: Path, base: str, head: str = "HEAD") -> list[tuple[str, str, list[str]]]:
    """Snapshot worker history once; close's later bookkeeping commits add no worker evidence."""
    def key(ref):
        return ("commits", top.resolve(), base, ref)

    def read():
        tip = repo.resolve_commit(top, head)
        return repo.command_fact(key(tip), top, lambda: select(tip))

    def select(tip):
        commits = repo.git("rev-list", "--no-merges", f"{base}..{tip}", cwd=top).splitlines()
        # Commit contents are immutable even when a fetch changes range membership.
        records = repo.command_fact(("commit records", top.resolve()), top, dict)
        missing = [sha for sha in commits if sha not in records]
        log = (repo.git("log", "--no-walk", "--format=%x00%x00%H%x00m%B",
                   "--name-only", "-z", *missing, cwd=top) if missing else "")
        for record in log.split("\0\0"):
            if not record:
                continue
            sha, message, *paths = record.lstrip("\0").split("\0", 2)
            files = [p for p in (paths[0].removeprefix("\n").split("\0") if paths else []) if p]
            records[sha] = (sha, message.removeprefix("m"), files)
        return [records[sha] for sha in commits]
    return repo.command_fact(key(head), top, read)
