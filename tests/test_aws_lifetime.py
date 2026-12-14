"""FORGE-PROVIDER-1: guest boot, heartbeats, shutdown, and the 15-minute / 3-hour watchdog."""
import base64
import json
import re
import subprocess
import sys
import zipfile

import pytest

from aws_endpoints import NODE, run_guest_userdata, run_scenario
from aws_fakes import aws_client, aws_state, install_fake_aws

STORY = "FORGE-PROVIDER-1"
RUNNER_URL = "https://github.com/actions/runner/releases/download/v2.339.0/actions-runner-linux-x64-2.339.0.tar.gz"
RUNNER_SHA256 = "f0838d46be1acab720e7d01fdb60ff7b3b5b6c763c3de9d045aadfcbbb4a1599"
pytestmark = [pytest.mark.platform, pytest.mark.skipif(
    sys.platform == "win32" or not NODE, reason="AWS runners need Node on Linux or macOS")]


def _job_event(job_id, *, action="queued", branch="feature/lifetime"):
    return {
        "action": action,
        "installation": {"id": 70},
        "repository": {"id": 42, "private": True, "full_name": "acme-corp/renamed"},
        "workflow_job": {"id": job_id, "labels": ["forge-aws"], "head_branch": branch},
    }


def _render_cfn(node, values, attrs):
    if isinstance(node, dict) and set(node) == {"Fn::Sub"}:
        return re.sub(
            r"\$\{(!?)([\w:]+)\}",
            lambda m: "${" + m[2] + "}" if m[1] else values.get(m[2], m[0]),
            node["Fn::Sub"],
        )
    if isinstance(node, dict) and set(node) == {"Fn::GetAtt"}:
        return attrs[tuple(node["Fn::GetAtt"])]
    if isinstance(node, dict) and set(node) == {"Ref"} and node["Ref"] in values:
        return values[node["Ref"]]
    if isinstance(node, dict):
        return {k: _render_cfn(v, values, attrs) for k, v in node.items()}
    if isinstance(node, list):
        return [_render_cfn(v, values, attrs) for v in node]
    if isinstance(node, str):
        return re.sub(r"\$\{([\w:]+)\}", lambda m: values.get(m[1], m[0]), node)
    return node


