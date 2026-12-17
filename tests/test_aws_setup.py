"""FORGE-PROVIDER-1: setup in the right account makes the repo's AWS stack once, with the machine
limit, the pinned image, the permissions boundary, the budget email and the optional spend stop."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from aws_fakes import (aws_calls, aws_client, aws_state, clear_aws_calls, cross_budget, install_fake_aws,
                       set_aws_state)
from installed_release import uv_no_index_config

STORY = "FORGE-PROVIDER-1"
ROOT = Path(__file__).resolve().parents[1]
pytestmark = [pytest.mark.platform, pytest.mark.skipif(sys.platform == "win32", reason="AWS runner tests skip on Windows")]
ACCOUNT, REGION, STACK = "123456789012", "ap-south-1", "forge-runners-42"
IDENTITY = {"Account": ACCOUNT, "Arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/ForgeSetup/owner"}
BOUNDARY = f"arn:aws:iam::{ACCOUNT}:policy/{STACK}-boundary"
FIRST = ("--budget", "50", "--email", "owner@example.com")
UBUNTU = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
NODE = shutil.which("node")  # Captured before a test puts its stub node on PATH.
WRITES = ("cloudformation create-stack", "cloudformation update-stack", "lambda update-function-code",
          "budgets execute-budget-action")


def simulate(aws, policy, resource, context=()):
    """IAM's decision on ec2:RunInstances for one resource, from the fake aws's policy evaluator."""
    entries = [{"ContextKeyName": key, "ContextKeyValues": [value], "ContextKeyType": "string"} for key, value in context]
    done = subprocess.run([str(aws), "iam", "simulate-custom-policy", "--policy-input-list", json.dumps([json.dumps(policy)]),
                           "--action-names", "ec2:RunInstances", "--resource-arns", resource,
                           "--context-entries", json.dumps(entries)], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)["EvaluationResults"][0]["EvalDecision"]


def test_2_setup_makes_the_stack_once(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    aws = install_fake_aws(repo.bin, {"region": REGION, "identity": IDENTITY})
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
    # A protection that must override another allow needs IAM's explicit deny, and an answer
    # IAM does not give (an error, no decision) never counts as a deny.
    for decisions, detail in (({"iam:DeleteRolePermissionsBoundary": "implicitDeny"},
                               "iam:DeleteRolePermissionsBoundary on a Forge role: implicitDeny"),
                              ({"iam:CreatePolicyVersion": "AccessDenied"},
                               "iam:CreatePolicyVersion on the boundary outside CloudFormation: AccessDenied"),
                              ({"iam:SetDefaultPolicyVersion": "allowed"},
                               "iam:SetDefaultPolicyVersion on the boundary outside CloudFormation: allowed"),
                              ({"iam:TagRole": "allowed"},
                               "iam:TagRole on a Forge role without the boundary outside CloudFormation: allowed"),
                              ({"budgets:TagResource": "implicitDeny"},
                               "budgets:TagResource on this repo's budget: implicitDeny")):
        set_aws_state(repo.bin, {"region": REGION, "identity": IDENTITY, "decisions": decisions})
        refused(setup(*FIRST), f"its permissions boundary ({detail}).")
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
                 "Estimate: up to 2 machines at about $0.210 an hour each: a 3-hour batch costs about $1.26, "
                 "and a month with every place busy about $306. AWS can add other charges, and its cost data "
                 "comes some hours late.",
                 "Budget email at $50 a month to owner@example.com. Spend stop: none.",
                 "Open AWS's confirmation email to owner@example.com and choose its link while signed in to "
                 "this account; AWS sends no budget email until you do (the link expires in 12 hours).",
                 f"Made the AWS stack {STACK} in {ACCOUNT} ({REGION}).",
                 "AWS runners are not ready yet: this Forge release starts no machines, so keep test_runner unset."):
        assert line in made.stdout, made.stdout
    assert "verified" not in made.stdout
    # Every check ran before the one write, and the simulation used Forge's shipped policy.
    calls = aws_calls(repo.bin)
    kinds = [" ".join(call[:2]) for call in calls]
    assert kinds.index("cloudformation create-stack") > max(
        kinds.index(kind) for kind in ("cloudformation validate-template", "service-quotas get-service-quota",
                                       "iam simulate-custom-policy", "ssm get-parameter", "ec2 describe-images"))
    # The image and the quota come from the named lookups.
    [ssm] = [call for call in calls if call[:2] == ["ssm", "get-parameter"]]
    assert ssm[ssm.index("--name") + 1] == UBUNTU
    [quota] = [call for call in calls if call[:2] == ["service-quotas", "get-service-quota"]]
    assert (quota[quota.index("--service-code") + 1], quota[quota.index("--quota-code") + 1]) == ("ec2", "L-1216C47A")
    # The simulated setup policy is this repo's: it names repo 42 and reaches no other repo's resources.
    simulated = {call[call.index("--policy-input-list") + 1] for call in calls if call[:2] == ["iam", "simulate-custom-policy"]}
    [policy] = [json.loads(json.loads(text)[0]) for text in simulated]
    text = json.dumps(policy)
    assert "forge-runners-42" in text and "forge-runners-*" not in text and "REPO_ID" not in text and "forge-jit/*" not in text
    statements = {statement["Sid"]: statement for statement in policy["Statement"]}
    assert {"ec2:DescribeAccountAttributes", "logs:DescribeLogGroups"} <= set(statements["ReadOnlyCallsWithoutResources"]["Action"])
    assert "CreateAction" in json.dumps(statements["TagOnCreate"]["Condition"])
    assert not any("iam:UpdateAssumeRolePolicy" in json.dumps(statement) and "PermissionsBoundary" not in json.dumps(statement)
                   for statement in policy["Statement"])
    # IAM evaluated the shipped policy for each protected change in both places it can come from:
    # a direct call (refused) and CloudFormation acting for this stack (allowed), including a
    # change to a role that has no boundary; and for the tags the stack puts on its budget.
    asked = {(call[call.index("--action-names") + 1], "aws:CalledVia" in (call[call.index("--context-entries") + 1] if "--context-entries" in call else ""))
             for call in calls if call[:2] == ["iam", "simulate-custom-policy"]}
    for action in ("iam:CreatePolicyVersion", "iam:SetDefaultPolicyVersion", "iam:DeletePolicyVersion",
                   "iam:TagRole", "iam:UntagRole", "iam:DeleteRole", "iam:AddRoleToInstanceProfile"):
        assert {(action, False), (action, True)} <= asked, action
    assert ("budgets:TagResource", False) in asked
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
    # The machine limit, the pinned image and the budget email reach the resources that use them.
    assert machine["ImageId"] == {"Ref": "ImageId"}
    assert resources["Timer"]["Properties"]["Environment"]["Variables"]["MACHINE_LIMIT"] == {"Ref": "MachineLimit"}
    budget = resources["Budget"]["Properties"]
    assert budget["Budget"]["BudgetLimit"] == {"Amount": {"Ref": "BudgetAmount"}, "Unit": "USD"}
    [notice] = budget["NotificationsWithSubscribers"]
    assert notice["Notification"]["NotificationType"] == "ACTUAL"
    assert notice["Subscribers"] == [{"SubscriptionType": "EMAIL", "Address": {"Ref": "BudgetEmail"}}]
    # The timer and the boundary launch only the approved machine type, tagged with this stack.
    timer = resources["TimerRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    boundary = resources["Boundary"]["Properties"]["PolicyDocument"]["Statement"]
    for grants in (timer, boundary):
        [launch] = [g for g in grants if g["Action"] == "ec2:RunInstances" and "instance/*" in json.dumps(g["Resource"])]
        assert launch["Condition"]["StringEquals"]["ec2:InstanceType"] == "m7i.xlarge"
        assert launch["Condition"]["StringEquals"]["aws:RequestTag/forge-stack"] == {"Fn::Sub": "forge-runners-${RepoId}"}
        assert "instance/*" not in json.dumps([g["Resource"] for g in grants if g["Action"] == "ec2:RunInstances" and g is not launch])
    # The boundary in AWS keeps a launch inside this stack even if a role's own policy is wider:
    # only through a launch template, and only with this stack's tagged subnet, security group and
    # launch template.
    deployed = aws_state(repo.bin)["policies"][BOUNDARY]
    machine_ok = [("ec2:InstanceType", "m7i.xlarge"), ("aws:RequestTag/forge-stack", STACK)]
    part = f"arn:aws:ec2:{REGION}:{ACCOUNT}"
    assert simulate(aws, deployed, f"{part}:instance/i-1", machine_ok) == "implicitDeny"
    assert simulate(aws, deployed, f"{part}:instance/i-1", [*machine_ok, ("ec2:LaunchTemplate", f"{part}:launch-template/lt-1")]) == "allowed"
    for kind in ("subnet", "security-group", "launch-template"):
        assert simulate(aws, deployed, f"{part}:{kind}/other") == "implicitDeny", kind
        assert simulate(aws, deployed, f"{part}:{kind}/other", [("aws:ResourceTag/forge-stack", "forge-runners-7")]) == "implicitDeny", kind
        assert simulate(aws, deployed, f"{part}:{kind}/ours", [("aws:ResourceTag/forge-stack", STACK)]) == "allowed", kind

    # The price comes from AWS Pricing in us-east-1 for this region's Linux On-Demand shared machine;
    # Forge adds the public address and the disk ($0.2016 + $0.005 + 30 GiB of gp3).
    [price] = [call for call in calls if call[:2] == ["pricing", "get-products"]]
    assert price[price.index("--region") + 1] == "us-east-1"
    for field in ("instanceType,Value=m7i.xlarge", f"regionCode,Value={REGION}", "operatingSystem,Value=Linux",
                  "tenancy,Value=Shared", "preInstalledSw,Value=NA", "capacitystatus,Value=Used"):
        assert f"Type=TERM_MATCH,Field={field}" in price, field
    # Both functions get Forge's packaged code after the stack is made, and each answers through
    # index.handler. Signed intake now rejects unsigned URL events with 401.
    uploads = [call[call.index("--function-name") + 1] for call in calls if call[:2] == ["lambda", "update-function-code"]]
    assert sorted(uploads) == [f"{STACK}-timer", f"{STACK}-webhook"]
    assert kinds.index("lambda update-function-code") > kinds.index("cloudformation create-stack")
    assert NODE, "The packaged handlers need Node.js"
    for function, answer in ((f"{STACK}-webhook", {"statusCode": 401}),
                             (f"{STACK}-timer", {"started": 0})):
        unpacked = tmp_path / function
        with zipfile.ZipFile(repo.bin / f"{function}.zip") as packed:
            packed.extractall(unpacked)
        ran = subprocess.run([NODE, "-e", "require('./index.js').handler({requestContext: {}, "
                              "action: 'verify-installation'}).then(r => console.log(JSON.stringify(r)))"],
                             cwd=unpacked, capture_output=True, text=True, timeout=60)
        assert json.loads(ran.stdout) == answer, ran.stderr
    first_params = stack["params"]

    # Status and turn-off name the stack instead of saying that nothing exists.
    for action in ("status", "off"):
        named = repo.forge("lanes", "--runners", action, cwd=client)
        assert named.returncode == 0 and f"This repo's AWS stack {STACK} is in {ACCOUNT} ({REGION})." in named.stdout
        assert "delete-stack" not in named.stdout

    # A second setup, from this clone or a second clone, makes no second stack and, with nothing
    # changed, writes nothing: the zip it builds in another folder has the same hash. When the price
    # lookup fails, setup estimates with $0.198 an hour and says so.
    second = tmp_path / "second"
    shutil.copytree(client, second)
    (second / ".git/forge/aws-stack.json").unlink()
    set_aws_state(repo.bin, {**aws_state(repo.bin), "errors": {"pricing get-products": "AccessDeniedException"}})
    clear_aws_calls(repo.bin)
    for cwd in (client, second):
        again = setup(cwd=cwd)
        assert again.returncode == 0, again.stderr
        assert f"The AWS stack {STACK} is already in {ACCOUNT} ({REGION}), so setup made no second one." in again.stdout
        for line in ("Forge could not look up the AWS price (AccessDeniedException), so it uses about $0.198 an hour.",
                     "Estimate: up to 2 machines at about $0.198 an hour each: a 3-hour batch costs about $1.19, "
                     "and a month with every place busy about $289."):
            assert line in again.stdout, again.stdout
    assert not [call for call in aws_calls(repo.bin) if " ".join(call[:2]) in WRITES]
    # The clone that found the stack remembers where it is.
    assert json.loads((second / ".git/forge/aws-stack.json").read_text("utf-8")) == {
        "account": ACCOUNT, "region": REGION, "stack": STACK}

    def updates():
        return [call for call in aws_calls(repo.bin) if call[:2] == ["cloudformation", "update-stack"]]

    # A new limit updates the stack and keeps the image pinned at the first setup, even when
    # Canonical has a newer one; the quota is checked for the new limit first.
    set_aws_state(repo.bin, {**aws_state(repo.bin), "errors": {}, "ami": "ami-0fedcba9876543210"})
    clear_aws_calls(repo.bin)
    bigger = setup("--max-machines", "3")
    assert bigger.returncode == 0, bigger.stderr
    assert f"Updated the AWS stack {STACK} in {ACCOUNT} ({REGION})." in bigger.stdout
    assert "Estimate: up to 3 machines" in bigger.stdout
    assert aws_state(repo.bin)["stacks"][STACK]["params"] == {**first_params, "MachineLimit": "3"}
    kinds = [" ".join(call[:2]) for call in aws_calls(repo.bin)]
    assert "ssm get-parameter" not in kinds and "lambda update-function-code" not in kinds
    assert kinds.index("service-quotas get-service-quota") < kinds.index("cloudformation update-stack")
    assert ["cloudformation", "wait", "stack-update-complete", "--stack-name", STACK] in [c[:5] for c in aws_calls(repo.bin)]

    # A stack made from an older template is updated to the shipped one, with the same settings. The
    # update sends no stack tags: CloudFormation would copy them onto every resource, which the setup
    # policy allows only at creation, and the sponsor's own tags on the stack stay.
    saved = aws_state(repo.bin)
    saved["stacks"][STACK]["template"]["Resources"]["Timer"]["Properties"]["Timeout"] = 30
    saved["stacks"][STACK]["tags"].append({"Key": "cost-centre", "Value": "ops"})
    set_aws_state(repo.bin, saved)
    clear_aws_calls(repo.bin)
    assert setup().returncode == 0
    [update] = updates()
    assert "--tags" not in update
    assert {"Key": "cost-centre", "Value": "ops"} in aws_state(repo.bin)["stacks"][STACK]["tags"]
    assert aws_state(repo.bin)["stacks"][STACK]["params"] == {**first_params, "MachineLimit": "3"}
    clear_aws_calls(repo.bin)
    assert setup().returncode == 0 and updates() == []

    # AWS cannot change the budget's email through the stack, so a new --email is refused before any write.
    clear_aws_calls(repo.bin)
    refused(setup("--email", "new@example.com"),
            f"AWS cannot change the email of the budget {STACK} through its stack, so setup keeps owner@example.com.",
            "Next: run forge lanes --runners setup without --email")
    assert not [call for call in aws_calls(repo.bin) if " ".join(call[:2]) in WRITES]

    # Changed code is uploaded; an upload that fails part way is finished by the next setup.
    saved = aws_state(repo.bin)
    saved["code"] = {f"{STACK}-webhook": "older", f"{STACK}-timer": "older"}
    set_aws_state(repo.bin, {**saved, "upload_fail": f"{STACK}-timer"})
    clear_aws_calls(repo.bin)
    refused(setup(), f"Forge could not check or upload its code for {STACK}-timer",
            "Next: run forge lanes --runners setup again")
    set_aws_state(repo.bin, {**aws_state(repo.bin), "upload_fail": ""})

    def uploaded():
        return [call[call.index("--function-name") + 1] for call in aws_calls(repo.bin)
                if call[:2] == ["lambda", "update-function-code"]]

    clear_aws_calls(repo.bin)
    retried = setup()
    assert retried.returncode == 0, retried.stderr
    assert uploaded() == [f"{STACK}-timer"]
    assert ["lambda", "wait", "function-updated-v2", "--function-name", f"{STACK}-timer"] in [c[:5] for c in aws_calls(repo.bin)]
    # A lookup that fails uploads nothing. Code with the right hash whose update is still running is
    # waited for, and an update that failed is uploaded again.
    set_aws_state(repo.bin, {**aws_state(repo.bin), "errors": {"lambda get-function": "An error occurred (TooManyRequestsException)"}})
    clear_aws_calls(repo.bin)
    refused(setup(), f"Forge could not check or upload its code for {STACK}-webhook: An error occurred (TooManyRequestsException).")
    assert uploaded() == []
    for status, uploads in (("InProgress", []), ("Failed", [f"{STACK}-timer"])):
        set_aws_state(repo.bin, {**aws_state(repo.bin), "errors": {}, "update_status": {f"{STACK}-timer": status}})
        clear_aws_calls(repo.bin)
        assert setup().returncode == 0, status
        assert uploaded() == uploads, status
        assert ["lambda", "wait", "function-updated-v2", "--function-name", f"{STACK}-timer"] in [c[:5] for c in aws_calls(repo.bin)]
        assert aws_state(repo.bin)["update_status"][f"{STACK}-timer"] == "Successful"

    # A stack already marked as serving AWS boxes keeps that use when runner setup changes the limit.
    saved = aws_state(repo.bin)
    saved["stacks"][STACK]["params"]["BoxesEnabled"] = "true"
    set_aws_state(repo.bin, saved)
    clear_aws_calls(repo.bin)
    assert setup("--max-machines", "4").returncode == 0
    assert aws_state(repo.bin)["stacks"][STACK]["params"] == {
        **first_params, "MachineLimit": "4", "BoxesEnabled": "true", "RunnersEnabled": "true"}
    assert len(updates()) == 1 and len(creates()) == 0

    # A substituted image without the approved owner must stop setup before a stack update.
    saved = aws_state(repo.bin)
    changed_image = aws_state(repo.bin)
    changed_image["stacks"][STACK]["params"]["ImageId"] = "ami-aaaaaaaaaaaaaaaaa"
    set_aws_state(repo.bin, {**changed_image, "ami_owner": "123456789012"})
    clear_aws_calls(repo.bin)
    refused(setup("--max-machines", "3"), "ami-aaaaaaaaaaaaaaaaa belongs to 123456789012, not Canonical")
    assert updates() == []
    # Canonical also publishes images for machines with a different processor.
    set_aws_state(repo.bin, {**changed_image,
                            "ami_name": "ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-arm64-server-20261201"})
    refused(setup("--max-machines", "3"), "ami-aaaaaaaaaaaaaaaaa is not Canonical's Ubuntu 24.04 x86-64 server image")
    assert updates() == []
    set_aws_state(repo.bin, saved)

    # A role that AWS shows with another boundary, or none, is not verified.
    saved = aws_state(repo.bin)
    set_aws_state(repo.bin, {**saved, "role_boundaries": {f"{STACK}-timer": None}})
    refused(setup(), f"The role {STACK}-timer in AWS does not carry the permissions boundary {STACK}-boundary, "
            "so Forge does not count this stack as verified.")
    set_aws_state(repo.bin, saved)

    # A boundary whose text in AWS differs from the shipped text is not verified.
    set_aws_state(repo.bin, {**aws_state(repo.bin), "boundary_override": {
        "Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]}})
    refused(setup(), f"The permissions boundary {STACK}-boundary in AWS is not the text Forge ships, "
            "so Forge does not count this stack as verified.")

    # A stack that is still being made is waited for; a stack that rolled back names the resource
    # that failed and how to start again.
    saved = aws_state(repo.bin)
    del saved["boundary_override"]
    saved["stacks"][STACK]["status"] = "CREATE_IN_PROGRESS"
    set_aws_state(repo.bin, saved)
    clear_aws_calls(repo.bin)
    waited = setup()
    assert waited.returncode == 0, waited.stderr
    assert ["cloudformation", "wait", "stack-create-complete", "--stack-name", STACK] in [c[:5] for c in aws_calls(repo.bin)]
    assert creates() == []
    saved = aws_state(repo.bin)
    stack_id = saved["stacks"][STACK]["id"]
    saved["stacks"][STACK]["status"] = "ROLLBACK_COMPLETE"
    saved["stacks"][STACK]["events"] = [
        {"LogicalResourceId": STACK, "ResourceStatus": "ROLLBACK_COMPLETE"},
        {"LogicalResourceId": "Subnet", "ResourceStatus": "CREATE_FAILED", "ResourceStatusReason": "Resource creation cancelled"},
        {"LogicalResourceId": "Vpc", "ResourceStatus": "CREATE_FAILED", "ResourceStatusReason": "not authorized to perform: ec2:CreateVpc"}]
    set_aws_state(repo.bin, saved)
    refused(setup(), f"AWS could not make the stack {STACK} (ROLLBACK_COMPLETE): Vpc failed: not authorized to perform: ec2:CreateVpc.",
            f"Next: fix that cause, remove the rolled-back stack (it holds no resources) with aws cloudformation "
            f"delete-stack --stack-name {stack_id} --region {REGION}, then run forge lanes --runners setup again")
    saved["stacks"][STACK]["status"] = "CREATE_COMPLETE"
    set_aws_state(repo.bin, saved)

    # A first create that rolls back names that exact stack, with its account, region and ID, so the
    # removal step cannot reach a stack of the same name that another sign-in sees.
    record.unlink()
    set_aws_state(repo.bin, {"region": REGION, "identity": IDENTITY, "create_status": "ROLLBACK_COMPLETE"})
    failed = setup(*FIRST)
    stack_id = aws_state(repo.bin)["stacks"][STACK]["id"]
    assert stack_id.startswith(f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{STACK}/")
    refused(failed, f"AWS could not make the stack {STACK} (ROLLBACK_COMPLETE)",
            f"delete-stack --stack-name {stack_id} --region {REGION}, then")

    # Setup in another account, or in another region of the same account, refuses before any AWS call
    # while the record names the first one.
    toml = client / "forge.toml"
    original = toml.read_text("utf-8")
    for account, region in (("999999999999", REGION), (ACCOUNT, "eu-west-1")):
        toml.write_text(original.replace(f"{ACCOUNT}/{REGION}", f"{account}/{region}"), "utf-8")
        clear_aws_calls(repo.bin)
        refused(setup(*FIRST), f"This repo's AWS runners are still in account {ACCOUNT} ({REGION}), so setup in "
                f"{account} ({region}) would leave them running.",
                "Next: set aws_account back, then run forge lanes --runners off.")
        assert aws_calls(repo.bin) == []
    # Only a clone that made or found the stack has that record, so the guide tells the owner to turn
    # runners off before changing aws_account: setup from a fresh clone cannot see the old stack.
    for rel in (".claude/skills/forge/settings-reference.md", ".codex/skills/forge/settings-reference.md"):
        assert ("Before a settings fix changes `aws_account`, run `forge lanes --runners off` in the old account"
                in (client / rel).read_text("utf-8")), rel

    # With aws_spend_stop set, the budget gets one automatic action that attaches a deny policy for
    # new machines to the timer's role, run by a Budgets role inside the boundary.
    toml.write_text("aws_spend_stop = 100\n" + original, "utf-8")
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
    stop_arn = f"arn:aws:iam::{ACCOUNT}:policy/{STACK}-stop"
    deny = aws_state(repo.bin)["policies"][stop_arn]
    assert deny["Statement"] == [{"Effect": "Deny", "Action": "ec2:RunInstances", "Resource": "*"}]

    def stop_at(amount):
        text = re.sub(r"^aws_spend_stop = .*\n", "", toml.read_text("utf-8"), flags=re.M)
        toml.write_text((f"aws_spend_stop = {amount}\n" if amount else "") + text, "utf-8")
        clear_aws_calls(repo.bin)
        done = setup()
        assert done.returncode == 0, done.stderr
        return done, [" ".join(call[:2]) + (f" {call[call.index('--execution-type') + 1]}" if "--execution-type" in call else "")
                      for call in aws_calls(repo.bin)]

    def blocked():
        return aws_state(repo.bin).get("attached", {}).get(f"{STACK}-timer", [])

    def executed(kinds, step):
        return [index for index, kind in enumerate(kinds) if kind == f"budgets execute-budget-action {step}"]

    # IT ops' own action on the same budget reuses Forge's stop policy for another role, has already run
    # and is listed first. It is not the stack's action, so setup never reverses or resets it.
    saved = aws_state(repo.bin)
    saved["actions"] = {"it-guard": {"ActionId": "it-guard", "BudgetName": STACK, "Status": "EXECUTION_SUCCESS", "Definition": {
        "IamActionDefinition": {"PolicyArn": stop_arn, "Roles": ["it-role"]}}}, **saved["actions"]}
    saved.setdefault("attached", {})["it-role"] = [stop_arn]
    set_aws_state(repo.bin, saved)

    # A stop that never ran needs no reversal: a raise only moves the amount, and setup reads the action
    # after the update.
    done, kinds = stop_at(150)
    assert not [kind for kind in kinds if kind.startswith("budgets execute-budget-action")]
    assert aws_state(repo.bin)["stacks"][STACK]["params"]["SpendStop"] == "150"
    assert "New machines can start again: AWS shows the spend stop's action as STANDBY." in done.stdout
    assert len(kinds) - 1 - kinds[::-1].index("budgets describe-budget-action") > kinds.index("cloudformation update-stack")
    # AWS Budgets blocks new machines at the actual cost of the stop.
    cross_budget(repo.bin, 140)
    assert blocked() == []
    cross_budget(repo.bin, 160)
    assert blocked() == [stop_arn]
    # A raise reverses the action (which detaches the deny policy), waits for AWS to finish, resets it
    # and updates the amount. AWS still sees the old amount during the update and runs the action
    # again, so after the update setup reverses and resets it once more, now at the new amount, and
    # says starts are restored only when AWS shows the action back in STANDBY.
    done, kinds = stop_at(200)
    update = kinds.index("cloudformation update-stack")
    [first_reverse, second_reverse], [first_reset, second_reset] = (
        executed(kinds, "REVERSE_BUDGET_ACTION"), executed(kinds, "RESET_BUDGET_ACTION"))
    assert first_reverse < first_reset < update < second_reverse < second_reset
    assert "New machines can start again: AWS shows the spend stop's action as STANDBY." in done.stdout
    assert blocked() == [] and aws_state(repo.bin)["stacks"][STACK]["params"]["SpendStop"] == "200"
    # The block applies again when the cost crosses the new, higher amount.
    cross_budget(repo.bin, 190)
    assert blocked() == []
    cross_budget(repo.bin, 210)
    assert blocked() == [stop_arn]
    # An action that AWS cannot reset is not reported as restored, and the amount stays.
    set_aws_state(repo.bin, {**aws_state(repo.bin), "reset_fails": True})
    toml.write_text(toml.read_text("utf-8").replace("aws_spend_stop = 200", "aws_spend_stop = 300"), "utf-8")
    stuck = setup()
    refused(stuck, "AWS shows the spend stop's action as REVERSE_SUCCESS, not STANDBY, so new machines may still not start.")
    assert "can start again" not in stuck.stdout
    assert aws_state(repo.bin)["stacks"][STACK]["params"]["SpendStop"] == "200"
    # The next setup finishes the reset.
    set_aws_state(repo.bin, {**aws_state(repo.bin), "reset_fails": False})
    done, kinds = stop_at(300)
    assert "New machines can start again" in done.stdout and aws_state(repo.bin)["stacks"][STACK]["params"]["SpendStop"] == "300"
    # AWS Budgets sees a cost late and runs the action at the old amount during the next raise; that setup
    # stops after the update, between the reverse and the reset. The next setup, with nothing to update,
    # finishes the reset, and the block applies when the cost crosses the new amount.
    set_aws_state(repo.bin, {**aws_state(repo.bin), "cost": 310, "reset_fails": True})
    toml.write_text(toml.read_text("utf-8").replace("aws_spend_stop = 300", "aws_spend_stop = 400"), "utf-8")
    refused(setup(), "AWS shows the spend stop's action as REVERSE_SUCCESS, not STANDBY")
    assert aws_state(repo.bin)["stacks"][STACK]["params"]["SpendStop"] == "400" and blocked() == []
    set_aws_state(repo.bin, {**aws_state(repo.bin), "reset_fails": False})
    done, kinds = stop_at(400)
    assert "cloudformation update-stack" not in kinds and executed(kinds, "RESET_BUDGET_ACTION")
    assert "New machines can start again: AWS shows the spend stop's action as STANDBY." in done.stdout
    cross_budget(repo.bin, 410)
    assert blocked() == [stop_arn]
    # A raise to an amount the actual spend has already reached keeps the block. Setup reads the budget's
    # actual spend before it lifts anything, and lifts nothing when it cannot read it.
    set_aws_state(repo.bin, {**aws_state(repo.bin), "errors": {"budgets describe-budget": "AccessDeniedException"}})
    toml.write_text(toml.read_text("utf-8").replace("aws_spend_stop = 400", "aws_spend_stop = 405"), "utf-8")
    refused(setup(), f"Forge could not read the actual spend of the budget {STACK}, so it keeps the spend stop's "
            "block: AccessDeniedException.")
    assert blocked() == [stop_arn] and aws_state(repo.bin)["stacks"][STACK]["params"]["SpendStop"] == "400"
    set_aws_state(repo.bin, {**aws_state(repo.bin), "errors": {}})
    done, kinds = stop_at(405)
    assert not executed(kinds, "REVERSE_BUDGET_ACTION") and blocked() == [stop_arn]
    assert aws_state(repo.bin)["stacks"][STACK]["params"]["SpendStop"] == "405"
    assert ("New machines stay blocked: AWS's actual spend this month has already reached the spend stop of $405."
            in done.stdout) and "can start again" not in done.stdout
    # Removing a stop that has run lifts the block before the stack deletes the action and its policy.
    # It reverses the action and does not reset it, so AWS cannot run it again before the deletion.
    cross_budget(repo.bin, 310)
    assert blocked() == [stop_arn]
    toml.write_text(re.sub(r"^aws_spend_stop = .*\n", "", toml.read_text("utf-8"), flags=re.M), "utf-8")
    clear_aws_calls(repo.bin)
    refused(setup(), "StopPolicy failed: Cannot delete a policy attached to entities.")
    calls = aws_calls(repo.bin)
    reversals = [index for index, call in enumerate(calls) if "REVERSE_BUDGET_ACTION" in call]
    update = next(index for index, call in enumerate(calls) if call[:2] == ["cloudformation", "update-stack"])
    assert len(reversals) == 1 and reversals[0] < update
    assert not any("RESET_BUDGET_ACTION" in call for call in calls)
    saved = aws_state(repo.bin)
    assert blocked() == [] and saved["attached"]["it-role"] == [stop_arn]
    assert saved["stacks"][STACK]["params"]["SpendStop"] == "405"
    # IT detaches its policy before Forge retries the removal.
    del saved["attached"]["it-role"]
    set_aws_state(repo.bin, saved)
    done, kinds = stop_at(None)
    assert not executed(kinds, "RESET_BUDGET_ACTION")
    assert "New machines can start again: AWS shows no spend stop on the budget." in done.stdout
    assert "Spend stop: none." in done.stdout
    stack = aws_state(repo.bin)["stacks"][STACK]
    assert stack["params"]["SpendStop"] == "0" and blocked() == []
    assert not {"StopPolicy", "BudgetsRole", "SpendStopAction"} & set(stack["resources"])
    assert aws_state(repo.bin)["actions"]["it-guard"]["Status"] == "EXECUTION_SUCCESS"
    _aws_installed_companion_runs_all_runner_commands(repo, gh, tmp_path, monkeypatch)


def _aws_installed_companion_runs_all_runner_commands(repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    install_fake_aws(repo.bin, {"region": REGION, "identity": IDENTITY})
    client = aws_client(repo, gh, tmp_path / "installed-client", f"{ACCOUNT}/{REGION}")
    clear_aws_calls(repo.bin)

    wheels = tmp_path / "wheels"
    wheels.mkdir()
    for source in (ROOT, ROOT / "companions/aws"):
        subprocess.run(["uv", "build", "--wheel", "--out-dir", str(wheels)], cwd=source,
                       check=True, capture_output=True, timeout=120)
    [core] = wheels.glob("symphony_forge-[0-9]*.whl")
    [aws_wheel] = wheels.glob("symphony_forge_aws-*.whl")
    with zipfile.ZipFile(core) as archive:
        core_files = archive.namelist()
        assert "forge/box.py" in core_files
        assert "forge/aws.py" not in core_files
        assert "forge/adapters/aws.py" not in core_files
        assert "forge/adapters/aws_install.py" not in core_files
        github_app = archive.read("forge/templates/github_app.mjs")
    with zipfile.ZipFile(aws_wheel) as archive:
        aws_files = archive.namelist()
        assert "symphony_forge_aws/aws.py" in aws_files
        assert "symphony_forge_aws/aws_install.py" in aws_files
        assert "symphony_forge_aws/templates/aws/stack.yml" in aws_files
        assert "symphony_forge_aws/templates/aws/forge-setup-policy.json" in aws_files
        assert "symphony_forge_aws/templates/aws/github_app.mjs" not in aws_files

    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, timeout=120)
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    subprocess.run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", str(core)],
                   check=True, capture_output=True, timeout=120)
    executable = scripts / ("forge.exe" if os.name == "nt" else "forge")
    monkeypatch.setenv("PATH", os.pathsep.join([str(scripts), str(repo.bin), os.environ["PATH"]]))
    data = tmp_path / "xdg-data"
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    monkeypatch.setenv("UV_CONFIG_FILE", uv_no_index_config(tmp_path))
    monkeypatch.setenv("UV_NO_CACHE", "1")
    monkeypatch.delenv("UV_FIND_LINKS", raising=False)

    def run(*args):
        return subprocess.run([str(executable), *args], cwd=client, capture_output=True, text=True,
                              encoding="utf-8", timeout=240)

    settings = client / "forge.toml"
    configured = settings.read_text(encoding="utf-8")
    core_only = configured.replace('runners = "aws"\n', 'boxes = "ssh"\n')
    settings.write_text(core_only, encoding="utf-8")
    off = run("lanes", "--runners", "status")
    assert off.returncode != 0 and 'runners = "off"' in off.stderr
    ssh = run("lanes", "--box", "setup")
    assert ssh.returncode != 0 and "Name your machine" in ssh.stderr
    settings.write_text('aws_runners = true\n' + core_only, encoding="utf-8")
    retired = run("lanes", "--runners", "status")
    assert retired.returncode != 0 and "remove aws_runners" in retired.stderr
    assert not (data / "forge/companions").exists()
    settings.write_text(configured, encoding="utf-8")

    missing = run("lanes", "--runners", "setup", *FIRST)
    assert missing.returncode != 0
    assert "Forge could not load symphony-forge-aws==" in missing.stderr
    assert "Check that uv can reach a package index with this version" in missing.stderr
    assert aws_calls(repo.bin) == []
    assert not (client / ".git/forge/aws-stack.json").exists()

    monkeypatch.setenv("UV_FIND_LINKS", str(wheels))
    set_aws_state(repo.bin, {"region": REGION, "identity": IDENTITY,
                             "decisions": {"iam:CreateRole": "allowed"}})
    setup_policy = run("lanes", "--runners", "setup", *FIRST)
    assert setup_policy.returncode != 0
    target = data / "forge/companions/aws" / aws_wheel.name.split("-")[1]
    policy = (target / "symphony_forge_aws/templates/aws/forge-setup-policy.json").resolve()
    assert str(policy) in setup_policy.stderr
    assert not [call for call in aws_calls(repo.bin) if " ".join(call[:2]) in WRITES]
    assert not (client / ".git/forge/aws-stack.json").exists()

    set_aws_state(repo.bin, {"region": REGION, "identity": IDENTITY})
    clear_aws_calls(repo.bin)
    monkeypatch.delenv("UV_FIND_LINKS")
    made = run("lanes", "--runners", "setup", *FIRST)
    assert made.returncode == 0, made.stderr
    assert (target / "symphony_forge_aws/aws.py").is_file()
    assert (target / "symphony_forge_aws/templates/aws/stack.yml").is_file()
    assert f"Made the AWS stack {STACK} in {ACCOUNT} ({REGION})." in made.stdout
    assert any(call[:2] == ["cloudformation", "create-stack"] for call in aws_calls(repo.bin))
    with zipfile.ZipFile(repo.bin / f"{STACK}-webhook.zip") as packaged:
        assert packaged.read("github_app.mjs") == github_app

    for action in ("status", "off"):
        done = run("lanes", "--runners", action)
        assert done.returncode == 0, done.stderr
        assert f"This repo's AWS stack {STACK} is in {ACCOUNT} ({REGION})." in done.stdout
