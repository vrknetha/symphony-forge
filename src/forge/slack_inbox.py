"""The owner-only local connection between the Slack listener and a session."""
import hashlib
import json
import os
import socket
import stat
from contextlib import contextmanager
from pathlib import Path


def private(path: Path, info: os.stat_result, kind: int, mode: int) -> None:
    if (info.st_uid != os.getuid() or stat.S_IFMT(info.st_mode) != kind
            or stat.S_IMODE(info.st_mode) != mode):
        raise ValueError(f"{path} must belong to the current user and have mode {mode:04o}.")


def inbox(directory: Path, user: str, channel: str, session: str) -> Path:
    key = hashlib.sha256(json.dumps([user, channel, session]).encode()).hexdigest()[:16]
    directory = directory / "slack"
    directory.mkdir(mode=0o700, exist_ok=True)
    private(directory, directory.lstat(), stat.S_IFDIR, 0o700)
    return directory / f"{key}.sock"


@contextmanager
def exclusive(path: Path):
    import fcntl

    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as lock:
        private(path, os.fstat(lock.fileno()), stat.S_IFREG, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("That Slack listener or session is already running.") from None
        yield


@contextmanager
def open_inbox(path: Path):
    with exclusive(path.with_suffix(".lock")), socket.socket(socket.AF_UNIX) as server:
        if path.exists():
            private(path, path.lstat(), stat.S_IFSOCK, 0o600)
            path.unlink()
        server.bind(str(path))
        try:
            path.chmod(0o600)
            server.listen()
            yield server
        finally:
            path.unlink()


def deliver(path: Path, message: dict) -> None:
    private(path, path.lstat(), stat.S_IFSOCK, 0o600)
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(2)
        connection.connect(str(path))
        connection.sendall(json.dumps(message).encode() + b"\n")


def receive(server: socket.socket) -> dict:
    connection, _ = server.accept()
    with connection:
        connection.settimeout(2)
        with connection.makefile("rb") as stream:
            return json.loads(stream.readline())