def _simulate_policy(aws, policy, action, resource_arn, context_entries):
    done = subprocess.run(
        [str(aws), "iam", "simulate-custom-policy", "--policy-input-list", json.dumps([json.dumps(policy)]),
         "--action-names", action, "--resource-arns", resource_arn,
         "--context-entries", json.dumps(context_entries)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(done.stdout)["EvaluationResults"][0]["EvalDecision"]


def test_5_a_machine_without_marks_or_past_three_hours_is_stopped(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    aws = install_fake_aws(repo.bin, {"region": "ap-south-1"})
    client = aws_client(repo, gh, tmp_path / "client", "123456789012/ap-south-1")
    setup = repo.forge("lanes", "--runners", "setup", "--budget", "50", "--email", "owner@example.com", cwd=client)
    assert setup.returncode == 0, setup.stdout + setup.stderr

    webhook_zip = repo.bin / "forge-runners-42-webhook.zip"
    timer_zip = repo.bin / "forge-runners-42-timer.zip"
    with zipfile.ZipFile(timer_zip) as packed:
        names = set(packed.namelist())
        assert {"guest.sh", "reap.mjs", "tick.mjs", "admit.mjs"} <= names

    # 1. Watchdog: no early termination, 15-minute missing-mark reap with retry & held place,
    #    3-hour absolute limit despite recent marks, and EC2 LaunchTime fallback without a mark row.
    steps = [
        {"op": "webhook", "payload": _job_event(501)},
        {"op": "webhook", "payload": _job_event(502)},
        {"op": "webhook", "payload": _job_event(503)},
        {"op": "tick"},  # 0: launches 501 (i-0001) at limit 1
        {"op": "advance_time", "seconds": 880},
        {"op": "tick"},  # 1: 881s without mark (< 900s) -> no early termination
        {"op": "advance_time", "seconds": 25},
        {"op": "ec2_terminate_error", "error": {"name": "RequestLimitExceeded", "once": True}},
        {"op": "tick", "expect_error": True},  # 2: >= 900s without mark; overdue recorded, TerminateInstances fails once
        {"op": "tick"},  # 3: retries TerminateInstances(i-0001) -> shutting-down, slot still held
        {"op": "advance_time", "seconds": 60},
        {"op": "tick"},  # 4: still shutting-down -> TerminateInstances(i-0001) called again, slot still held
        {"op": "github_job", "job_id": 501, "status": "completed"},
        {"op": "ec2_state", "instance_id": "i-0001", "state": "terminated"},
        {"op": "tick"},  # 5: confirmed terminated -> releases slot#1, launches 502 (i-0002)
    ]
    # Keep i-0002 marked every 300s up to 10,700s (under 3 hours): must never be terminated early.
    for _ in range(35):
        steps.append({"op": "advance_time", "seconds": 300})
        steps.append({"op": "mark_machine", "instance_id": "i-0002"})
    steps.extend([
        {"op": "advance_time", "seconds": 200},
        {"op": "mark_machine", "instance_id": "i-0002"},
        {"op": "tick"},  # 6: ~10,700s age with fresh mark (< 10,800s) -> no early termination
        {"op": "advance_time", "seconds": 120},
        {"op": "tick"},  # 7: >= 10,800s (3h) despite mark 120s ago -> TerminateInstances(i-0002), slot still held
        {"op": "advance_time", "seconds": 60},
        {"op": "tick"},  # 8: still shutting-down -> TerminateInstances(i-0002) called again, slot still held
        {"op": "github_job", "job_id": 502, "status": "completed"},
        {"op": "ec2_state", "instance_id": "i-0002", "state": "terminated"},
        {"op": "tick"},  # 9: confirmed terminated -> releases slot#1, launches 503 (i-0003)
        # Missing mark row: watchdog falls back to EC2 LaunchTime for the 900s deadline.
        {"op": "delete_row", "pk": "AROAEXAMPLE:i-0003"},
        {"op": "advance_time", "seconds": 880},
        {"op": "tick"},  # 10: 881s since EC2 LaunchTime (< 900s) -> no termination
        {"op": "advance_time", "seconds": 30},
        {"op": "tick"},  # 11: >= 900s since EC2 LaunchTime -> TerminateInstances(i-0003), overdue survivor in slot#1
    ])

    result = run_scenario(tmp_path / "watchdog", webhook_zip, timer_zip, steps, machine_limit=1)
    assert result["tickReplies"][0] == {"started": 1}
    assert result["tickReplies"][1] == {"started": 0}
    assert "RequestLimitExceeded" in result["tickReplies"][2].get("error", "")
    assert result["tickReplies"][3] == {"started": 0}
    assert result["tickReplies"][4] == {"started": 0}
    assert result["tickReplies"][5] == {"started": 1}
    assert result["tickReplies"][6] == {"started": 0}
    assert result["tickReplies"][7] == {"started": 0}
    assert result["tickReplies"][8] == {"started": 0}
    assert result["tickReplies"][9] == {"started": 1}
    assert result["tickReplies"][10] == {"started": 0}
    assert result["tickReplies"][11] == {"started": 0}

    assert [launch["ClientToken"] for launch in result["launches"]] == ["501-1", "502-1", "503-1"]
    assert result["terminatedRequests"] == ["i-0001", "i-0001", "i-0002", "i-0002", "i-0003"]
    # Overdue survivor i-0003 holds slot#1 with overdue metadata for status, while terminated i-0001/i-0002 are cleared.
    assert "AROAEXAMPLE:i-0001" not in result["rows"]
    assert "AROAEXAMPLE:i-0002" not in result["rows"]
    assert result["rows"]["slot#1"]["instanceId"] == {"S": "i-0003"}
    assert result["rows"]["slot#1"]["overdueReason"] == {"S": "no-mark"}
    assert "overdueAt" in result["rows"]["slot#1"] and "terminateRequestedAt" in result["rows"]["slot#1"]

    # Check that max-age overdue survivor metadata is recorded on both slot and machine mark rows while surviving.
    max_age_survivor = run_scenario(
        tmp_path / "max-age-survivor", webhook_zip, timer_zip,
        [
            {"op": "webhook", "payload": _job_event(601)},
            {"op": "tick"},
            *[
                step
                for _ in range(36)
                for step in ({"op": "advance_time", "seconds": 300}, {"op": "mark_machine", "instance_id": "i-0001"})
            ],
            {"op": "tick"},
        ],
        machine_limit=1,
    )
    assert max_age_survivor["terminatedRequests"] == ["i-0001"]
    assert max_age_survivor["rows"]["slot#1"]["overdueReason"] == {"S": "max-age"}
    assert max_age_survivor["rows"]["AROAEXAMPLE:i-0001"]["overdueReason"] == {"S": "max-age"}

    # 2. Packaged guest.sh via emitted UserData: shutdown ordering, Docker setup, SHA-256 verify,
    #    IMDSv2 + SigV4 secret read/retry/delete, 300s DynamoDB marks on per-machine key, and power off on exit.
    user_data = base64.b64decode(result["launches"][0]["UserData"]).decode("utf-8")
    guest = run_guest_userdata(
        tmp_path / "guest-ok",
        user_data,
        secret_name="forge-jit/42/501-1",
        secret_value="jit-secret-forge-501-1",
        runner_url=RUNNER_URL,
        runner_sha256=RUNNER_SHA256,
        retry_once=True,
        instance_id="i-0001",
        heartbeats=2,
    )
    cmds = guest["commands"]
    apt_idx = next(i for i, c in enumerate(cmds) if c[:2] == ["apt-get", "update"])
    shutdown_175_idx = cmds.index(["shutdown", "-P", "+175"])
    shutdown_15_idx = cmds.index(["shutdown", "-P", "+15"])
    assert shutdown_175_idx < apt_idx and shutdown_15_idx < apt_idx
    assert cmds[-1] == ["shutdown", "-P", "now"]
    apt_install = next(c for c in cmds if c[:2] == ["apt-get", "install"])
    for pkg in ("docker.io", "docker-compose-v2", "git", "curl", "jq"):
        assert pkg in apt_install
    assert ["useradd", "-m", "-s", "/bin/bash", "runner"] in cmds
    assert ["usermod", "-aG", "docker", "runner"] in cmds
    assert any(c[0] == "sha256sum" and c[1].startswith(f"{RUNNER_SHA256}  ") for c in cmds)
    assert cmds.count(["sleep", "300"]) >= 2
    assert guest["runner"] == [["--jitconfig", "jit-secret-forge-501-1"]]

    mark_calls = [c for c in guest["curl"] if c["headers"].get("x-amz-target") == "DynamoDB_20120810.UpdateItem"]
    assert len(mark_calls) >= 2
    assert all(c["sigv4"] == "aws:amz:ap-south-1:dynamodb" for c in mark_calls)
    assert all(json.loads(c["data"])["Key"] == {"pk": {"S": "AROAEXAMPLE:i-0001"}} for c in mark_calls)

    # Failed boot (secret never appears after 24 x 5s = 2 minutes of retries): aborts and powers off.
    failed_guest = run_guest_userdata(
        tmp_path / "guest-fail",
        user_data,
        secret_name="forge-jit/42/501-1",
        secret_value="jit-secret-forge-501-1",
        runner_url=RUNNER_URL,
        runner_sha256=RUNNER_SHA256,
        instance_id="i-0001",
        fail_secret=True,
        expect_returncode=1,
    )
    assert failed_guest["runner"] == []
    assert failed_guest["commands"].count(["sleep", "5"]) == 24
    assert failed_guest["commands"][-1] == ["shutdown", "-P", "now"]

    # 3. Per-machine mark key & secret IAM isolation from the deployed MachineRole policy.
    machine_role = aws_state(repo.bin)["stacks"]["forge-runners-42"]["template"]["Resources"]["MachineRole"]
    raw_policies = [p["PolicyDocument"] for p in machine_role["Properties"]["Policies"]]
    table_arn = "arn:aws:dynamodb:ap-south-1:123456789012:table/forge-runners-42"
    rendered = {
        "Version": "2012-10-17",
        "Statement": [
            stmt
            for policy in raw_policies
            for stmt in _render_cfn(
                policy,
                {
                    "AWS::Partition": "aws",
                    "AWS::Region": "ap-south-1",
                    "AWS::AccountId": "123456789012",
                    "RepoId": "42",
                    "aws:userid": "AROAEXAMPLE:i-0001",
                },
                {("Table", "Arn"): table_arn},
            )["Statement"]
        ],
    }
    own_key = [{"ContextKeyName": "dynamodb:LeadingKeys", "ContextKeyValues": ["AROAEXAMPLE:i-0001"], "ContextKeyType": "string"}]
    other_key = [{"ContextKeyName": "dynamodb:LeadingKeys", "ContextKeyValues": ["AROAEXAMPLE:i-0002"], "ContextKeyType": "string"}]
    for action in ("dynamodb:GetItem", "dynamodb:UpdateItem"):
        assert _simulate_policy(aws, rendered, action, table_arn, own_key) == "allowed"
        assert _simulate_policy(aws, rendered, action, table_arn, other_key) == "implicitDeny"
    own_secret = "arn:aws:secretsmanager:ap-south-1:123456789012:secret:forge-jit/42/501-1-AbCdEf"
    other_secret = "arn:aws:secretsmanager:ap-south-1:123456789012:secret:forge-jit/42/502-1-XyZ123"
    own_tag = [{"ContextKeyName": "secretsmanager:ResourceTag/forge-machine", "ContextKeyValues": ["AROAEXAMPLE:i-0001"], "ContextKeyType": "string"}]
    other_tag = [{"ContextKeyName": "secretsmanager:ResourceTag/forge-machine", "ContextKeyValues": ["AROAEXAMPLE:i-0002"], "ContextKeyType": "string"}]
    assert _simulate_policy(aws, rendered, "secretsmanager:GetSecretValue", own_secret, own_tag) == "allowed"
    assert _simulate_policy(aws, rendered, "secretsmanager:GetSecretValue", other_secret, other_tag) == "implicitDeny"
