"""Fake `aws` CLI for tests: records every call and answers from a JSON state file.

It plays CloudFormation and IAM only as far as Forge reads them: create-stack keeps the
parameters and the resources whose conditions hold, renders each managed policy's text and
each role's boundary, describe-stacks and wait follow a stack's status, and
simulate-custom-policy evaluates the policy it is given (actions, resources, the String/Arn
condition operators and explicit deny). SSM and Service Quotas answer only the names Forge needs."""
from __future__ import annotations

import json
import stat
import sys
from pathlib import Path
from typing import Any

AWS_SCRIPT = r"""#!@PYTHON@
import fnmatch, json, pathlib, re, sys, uuid

here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with (here / "aws-calls.jsonl").open("a", encoding="utf-8") as out:
    out.write(json.dumps(args) + "\n")

state_path = here / "aws-state.json"
state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
extra = state.get("extra", {})


def save():
    state_path.write_text(json.dumps(state), encoding="utf-8")


def reply(data, code=0):
    sys.stdout.write(json.dumps({**data, **extra}) + "\n")
    sys.exit(code)


def fail(message, code=254):
    sys.stderr.write(message + "\n")
    sys.exit(code)


def opt(name, default=None):
    return args[args.index(name) + 1] if name in args else default


if args == ["--version"]:
    sys.stdout.write(state.get("version", "aws-cli/2.17.0 Python/3.11.8") + "\n")
    sys.exit(state.get("version_exit", 0))

if args[:2] == ["sts", "get-caller-identity"]:
    if state.get("sts_exit", 0) != 0:
        fail(state.get("sts_stderr", "Unable to locate credentials"), state["sts_exit"])
    reply(state.get("identity", {"Account": "123456789012"}))

if args[:3] == ["configure", "get", "region"]:
    if state.get("region"):
        sys.stdout.write(state["region"] + "\n")
        sys.exit(0)
    sys.exit(1)

region = opt("--region", state.get("region", ""))
account = state.get("identity", {}).get("Account", "123456789012")
command = tuple(args[:2])
if error := state.get("errors", {}).get(" ".join(command)):
    fail(error)


def body():
    return json.loads(pathlib.Path(opt("--template-body").removeprefix("file://")).read_text(encoding="utf-8"))


def sub(node, values):
    # CloudFormation's Fn::Sub and Ref, as far as Forge's template uses them for policy text.
    if isinstance(node, dict) and set(node) == {"Fn::Sub"}:
        return re.sub(r"\$\{(!?)([\w:]+)\}",
                      lambda m: "${" + m[2] + "}" if m[1] else values.get(m[2], m[0]), node["Fn::Sub"])
    if isinstance(node, dict) and set(node) == {"Ref"} and node["Ref"] in values:
        return values[node["Ref"]]
    if isinstance(node, dict):
        return {key: sub(value, values) for key, value in node.items()}
    if isinstance(node, list):
        return [sub(value, values) for value in node]
    return node


def holds(cond, params):
    if "Fn::Not" in cond:
        return not holds(cond["Fn::Not"][0], params)
    left, right = (str(params[side["Ref"]]) if isinstance(side, dict) else str(side) for side in cond["Fn::Equals"])
    return left == right


def listed(value):
    return value if isinstance(value, list) else [value]


def decide(policy, action, resource, context):
    allowed = False
    for statement in listed(policy["Statement"]):
        if not any(fnmatch.fnmatchcase(action.lower(), p.lower()) for p in listed(statement.get("Action", []))):
            continue
        if not any(fnmatch.fnmatchcase(resource, p) for p in listed(statement.get("Resource", "*"))):
            continue
        met = True
        for operator, tests in statement.get("Condition", {}).items():
            for key, wanted in tests.items():
                have = context.get(key, [])
                like = operator.endswith("Like")
                hit = any(fnmatch.fnmatchcase(h, w) if like else h == w for h in have for w in listed(wanted))
                met = met and (not hit if "Not" in operator else hit)
        if met and statement["Effect"] == "Deny":
            return "explicitDeny"
        allowed = allowed or met
    return "allowed" if allowed else "implicitDeny"


stacks = state.setdefault("stacks", {})
name = opt("--stack-name")

if command == ("cloudformation", "validate-template"):
    reply({"Parameters": [{"ParameterKey": key} for key in body().get("Parameters", {})]})

if command == ("service-quotas", "get-service-quota"):
    if (opt("--service-code"), opt("--quota-code")) != ("ec2", "L-1216C47A"):
        fail("An error occurred (NoSuchResourceException) when calling the GetServiceQuota operation")
    reply({"Quota": {"QuotaCode": opt("--quota-code"), "Value": state.get("vcpus", 32.0)}})

if command == ("iam", "simulate-custom-policy"):
    policy = json.loads(json.loads(opt("--policy-input-list"))[0])
    context = {entry["ContextKeyName"]: entry["ContextKeyValues"]
               for entry in json.loads(opt("--context-entries", "[]"))}
    action, resource = opt("--action-names"), opt("--resource-arns")
    decision = state.get("decisions", {}).get(action) or decide(policy, action, resource, context)
    reply({"EvaluationResults": [{"EvalActionName": action, "EvalResourceName": resource,
                                  "EvalDecision": decision, **extra}]})

if command == ("ssm", "get-parameter"):
    if opt("--name") != "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id":
        fail("An error occurred (ParameterNotFound) when calling the GetParameter operation")
    reply({"Parameter": {"Name": opt("--name"), "Value": state.get("ami", "ami-0123456789abcdef0"), **extra}})

if command == ("ec2", "describe-images"):
    reply({"Images": [{"ImageId": opt("--image-ids"), "OwnerId": state.get("ami_owner", "099720109477"), **extra}]})

if command == ("cloudformation", "describe-stacks"):
    if name not in stacks:
        fail(f"An error occurred (ValidationError) when calling the DescribeStacks operation: Stack with id {name} does not exist")
    stack = stacks[name]
    reply({"Stacks": [{"StackName": name, "StackId": stack["id"], "StackStatus": stack.get("status", "CREATE_COMPLETE"),
                       "Parameters": [{"ParameterKey": k, "ParameterValue": v, **extra} for k, v in stack["params"].items()],
                       **extra}]})

if command == ("cloudformation", "create-stack"):
    if name in stacks:
        fail(f"An error occurred (AlreadyExistsException) when calling the CreateStack operation: Stack [{name}] already exists")
    template = body()
    params = {p["ParameterKey"]: p["ParameterValue"] for p in json.loads(opt("--parameters"))}
    params = {**{k: str(v.get("Default")) for k, v in template["Parameters"].items() if "Default" in v}, **params}
    conditions = {key: holds(cond, params) for key, cond in template.get("Conditions", {}).items()}
    resources = {key: res for key, res in template["Resources"].items() if conditions.get(res.get("Condition"), True)}
    values = {**params, "AWS::AccountId": account, "AWS::Region": region, "AWS::Partition": "aws", "AWS::StackName": name}
    policies = state.setdefault("policies", {})
    for key, res in resources.items():
        if res["Type"] == "AWS::IAM::ManagedPolicy":
            props = sub(res["Properties"], values)
            values[key] = f"arn:aws:iam::{account}:policy/{props['ManagedPolicyName']}"
            policies[values[key]] = props["PolicyDocument"]
    roles = state.setdefault("roles", {})
    for res in resources.values():
        if res["Type"] == "AWS::IAM::Role":
            props = sub(res["Properties"], values)
            roles[props["RoleName"]] = props.get("PermissionsBoundary")
    stacks[name] = {"params": params, "resources": sorted(resources), "tags": json.loads(opt("--tags", "[]")),
                    "capabilities": opt("--capabilities"), "template": template,
                    "id": f"arn:aws:cloudformation:{region}:{account}:stack/{name}/{uuid.uuid4()}",
                    **({"status": state["create_status"]} if "create_status" in state else {})}
    save()
    reply({"StackId": stacks[name]["id"]})

if command == ("cloudformation", "wait"):
    if name in stacks and stacks[name].get("status") == "CREATE_IN_PROGRESS":
        stacks[name]["status"] = "CREATE_COMPLETE"
        save()
    if name in stacks and stacks[name].get("status", "CREATE_COMPLETE") == "CREATE_COMPLETE":
        sys.exit(0)
    fail("Waiter StackCreateComplete failed: Waiter encountered a terminal failure state", 255)

if command == ("cloudformation", "describe-stack-events"):
    reply({"StackEvents": [{**event, **extra} for event in stacks[name].get("events", [])]})

if command == ("iam", "get-role"):
    role = opt("--role-name")
    boundary = state.get("role_boundaries", {}).get(role, state.get("roles", {}).get(role))
    reply({"Role": {"RoleName": role, **({"PermissionsBoundary": {"PermissionsBoundaryType": "Policy",
                                                                 "PermissionsBoundaryArn": boundary, **extra}}
                                         if boundary else {}), **extra}})

if command == ("iam", "get-policy"):
    if opt("--policy-arn") not in state.get("policies", {}):
        fail("An error occurred (NoSuchEntity) when calling the GetPolicy operation: policy not found")
    reply({"Policy": {"Arn": opt("--policy-arn"), "DefaultVersionId": "v1", **extra}})

if command == ("iam", "get-policy-version"):
    document = state.get("boundary_override") or state["policies"][opt("--policy-arn")]
    reply({"PolicyVersion": {"VersionId": opt("--version-id"), "Document": document, **extra}})

fail("fake aws: unexpected command: aws " + " ".join(args), 1)
"""


