"""Prove post-send shutdown OSError in Slack local inbox never re-queues delivered messages."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

from test_slack_wake import (
    FAKE_SOCKET_MODE,
    SOURCE,
    _read_line,
    _send_event,
    _setup_workspace,
    _start_listener,
    _stop_listener,
    _wait_until,
)

STORY = "FIX-SLACK-SHUTDOWN-NO-REQUEUE"

FAIL_SHUTDOWN_PATCH = '''
import errno as _errno
import socket as _socket

_orig_shutdown = _socket.socket.shutdown
_shutdown_errors = iter([
    OSError(_errno.ENOTCONN, "Socket is not connected"),
    OSError(_errno.EBADF, "Bad file descriptor"),
])


def _failing_shutdown(self, how):
    if self.family == _socket.AF_UNIX and how == _socket.SHUT_WR:
        raise next(_shutdown_errors, OSError(_errno.ENOTCONN, "Socket is not connected"))
    return _orig_shutdown(self, how)


_socket.socket.shutdown = _failing_shutdown
'''


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_1_post_send_shutdown_oserror_does_not_requeue_delivered_messages():
    with tempfile.TemporaryDirectory(prefix="ss-", dir="/tmp") as temporary:
        root = Path(temporary)
        home, checkout, config_root, fake_modules = _setup_workspace(root)
        (fake_modules / "sitecustomize.py").write_text(
            FAKE_SOCKET_MODE + FAIL_SHUTDOWN_PATCH, encoding="utf-8",
        )
        client_env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(config_root),
            "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        }

        listener, _, stderr_lines, stderr_lock, threads = _start_listener(
            root, home, checkout, config_root, fake_modules,
        )
        wait_procs = []

        def stderr_text() -> str:
            with stderr_lock:
                return "".join(stderr_lines)

        try:
            # 1. Live LocalInbox.deliver: shutdown(SHUT_WR) raises ENOTCONN after _send_bounded.
            ui_wait = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            wait_procs.append(ui_wait)
            assert _read_line(ui_wait.stderr) == "Waiting for Slack messages on session ui."

            _send_event(listener, "live-1", text="<@U1> ui: first live message")
            ui_out, ui_err = ui_wait.communicate(timeout=5)
            assert ui_wait.returncode == 0, ui_err
            assert json.loads(ui_out)["event_id"] == "live-1"

            # Buffer a second message while ui is re-arming; live-1 must not be re-queued ahead of it.
            _send_event(listener, "rearm-2", text="<@U1> ui: arrived while re-arming")
            acks = root / "acks.log"
            _wait_until(
                lambda: acks.is_file() and "env-rearm-2" in acks.read_text(encoding="utf-8"),
                message="re-arm event was not acknowledged",
            )
            assert "could not be delivered to session ui" not in stderr_text()

            # 2. Immediate delivery in LocalInbox._handle: shutdown(SHUT_WR) raises EBADF after _send_bounded.
            ui_rearm = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert ui_rearm.returncode == 0, ui_rearm.stderr
            assert json.loads(ui_rearm.stdout)["event_id"] == "rearm-2"

            # Next wait must arm cleanly and receive only a new event, not a duplicate of rearm-2.
            ui_next = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            wait_procs.append(ui_next)
            assert _read_line(ui_next.stderr) == "Waiting for Slack messages on session ui."

            _send_event(listener, "after-immediate-3", text="<@U1> ui: after immediate delivery")
            next_out, next_err = ui_next.communicate(timeout=5)
            assert ui_next.returncode == 0, next_err
            assert json.loads(next_out)["event_id"] == "after-immediate-3"
        finally:
            for proc in wait_procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
            _stop_listener(listener, threads)
