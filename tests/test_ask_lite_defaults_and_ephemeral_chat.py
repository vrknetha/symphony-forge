"""Forge asks with per-question overrides and a disposable Codex conversation."""
import json
import os
from pathlib import Path
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from conftest import CODEX_PIN, CODEX_SDK, REAL_UV
from test_codex_worker import _codex_repo, _sent, _stub, sdk_data  # noqa: F401

STORY = "forge-ask-always-uses-the-models-in-forg"
pytestmark = pytest.mark.platform


def test_1_ask_uses_overrides_then_lite_and_starts_read_only_ephemeral_chats(repo, monkeypatch, sdk_data):
    _, log = _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")

    cases = [
        ((), "gpt-6-sol", "low"),
        (("--model", "gpt-6.2-astra"), "gpt-6.2-astra", "low"),
        (("--effort", "high"), "gpt-6-sol", "high"),
        (("--model", "gpt-6.2-astra", "--effort", "xhigh"), "gpt-6.2-astra", "xhigh"),
        ((), "gpt-6-sol", "low"),
    ]
    settings = repo.path / "forge.toml"
    before = settings.read_bytes()
    for flags, _, _ in cases:
        asked = repo.forge("ask", "Explain the repository", *flags)
        assert asked.returncode == 0, asked.stdout + asked.stderr
        assert "stub codex: built it with" in asked.stdout

    starts = _sent(log, "thread/start")
    assert [(start["config"].get("model"), start["config"].get("model_reasoning_effort"))
            for start in starts] == [(model, effort) for _, model, effort in cases]
    assert all(start.get("ephemeral") is True for start in starts)
    assert all(start["sandbox"] == "read-only" and start["approvalPolicy"] == "never" for start in starts)
    assert [turn["sandboxPolicy"]["type"] for turn in _sent(log, "turn/start")] == ["readOnly"] * len(cases)
    approvals = [entry["ran"] for entry in _stub(log)
                 if entry.get("answered") == "item/commandExecution/requestApproval"]
    assert approvals == [False] * len(cases)
    assert settings.read_bytes() == before


class _ModelService(BaseHTTPRequestHandler):
    """Serve one final answer over the Responses API without an account or model call."""

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        answer = {"id": "msg_test", "type": "message", "status": "completed", "role": "assistant",
                  "content": [{"type": "output_text", "text": "The repository is readable.", "annotations": []}]}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in (
            {"type": "response.output_item.done", "item": answer, "output_index": 0},
            {"type": "response.completed", "response": {"id": "resp_test"}},
        ):
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())


@pytest.fixture(scope="session")
def pinned_codex_binary():
    done = subprocess.run(
        [REAL_UV, "run", "--no-project", "--python", sys.executable,
         "--with", f"openai-codex-cli-bin=={CODEX_PIN}", "python", "-c",
         "from codex_cli_bin import bundled_codex_path; print(bundled_codex_path())"],
        capture_output=True, text=True, check=True, timeout=120,
    )
    return done.stdout.strip()


def test_2_a_completed_ask_is_absent_from_the_real_codex_chat_list(
        repo, monkeypatch, sdk_data, pinned_codex_binary):
    _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    monkeypatch.setenv("CODEX_BIN", pinned_codex_binary)
    codex_home = Path(os.environ["CODEX_HOME"])
    config = codex_home / "config.toml"
    trust = config.read_text("utf-8")
    with HTTPServer(("127.0.0.1", 0), _ModelService) as server:
        config.write_text('model_provider = "fixture"\n'
                          '[model_providers.fixture]\nname = "Fixture"\nwire_api = "responses"\n'
                          f'base_url = "http://127.0.0.1:{server.server_port}"\n' + trust,
                          encoding="utf-8")
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            asked = repo.forge("ask", "Explain the repository", "--model", "gpt-6-sol", timeout=60)
        finally:
            server.shutdown()
            worker.join()
    assert asked.returncode == 0, asked.stdout + asked.stderr
    assert "The repository is readable." in asked.stdout

    python = sdk_data / CODEX_SDK / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    listed = subprocess.run(
        [str(python), "-c", "from openai_codex import Codex\n"
         "with Codex() as codex:\n"
         "    print(len(codex.thread_list(archived=False).data), len(codex.thread_list(archived=True).data))"],
        cwd=repo.path, capture_output=True, text=True, check=True, timeout=30,
    )
    assert listed.stdout.strip() == "0 0"
