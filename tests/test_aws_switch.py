"""FORGE-PROVIDER-1 SWITCH: AWS runners are off by default, setup refuses what it must, and
test_runner = "forge-aws" routes Linux test jobs and the nightly full run to AWS.
FORGE-RUNNERS-1 names the provider: runners = "off" or "aws", with aws_account for AWS setup."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

from aws_fakes import aws_calls, clear_aws_calls, install_fake_aws, set_aws_state

STORY = "FORGE-PROVIDER-1"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="AWS runner tests skip on Windows")
ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = "123456789012/ap-south-1"


def _job_runs_on(workflow: str) -> dict[str, str]:
    """Map each top-level GitHub Actions job name to its runs-on value."""
    jobs: dict[str, str] = {}
    current: str | None = None
    in_jobs = False
    for line in workflow.splitlines():
        if line == "jobs:":
            in_jobs = True
            continue
        if in_jobs and line and not line.startswith(" "):
            break
        if in_jobs and (m := re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)):
            current = m[1]
        elif current and (m := re.match(r"^    runs-on:\s*(.+?)\s*$", line)):
            jobs[current] = m[1]
    return jobs


@pytest.mark.platform
def test_1_aws_runners_are_off_by_default(repo, gh, tmp_path, monkeypatch):
    # Old Mainline-only spec and its read file are removed.
    assert not (ROOT / "docs/specs/sandbox-runs.md").exists()
    assert not (ROOT / "docs/specs/sandbox-runs.read.md").exists()

    # Clear AWS region env vars so fake `aws configure get region` drives region checks.
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)

    install_fake_aws(repo.bin, {"region": "ap-south-1", "identity": {"Account": "123456789012"}})

    client = tmp_path / "client"
    origin = tmp_path / "client-origin.git"
    client.mkdir()
    repo.git("init", "-q", "--bare", str(origin))
    repo.git("init", "-q", "-b", "main", str(client))
    repo.git("remote", "add", "origin", str(origin), cwd=client)

    # New repo: forge init leaves runners unset and makes no AWS or runner-related GitHub call.
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", stdout="{}")
    gh.respond("api", "--method", "PUT", "repos/{owner}/{repo}/branches/main/protection", stdout="{}")
    init = repo.forge("init", "--actions", "yes", cwd=client)
    assert init.returncode == 0, init.stderr
    assert aws_calls(repo.bin) == []
    # Only branch-protection calls may occur during init; no repo/runner/app calls.
    for call in gh.calls():
        assert any("branches/main/protection" in arg for arg in call), call
    gh_after_init = len(gh.calls())

    config_text = (client / "forge.toml").read_text(encoding="utf-8")
    assert "runners" not in config_text and "aws_account" not in config_text
    assert repo.forge("sync", cwd=client).returncode == 0
    default_workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    review_path = client / ".github/workflows/forge-review.yml"
    default_review = review_path.read_text(encoding="utf-8")
    assert "forge-aws" not in default_workflow
    assert _job_runs_on(default_workflow) | _job_runs_on(default_review) == {
        "tests": '"ubuntu-24.04"',
        "forge-pr-check": '"ubuntu-24.04"',
        "full-suite": '"ubuntu-24.04"',
        "full-suite-result": '"ubuntu-24.04"',
        "launch-full-suite": '"ubuntu-24.04"',
        "review-merge-group": '"ubuntu-24.04"',
    }
    assert aws_calls(repo.bin) == []
    assert len(gh.calls()) == gh_after_init
    # Guide in both host skills documents the runner settings, the commands and the retired setting.
    for rel in (".claude/skills/forge/settings-reference.md", ".codex/skills/forge/settings-reference.md"):
        guide = (client / rel).read_text(encoding="utf-8")
        for words in ('runners = "aws"', "aws_account", 'test_runner = "forge-aws"', "forge lanes --runners setup",
                      "forge lanes --runners status", "forge lanes --runners off", "aws_runners"):
            assert words in guide, (rel, words)
        assert "symphony_forge_aws/templates/aws/forge-setup-policy.json" in guide
    # Help and the command reference name the new command, not the retired flag.
    help_text = repo.forge("lanes", "--help", cwd=client).stdout
    assert "--runners" in help_text and "--aws" not in help_text
    reference = (ROOT / "docs/commands.md").read_text(encoding="utf-8")
    assert "`--runners setup`, `--runners status` or `--runners off`" in reference and "--aws" not in reference

    # Option refusals on `forge lanes`.
    both = repo.forge("lanes", "--box", "setup", "--runners", "setup", cwd=client)
    assert both.returncode != 0
    assert "Use --box or --runners, not both." in both.stderr
    for args in (("--max-machines", "2"), ("--runners", "status", "--budget", "5")):
        bare_opt = repo.forge("lanes", *args, cwd=client)
        assert bare_opt.returncode != 0
        assert "Use --max-machines, --budget, --email and --region only with --runners setup." in bare_opt.stderr

    base_toml = (client / "forge.toml").read_text(encoding="utf-8")

    def write_toml(extra: str) -> None:
        keys = {line.split("=")[0].strip() for line in extra.splitlines() if "=" in line}
        kept = "\n".join(line for line in base_toml.splitlines()
                         if not (("=" in line) and line.split("=")[0].strip() in keys)) + "\n"
        (client / "forge.toml").write_text(extra + kept, encoding="utf-8")

    # An absent or explicit off setting refuses every runner operation before calling aws or gh.
    for setting in ("", 'runners = "off"\n'):
        write_toml(setting)
        for action in ("setup", "status", "off"):
            off = repo.forge("lanes", "--runners", action, cwd=client)
            assert off.returncode != 0
            assert 'This repo\'s forge.toml has runners = "off", so Forge manages no CI runners.' in off.stderr
            assert 'Next: ask the owner, then choose a provider in a settings fix: runners = "aws"' in off.stderr
    assert aws_calls(repo.bin) == []
    assert len(gh.calls()) == gh_after_init

    # AWS with a missing or malformed account and region refuses setup before any provider call.
    write_toml('runners = "aws"\n')
    no_target = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert no_target.returncode != 0
    assert 'forge.toml has runners = "aws" but no aws_account' in no_target.stderr
    assert 'aws_account = "<12-digit account>/<region>"' in no_target.stderr
    write_toml('runners = "aws"\naws_account = "ap-south-1"\n')
    bad_target = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert bad_target.returncode != 0
    assert "forge.toml's aws_account must be \"<12-digit account>/<region>\", not 'ap-south-1'." in bad_target.stderr
    assert aws_calls(repo.bin) == []
    assert len(gh.calls()) == gh_after_init

    # AWS status and turn-off report that nothing exists yet.
    write_toml(f'runners = "aws"\naws_account = "{ACCOUNT}"\n')
    for action in ("status", "off"):
        done = repo.forge("lanes", "--runners", action, cwd=client)
        assert done.returncode == 0, done.stderr
        assert done.stdout == "Nothing created yet.\n"
    assert aws_calls(repo.bin) == []

    # Turning on runners alone does not change the workflow bytes.
    assert repo.forge("sync", cwd=client).returncode == 0
    assert (client / ".github/workflows/forge.yml").read_text(encoding="utf-8") == default_workflow
    assert review_path.read_text(encoding="utf-8") == default_review

    # Refusal: test_runner set to a label other than forge-aws.
    write_toml(f'runners = "aws"\naws_account = "{ACCOUNT}"\ntest_runner = "custom-runner"\n')
    other = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert other.returncode != 0
    assert "forge.toml sets test_runner to custom-runner, so test jobs would not use AWS." in other.stderr

    # Refusal (note 66): non-Linux runner (Windows, macOS) or non-Linux test command.
    for bad_runner in ("windows-2022", "macos-14"):
        write_toml(f'runners = "aws"\naws_account = "{ACCOUNT}"\nrunner = "{bad_runner}"\n')
        non_linux = repo.forge("lanes", "--runners", "setup", cwd=client)
        assert non_linux.returncode != 0
        assert bad_runner in non_linux.stderr and "Linux" in non_linux.stderr
    write_toml(f'runners = "aws"\naws_account = "{ACCOUNT}"\ntest = "powershell -File run.ps1"\n')
    win_cmd = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert win_cmd.returncode != 0
    assert "non-Linux test command" in win_cmd.stderr and "Linux" in win_cmd.stderr

    # Refusal: origin is not a GitHub repository URL.
    write_toml(f'runners = "aws"\naws_account = "{ACCOUNT}"\n')
    no_gh_origin = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert no_gh_origin.returncode != 0
    assert "origin remote does not point to a GitHub repository" in no_gh_origin.stderr

    # A private repo on the host selected by GH_HOST must not hide a public origin.
    repo.git("remote", "set-url", "origin", "https://github.example.test/acme/public-demo.git", cwd=client)
    monkeypatch.setenv("GH_REPO", "acme/private-other")
    gh.respond("api", "repos/acme/private-other",
               stdout=json.dumps({"id": 99, "full_name": "acme/private-other", "private": True}))
    gh.respond("api", "repos/acme/public-demo",
               stdout=json.dumps({"id": 51, "full_name": "acme/public-demo", "private": True}))
    gh.respond("api", "repos/acme/public-demo", "--hostname", "github.example.test",
               stdout=json.dumps({"id": 42, "full_name": "acme/public-demo", "private": False}))
    with monkeypatch.context() as env:
        env.setenv("GH_HOST", "other.example.test")
        pub = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert pub.returncode != 0
    assert "acme/public-demo is public." in pub.stderr
    assert "public repositories" in pub.stderr
    assert aws_calls(repo.bin) == []
    assert gh.calls("api", "repos/acme/public-demo")
    assert not gh.calls("api", "repos/acme/private-other")
    assert not gh.calls("api", "repos/{owner}/{repo}")

    # Refusal: GitHub answers for a different repo than origin.
    gh.respond("api", "repos/acme/public-demo",
               stdout=json.dumps({"id": 99, "full_name": "acme/private-other", "private": True}))
    mismatch = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert mismatch.returncode != 0
    assert "acme/private-other" in mismatch.stderr and "acme/public-demo" in mismatch.stderr

    # Switch origin to the private repo for remaining checks.
    repo.git("remote", "set-url", "origin", "https://github.com/acme/demo.git", cwd=client)

    # Refusal: gh api fails.
    gh.respond("api", "repos/acme/demo", stderr="HTTP 401: Bad credentials\n", exit=1)
    gh_err = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert gh_err.returncode != 0
    assert "Forge could not read if acme/demo is private:" in gh_err.stderr
    assert "HTTP 401: Bad credentials" in gh_err.stderr

    # Private repo from here on.
    gh.respond("api", "repos/acme/demo",
               stdout=json.dumps({"id": 42, "full_name": "acme/demo", "private": True}))

    # Refusal: no AWS CLI on PATH.
    (repo.bin / "aws").unlink()
    clean_path = os.pathsep.join(
        part for part in os.environ.get("PATH", "").split(os.pathsep)
        if not (Path(part) / "aws").is_file()
    )
    monkeypatch.setenv("PATH", f"{repo.bin}{os.pathsep}{clean_path}")
    no_cli = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert no_cli.returncode != 0
    assert "Forge needs the AWS CLI version 2 signed in on this laptop." in no_cli.stderr

    # Refusal: AWS CLI version 1.
    install_fake_aws(repo.bin, {"version": "aws-cli/1.32.0 Python/3.11.8", "region": "ap-south-1"})
    v1 = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert v1.returncode != 0
    assert "Forge needs the AWS CLI version 2 signed in on this laptop." in v1.stderr

    # Refusal: no Node, which the GitHub App setup needs.
    install_fake_aws(repo.bin, {"region": "ap-south-1"})
    no_node_path = os.pathsep.join(part for part in os.environ["PATH"].split(os.pathsep)
                                   if not (Path(part) / "node").is_file())
    monkeypatch.setenv("PATH", no_node_path)
    no_node = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert no_node.returncode != 0
    assert "Forge needs Node.js on this laptop: the GitHub App setup runs in Node." in no_node.stderr
    assert "Next: install Node.js 22 or later, then run forge lanes --runners setup again" in no_node.stderr
    (repo.bin / "node").write_text("#!/bin/sh\necho v22.11.0\n", encoding="utf-8")
    (repo.bin / "node").chmod(0o755)

    # Refusal: failed sts get-caller-identity.
    set_aws_state(repo.bin, {"sts_exit": 255, "region": "ap-south-1"})
    no_auth = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert no_auth.returncode != 0
    assert "Forge needs the AWS CLI version 2 signed in on this laptop." in no_auth.stderr

    # Refusal: wrong account.
    set_aws_state(repo.bin, {"identity": {"Account": "999999999999"}, "region": "ap-south-1"})
    wrong_acct = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert wrong_acct.returncode != 0
    assert "This AWS sign-in is account 999999999999 in ap-south-1; forge.toml names 123456789012/ap-south-1" in wrong_acct.stderr

    # Refusal: wrong region.
    set_aws_state(repo.bin, {"identity": {"Account": "123456789012"}, "region": "us-east-1"})
    wrong_reg = repo.forge("lanes", "--runners", "setup", cwd=client)
    assert wrong_reg.returncode != 0
    assert "This AWS sign-in is account 123456789012 in us-east-1; forge.toml names 123456789012/ap-south-1" in wrong_reg.stderr

    # No aws call created anything across all refusal cases.
    allowed_prefixes = (["--version"], ["sts", "get-caller-identity"], ["configure", "get", "region"])
    for call in aws_calls(repo.bin):
        assert any(call[:len(prefix)] == prefix for prefix in allowed_prefixes), call

    # Matching account and region passes the checks (both ubuntu-24.04 and a documented self-hosted
    # Linux runner, with an empty test_runner as unset): setup prints the account and region it uses,
    # then a first setup without a budget stops before it writes anything.
    for ok_runner in ("ubuntu-24.04", "self-hosted"):
        write_toml(f'runners = "aws"\naws_account = "{ACCOUNT}"\nrunner = "{ok_runner}"\ntest_runner = ""\n')
        clear_aws_calls(repo.bin)
        set_aws_state(repo.bin, {"identity": {"Account": "123456789012"}, "region": "ap-south-1"})
        ok = repo.forge("lanes", "--runners", "setup", cwd=client)
        assert ok.stdout == "AWS account 123456789012, region ap-south-1.\n"
        assert "The first setup needs a monthly budget and an email address" in ok.stderr
        assert [call[:2] for call in aws_calls(repo.bin)][-1] == ["cloudformation", "describe-stacks"]

    # Workflow label routing with test_runner = "forge-aws" for grouped (2) and one-group (1) repos.
    # Use a splittable command ({group}/{groups}) so groups = 2 genuinely generates a 2-group matrix.
    repo.git("checkout", "-q", "-b", "fix/aws-runner-test", cwd=client)
    for groups in (2, 1):
        write_toml(
            'test = "echo {group}/{groups}"\n'
            f'runners = "aws"\naws_account = "{ACCOUNT}"\n'
            'test_runner = "forge-aws"\n'
            f"groups = {groups}\n"
        )
        assert repo.forge("sync", cwd=client).returncode == 0
        wf = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
        assert _job_runs_on(wf) | _job_runs_on(review_path.read_text(encoding="utf-8")) == {
            "docs-check": '"ubuntu-24.04"',
            "tests": "${{ needs.docs-check.outputs.docs-tests == 'true' && 'ubuntu-24.04' || 'forge-aws' }}",
            "tests-passed": '"ubuntu-24.04"',
            "forge-pr-check": '"ubuntu-24.04"',
            "full-suite": '"forge-aws"',
            "full-suite-result": '"ubuntu-24.04"',
            "launch-full-suite": '"ubuntu-24.04"',
            "review-merge-group": '"ubuntu-24.04"',
        }
        if groups == 2:
            assert "group: [1, 2]" in wf
        else:
            assert "group: [1, 2]" not in wf
