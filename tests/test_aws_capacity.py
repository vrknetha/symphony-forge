"""FORGE-PROVIDER-1: the machine limit, confirmed-termination release, failure recovery, and one-job guest."""
import base64
import json
import subprocess
import sys

import pytest

from aws_endpoints import APP_REPO, NODE, run_guest_userdata, run_scenario
from aws_fakes import aws_client, aws_state, install_fake_aws

STORY = "FORGE-PROVIDER-1"
# Latest official actions/runner Linux x64 release (v2.339.0, published 2026-12-10) and its published SHA-256.
RUNNER_URL = "https://github.com/actions/runner/releases/download/v2.339.0/actions-runner-linux-x64-2.339.0.tar.gz"
RUNNER_SHA256 = "f0838d46be1acab720e7d01fdb60ff7b3b5b6c763c3de9d045aadfcbbb4a1599"
pytestmark = [pytest.mark.platform, pytest.mark.skipif(
    sys.platform == "win32" or not NODE, reason="AWS runners need Node on Linux or macOS")]


def _job_event(job_id, *, action="queued", branch="feature/launch", **extra):
    return {
        "action": action,
        "installation": {"id": 70},
        "repository": {"id": 42, "private": True, "full_name": "acme-corp/renamed"},
        "workflow_job": {"id": job_id, "labels": ["forge-aws"], "head_branch": branch, **extra},
    }


