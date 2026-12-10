"""Exercise the pinned SDK's message limit through the background runner."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import zlib

import pytest

from conftest import CLAUDE_PIN, CLAUDE_SDK, REAL_UV, _install, patient
from test_claude_agent_sdk_smoke import FAKE_CLAUDE
from test_close import env  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh, _runner_exited, _runner_log, _wait_for, runner_cleanup,  # noqa: F401
)

STORY = "a-large-design-image-can-exceed-claude-s"

IMAGE_RESULT = r'''
        import base64, pathlib, subprocess
        image = pathlib.Path(os.environ["CLAUDE_TEST_IMAGE"]).read_bytes()
        print(json.dumps({"type": "user", "session_id": session, "message": {"role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "read-design",
                "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                    "data": base64.b64encode(image).decode("ascii")}}]}]}}), flush=True)
        if os.environ.get("CLAUDE_TEST_COMMIT") == "1":
            pathlib.Path("worker.txt").write_text("Read the design.\n", encoding="utf-8")
            subprocess.run(["git", "add", "worker.txt"], check=True, timeout=10)
            subprocess.run(["git", "commit", "-qm", "Read the design"], check=True, timeout=10)
'''


def _png(path, rows):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1024, rows, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(1025 * rows), level=0))
        + chunk(b"IEND", b"")
    )


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt", reason="the pinned SDK requires a native claude.exe on Windows")
@pytest.mark.parametrize("overflow", [False, True], ids=["large-image", "over-limit"])
def test_1_runner_claude_image_buffer(land, tmp_path, monkeypatch, overflow):
    _install_multi_gh(land, tmp_path)
    _agent(land)
    sdk = Path(os.environ["XDG_DATA_HOME"]) / CLAUDE_SDK
    subprocess.run([REAL_UV, "pip", "install", "--python", str(sdk / "bin" / "python"),
                    f"claude-agent-sdk=={CLAUDE_PIN}"], check=True, stdin=subprocess.DEVNULL, timeout=90)
    for bundled in sdk.glob("lib/python*/site-packages/claude_agent_sdk/_bundled"):
        patient(lambda: bundled.rename(bundled.with_name("_bundled-disabled")))
    patient(lambda: (land.repo.bin / "claude_agent_sdk").rename(land.repo.bin / "stub_claude_agent_sdk"))
    patient(lambda: (land.repo.bin / f"claude_agent_sdk-{CLAUDE_PIN}.dist-info").rename(
        land.repo.bin / "stub-metadata"))

    fake = FAKE_CLAUDE.replace('    elif message.get("type") == "user":',
                               '    elif message.get("type") == "user":\n' + IMAGE_RESULT)
    _install(land.repo.bin, "claude", f"#!{sys.executable}\n{fake}")
    image = tmp_path / "design.png"
    log = tmp_path / "claude.jsonl"
    _png(image, 13_000 if overflow else 1_024)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_TEST_IMAGE", str(image))
    monkeypatch.setenv("CLAUDE_SDK_SMOKE_LOG", str(log))
    monkeypatch.setenv("CLAUDE_TEST_COMMIT", "0" if overflow else "1")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

    item = "read-design"
    started = land.repo.forge("fix", "start", "Read the design", "--done", "Read the design", "--slug", item)
    assert started.returncode == 0, started.stdout + started.stderr
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60, detail=lambda: _runner_log(land))
    output = _runner_log(land)
    if not overflow:
        assert f"[{item}] Closing {item}." in output, output
        return

    notice = next((line for line in output.splitlines() if line.startswith(f"[stop {item} ")), "")
    assert "16 MiB buffer limit" in notice, output
    assert f"Next: forge work {item}" in notice, notice
    assert log.read_text("utf-8").count('"type": "user"') == 1

    _png(image, 1_024)
    monkeypatch.setenv("CLAUDE_TEST_COMMIT", "1")
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    retried = land.repo.forge("work", item)
    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert "pinned Claude SDK smoke turn" in retried.stdout