def aws_client(repo: Any, gh: Any, client: Path, account_region: str) -> Path:
    """A new client repo on runners = "aws" whose origin is the private GitHub repo acme/demo (ID 42),
    on a laptop with Node."""
    (repo.bin / "node").write_text("#!/bin/sh\necho v22.11.0\n", encoding="utf-8")
    (repo.bin / "node").chmod(0o755)
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", stdout="{}")
    gh.respond("api", "--method", "PUT", "repos/{owner}/{repo}/branches/main/protection", stdout="{}")
    gh.respond("api", "repos/acme/demo", stdout=json.dumps({"id": 42, "full_name": "acme/demo", "private": True}))
    origin = client.parent / f"{client.name}-origin.git"
    client.mkdir()
    repo.git("init", "-q", "--bare", str(origin))
    repo.git("init", "-q", "-b", "main", str(client))
    repo.git("remote", "add", "origin", str(origin), cwd=client)
    assert repo.forge("init", "--actions", "yes", cwd=client).returncode == 0
    repo.git("remote", "set-url", "origin", "https://github.com/acme/demo.git", cwd=client)
    toml = client / "forge.toml"
    toml.write_text(f'runners = "aws"\naws_account = "{account_region}"\n' + toml.read_text("utf-8"), "utf-8")
    return client


def install_fake_aws(bin_dir: Path, state: dict[str, Any] | None = None) -> Path:
    """Install a fake `aws` script in bin_dir and write its state file."""
    path = bin_dir / "aws"
    path.write_text(AWS_SCRIPT.replace("@PYTHON@", sys.executable), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    set_aws_state(bin_dir, state or {})
    return path


def aws_state(bin_dir: Path) -> dict[str, Any]:
    return json.loads((bin_dir / "aws-state.json").read_text(encoding="utf-8"))


def set_aws_state(bin_dir: Path, state: dict[str, Any]) -> None:
    (bin_dir / "aws-state.json").write_text(json.dumps(state), encoding="utf-8")


def aws_calls(bin_dir: Path) -> list[list[str]]:
    log = bin_dir / "aws-calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]


def clear_aws_calls(bin_dir: Path) -> None:
    (bin_dir / "aws-calls.jsonl").unlink(missing_ok=True)
