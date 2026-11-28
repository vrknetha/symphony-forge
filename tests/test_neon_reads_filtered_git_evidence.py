"""Neon can finish close using Git evidence from its filtered copy."""
import json

import pytest

from test_close import env
from test_neon_review_recovers_after_shell_denial import neon_review
from test_worker import calls

STORY = "a-neon-code-review-or-cold-read-can-lose"


@pytest.mark.platform
def test_1_neon_reads_filtered_git_evidence(env, repo, monkeypatch, neon_review):
    item, log = neon_review
    env.commit(repo.path, ".env.production", "This must stay out of the review copy.\n")
    repo.git("push", "-q", "origin", "main")
    commands = ["git ls-files", "git log -1 --oneline", "git ls-files | git status",
                "git log -1 > output", "git status && git ls-files",
                "git log --output=output", "git status --porcelain\ngit ls-files"]
    monkeypatch.setenv("STUB_AGY_GIT_EVIDENCE", json.dumps(commands))

    closed = env.close(item)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    evidence = [row["git_evidence"] for row in calls(log) if "git_evidence" in row]
    assert [(row["granted"], row["guard"]) for row in evidence] == [
        (True, "allow"), (True, "allow"), *[(False, "deny")] * 5,
    ]
    assert "app.py" in evidence[0]["output"].splitlines()
    assert ".env.production" not in evidence[0]["output"]
    assert "Filtered review snapshot" in evidence[1]["output"]
