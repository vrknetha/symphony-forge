"""FORGE-PROVIDER-1: setup verifies the App's full installation scope."""
import base64
import hmac
import html
import json
import os
import re
import select
import shlex
import signal
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from aws_endpoints import APP_REPO, NODE, deliver_jobs, github_fixture
from aws_fakes import aws_calls, aws_client, aws_state, install_fake_aws, set_aws_state

STORY = "FORGE-PROVIDER-1"
pytestmark = [pytest.mark.platform, pytest.mark.skipif(
    sys.platform == "win32" or not NODE, reason="AWS runners need Node on Linux or macOS")]


def test_3_only_a_signed_private_aws_job_event_counts(repo, gh, tmp_path, monkeypatch):
    # APP owns the IAM-authenticated invoke. INTAKE extends this to signed job events.
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    fixture = github_fixture(tmp_path)
    install_fake_aws(repo.bin, {"region": "ap-south-1", "app_secret": {}, **fixture})
    client = aws_client(repo, gh, tmp_path / "client", "123456789012/ap-south-1")
    repo_url = f"https://github.com/{APP_REPO}"
    repo.git("remote", "set-url", "origin", f"{repo_url}.git", cwd=client)
    gh.respond("api", f"repos/{APP_REPO}", stdout=json.dumps({
        "id": 42, "full_name": APP_REPO, "private": True, "owner": {"type": "Organization"},
    }))
    preload = Path(fixture["github_fixture"]).as_uri()
    (repo.bin / "node").write_text(f'#!/bin/sh\nexec {shlex.join([NODE, "--import", preload])} "$@"\n',
                                   encoding="utf-8")
    args = ("lanes", "--runners", "setup", "--budget", "50", "--email", "owner@example.com")

    with subprocess.Popen([sys.executable, str(repo.bin / "forge"), *args], cwd=client,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True) as run:
        try:
            assert select.select([run.stderr], [], [], 30)[0], "Forge did not open the setup page"
            line = run.stderr.readline()
            match = re.fullmatch(r"Open (http://127\.0\.0\.1:\d+/) to create the GitHub App for "
                                 + re.escape(APP_REPO) + r"\.\n", line)
            assert match, line
            base = match[1]
            with urlopen(base, timeout=5) as page:
                form = page.read().decode()
            owner = APP_REPO.split("/")[0]
            state = re.search(rf"/organizations/{re.escape(owner)}/settings/apps/new\?state=([0-9a-f]+)", form)
            assert state and "<button>Continue to GitHub</button>" in form
            manifest = json.loads(html.unescape(re.search(r'name="manifest" value="([^"]+)"', form)[1]))
            assert 0 < len(manifest["name"]) <= 34, manifest["name"]
            assert manifest["url"] == repo_url
            assert manifest["public"] is False
            assert manifest["default_events"] == ["workflow_job"]
            assert manifest["default_permissions"] == {"administration": "write", "actions": "read"}
            assert manifest["hook_attributes"]["url"] == "https://webhook.example.test/"
            assert manifest["redirect_url"] == base + "callback"
            callback = manifest["redirect_url"] + "?code=owner-approved&state="
            with pytest.raises(HTTPError, match="400") as invalid:
                urlopen(callback + "wrong", timeout=5)
            invalid.value.close()
            with urlopen(callback + state[1], timeout=5) as completed:
                assert "Return to Forge" in completed.read().decode()
            stdout, stderr = run.communicate(timeout=30)
            assert run.returncode == 0, stdout + stderr
            assert f"Verified the GitHub App can reach only {APP_REPO}." in stdout
            assert "runner-app-test-secret" not in stdout + stderr
        finally:
            if run.poll() is None:
                os.killpg(run.pid, signal.SIGTERM)

    stored = aws_state(repo.bin)["app_secret"]
    assert set(stored) == {"id", "slug", "pem", "webhook_secret"}
    assert stored["webhook_secret"] == "runner-app-test-secret"
    narrow = repo.forge(*args, cwd=client)
    assert narrow.returncode == 0, narrow.stdout + narrow.stderr
    assert f"Verified the GitHub App can reach only {APP_REPO}." in narrow.stdout
    assert "AWS runners are ready and verified" not in narrow.stdout
    commands = [call[:2] for call in aws_calls(repo.bin)]
    assert commands.index(["secretsmanager", "get-secret-value"]) < commands.index(["lambda", "invoke"])
    assert commands.count(["secretsmanager", "put-secret-value"]) == 1
    assert commands.index(["secretsmanager", "put-secret-value"]) < commands.index(["lambda", "invoke"])

    for case, message in (
        ("too broad", "Install the App on this repo only"),
        ("wrong-repo", "Install the App on this repo only"),
        ("all", "Choose Only select repositories"),
        ("extra-install", "Remove the other installations"),
        ("wrong-permissions", "Give the App Administration write and Actions read"),
        ("public", "The App must have access to this private repo"),
    ):
        set_aws_state(repo.bin, {**aws_state(repo.bin), "app_scope": case})
        refused = repo.forge(*args, cwd=client)
        assert refused.returncode != 0, refused.stdout
        assert message in refused.stderr
        assert "Verified the GitHub App" not in refused.stdout
        assert "runner-app-test-secret" not in refused.stdout + refused.stderr
    assert "runner-app-test-secret" not in narrow.stdout + narrow.stderr
    assert "runner-app-test-secret" not in repr(aws_calls(repo.bin))

    def delivery(action="queued", *, repo_id=42, private=True, label="forge-aws",
                 event_type="workflow_job", encoded=False, signature=True, **job_fields):
        body = json.dumps({
            "action": action, "installation": {"id": 70},
            "repository": {"id": repo_id, "private": private, "full_name": "acme-corp/renamed"},
            "workflow_job": {"id": 91, "labels": [label], "head_branch": "café", **job_fields},
        }, ensure_ascii=False).encode()
        digest = hmac.digest(stored["webhook_secret"].encode(), body, "sha256").hex()
        return {
            "requestContext": {}, "isBase64Encoded": encoded,
            "body": base64.b64encode(body).decode() if encoded else body.decode(),
            "headers": {"X-GitHub-Event": event_type,
                        "X-Hub-Signature-256": f"sha256={digest if signature else '0' * 64}"},
        }

    queued = delivery(encoded=True)
    assigned = delivery("in_progress", runner_id=12, runner_name="forge-89-1")
    complete = delivery("completed", runner_id=12, runner_name="forge-89-1")
    events = [
        {"event": {**queued, "action": "verify-installation", "headers": {}}},
        {"event": {"action": "queued", "workflow_job": {"id": 91}}},
        {"event": delivery(signature=False)},
        {"event": queued, "emptySecret": True},
        {"event": delivery(repo_id=43)},
        {"event": delivery(repo_id="42")},
        {"event": delivery(private=False)},
        {"event": delivery(label="ubuntu-latest")},
        {"event": delivery(event_type="workflow_run")},
        {"event": queued, "failWrite": True},
        {"event": queued},
        {"event": queued},
        {"event": assigned},
        {"event": queued},
        {"event": complete},
        {"event": queued},
        {"event": assigned},
        {"event": delivery("completed", id=92)},
        {"event": delivery(id=92)},
    ]
    package = repo.bin / "forge-runners-42-webhook.zip"
    unsigned, direct, bad, empty, *ignored, failed, waiting, duplicate, running, delayed, done, replay, late, early_done, early_replay = (
        deliver_jobs(tmp_path / "webhook", package, stored, events))
    for rejected in (unsigned, bad, empty):
        assert rejected == {"reply": {"statusCode": 401}, "rows": {}}
    assert "error" in direct["reply"] and direct["rows"] == {}
    for result in ignored:
        assert result == {"reply": {"statusCode": 204}, "rows": {}}
    assert failed == {"writeFailed": True, "rows": {}}
    assert waiting["reply"]["statusCode"] == 204
    assert set(waiting["rows"]) == {"wait#91"}
    job = waiting["rows"]["wait#91"]
    assert job["status"] == {"S": "queued"} and job["installationId"] == {"N": "70"}
    assert job["branch"] == {"S": "café"}
    assert duplicate == waiting
    job = running["rows"]["wait#91"]
    assert job["status"] == {"S": "in_progress"}
    assert job["runnerId"] == {"N": "12"} and job["runnerName"] == {"S": "forge-89-1"}
    assert delayed == running
    job = done["rows"]["wait#91"]
    assert job["status"] == {"S": "completed"}
    assert int(job["ttl"]["N"]) > int(job["receivedAt"]["N"])
    assert replay == late == done
    assert early_done["rows"]["wait#92"]["status"] == {"S": "completed"}
    assert early_replay == early_done
