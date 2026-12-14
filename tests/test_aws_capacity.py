"""FORGE-PROVIDER-1: a signed queued job reaches EC2, GitHub JIT registration, and its own secret."""
import base64
import json
import sys

import pytest

from aws_endpoints import APP_REPO, NODE, run_launch
from aws_fakes import aws_client, install_fake_aws

STORY = "FORGE-PROVIDER-1"
pytestmark = [pytest.mark.platform, pytest.mark.skipif(
    sys.platform == "win32" or not NODE, reason="AWS runners need Node on Linux or macOS")]


def test_4_the_machine_limit_holds(repo, gh, tmp_path, monkeypatch):
    # LAUNCH proves one signed queued job through EC2, JIT registration and its own Secrets Manager config.
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    install_fake_aws(repo.bin, {"region": "ap-south-1"})
    client = aws_client(repo, gh, tmp_path / "client", "123456789012/ap-south-1")
    setup = repo.forge("lanes", "--runners", "setup", "--budget", "50", "--email", "owner@example.com", cwd=client)
    assert setup.returncode == 0, setup.stdout + setup.stderr

    queued = {
        "action": "queued",
        "installation": {"id": 70},
        "repository": {"id": 42, "private": True, "full_name": "acme-corp/renamed"},
        "workflow_job": {"id": 91, "labels": ["forge-aws"], "head_branch": "feature/launch"},
    }
    result = run_launch(
        tmp_path / "runtime",
        repo.bin / "forge-runners-42-webhook.zip",
        repo.bin / "forge-runners-42-timer.zip",
        [queued],
        ticks=2,
    )

    assert result["webhookReplies"] == [{"statusCode": 204}]
    assert result["tickReplies"] == [{"started": 1}, {"started": 0}]

    # GitHub calls use a repo-scoped installation token, check repo privacy + queued job, and call JIT.
    token_call, repo_call, job_call, jit_call = result["githubCalls"]
    assert token_call["pathname"] == "/app/installations/70/access_tokens"
    assert token_call["body"] == {"repository_ids": [42], "permissions": {"administration": "write", "actions": "read"}}
    assert repo_call["pathname"] == "/repositories/42" and repo_call["auth"] == "Bearer repo-42-token"
    assert job_call["pathname"] == f"/repos/{APP_REPO}/actions/jobs/91"
    assert jit_call["pathname"] == f"/repos/{APP_REPO}/actions/runners/generate-jitconfig"
    assert jit_call["auth"] == "Bearer repo-42-token"
    assert jit_call["body"] == {"name": "forge-91-1", "runner_group_id": 1, "labels": ["forge-aws"]}

    # EC2 launch carries the launch template, deterministic client token and tags, and safe user data.
    assert len(result["launches"]) == 1
    launch = result["launches"][0]
    assert launch["ClientToken"] == "91-1"
    assert launch["LaunchTemplate"] == {"LaunchTemplateId": "lt-42", "Version": "$Latest"}
    tags = {t["Key"]: t["Value"] for t in launch["TagSpecifications"][0]["Tags"]}
    assert tags == {"forge-stack": "forge-runners-42", "forge-launch": "91-1"}
    user_data = base64.b64decode(launch["UserData"]).decode("utf-8")
    assert "AWS_REGION=ap-south-1" in user_data
    assert "FORGE_SECRET_NAME=forge-jit/42/91-1" in user_data
    assert "FORGE_TABLE_NAME=forge-runners-42" in user_data
    assert "jit-config-secret-payload" not in user_data
    assert "runner-app-test-secret" not in user_data

    # The JIT config lives only in the instance-tagged secret, never in DynamoDB.
    secret = result["secrets"]["forge-jit/42/91-1"]
    assert secret["SecretString"] == "jit-config-secret-payload"
    secret_tags = {t["Key"]: t["Value"] for t in secret["Tags"]}
    assert secret_tags == {"forge-machine": "AROAEXAMPLE:i-0001", "forge-stack": "forge-runners-42"}
    assert "jit-config-secret-payload" not in json.dumps(result["rows"])

    # DynamoDB holds the slot, work claim, and machine item with 4-hour TTL.
    rows = result["rows"]
    assert set(rows) == {"wait#91", "slot#1", "work#91", "AROAEXAMPLE:i-0001"}
    slot = rows["slot#1"]
    assert slot["kind"] == {"S": "runner"}
    assert slot["work"] == {"L": [{"S": "work#91"}]}
    assert slot["token"] == {"S": "91-1"}
    assert slot["instanceId"] == {"S": "i-0001"}
    assert slot["runnerId"] == {"N": "501"}
    assert slot["runnerName"] == {"S": "forge-91-1"}
    assert slot["branch"] == {"S": "feature/launch"}
    machine = rows["AROAEXAMPLE:i-0001"]
    assert machine["slot"] == {"S": "slot#1"}
    assert machine["instanceId"] == {"S": "i-0001"}
    assert machine["launchTime"] == machine["markedAt"]
    assert int(machine["ttl"]["N"]) - int(slot["claimedAt"]["N"]) == 4 * 3600
