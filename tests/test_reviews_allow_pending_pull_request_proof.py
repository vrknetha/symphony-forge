"""Review-prompt delivery contracts; these do not prove a model follows the rule."""
from pathlib import Path

import pytest

from conftest import Repo
from test_close import GREEN, env, run  # noqa: F401
from test_setup import _fresh_client
from test_upgrade_command import Upgrade

STORY = "FIX-PENDING-CI-PROOF"


@pytest.mark.parametrize("_adopted", [False], ids=["init"])
def test_1_review_defers_pending_pr_check_proof_but_keeps_failed_or_absent_proof_p1(
        env, tmp_path, _adopted):
    repo = env.repo
    config = (repo.path / "forge.toml").read_text("utf-8")
    client, initialized = _fresh_client(repo, env.gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    env.repo = Repo(client, repo.bin)
    # Configure checks before the product fix, whose Done-when permits no settings edit.
    Upgrade(env, tmp_path).on_main("forge.toml", config, "Configure the client's checks")
    started = env.repo.forge("fix", "start", "Scan the client image", "--done",
                             "The image scan pull request check proves the image is safe", "--kind", "mechanical")
    assert started.returncode == 0, started.stdout + started.stderr
    where = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    env.commit(where, "README.md", "# Scan the client image\n",
               "Describe the scan\n\nProof list:\n- Done when: check: The README identifies the client image scan.")
    env.checks(GREEN + [run("image scan", None, "in_progress")])
    closed = env.close("scan-the-client-image")
    assert closed.returncode != 0
    assert "image scan is still running" in closed.stdout + closed.stderr
    prompt = " ".join(env.prompt().split())
    # Old contract called unfinished CI proof Not done; the checks gate already waits for it.
    assert ("When a Done-when item's named proof is a pull request check that has not finished "
            "yet, do not report it as `Not done` if the check is configured to run on the pull "
            "request.") in prompt
    assert "Close's checks gate holds the merge until that check passes." in prompt
    assert "A failed check or a proof with no check behind it is still P1 `Not done`." in prompt
