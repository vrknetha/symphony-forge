"""Antigravity run records preserve reported counts and mark missing cache as unknown."""
import json
import os

import pytest

from test_antigravity_build import install_agy, setup
from test_close import env as close_env
from test_review_runs_keep_partial_token_counts import use_real_autoreview
from test_run_records import records
from test_story import worktree
from test_worker import calls

STORY = "missing-counts-hide-model-costs-and-zero"
pytestmark = pytest.mark.platform
COUNTS = ("input_tokens", "cached_input_tokens", "output_tokens")


def test_5_antigravity_build_read_and_ask_record_unknown_cache_and_reported_zero(
        repo, gh, tmp_path, monkeypatch):
    setup(repo, gh, monkeypatch)
    use_real_autoreview(repo, tmp_path, monkeypatch)
    settings = (repo.path / "forge.toml").read_text("utf-8")
    repo.write("forge.toml", 'reviews = "antigravity"\n' + settings)
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Use Antigravity for reads")
    repo.git("push", "-q", "origin", "main")
    monkeypatch.setenv("STUB_AGY_NO_CACHE", "1")

    asked = repo.forge("ask", "What changed?", "--model", "gemini-4-argon")
    read = repo.forge("read", "BOARD", cwd=worktree(repo, "task/BOARD-API"))
    monkeypatch.setenv("STUB_AGY_COMMIT", "1")
    built = repo.forge("work", "BOARD/HELP")

    assert asked.returncode == 0, asked.stdout + asked.stderr
    assert read.returncode == 0, read.stdout + read.stderr
    assert built.returncode == 0, built.stdout + built.stderr
    events = records(repo, "events.jsonl")
    ends = [row for row in events if row["event"] == "run end"]
    for item, kind in (("BOARD", "read"), ("BOARD/HELP", "worker")):
        end = [row for row in ends if row["item"] == item and row["kind"] == kind][-1]
        assert end["family"] == "antigravity"
        assert tuple(end[key] for key in COUNTS) == (200, None, 300)
    ask_end = [row for row in ends if row["kind"] == "ask"][-1]
    assert ask_end["family"] == "antigravity"
    assert tuple(ask_end[key] for key in COUNTS) == (200, None, 300)

    monkeypatch.delenv("STUB_AGY_NO_CACHE")
    monkeypatch.setenv("STUB_AGY_REVIEW_PERMISSION", "update")
    monkeypatch.setenv("STUB_AGY_REVIEW_PERMISSION_ONCE", "1")
    monkeypatch.setenv("STUB_AGY_OMIT_CACHE_AFTER_FIRST_PROMPT", "1")
    repeated = repo.forge("ask", "What changed?", "--model", "gemini-4-argon")
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    repeated_end = [row for row in records(repo, "events.jsonl")
                    if row["event"] == "run end" and row["kind"] == "ask"][-1]
    assert tuple(repeated_end[key] for key in COUNTS) == (1400, 1000, 600)
    monkeypatch.delenv("STUB_AGY_REVIEW_PERMISSION")
    monkeypatch.delenv("STUB_AGY_REVIEW_PERMISSION_ONCE")
    monkeypatch.delenv("STUB_AGY_OMIT_CACHE_AFTER_FIRST_PROMPT")

    stub = repo.bin / "agy"
    stub.write_text(stub.read_text("utf-8").replace(
        'usage["cachedReadTokens"] = 1000', 'usage["cachedReadTokens"] = 0'), encoding="utf-8")
    zero = repo.forge("ask", "What changed?", "--model", "gemini-4-argon")
    assert zero.returncode == 0, zero.stdout + zero.stderr
    zero_end = [row for row in records(repo, "events.jsonl")
                if row["event"] == "run end" and row["kind"] == "ask"][-1]
    assert tuple(zero_end[key] for key in COUNTS) == (200, 0, 300)

    monkeypatch.setenv("STUB_AGY_BROKEN", "1")
    failed = repo.forge("ask", "What changed?", "--model", "gemini-4-argon")
    assert failed.returncode != 0, failed.stdout + failed.stderr
    failed_end = [row for row in records(repo, "events.jsonl")
                  if row["event"] == "run end" and row["kind"] == "ask"][-1]
    assert all(key in failed_end and failed_end[key] is None for key in COUNTS)


@pytest.fixture
def antigravity_review(repo, gh, tmp_path, monkeypatch):
    review = close_env.__wrapped__(repo, gh, tmp_path, monkeypatch)
    agy_log = install_agy(repo, monkeypatch)
    use_real_autoreview(repo, tmp_path, monkeypatch)
    settings = (repo.path / "forge.toml").read_text("utf-8")
    review.commit(repo.path, "forge.toml", settings + 'reviews = "antigravity"\n'
                  '[models.review.antigravity]\nmodel = "gemini-4-neon"\neffort = "low"\n')
    repo.git("push", "-q", "origin", "main")
    return review, agy_log


def test_6_antigravity_review_run_records_unknown_cache_usage(repo, monkeypatch, antigravity_review):
    review, _ = antigravity_review
    monkeypatch.setenv("STUB_AGY_NO_CACHE", "1")
    monkeypatch.setenv("STUB_AGY_REVIEW", json.dumps({
        "review_completion": "complete", "overall_correctness": "patch is correct",
        "overall_explanation": "The change is correct.", "overall_confidence": 1, "findings": [],
    }))
    item, _ = review.start_fix(worker="claude")

    closed = review.close(item)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    end = [row for row in records(repo, "events.jsonl")
           if row["item"] == item and row["event"] == "run end" and row["kind"] == "review"
           and row.get("family") == "antigravity"][-1]
    assert tuple(end[key] for key in COUNTS) == (200, None, 300)


def test_7_antigravity_failed_review_run_records_unknown_counts(repo, monkeypatch, antigravity_review):
    review, agy_log = antigravity_review
    monkeypatch.setenv("STUB_AGY_BROKEN", "1")
    item, _ = review.start_fix(worker="claude")

    closed = review.close(item)

    assert closed.returncode != 0, closed.stdout + closed.stderr
    assert any(row.get("method") == "session/new" for row in calls(agy_log))
    ends = [row for row in records(repo, "events.jsonl")
            if row["item"] == item and row["event"] == "run end" and row["kind"] == "review"
            and row.get("family") == "antigravity"]
    assert ends
    assert all(key in end and end[key] is None for end in ends for key in COUNTS)


def test_9_antigravity_profile_lock_refusal_records_unknown_token_counts(repo, gh, tmp_path,
                                                                          monkeypatch):
    setup(repo, gh, monkeypatch)
    profile = tmp_path / "antigravity-profile"
    profile.mkdir()
    monkeypatch.setenv("FORGE_BOX_AGY_PROFILE", str(profile))

    with (profile / ".lock").open("ab") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        refused = repo.forge("work", "BOARD/API")

    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert "Antigravity's profile is busy." in refused.stderr
    ends = [row for row in records(repo, "events.jsonl")
            if row["item"] == "BOARD/API" and row["event"] == "run end"
            and row["kind"] == "worker"]
    assert ends
    end = ends[-1]
    assert end["family"] == "antigravity"
    assert all(key in end for key in COUNTS)
    assert tuple(end[key] for key in COUNTS) == (None, None, None)