def _simulate_secret(aws, policy, action, secret_arn, machine_tag=None):
    context = ([{"ContextKeyName": "secretsmanager:ResourceTag/forge-machine",
                 "ContextKeyValues": [machine_tag], "ContextKeyType": "string"}]
               if machine_tag is not None else [])
    done = subprocess.run(
        [str(aws), "iam", "simulate-custom-policy", "--policy-input-list", json.dumps([json.dumps(policy)]),
         "--action-names", action, "--resource-arns", secret_arn,
         "--context-entries", json.dumps(context)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(done.stdout)["EvaluationResults"][0]["EvalDecision"]


def test_4_the_machine_limit_holds(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    aws = install_fake_aws(repo.bin, {"region": "ap-south-1"})
    client = aws_client(repo, gh, tmp_path / "client", "123456789012/ap-south-1")
    setup = repo.forge("lanes", "--runners", "setup", "--budget", "50", "--email", "owner@example.com", cwd=client)
    assert setup.returncode == 0, setup.stdout + setup.stderr

    webhook_zip = repo.bin / "forge-runners-42-webhook.zip"
    timer_zip = repo.bin / "forge-runners-42-timer.zip"

    steps = [
        # Six queued jobs plus a repeated delivery of job 91 at limit 2.
        *[{"op": "webhook", "payload": _job_event(jid)} for jid in (91, 92, 93, 94, 95, 96)],
        {"op": "webhook", "payload": _job_event(91)},
        {"op": "tick"},  # 0: starts jobs 91 (i-0001) and 92 (i-0002)
        {"op": "tick"},  # 1: cap holds while both run
        {"op": "webhook", "payload": _job_event(91, action="completed", runner_id=501, runner_name="forge-91-1")},
        {"op": "github_job", "job_id": 91, "status": "completed"},
        {"op": "ec2_state", "instance_id": "i-0001", "state": "shutting-down"},
        {"op": "tick"},  # 2: still occupied before confirmed termination
        # Job 93 is cancelled while waiting; job 94 is unreadable (404) and must not block job 95.
        {"op": "github_job", "job_id": 93, "status": "completed"},
        {"op": "github_job", "job_id": 94, "status": 404},
        {"op": "ec2_state", "instance_id": "i-0001", "state": "terminated"},
        {"op": "tick"},  # 3: releases i-0001, skips cancelled 93 & unreadable 94, starts 95 (i-0003)
        # Definite launch denial (spend stop) releases capacity without registering a runner.
        {"op": "webhook", "payload": _job_event(92, action="completed", runner_id=502, runner_name="forge-92-1")},
        {"op": "github_job", "job_id": 92, "status": "completed"},
        {"op": "ec2_state", "instance_id": "i-0002", "state": "terminated"},
        {"op": "ec2_error", "error": {"name": "UnauthorizedOperation", "once": True}},
        {"op": "tick"},  # 4: releases i-0002, 96-1 denied, capacity stays free
        {"op": "tick"},  # 5: 96 launches on fresh attempt 96-2 (i-0004)
        # Partial launch failure after EC2 starts: JIT 500 after creating runner 505 deletes abandoned registration and terminates instance.
        {"op": "webhook", "payload": _job_event(97)},
        {"op": "webhook", "payload": _job_event(95, action="completed", runner_id=503, runner_name="forge-95-1")},
        {"op": "github_job", "job_id": 95, "status": "completed"},
        {"op": "ec2_state", "instance_id": "i-0003", "state": "terminated"},
        {"op": "github_jit_error", "status": 500, "once": True, "createRunner": True},
        {"op": "tick"},  # 6: EC2 starts i-0005 (97-1), JIT 500 -> deletes runner 505 by name & TerminateInstances(i-0005)
        {"op": "tick"},  # 7: i-0005 still shutting-down, slot stays held
        {"op": "ec2_state", "instance_id": "i-0005", "state": "terminated"},
        {"op": "tick"},  # 8: releases i-0005, starts 97 on fresh attempt 97-2 (i-0006, runner 506)
        # Displaced job: runner forge-97-2 actually takes job 98 (different branch), freeing job 97 for a fresh attempt.
        {"op": "webhook", "payload": _job_event(98, branch="feature/displaced")},
        {"op": "webhook", "payload": _job_event(98, action="in_progress", branch="feature/displaced", runner_id=506, runner_name="forge-97-2")},
        {"op": "webhook", "payload": _job_event(96, action="completed", runner_id=504, runner_name="forge-96-2")},
        {"op": "github_job", "job_id": 96, "status": "completed"},
        {"op": "ec2_state", "instance_id": "i-0004", "state": "terminated"},
        {"op": "tick"},  # 9: releases i-0004, displaced 97 relaunches on fresh attempt 97-3 (i-0007)
        # Ambiguous launch error holds slot, skips retry before 2 minutes, retries same token after 2 minutes.
        {"op": "webhook", "payload": _job_event(98, action="completed", branch="feature/displaced", runner_id=506, runner_name="forge-97-2")},
        {"op": "github_job", "job_id": 98, "status": "completed"},
        {"op": "webhook", "payload": _job_event(99)},
        {"op": "ec2_state", "instance_id": "i-0006", "state": "terminated"},
        {"op": "ec2_error", "error": {"name": "TimeoutError", "once": True}},
        {"op": "tick"},  # 10: releases i-0006, 99-1 times out ambiguously -> holds slot
        {"op": "tick"},  # 11: < 2 minutes -> still holding, no retry yet
        {"op": "advance_time", "seconds": 130},
        {"op": "tick"},  # 12: >= 2 minutes -> retries same token 99-1 (i-0008) and succeeds
    ]
    result = run_scenario(tmp_path / "runtime", webhook_zip, timer_zip, steps)

    assert all(reply == {"statusCode": 204} for reply in result["webhookReplies"])
    assert result["tickReplies"] == [
        {"started": 2},  # tick 0: 91, 92
        {"started": 0},  # tick 1: at cap 2
        {"started": 0},  # tick 2: shutting-down is not terminated
        {"started": 1},  # tick 3: confirmed termination -> 95 starts (93 cancelled, 94 unreadable)
        {"started": 0},  # tick 4: UnauthorizedOperation on 96-1
        {"started": 1},  # tick 5: 96-2 recovers without losing capacity
        {"started": 0},  # tick 6: JIT 500 on 97-1 triggers TerminateInstances
        {"started": 0},  # tick 7: failed i-0005 held until confirmed terminated
        {"started": 1},  # tick 8: 97-2 starts after i-0005 confirmed terminated
        {"started": 1},  # tick 9: displaced 97 relaunches as 97-3
        {"started": 0},  # tick 10: ambiguous timeout on 99-1 holds slot
        {"started": 0},  # tick 11: held before 2-minute retry window
        {"started": 1},  # tick 12: 99-1 retried with same token after 2 minutes
    ]

    # Verify observable EC2 launch tokens and tags: cancelled 93 and unreadable 94 never launched;
    # definite failure and displacement used fresh tokens; ambiguous retry reused 99-1.
    launch_tokens = [launch["ClientToken"] for launch in result["launches"]]
    assert launch_tokens == ["91-1", "92-1", "95-1", "96-1", "96-2", "97-1", "97-2", "97-3", "99-1", "99-1"]
    assert "i-0005" in result["terminatedRequests"]

    first_launch = result["launches"][0]
    assert first_launch["LaunchTemplate"] == {"LaunchTemplateId": "lt-42", "Version": "$Latest"}
    tags = {t["Key"]: t["Value"] for t in first_launch["TagSpecifications"][0]["Tags"]}
    assert tags == {"forge-stack": "forge-runners-42", "forge-launch": "91-1"}

    # Verify GitHub calls: repo-scoped token, JIT names match tokens, no JIT for denied 96-1,
    # and terminated runners were cleaned up on GitHub.
    token_calls = [c for c in result["githubCalls"] if c["pathname"] == "/app/installations/70/access_tokens"]
    assert token_calls and all(
        c["body"] == {"repository_ids": [42], "permissions": {"administration": "write", "actions": "read"}}
        for c in token_calls
    )
    jit_calls = [c for c in result["githubCalls"]
                 if c["pathname"] == f"/repos/{APP_REPO}/actions/runners/generate-jitconfig"]
    assert [c["body"]["name"] for c in jit_calls] == [
        "forge-91-1", "forge-92-1", "forge-95-1", "forge-96-2", "forge-97-1", "forge-97-2", "forge-97-3", "forge-99-1",
    ]
    assert all(c["auth"] == "Bearer repo-42-token" and c["body"]["runner_group_id"] == 1
               and c["body"]["labels"] == ["forge-aws"] for c in jit_calls)
    assert {501, 502, 505} <= set(result["deletedRunners"])
    assert "505" not in result["runners"]

    # Security invariant: JIT configs never enter DynamoDB or EC2 UserData, each secret is machine-tagged,
    # and the deployed MachineRole policy denies access to a second machine's config and the App secret.
    assert "jit-secret-" not in json.dumps(result["rows"])
    assert "runner-app-test-secret" not in json.dumps(result["rows"])
    first_tags = {t["Key"]: t["Value"] for t in result["createdSecrets"]["forge-jit/42/91-1"]["Tags"]}
    second_tags = {t["Key"]: t["Value"] for t in result["createdSecrets"]["forge-jit/42/92-1"]["Tags"]}
    assert first_tags == {"forge-machine": "AROAEXAMPLE:i-0001", "forge-stack": "forge-runners-42"}
    assert second_tags == {"forge-machine": "AROAEXAMPLE:i-0002", "forge-stack": "forge-runners-42"}
    active_secret = result["secrets"]["forge-jit/42/99-1"]
    assert active_secret["SecretString"] == "jit-secret-forge-99-1"
    assert {t["Key"]: t["Value"] for t in active_secret["Tags"]} == {
        "forge-machine": "AROAEXAMPLE:i-0008", "forge-stack": "forge-runners-42",
    }
    assert "forge-jit/42/91-1" in result["deletedSecrets"]
    # Failed launch records empty branch; displaced runner records the actually-assigned job's branch.
    assert result["rows"]["done#i-0005"]["branch"] == {"S": ""}
    assert result["rows"]["done#i-0006"]["branch"] == {"S": "feature/displaced"}

    machine_role = aws_state(repo.bin)["stacks"]["forge-runners-42"]["template"]["Resources"]["MachineRole"]
    raw_policy = machine_role["Properties"]["Policies"][0]["PolicyDocument"]
    secret_stmt = next(s for s in raw_policy["Statement"] if "secretsmanager:GetSecretValue" in s["Action"])
    assert secret_stmt["Condition"] == {"StringEquals": {"secretsmanager:ResourceTag/forge-machine": "${aws:userid}"}}
    rendered_policy = {
        "Version": raw_policy["Version"],
        "Statement": [{
            "Effect": secret_stmt["Effect"],
            "Action": secret_stmt["Action"],
            "Resource": "arn:aws:secretsmanager:ap-south-1:123456789012:secret:forge-jit/42/*",
            "Condition": {"StringEquals": {"secretsmanager:ResourceTag/forge-machine": "AROAEXAMPLE:i-0001"}},
        }],
    }
    own_arn = "arn:aws:secretsmanager:ap-south-1:123456789012:secret:forge-jit/42/91-1-AbCdEf"
    other_arn = "arn:aws:secretsmanager:ap-south-1:123456789012:secret:forge-jit/42/92-1-XyZ123"
    app_arn = "arn:aws:secretsmanager:ap-south-1:123456789012:secret:forge-runners-42-app-AbCdEf"
    for action in ("secretsmanager:GetSecretValue", "secretsmanager:DeleteSecret"):
        assert _simulate_secret(aws, rendered_policy, action, own_arn, first_tags["forge-machine"]) == "allowed"
        assert _simulate_secret(aws, rendered_policy, action, other_arn, second_tags["forge-machine"]) == "implicitDeny"
    assert _simulate_secret(aws, rendered_policy, "secretsmanager:GetSecretValue", app_arn, "AROAEXAMPLE:i-0001") == "implicitDeny"

    # Limits 1 and 4, plus preserved places when the cap is lowered from 4 to 2.
    limit_one = run_scenario(
        tmp_path / "limit-one", webhook_zip, timer_zip,
        [
            *[{"op": "webhook", "payload": _job_event(jid)} for jid in (101, 102, 103)],
            {"op": "tick"},
            {"op": "tick"},
            {"op": "webhook", "payload": _job_event(101, action="completed", runner_id=501, runner_name="forge-101-1")},
            {"op": "github_job", "job_id": 101, "status": "completed"},
            {"op": "ec2_state", "instance_id": "i-0001", "state": "terminated"},
            {"op": "tick"},
        ],
        machine_limit=1,
    )
    assert limit_one["tickReplies"] == [{"started": 1}, {"started": 0}, {"started": 1}]
    assert [launch["ClientToken"] for launch in limit_one["launches"]] == ["101-1", "102-1"]

    lowered = run_scenario(
        tmp_path / "limit-four-lowered", webhook_zip, timer_zip,
        [
            *[{"op": "webhook", "payload": _job_event(jid)} for jid in (201, 202, 203, 204, 205, 206)],
            {"op": "tick"},  # 0: starts 4 at limit 4 (slot#1..slot#4)
            {"op": "tick"},  # 1: cap 4 holds
            {"op": "set_limit", "limit": 2},
            {"op": "tick"},  # 2: 4 occupied >= 2 -> starts 0
            {"op": "github_job", "job_id": 201, "status": "completed"},
            {"op": "ec2_state", "instance_id": "i-0001", "state": "terminated"},
            {"op": "tick"},  # 3: 3 occupied (slot#2..#4) >= 2 -> starts 0
            {"op": "github_job", "job_id": 202, "status": "completed"},
            {"op": "ec2_state", "instance_id": "i-0002", "state": "terminated"},
            {"op": "tick"},  # 4: 2 occupied (slot#3, slot#4) >= 2 -> starts 0 even though slot#1/#2 are free
            {"op": "github_job", "job_id": 203, "status": "completed"},
            {"op": "ec2_state", "instance_id": "i-0003", "state": "terminated"},
            {"op": "tick"},  # 5: 1 occupied (slot#4) < 2 -> starts 1 (205-1)
            {"op": "tick"},  # 6: 2 occupied (slot#1, slot#4) -> cap 2 holds
        ],
        machine_limit=4,
    )
    assert lowered["tickReplies"] == [
        {"started": 4}, {"started": 0}, {"started": 0}, {"started": 0}, {"started": 0}, {"started": 1}, {"started": 0},
    ]
    assert [launch["ClientToken"] for launch in lowered["launches"]] == ["201-1", "202-1", "203-1", "204-1", "205-1"]
    assert lowered["rows"]["done#i-0001"]["branch"] == {"S": ""}

    # Ambiguous launch with hidden EC2 instance reconciled by forge-launch tag (eligible & cancelled),
    # and public visibility change stopping admission and removing pending (unassigned) runner registrations.
    reconcile_and_public = run_scenario(
        tmp_path / "reconcile-public", webhook_zip, timer_zip,
        [
            {"op": "webhook", "payload": _job_event(301)},
            {"op": "ec2_error", "error": {"name": "TimeoutError", "once": True, "createHidden": True}},
            {"op": "tick"},  # 0: 301-1 times out ambiguously but EC2 created i-0001
            {"op": "tick"},  # 1: reconciles i-0001 by tag and finishes launch without a second RunInstances
            {"op": "webhook", "payload": _job_event(302)},
            {"op": "ec2_error", "error": {"name": "TimeoutError", "once": True, "createHidden": True}},
            {"op": "tick"},  # 2: 302-1 times out ambiguously but EC2 created i-0002
            {"op": "github_job", "job_id": 302, "status": "completed"},
            {"op": "tick"},  # 3: reconciles i-0002 by tag, sees 302 cancelled -> TerminateInstances(i-0002)
            {"op": "ec2_state", "instance_id": "i-0002", "state": "terminated"},
            {"op": "webhook", "payload": _job_event(304)},
            {"op": "tick"},  # 4: releases i-0002, starts 304-1 (i-0003, runner 502)
            {"op": "webhook", "payload": _job_event(304, action="in_progress", runner_id=502, runner_name="forge-304-1")},
            {"op": "webhook", "payload": _job_event(303)},
            {"op": "github_repo", "private": False},
            {"op": "tick"},  # 5: repo turned public -> stops admitting 303, deletes pending runner 501, keeps assigned 502
        ],
        machine_limit=3,
    )
    assert reconcile_and_public["tickReplies"] == [
        {"started": 0}, {"started": 1}, {"started": 0}, {"started": 0}, {"started": 1}, {"started": 0},
    ]
    assert [launch["ClientToken"] for launch in reconcile_and_public["launches"]] == ["301-1", "302-1", "304-1"]
    assert "i-0002" in reconcile_and_public["terminatedRequests"]
    assert reconcile_and_public["rows"]["done#i-0002"]["branch"] == {"S": ""}
    assert 501 in reconcile_and_public["deletedRunners"]
    assert "forge-jit/42/301-1" in reconcile_and_public["deletedSecrets"]
    assert 502 not in reconcile_and_public["deletedRunners"] and "502" in reconcile_and_public["runners"]

    # Guest boundary: execute the real emitted UserData script for i-0001 and verify one-job lifecycle.
    user_data = base64.b64decode(first_launch["UserData"]).decode("utf-8")
    assert "jit-secret-" not in user_data and "runner-app-test-secret" not in user_data
    guest = run_guest_userdata(
        tmp_path / "guest",
        user_data,
        secret_name="forge-jit/42/91-1",
        secret_value="jit-secret-forge-91-1",
        runner_url=RUNNER_URL,
        runner_sha256=RUNNER_SHA256,
        retry_once=True,
    )
    commands = guest["commands"]
    assert ["shutdown", "-P", "+175"] in commands
    assert commands[-1] == ["shutdown", "-P", "now"]
    apt_install = next(c for c in commands if c[:2] == ["apt-get", "install"])
    for pkg in ("docker.io", "docker-compose-v2", "git", "curl", "jq"):
        assert pkg in apt_install
    assert any(c["url"] == RUNNER_URL for c in guest["curl"])
    assert any(c[0] == "sha256sum" and c[1].startswith(f"{RUNNER_SHA256}  ") for c in commands)
    assert guest["runner"] == [["--jitconfig", "jit-secret-forge-91-1"]]
    targets = [c["headers"].get("x-amz-target") for c in guest["curl"] if c["headers"].get("x-amz-target")]
    assert targets == ["secretsmanager.GetSecretValue", "secretsmanager.GetSecretValue", "secretsmanager.DeleteSecret"]
