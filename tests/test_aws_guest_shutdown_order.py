"""Regression test: fake sleep shim cannot log after shutdown -P now in run_guest_userdata."""
import sys

import pytest

from aws_endpoints import run_guest_userdata

STORY = "fix-aws-sleep-shim-flake"
pytestmark = [
    pytest.mark.platform,
    pytest.mark.skipif(sys.platform == "win32", reason="run_guest_userdata runs bash guest scripts on Linux or macOS"),
]


def test_1_sleep_shim_cannot_log_after_shutdown_now(tmp_path):
    script = """#!/usr/bin/env bash
set -euo pipefail
shutdown -P +15
sleep 300
HEARTBEAT_PID=""
cleanup() {
  if [ -n "${HEARTBEAT_PID}" ]; then
    kill "${HEARTBEAT_PID}" 2>/dev/null || true
    wait "${HEARTBEAT_PID}" 2>/dev/null || true
  fi
  shutdown -P now
  # Simulate an orphaned sleep 300 from the killed heartbeat subshell finishing after power-off.
  sleep 300
}
trap cleanup EXIT
(
  while true; do
    sleep 300
    break
  done
) &
HEARTBEAT_PID=$!
"""
    guest = run_guest_userdata(
        tmp_path / "guest",
        script,
        secret_name="forge-jit/42/91-1",
        secret_value="jit-secret-forge-91-1",
        runner_url="https://example.invalid/runner.tar.gz",
        runner_sha256="0" * 64,
        start_time=1796119200,
    )
    commands = guest["commands"]
    assert ["shutdown", "-P", "+15"] in commands
    assert ["sleep", "300"] in commands
    shutdown_idx = commands.index(["shutdown", "-P", "now"])
    assert ["sleep", "300"] not in commands[shutdown_idx + 1:]
    assert commands[-1] == ["shutdown", "-P", "now"]
    assert guest["clock"] >= 1796119200 + 300
