"""Merge reports blockers on the existing pull request instead of asking to open one."""
from __future__ import annotations

import json

from test_close import body, env
from test_merge_command import _ready

STORY = "FIX-FORGE-CAN-SAY-AN-ITEM-IS-READY-DESPITE-A"


def test_2_merge_finds_existing_pull_request_and_reports_its_blocker(env):
    item, where = _ready(env)
    branch = f"fix/{item}"
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    published_body = body(env.gh_calls("pr", "edit")[-1])
    pull_request = {
        "number": 7,
        "state": "OPEN",
        "baseRefName": "main",
        "headRefName": branch,
        "headRefOid": head,
        "title": "Tidy readme",
        "isDraft": True,
        "isCrossRepository": False,
        "body": published_body,
    }
    env.gh.respond("pr", "view", branch,
                   stderr="could not resolve the branch to one pull request\n", exit=1)
    env.gh.respond("pr", "list", "--head", branch, "--base", "main", "--state", "all",
                   stdout=json.dumps([pull_request]))

    draft = env.repo.forge("merge", item)
    assert draft.returncode != 0
    assert draft.stderr == (f"The pull request for {item} is a draft, so GitHub cannot merge it.\n"
                            f"Next: mark the pull request ready for review, then forge merge {item}\n")
    assert not env.gh_calls("pr", "merge")

    pull_request["isDraft"] = False
    wrong_base = {**pull_request, "baseRefName": "other"}
    fork_pull_request = {**pull_request, "number": 8, "title": "Fork PR",
                         "isCrossRepository": True}
    env.gh.respond("pr", "view", branch, stdout=json.dumps(wrong_base))
    env.gh.respond("pr", "list", "--head", branch, "--base", "main", "--state", "all",
                   stdout=json.dumps([fork_pull_request, pull_request]))
    env.gh.respond("pr", "view", branch, "--json", "mergeable,headRefOid,number,headRefName",
                   stdout=json.dumps({"mergeable": "MERGEABLE", "headRefOid": head,
                                      "number": 7, "headRefName": branch}))
    env.gh.respond("pr", "merge", "7", stderr="Pull request is not mergeable: merge conflict\n", exit=1)
    env.gh.respond("pr", "view", "7", "--json", "state", "--jq", ".state", stdout="OPEN\n")
    env.gh.respond("pr", "view", "7", "--json", "mergeStateStatus,headRefOid",
                   stdout=json.dumps({"mergeStateStatus": "DIRTY", "headRefOid": head}))

    conflict = env.repo.forge("merge", item)
    assert conflict.returncode != 0
    assert conflict.stderr == (f"GitHub did not merge the pull request for {item}: "
                               f"Pull request is not mergeable: merge conflict.\n"
                               f"Next: check the pull request, then forge merge {item}\n")
    assert env.gh_calls("pr", "merge", "7")
    assert not env.gh_calls("pr", "merge", "8")
