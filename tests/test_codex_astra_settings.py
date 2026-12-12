"""Forge runs a Codex turn with Astra from either model settings file."""
import sys

import pytest

from conftest import _install
from test_codex_worker import _codex_repo, _running, _sent, _stub

STORY = "openai-is-rolling-out-gpt-6-3-astra-in-c"


@pytest.mark.platform
@pytest.mark.parametrize("settings_file", ["forge.toml", "forge.local.toml"])
def test_1_codex_runs_astra_from_settings(repo, monkeypatch, sdk_data, tmp_path, settings_file):
    # The repo fixture copies sdk_data here. Use that SDK and keep downloads out of this test.
    checkout, log = _codex_repo(repo, monkeypatch, tmp_path / "data", start_task=False)
    _install(repo.bin, "uv", f"#!{sys.executable}\nimport sys\n"
             'sys.exit("Expected the installed Codex SDK, but Forge called uv " + " ".join(sys.argv[1:]))\n')
    shared = (checkout / "forge.toml").read_text(encoding="utf-8")
    opt_in = '\n[models.ask]\nmodel = "gpt-6.3-astra"\neffort = "low"\n'
    if settings_file == "forge.toml":
        repo.write(settings_file, shared + opt_in)
    else:
        repo.write("forge.toml", shared + '\n[models.ask]\nmodel = "gpt-6.2-sol"\neffort = "high"\n')
        repo.write(settings_file, opt_in)

    answer = repo.forge("ask", "Which model is selected?", "--new")

    processes = [(call["pid"], call["started"]) for call in _stub(log) if "pid" in call]
    assert not any(_running(pid, started) for pid, started in processes)
    assert answer.returncode == 0, answer.stdout + answer.stderr
    assert "stub codex: built it with" in answer.stdout
    [thread] = _sent(log, "thread/start")
    assert thread["config"]["model"] == "gpt-6.3-astra"
    assert thread["config"]["model_reasoning_effort"] == "low"
