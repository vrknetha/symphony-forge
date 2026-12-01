"""FORGE-PROVIDER-1: setup in the right account makes the repo's AWS stack once, with the machine
limit, the pinned image, the permissions boundary, the budget email and the optional spend stop."""
from __future__ import annotations

import json
import shutil
import sys

import pytest

from aws_fakes import aws_calls, aws_client, aws_state, clear_aws_calls, install_fake_aws, set_aws_state

STORY = "FORGE-PROVIDER-1"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="AWS runner tests skip on Windows")
ACCOUNT, REGION, STACK = "123456789012", "ap-south-1", "forge-runners-42"
IDENTITY = {"Account": ACCOUNT, "Arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/ForgeSetup/owner"}
BOUNDARY = f"arn:aws:iam::{ACCOUNT}:policy/{STACK}-boundary"
FIRST = ("--budget", "50", "--email", "owner@example.com")


def test_2_setup_makes_the_stack_once(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    install_fake_aws(repo.bin, {"region": REGION, "identity": IDENTITY})
    client = aws_client(repo, gh, tmp_path / "client", f"{ACCOUNT}/{REGION}")
    record = client / ".git/forge/aws-stack.json"

    def setup(*args, cwd=client):
        return repo.forge("lanes", "--runners", "setup", *args, cwd=cwd)

    def creates():
        return [call for call in aws_calls(repo.bin) if call[:2] == ["cloudformation", "create-stack"]]

    def refused(done, *lines):
        assert done.returncode != 0, done.stdout
        for line in lines:
            assert line in done.stderr, done.stderr

    # Refusals before any write: no budget on a first setup, a limit outside 1 to 4, too small a
    # vCPU quota, a setup policy that lets a role be made without the boundary, a non-Canonical image.
    first = setup()
    assert f"AWS account {ACCOUNT}, region {REGION}." in first.stdout
    refused(first, "The first setup needs a monthly budget and an email address for AWS's budget email.",
            "Next: forge lanes --runners setup --budget <dollars a month> --email <address>")
    refused(setup("--max-machines", "5", *FIRST), "--max-machines must be 1, 2, 3 or 4, not 5.")
    set_aws_state(repo.bin, {"region": REGION, "identity": IDENTITY, "vcpus": 4.0})
    refused(setup(*FIRST), f"This AWS account allows 4 On-Demand Standard vCPUs in {REGION}, and 2 machines need 8.",
            "ask IT ops to raise the EC2 quota L-1216C47A")
    set_aws_state(repo.bin, {"region": REGION, "identity": IDENTITY, "decisions": {"iam:CreateRole": "allowed"}})
    refused(setup(*FIRST), "The IAM simulation of Forge's setup policy does not show that every Forge role "
            "must carry its permissions boundary (iam:CreateRole without the boundary: allowed).",
            "ask IT ops for iam:SimulateCustomPolicy and the permission set from Forge's setup policy")
    set_aws_state(repo.bin, {"region": REGION, "identity": IDENTITY, "ami_owner": "111122223333"})
    refused(setup(*FIRST), f"Forge could not confirm Canonical's Ubuntu 24.04 image in {REGION}: "
            "ami-0123456789abcdef0 belongs to 111122223333, not Canonical (099720109477).")
    assert creates() == [] and not record.exists()

    # First setup: one stack, named by the repo's numeric GitHub ID, with the checked image.
    set_aws_state(repo.bin, {"region": REGION, "identity": IDENTITY})
    clear_aws_calls(repo.bin)
    made = setup(*FIRST)
    assert made.returncode == 0, made.stderr
    for line in (f"AWS account {ACCOUNT}, region {REGION}.",
                 "Estimate: up to 2 machines at about $0.198 an hour each: a 3-hour batch costs about $1.19, "
                 "and a month with every place busy about $289. AWS can add other charges, and its cost data "
                 "comes some hours late.",
                 "Budget email at $50 a month to owner@example.com. Spend stop: none.",
                 "Open AWS's confirmation email to owner@example.com and choose its link while signed in to "
                 "this account; AWS sends no budget email until you do (the link expires in 12 hours).",
                 f"Made the AWS stack {STACK} in {ACCOUNT} ({REGION}).",
                 "AWS runners are not ready yet: this Forge release starts no machines, so keep test_runner unset."):
        assert line in made.stdout, made.stdout
    assert "verified" not in made.stdout
    # Every check ran before the one write, and the simulation used Forge's shipped policy.
    kinds = [" ".join(call[:2]) for call in aws_calls(repo.bin)]
    assert kinds.index("cloudformation create-stack") > max(
        kinds.index(kind) for kind in ("cloudformation validate-template", "service-quotas get-service-quota",
                                       "iam simulate-custom-policy", "ssm get-parameter", "ec2 describe-images"))
    [create] = creates()
    assert create[create.index("--stack-name") + 1] == STACK
    stack = aws_state(repo.bin)["stacks"][STACK]
    assert stack["params"] == {"RepoId": "42", "ImageId": "ami-0123456789abcdef0", "MachineLimit": "2",
                               "BudgetAmount": "50", "BudgetEmail": "owner@example.com", "SpendStop": "0",
                               "RunnersEnabled": "true", "BoxesEnabled": "false"}
    assert stack["capabilities"] == "CAPABILITY_NAMED_IAM"
    assert {"Key": "forge-stack", "Value": STACK} in stack["tags"] and {"Key": "forge-repo-id", "Value": "42"} in stack["tags"]
    assert not {"StopPolicy", "BudgetsRole", "SpendStopAction"} & set(stack["resources"])
    assert json.loads(record.read_text("utf-8")) == {"account": ACCOUNT, "region": REGION, "stack": STACK}
    # The shipped template: every role carries the one boundary, nothing reaches in, one size of machine.
    resources = stack["template"]["Resources"]
    roles = [res for res in resources.values() if res["Type"] == "AWS::IAM::Role"]
    assert len(roles) == 5 and all(role["Properties"]["PermissionsBoundary"] == {"Ref": "Boundary"} for role in roles)
    assert "SecurityGroupIngress" not in resources["MachineGroup"]["Properties"]
    assert not [res for res in resources.values() if res["Type"] == "AWS::EC2::NatGateway"]
    machine = resources["LaunchTemplate"]["Properties"]["LaunchTemplateData"]
    assert (machine["InstanceType"], machine["InstanceInitiatedShutdownBehavior"], "KeyName" in machine) == (
        "m7i.xlarge", "terminate", False)
    assert machine["MetadataOptions"] == {"HttpEndpoint": "enabled", "HttpTokens": "required", "HttpPutResponseHopLimit": 1}
    assert machine["BlockDeviceMappings"][0]["Ebs"] == {"VolumeSize": 30, "VolumeType": "gp3", "Encrypted": True,
                                                       "DeleteOnTermination": True}
    assert resources["Tick"]["Properties"]["FlexibleTimeWindow"] == {"Mode": "OFF"}
    assert resources["Timer"]["Properties"]["ReservedConcurrentExecutions"] == 1

    # Status and turn-off name the stack instead of saying that nothing exists.
    for action in ("status", "off"):
        named = repo.forge("lanes", "--runners", action, cwd=client)
        assert named.returncode == 0 and f"This repo's AWS stack {STACK} is in {ACCOUNT} ({REGION})." in named.stdout

    # A second setup, from this clone or a second clone, makes no second stack.
    second = tmp_path / "second"
    shutil.copytree(client, second)
    (second / ".git/forge/aws-stack.json").unlink()
    for cwd in (client, second):
        again = setup(cwd=cwd)
        assert again.returncode == 0, again.stderr
        assert f"The AWS stack {STACK} is already in {ACCOUNT} ({REGION}), so setup made no second one." in again.stdout
    assert len(creates()) == 1

    # A boundary whose text in AWS differs from the shipped text is not verified.
    set_aws_state(repo.bin, {**aws_state(repo.bin), "boundary_override": {
        "Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]}})
    refused(setup(), f"The permissions boundary {STACK}-boundary in AWS is not the text Forge ships, "
            "so Forge does not count this stack as verified.")

    # Setup in another account refuses before any AWS call while the record names the first one.
    toml = client / "forge.toml"
    toml.write_text(toml.read_text("utf-8").replace(f"{ACCOUNT}/{REGION}", f"999999999999/{REGION}"), "utf-8")
    clear_aws_calls(repo.bin)
    refused(setup(*FIRST), f"This repo's AWS runners are still in account {ACCOUNT} ({REGION}), so setup in "
            f"999999999999 ({REGION}) would leave them running.",
            "Next: set aws_account back, then run forge lanes --runners off.")
    assert aws_calls(repo.bin) == []

    # With aws_spend_stop set, the budget gets one automatic action that attaches a deny policy for
    # new machines to the timer's role, run by a Budgets role inside the boundary.
    toml.write_text("aws_spend_stop = 100\n" + toml.read_text("utf-8").replace(
        f"999999999999/{REGION}", f"{ACCOUNT}/{REGION}"), "utf-8")
    record.unlink()
    set_aws_state(repo.bin, {"region": REGION, "identity": IDENTITY})
    stopped = setup(*FIRST)
    assert stopped.returncode == 0, stopped.stderr
    assert "Budget email at $50 a month to owner@example.com. Spend stop: $100 a month." in stopped.stdout
    stack = aws_state(repo.bin)["stacks"][STACK]
    assert stack["params"]["SpendStop"] == "100"
    assert {"StopPolicy", "BudgetsRole", "SpendStopAction"} <= set(stack["resources"])
    action = stack["template"]["Resources"]["SpendStopAction"]["Properties"]
    assert (action["ActionType"], action["ApprovalModel"], action["NotificationType"], action["ActionThreshold"]) == (
        "APPLY_IAM_POLICY", "AUTOMATIC", "ACTUAL", {"Type": "ABSOLUTE_VALUE", "Value": {"Ref": "SpendStop"}})
    assert action["Definition"] == {"IamActionDefinition": {"PolicyArn": {"Ref": "StopPolicy"}, "Roles": [{"Ref": "TimerRole"}]}}
    deny = aws_state(repo.bin)["policies"][f"arn:aws:iam::{ACCOUNT}:policy/{STACK}-stop"]
    assert deny["Statement"] == [{"Effect": "Deny", "Action": "ec2:RunInstances", "Resource": "*"}]
