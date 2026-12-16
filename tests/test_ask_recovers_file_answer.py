"""A read-only question can recover its answer after a refused tool call."""
import pytest

from test_ask_command import _install_agy_with_autoreview

STORY = "FIX-ASK-FILE-ANSWER"
pytestmark = pytest.mark.platform


def test_1_ask_prints_the_file_answer_after_a_tool_refusal(repo, monkeypatch):
    _install_agy_with_autoreview(repo, monkeypatch)
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n')
    answer = "The repository marker is copper."
    repo.write("answer.txt", answer + "\n")
    monkeypatch.setenv("STUB_AGY_REVIEW_PERMISSION", "id-only")
    monkeypatch.setenv("STUB_AGY_REVIEW_RECOVERY", "end_turn")
    monkeypatch.setenv("STUB_AGY_ASK_FILE", "answer.txt")

    result = repo.forge("ask", "Read answer.txt and return its contents.", "--model", "gemini-4-neon")

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1] == answer
