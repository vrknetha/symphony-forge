"""An Antigravity ask needs a usable answer to exit successfully."""
import pytest

from test_ask_command import _install_agy_with_autoreview

STORY = "an-empty-answer-or-an-unresolved-tool-re"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("refused", [False, True], ids=["empty", "refused"])
def test_1_ask_explains_why_it_could_not_answer(repo, monkeypatch, refused):
    _install_agy_with_autoreview(repo, monkeypatch)
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n')
    monkeypatch.setenv("STUB_AGY_REVIEW", "I could not complete the lookup." if refused else "  ")
    if refused:
        monkeypatch.setenv("STUB_AGY_REVIEW_PERMISSION", "request")
        monkeypatch.setenv("STUB_AGY_SECOND_REFUSAL", "1")

    result = repo.forge("ask", "Read the rate limit settings.", "--model", "gemini-4-neon")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "Next: run forge ask again with the same question and --model gemini-4-neon" in result.stderr
    if refused:
        assert "Inspect rate limit configuration" in result.stderr
        assert "Read the local settings" in result.stderr
        assert "I could not complete the lookup." not in result.stdout
    else:
        assert "Antigravity finished without answer text." in result.stderr
