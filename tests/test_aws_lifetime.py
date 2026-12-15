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


def _job_event(job_id, *, action="queued", branch="feature/lifetime", **extra):
    return {
        "action": action,
        "installation": {"id": 70},
        "repository": {"id": 42, "private": True, "full_name": "acme-corp/renamed"},
        "workflow_job": {"id": job_id, "labels": ["forge-aws"], "head_branch": branch, **extra},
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

    # Emit real UserData from admit.mjs so every guest test and watchdog mark uses the packaged script.
    seed = run_scenario(
        tmp_path / "seed", webhook_zip, timer_zip,
        [{"op": "webhook", "payload": _job_event(501)}, {"op": "tick"}],
        machine_limit=1,
    )
    user_data = base64.b64decode(seed["launches"][0]["UserData"]).decode("utf-8")

    # 1. Packaged guest.sh: shutdown ordering, effective 15-minute deadline after startup, Docker setup,
    #    SHA-256 verify, IMDSv2 + SigV4 secret read/retry/delete, real jq DynamoDB marks, power off on exit.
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
        start_time=1796119200,
    )
    cmds = guest["commands"]
    apt_idx = next(i for i, c in enumerate(cmds) if c[:2] == ["apt-get", "update"])
    shutdown_175_idx = cmds.index(["shutdown", "-P", "+175"])
    shutdown_15_idx = cmds.index(["shutdown", "-P", "+15"])
    assert shutdown_175_idx < apt_idx and shutdown_15_idx < apt_idx
    post_boot_shutdowns = [c for c in cmds[apt_idx:] if c[0] == "shutdown"]
    assert ["shutdown", "-P", "+15"] in post_boot_shutdowns
    assert ["shutdown", "-P", "+175"] not in post_boot_shutdowns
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
    mark_payloads = [json.loads(c["data"]) for c in mark_calls]
    mark_times = [
        int(next(v["N"] for v in payload["ExpressionAttributeValues"].values() if isinstance(v, dict) and "N" in v))
        for payload in mark_payloads
    ]
    assert mark_times[0] == 1796119205
    assert mark_times[1] == 1796119505
    assert all(later - earlier == 300 for earlier, later in zip(mark_times, mark_times[1:]))
    guest_mark_payload = mark_payloads[0]
    assert guest_mark_payload["Key"] == {"pk": {"S": "AROAEXAMPLE:i-0001"}}
    recorded_now = str(mark_times[0])

    def guest_mark(instance_id):
        return {
            "op": "guest_mark",
            "payload": guest_mark_payload,
            "recorded_now": recorded_now,
            "recorded_instance_id": "i-0001",
            "instance_id": instance_id,
        }

    # 2. Guest self-powers off independently of EC2 when heartbeat writes fail for 15 minutes while runner stays alive.
    failed_marks_guest = run_guest_userdata(
        tmp_path / "guest-failed-marks",
        user_data,
        secret_name="forge-jit/42/501-1",
        secret_value="jit-secret-forge-501-1",
        runner_url=RUNNER_URL,
        runner_sha256=RUNNER_SHA256,
        retry_once=True,
        instance_id="i-0001",
        fail_marks_after=1,
        runner_stays_alive=True,
        start_time=1796119200,
        expect_returncode="nonzero",
    )
    fm_cmds = failed_marks_guest["commands"]
    fm_apt_idx = next(i for i, c in enumerate(fm_cmds) if c[:2] == ["apt-get", "update"])
    fm_post_shutdowns = [c for c in fm_cmds[fm_apt_idx:] if c[0] == "shutdown"]
    # Initial mark arms +15 once; the 3 failed marks (900s) never push out the deadline and trigger power-off.
    assert fm_post_shutdowns.count(["shutdown", "-P", "+15"]) == 1
    assert ["shutdown", "-P", "+175"] not in fm_post_shutdowns
    assert fm_cmds.count(["sleep", "300"]) == 3
    assert failed_marks_guest["clock"] - 1796119200 == 5 + 15 * 60
    assert ["SIGTERM"] in failed_marks_guest["runner"]
    assert fm_cmds[-1] == ["shutdown", "-P", "now"]

    # 3. Guest self-powers off at the 175-minute hard cutoff even when marks keep succeeding on a continuing runner.
    hard_cap_guest = run_guest_userdata(
        tmp_path / "guest-hard-cap",
        user_data,
        secret_name="forge-jit/42/501-1",
        secret_value="jit-secret-forge-501-1",
        runner_url=RUNNER_URL,
        runner_sha256=RUNNER_SHA256,
        retry_once=False,
        instance_id="i-0001",
        runner_stays_alive=True,
        start_time=1796119200,
        expect_returncode="nonzero",
    )
    hc_cmds = hard_cap_guest["commands"]
    hc_apt_idx = next(i for i, c in enumerate(hc_cmds) if c[:2] == ["apt-get", "update"])
    hc_post_shutdowns = [c for c in hc_cmds[hc_apt_idx:] if c[0] == "shutdown"]
    hc_mark_times = [
        int(next(
            v["N"] for v in json.loads(c["data"])["ExpressionAttributeValues"].values()
            if isinstance(v, dict) and "N" in v
        ))
        for c in hard_cap_guest["curl"]
        if c["headers"].get("x-amz-target") == "DynamoDB_20120810.UpdateItem"
    ]
    assert hc_mark_times == [1796119200 + 300 * step for step in range(36)]
    assert hard_cap_guest["clock"] - 1796119200 == 175 * 60
    assert hc_cmds.count(["sleep", "300"]) == 35
    assert ["shutdown", "-P", "+10"] in hc_post_shutdowns
    assert ["shutdown", "-P", "+5"] in hc_post_shutdowns
    assert ["SIGTERM"] in hard_cap_guest["runner"]
    assert hc_cmds[-1] == ["shutdown", "-P", "now"]

    # 4. Failed boot (secret never appears after 24 x 5s = 2 minutes of retries): aborts and powers off.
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

    # 5. Watchdog with real emitted guest_mark updates: initial mark keeps machine alive past 900s from launch,
    #    stale mark expires -> retry after EC2 error even when a late mark arrives, job completion before
    #    confirmed termination holds the place, 3-hour max-age reaps despite recent marks, and LaunchTime fallback.
    steps = [
        {"op": "webhook", "payload": _job_event(501)},
        {"op": "webhook", "payload": _job_event(502)},
        {"op": "webhook", "payload": _job_event(503)},
        {"op": "tick"},  # 0: launches 501 (i-0001) at limit 1
        {"op": "advance_time", "seconds": 300},
        guest_mark("i-0001"),  # real emitted UpdateItem updates markedAt at t+301s
        {"op": "advance_time", "seconds": 610},
        {"op": "tick"},  # 1: 911s since launch, 610s since last mark (< 900s) -> no early termination
        {"op": "advance_time", "seconds": 270},
        {"op": "tick"},  # 2: 881s since last mark (< 900s) -> still no early termination
        {"op": "advance_time", "seconds": 25},
        {"op": "ec2_terminate_error", "error": {"name": "RequestLimitExceeded", "once": True}},
        {"op": "tick", "expect_error": True},  # 3: >= 900s since last mark -> overdue recorded, Terminate fails once
        guest_mark("i-0001"),  # late mark arrives during retry; must NOT cancel termination
        {"op": "tick"},  # 4: still retries TerminateInstances(i-0001) despite late mark -> shutting-down, slot held
        # Job completes on GitHub while EC2 still reports shutting-down: must NOT release slot or start 502 yet.
        {"op": "webhook", "payload": _job_event(501, action="completed", runner_id=501, runner_name="forge-501-1")},
        {"op": "github_job", "job_id": 501, "status": "completed"},
        {"op": "advance_time", "seconds": 60},
        {"op": "tick"},  # 5: job completed, EC2 still shutting-down -> Terminate called again, slot STILL held
        {"op": "ec2_state", "instance_id": "i-0001", "state": "terminated"},
        {"op": "tick"},  # 6: confirmed terminated -> releases slot#1, launches 502 (i-0002)
    ]
    # Keep i-0002 marked every 300s using real guest_mark up to 10,700s (< 3h): must never be terminated early.
    for _ in range(35):
        steps.append({"op": "advance_time", "seconds": 300})
        steps.append(guest_mark("i-0002"))
    steps.extend([
        {"op": "advance_time", "seconds": 200},
        guest_mark("i-0002"),
        {"op": "tick"},  # 7: ~10,700s age with fresh mark (< 10,800s) -> no early termination
        {"op": "advance_time", "seconds": 120},
        {"op": "tick"},  # 8: >= 10,800s (3h) despite mark 120s ago -> TerminateInstances(i-0002), slot still held
        # Job 502 completes on GitHub while EC2 still reports shutting-down: must NOT release slot or start 503 yet.
        {"op": "webhook", "payload": _job_event(502, action="completed", runner_id=502, runner_name="forge-502-1")},
        {"op": "github_job", "job_id": 502, "status": "completed"},
        {"op": "advance_time", "seconds": 60},
        {"op": "tick"},  # 9: job completed, EC2 still shutting-down -> Terminate called again, slot STILL held
        {"op": "ec2_state", "instance_id": "i-0002", "state": "terminated"},
        {"op": "tick"},  # 10: confirmed terminated -> releases slot#1, launches 503 (i-0003)
        # Missing mark row: watchdog falls back to EC2 LaunchTime for the 900s deadline.
        {"op": "delete_row", "pk": "AROAEXAMPLE:i-0003"},
        {"op": "advance_time", "seconds": 880},
        {"op": "tick"},  # 11: 881s since EC2 LaunchTime (< 900s) -> no termination
        {"op": "advance_time", "seconds": 30},
        {"op": "tick"},  # 12: >= 900s since EC2 LaunchTime -> TerminateInstances(i-0003), overdue survivor in slot#1
    ])

    result = run_scenario(tmp_path / "watchdog", webhook_zip, timer_zip, steps, machine_limit=1)
    assert result["tickReplies"][0] == {"started": 1}
    assert result["tickReplies"][1] == {"started": 0}
    assert result["tickReplies"][2] == {"started": 0}
    assert "RequestLimitExceeded" in result["tickReplies"][3].get("error", "")
    assert result["tickReplies"][4] == {"started": 0}
    assert result["tickReplies"][5] == {"started": 0}  # job 501 completed, EC2 still shutting-down
    assert result["tickReplies"][6] == {"started": 1}  # EC2 confirmed terminated -> 502 starts
    assert result["tickReplies"][7] == {"started": 0}
    assert result["tickReplies"][8] == {"started": 0}
    assert result["tickReplies"][9] == {"started": 0}  # job 502 completed, EC2 still shutting-down
    assert result["tickReplies"][10] == {"started": 1}  # EC2 confirmed terminated -> 503 starts
    assert result["tickReplies"][11] == {"started": 0}
    assert result["tickReplies"][12] == {"started": 0}

    assert [launch["ClientToken"] for launch in result["launches"]] == ["501-1", "502-1", "503-1"]
    assert result["terminatedRequests"] == ["i-0001", "i-0001", "i-0002", "i-0002", "i-0003"]
    assert "AROAEXAMPLE:i-0001" not in result["rows"]
    assert "AROAEXAMPLE:i-0002" not in result["rows"]
    assert result["rows"]["slot#1"]["instanceId"] == {"S": "i-0003"}
    assert result["rows"]["slot#1"]["overdueReason"] == {"S": "no-mark"}
    assert "overdueAt" in result["rows"]["slot#1"] and "terminateRequestedAt" in result["rows"]["slot#1"]

    # 6. DynamoDB failures never prevent termination at the 3-hour cutoff or suppress remaining overdue instances.
    ddb_outage_steps = [
        {"op": "webhook", "payload": _job_event(601)},
        {"op": "tick"},  # 0: launches 601 (i-0001) at t=0
    ]
    for _ in range(31):
        ddb_outage_steps.append({"op": "advance_time", "seconds": 300})
        ddb_outage_steps.append(guest_mark("i-0001"))
    ddb_outage_steps.extend([
        {"op": "webhook", "payload": _job_event(602)},
        {"op": "tick"},  # 1: launches 602 (i-0002) at t~9300s
        {"op": "advance_time", "seconds": 300},
        guest_mark("i-0001"),
        {"op": "advance_time", "seconds": 300},
        guest_mark("i-0001"),
        {"op": "advance_time", "seconds": 300},
        guest_mark("i-0001"),
        {"op": "advance_time", "seconds": 300},
        guest_mark("i-0001"),
        {"op": "advance_time", "seconds": 350},  # i-0001 >= 10,800s (3h); i-0002 ~1550s (< 3h, stale mark)
        {"op": "dynamodb_scan_error", "error": {"name": "ProvisionedThroughputExceededException", "once": True}},
        {"op": "tick", "expect_error": True},  # 2: scan fails -> i-0001 STILL terminated from LaunchTime; i-0002 untouched
        {"op": "dynamodb_update_error", "error": {"name": "InternalServerError", "once": True}},
        {"op": "tick", "expect_error": True},  # 3: status write fails on 1st instance -> BOTH i-0001 & i-0002 terminated
        {"op": "tick"},  # 4: clean tick records max-age / no-mark overdue status on both survivors
    ])
    ddb_outage = run_scenario(tmp_path / "ddb-outage", webhook_zip, timer_zip, ddb_outage_steps, machine_limit=2)
    assert "ProvisionedThroughputExceededException" in ddb_outage["tickReplies"][2].get("error", "")
    assert "InternalServerError" in ddb_outage["tickReplies"][3].get("error", "")
    assert ddb_outage["tickReplies"][4] == {"started": 0}
    # Tick 2 terminated only i-0001 (3h cutoff); tick 3 terminated both despite update failure; tick 4 terminated both.
    assert ddb_outage["terminatedRequests"] == ["i-0001", "i-0001", "i-0002", "i-0001", "i-0002"]
    assert ddb_outage["rows"]["slot#1"]["overdueReason"] == {"S": "max-age"}
    assert ddb_outage["rows"]["AROAEXAMPLE:i-0001"]["overdueReason"] == {"S": "max-age"}
    assert ddb_outage["rows"]["slot#2"]["overdueReason"] == {"S": "no-mark"}
    assert ddb_outage["rows"]["AROAEXAMPLE:i-0002"]["overdueReason"] == {"S": "no-mark"}

    # 7. Per-machine mark key & secret IAM isolation from the deployed MachineRole policy.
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
