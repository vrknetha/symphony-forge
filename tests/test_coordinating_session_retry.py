"""A missing coordinating session tells the user where to retry."""

STORY = "when-forge-cannot-find-the-coordinating"


def test_1_missing_claude_session_tells_user_where_to_retry(repo, monkeypatch):
    # Rule 1: A missing coordinating Claude Code session names the retry location.
    monkeypatch.delenv("FORGE_RUNNER", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")

    result = repo.forge("handback", "SHOP", "--round", "1", "--subagent", "reader")

    assert result.returncode == 1
    assert "Forge cannot find the coordinating Claude Code session" in result.stderr
    assert (
        "Next: Run the same command from the coordinating Claude Code session in this repo."
        in result.stderr.splitlines()
    )
