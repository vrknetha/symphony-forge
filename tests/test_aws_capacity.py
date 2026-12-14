"""FORGE-PROVIDER-1: the machine limit, confirmed-termination release, failure recovery, and one-job guest."""
import base64
import json
import sys

import pytest

from aws_endpoints import APP_REPO, NODE, run_guest_userdata, run_scenario
from aws_fakes import aws_client, install_fake_aws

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


def test_4_the_machine_limit_holds(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    install_fake_aws(repo.bin, {"region": "ap-south-1"})
    client = aws_client(repo, gh, tmp_path / "client", "123456789012/ap-south-1")
    setup = repo.forge("lanes", "--runners", "setup", "--budget", "50", "--email", "owner@example.com", cwd=client)
    assert setup.returncode == 0, setup.stdout + setup.stderr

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
        # Partial launch failure after EC2 starts: JIT 500 terminates the paid instance and recovers.
        {"op": "webhook", "payload": _job_event(97)},
        {"op": "webhook", "payload": _job_event(95, action="completed", runner_id=503, runner_name="forge-95-1")},
        {"op": "github_job", "job_id": 95, "status": "completed"},
        {"op": "ec2_state", "instance_id": "i-0003", "state": "terminated"},
        {"op": "github_jit_error", "status": 500, "once": True},
        {"op": "tick"},  # 6: EC2 starts i-0005 (97-1), JIT 500 -> TerminateInstances(i-0005)
        {"op": "tick"},  # 7: i-0005 still shutting-down, slot stays held
        {"op": "ec2_state", "instance_id": "i-0005", "state": "terminated"},
        {"op": "tick"},  # 8: releases i-0005, starts 97 on fresh attempt 97-2 (i-0006)
        # Displaced job: runner forge-97-2 actually takes job 98, freeing job 97 for a fresh attempt.
        {"op": "webhook", "payload": _job_event(98)},
        {"op": "webhook", "payload": _job_event(98, action="in_progress", runner_id=505, runner_name="forge-97-2")},
        {"op": "webhook", "payload": _job_event(96, action="completed", runner_id=504, runner_name="forge-96-2")},
        {"op": "github_job", "job_id": 96, "status": "completed"},
        {"op": "ec2_state", "instance_id": "i-0004", "state": "terminated"},
        {"op": "tick"},  # 9: releases i-0004, displaced 97 relaunches on fresh attempt 97-3 (i-0007)
        # Ambiguous launch error holds slot, skips retry before 2 minutes, retries same token after 2 minutes.
        {"op": "webhook", "payload": _job_event(98, action="completed", runner_id=505, runner_name="forge-97-2")},
        {"op": "github_job", "job_id": 98, "status": "completed"},
        {"op": "webhook", "payload": _job_event(99)},
        {"op": "ec2_state", "instance_id": "i-0006", "state": "terminated"},
        {"op": "ec2_error", "error": {"name": "TimeoutError", "once": True}},
        {"op": "tick"},  # 10: releases i-0006, 99-1 times out ambiguously -> holds slot
        {"op": "tick"},  # 11: < 2 minutes -> still holding, no retry yet
        {"op": "advance_time", "seconds": 130},
        {"op": "tick"},  # 12: >= 2 minutes -> retries same token 99-1 (i-0008) and succeeds
    ]
    result = run_scenario(
        tmp_path / "runtime",
        repo.bin / "forge-runners-42-webhook.zip",
        repo.bin / "forge-runners-42-timer.zip",
        steps,
    )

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
    assert 501 in result["deletedRunners"] and 502 in result["deletedRunners"]

    # Security invariant: JIT configs never enter DynamoDB or EC2 UserData, and each secret is machine-tagged.
    assert "jit-secret-" not in json.dumps(result["rows"])
    assert "runner-app-test-secret" not in json.dumps(result["rows"])
    active_secret = result["secrets"]["forge-jit/42/99-1"]
    assert active_secret["SecretString"] == "jit-secret-forge-99-1"
    assert {t["Key"]: t["Value"] for t in active_secret["Tags"]} == {
        "forge-machine": "AROAEXAMPLE:i-0008", "forge-stack": "forge-runners-42",
    }
    assert "forge-jit/42/91-1" in result["deletedSecrets"]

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
