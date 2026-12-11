import shlex

import pytest

from conftest import ROOT
from test_antigravity_build import install_agy
from test_story import DOC, approved_constitution, new_story
from test_worker import calls

STORY = "every-retry-reuses-the-saved-antigravity"


@pytest.mark.platform
def test_1_antigravity_discards_the_lost_reader_before_retrying(repo, monkeypatch):
    log = install_agy(repo, monkeypatch)
    monkeypatch.setenv("AUTOREVIEW", str(ROOT / "tests/fixtures/autoreview-cde3fcb2/scripts/autoreview"))
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\nreviews = "antigravity"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Choose Antigravity for cold reads")
    repo.git("push", "-q", "origin", "main")
    approved_constitution(repo)
    shop = new_story(repo, "BASKET")
    doc = shop / "plans/BASKET.md"
    doc.write_text(DOC, encoding="utf-8")
    monkeypatch.setenv("STUB_AGY_REVIEW", "1. Advisory: Check the basket.")
    first = repo.forge("read", "BASKET", cwd=shop)
    assert first.returncode == 0, first.stdout + first.stderr
    [prompt] = [row for row in calls(log) if row.get("method") == "session/prompt"]

    doc.write_text(DOC + "\nAn amended basket plan.\n", encoding="utf-8")
    monkeypatch.setenv("STUB_AGY_FORGET", "1")
    monkeypatch.setenv("STUB_AGY_NEW_SIGNED_OUT", "1")
    start = len(calls(log))
    failed = repo.forge("read", "BASKET", cwd=shop)
    assert failed.returncode == 1 and "Antigravity is not signed in." in failed.stderr
    attempts = [row for row in calls(log)[start:]
                if row.get("method") in ("session/new", "session/resume")]
    assert [row["method"] for row in attempts] == ["session/resume", "session/new"]
    assert attempts[0]["params"]["sessionId"] == prompt["params"]["sessionId"]
    retry = failed.stderr.rstrip().rsplit("then ", 1)[1]
    assert retry == "forge read BASKET"

    monkeypatch.delenv("STUB_AGY_NEW_SIGNED_OUT")
    monkeypatch.setenv("STUB_AGY_REVIEW", "1. Advisory: Check the amended basket.")
    monkeypatch.setenv("STUB_AGY_SNAPSHOT", "plans/BASKET.md")
    start = len(calls(log))
    read = repo.forge(*shlex.split(retry)[1:], cwd=shop)
    assert read.returncode == 0, read.stdout + read.stderr
    retried = calls(log)[start:]
    assert [row["method"] for row in retried
            if row.get("method") in ("session/new", "session/resume")] == ["session/new"]
    assert any("An amended basket plan." in row.get("workspace_files", {}).get("plans/BASKET.md", "")
               for row in retried)
    assert "Check the amended basket." in (shop / "plans/BASKET.read.md").read_text("utf-8")
    assert failed.stdout.count("Antigravity could not load the saved conversation. Starting a fresh read.") == 1
