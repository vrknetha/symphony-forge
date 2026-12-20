"""Dismissals refer to open findings before a repair review changes its report."""
import json
import sys

import pytest
import conftest
from test_close import CLEAN, blocked, body, env, finding
from test_close_explains_findings_and_requires_done_when import setup_client

STORY = "dismiss-checked-first"
GREETING = "The greeting is missing"
PUNCTUATION = "The greeting loses its punctuation"
SUFFIX = "The greeting drops its suffix"


def _greeting_review(*titles):
    return blocked(*({**finding("P1", title), "body": f"Gain 4, Work 1, Harm 2\n{title}."}
                     for title in titles))


def _reviewed_part(env, adopted=False):
    setup_client(env, adopted)
    marker = env.tmp / "client-tests-ran"
    conftest._install(env.repo.bin, "client-tests", f'''#!{sys.executable}
from pathlib import Path
Path({json.dumps(marker.as_posix())}).write_text("ran", encoding="utf-8")
''')
    settings = (env.repo.path / "forge.toml").read_text("utf-8")
    env.commit(env.repo.path, "forge.toml", settings + '\ntest = "client-tests"\ntest_place = "local"\n')
    env.commit(env.repo.path, "app.py", "print('base')\n")
    env.repo.git("push", "-q", "origin", "main")
    env.reviews(_greeting_review(GREETING, PUNCTUATION), CLEAN)
    item, where = env.start_task()
    first = env.close(item)
    assert first.returncode == 1, first.stdout + first.stderr
    assert marker.exists()
    marker.unlink()
    return item, marker, where


@pytest.mark.parametrize("adopted,settled", [(False, False), (False, True)],
                         ids=["new-unknown", "new-dismissed"])
def test_1_unknown_dismissal_stops_before_tests_or_review(env, adopted, settled):
    # Contract: bad input costs no test or model run. Previously validation was too late.
    # Existing refusal cases check text, but do not check either expensive side effect.
    # Only external tools are faked; close is the real command, with no production seam.
    item, marker, where = _reviewed_part(env, adopted)
    env.commit(where, "other.py", "value = 1\n")
    if settled:
        # The first number stays open, but the second is no longer open.
        env.reviews(_greeting_review(GREETING, PUNCTUATION))
        accepted = env.close(item, "--dismiss", "2", "--because", "app.py:1 punctuation exists")
        assert accepted.returncode == 0, accepted.stdout + accepted.stderr
        assert f"{PUNCTUATION} (app.py:1): dismissed because app.py:1 punctuation exists" in body(
            env.gh_calls("pr", "edit")[-1])
        marker.unlink()
        env.commit(where, "other.py", "value = 2\n")
    calls = len(env.review_calls())
    result = env.close(item, "--dismiss", "1", "--because", "app.py:1 the greeting exists",
                       "--dismiss", "2" if settled else "9", "--because", "app.py:1 punctuation exists")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Each --dismiss needs an open finding number" in result.stderr
    assert f'Next: forge close {item} --dismiss <n> --because "<file:line> <reason>"' in result.stderr
    assert not marker.exists()
    assert len(env.review_calls()) == calls


@pytest.mark.parametrize("adopted", [False], ids=["new"])
def test_2_dismiss_an_open_finding_from_an_earlier_round(env, adopted):
    # Contract: a repair report with no new findings still accepts the owner's dismissal.
    # Existing dismissal cases reuse or repeat the finding; none omit it in a new report.
    # The real command owns validation and publication; stubs only supply external reports.
    item, marker, where = _reviewed_part(env, adopted)
    env.commit(where, "other.py", "value = 1\n")
    # The old finding's file leaves the branch diff. Appending it to the repair
    # report used to make the saved review disagree with the required check.
    env.commit(where, "app.py", "print('base')\n")
    result = env.close(item, "--dismiss", "1", "--because", "app.py:1 the greeting exists",
                       "--dismiss", "2", "--because", "app.py:1 punctuation exists")
    assert result.returncode == 0, result.stdout + result.stderr
    assert marker.exists() and len(env.review_calls()) == 2
    checked = env.repo.forge("hook", "pr-check", "--base", env.repo.git("rev-parse", "HEAD"),
                             "--head", env.repo.git("rev-parse", "HEAD", cwd=where),
                             "--branch", env.repo.git("symbolic-ref", "--short", "HEAD", cwd=where))
    assert checked.returncode == 0, checked.stdout + checked.stderr


@pytest.mark.parametrize("adopted,settled", [(False, False), (False, True)],
                         ids=["new-remote-number", "remotely-dismissed"])
def test_3_dismissal_numbers_use_the_reconciled_remote_review(env, adopted, settled):
    # Contract: another machine's review owns the current numbers and open status.
    # A local-only review fixture cannot expose a stale review after a remote merge.
    # Both machines use the real command, with only GitHub and the reviewer faked.
    item, marker, where = _reviewed_part(env, adopted)
    env.commit(where, "other.py", "value = 1\n")
    teammate = env.tmp / "teammate"
    branch = env.repo.git("symbolic-ref", "--short", "HEAD", cwd=where)
    env.repo.git("clone", "-q", "-b", branch,
                 env.repo.git("remote", "get-url", "origin"), str(teammate))
    env.commit(teammate, "teammate.py", "value = 1\n")
    env.reviews(_greeting_review(GREETING, PUNCTUATION, SUFFIX))
    extra = ("--dismiss", "2", "--because", "app.py:1 punctuation exists") if settled else ()
    remote = env.repo.forge("close", item, *extra, cwd=teammate)
    assert remote.returncode == 0, remote.stdout + remote.stderr
    marker.unlink()
    calls = len(env.review_calls())
    result = env.close(item, "--dismiss", "2" if settled else "3", "--because", "app.py:1 the greeting exists")
    if settled:
        assert result.returncode == 1 and "Each --dismiss needs an open finding number" in result.stderr
        assert not marker.exists() and len(env.review_calls()) == calls
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert marker.exists() and len(env.review_calls()) == calls + 1
        assert "The greeting drops its suffix (app.py:1): dismissed because app.py:1 the greeting exists" in body(
            env.gh_calls("pr", "edit")[-1])


@pytest.mark.parametrize("adopted", [False], ids=["new"])
def test_4_reused_review_checks_evidence_at_its_reviewed_commit(env, adopted):
    # Contract: evidence for a reused review must exist at that review's commit.
    # Existing line checks do not merge a new evidence file while reusing a review.
    # Real Git history and close expose the lifetime mismatch without a new seam.
    item, marker, where = _reviewed_part(env, adopted)
    # Keep the branch diff unchanged so close can reuse its earlier review.
    env.commit(env.repo.path, "proof.txt", "The greeting exists\n")
    env.repo.git("push", "-q", "origin", "main")
    env.gh.respond("pr", "list", "--head", stdout=json.dumps([
        {"number": 7, "state": "OPEN", "body": "", "isDraft": True, "mergeStateStatus": "BEHIND"}]))
    calls = len(env.review_calls())
    result = env.close(item, "--dismiss", "1", "--because", "proof.txt:1 the greeting exists")
    assert result.returncode == 1 and "proof.txt:1 is not a line of the reviewed commit" in result.stderr, result.stdout + result.stderr
    assert (where / "proof.txt").exists()
    assert not marker.exists() and len(env.review_calls()) == calls
