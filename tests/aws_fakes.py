"""Fake `aws` CLI for tests: records every call and answers from a JSON state file.

It plays CloudFormation and IAM only as far as Forge reads them: create-stack keeps the
parameters and the resources whose conditions hold, renders each managed policy's text and
each role's boundary, update-stack renders them again, describe-stacks and wait follow a stack's
status, describe-stacks gives the one output Forge reads (the spend-stop action's ID), get-template
gives back the template as the AWS CLI does (already read as JSON), an update without --tags keeps
the stack's tags, and simulate-custom-policy evaluates the policy it is given (actions, resources,
the String/Arn condition operators and explicit deny). Lambda keeps each function's code hash, its
last update's state and the last zip uploaded. Budgets keeps each action by its ID; a reverse or
reset is in progress until the next describe-budget-action, cross_budget plays AWS Budgets seeing an
actual cost, describe-budget reports the last cost as the actual spend, and AWS Budgets checks that
cost again, at the old amount, while an update is in progress. SSM, Pricing and Service Quotas
answer only the names Forge needs."""
from __future__ import annotations

import json
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

AWS_SCRIPT = r"""#!@PYTHON@
import base64, fnmatch, hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile, uuid, zipfile

here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
if args[:2] != ["budgets", "fake-evaluate"]:  # the test playing AWS Budgets is not a call Forge made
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


def evaluate():
    # AWS Budgets at the actual cost it last saw: an armed (STANDBY) Forge stop at or below it runs and
    # attaches its deny policy to the timer's role. A reversed action runs again only after a reset.
    for action in state.get("actions", {}).values():
        stack = stacks.get(action.get("stack"))
        if stack and action["Status"] == "STANDBY" and state.get("cost", 0) >= float(stack["params"]["SpendStop"]):
            action["Status"] = "EXECUTION_SUCCESS"
            state.setdefault("attached", {})[f"{action['stack']}-timer"] = [
                action["Definition"]["IamActionDefinition"]["PolicyArn"]]


if command == ("budgets", "fake-evaluate"):
    state["cost"] = float(opt("--cost"))
    evaluate()
    save()
    sys.exit(0)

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
    reply({"Images": [{"ImageId": opt("--image-ids"), "OwnerId": state.get("ami_owner", "099720109477"),
                       "Name": state.get("ami_name", "ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-20261201"),
                       **extra}]})

if command == ("cloudformation", "describe-stacks"):
    if name not in stacks:
        fail(f"An error occurred (ValidationError) when calling the DescribeStacks operation: Stack with id {name} does not exist")
    stack = stacks[name]
    reply({"Stacks": [{"StackName": name, "StackId": stack["id"], "StackStatus": stack.get("status", "CREATE_COMPLETE"),
                       "Parameters": [{"ParameterKey": k, "ParameterValue": v, **extra} for k, v in stack["params"].items()],
                       "Tags": [{**tag, **extra} for tag in stack.get("tags", [])],
                       "Outputs": [{"OutputKey": k, "OutputValue": v, **extra} for k, v in stack.get("outputs", {}).items()],
                       **extra}]})


def render(stack, template, params):
    # Keep the parameters, the resources whose conditions hold, each managed policy's text and each role's boundary.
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
    actions = state.setdefault("actions", {})
    mine = [key for key, action in actions.items() if action.get("stack") == name]
    if "SpendStopAction" not in resources:
        for key in mine:
            del actions[key]
    elif not mine:
        key = str(uuid.uuid4())
        actions[key] = {"ActionId": key, "BudgetName": name, "Status": "STANDBY", "stack": name,
                        "Definition": sub(resources["SpendStopAction"]["Properties"]["Definition"], values)}
    ids = [key for key, action in actions.items() if action.get("stack") == name]
    stack["outputs"] = {key: ids[0] for key, out in template.get("Outputs", {}).items()
                        if out["Value"] == {"Fn::GetAtt": ["SpendStopAction", "ActionId"]} and ids}
    if "WebhookUrl" in template.get("Outputs", {}):
        stack["outputs"]["WebhookUrl"] = "https://webhook.example.test/"
    stack.update({"params": params, "resources": sorted(resources), "capabilities": opt("--capabilities"),
                  "template": template, "tags": json.loads(opt("--tags")) if "--tags" in args else stack.get("tags", [])})


if command == ("cloudformation", "create-stack"):
    if name in stacks:
        fail(f"An error occurred (AlreadyExistsException) when calling the CreateStack operation: Stack [{name}] already exists")
    stacks[name] = {"id": f"arn:aws:cloudformation:{region}:{account}:stack/{name}/{uuid.uuid4()}",
                    **({"status": state["create_status"]} if "create_status" in state else {})}
    render(stacks[name], body(), {p["ParameterKey"]: p["ParameterValue"] for p in json.loads(opt("--parameters"))})
    save()
    reply({"StackId": stacks[name]["id"]})

if command == ("cloudformation", "update-stack"):
    stack = stacks[name]
    params = {p["ParameterKey"]: p["ParameterValue"] for p in json.loads(opt("--parameters"))}
    evaluate()  # AWS Budgets can still see the old amount until CloudFormation changes it.
    stop_policy = f"arn:aws:iam::{account}:policy/{name}-stop"
    if ("StopPolicy" in stack["resources"] and params.get("SpendStop", "0") == "0"
            and any(stop_policy in policies for policies in state.get("attached", {}).values())):
        # IAM refuses to delete a policy that is still attached, so CloudFormation rolls the update back.
        stack.update({"status": "UPDATE_ROLLBACK_COMPLETE", "events": [{
            "LogicalResourceId": "StopPolicy", "ResourceStatus": "DELETE_FAILED",
            "ResourceStatusReason": "Cannot delete a policy attached to entities."}]})
    else:
        render(stack, body(), params)
        stack["status"] = "UPDATE_COMPLETE"
    save()
    reply({"StackId": stack["id"]})

if command == ("cloudformation", "wait"):
    done = "UPDATE_COMPLETE" if args[2] == "stack-update-complete" else "CREATE_COMPLETE"
    if name in stacks and stacks[name].get("status") == done.replace("COMPLETE", "IN_PROGRESS"):
        stacks[name]["status"] = done
        save()
    if name in stacks and stacks[name].get("status", "CREATE_COMPLETE") == done:
        sys.exit(0)
    fail("Waiter failed: Waiter encountered a terminal failure state", 255)

if command == ("cloudformation", "get-template"):
    reply({"TemplateBody": stacks[name]["template"], "StagesAvailable": ["Original", "Processed"]})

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

if command == ("pricing", "get-products"):
    product = {"product": {"attributes": {"instanceType": "m7i.xlarge"}, **extra}, "terms": {"OnDemand": {"T.1": {
        "priceDimensions": {"T.1.D": {"unit": "Hrs", "pricePerUnit": {"USD": state.get("price", "0.2016000000"), **extra},
                                      **extra}}, **extra}, **extra}, **extra}, **extra}
    reply({"FormatVersion": "aws_v1", "PriceList": [json.dumps(product)]})

function = opt("--function-name")
updating = state.setdefault("update_status", {})
if command == ("secretsmanager", "get-secret-value"):
    reply({"SecretString": json.dumps(state.get("app_secret", {"slug": "forge-test"}))})

if command == ("secretsmanager", "put-secret-value"):
    if opt("--secret-string") != "file:///dev/stdin":
        fail("Expected the secret on stdin")
    state["app_secret"] = json.load(sys.stdin)
    save()
    reply({"VersionId": "app-version"})

if command == ("lambda", "invoke"):
    function = opt("--function-name")
    if fixture := state.get("github_fixture"):
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(here / f"{function}.zip") as packed:
                packed.extractall(tmp)
            sdk = pathlib.Path(tmp) / "node_modules/@aws-sdk/client-secrets-manager"
            sdk.mkdir(parents=True)
            (sdk / "index.js").write_text(
                "exports.GetSecretValueCommand = class { constructor(input) { this.input = input; } };"
                "exports.SecretsManagerClient = class { async send(cmd) {"
                "if (cmd.input.SecretId !== 'forge-runners-42-app') throw Error('Wrong secret');"
                "return { SecretString: process.env.STORED_APP }; } };", encoding="utf-8")
            run = subprocess.run([state["real_node"], "--import", pathlib.Path(fixture).as_uri(), "-e",
                                  "require('./index.js').handler(JSON.parse(process.argv[1]))"
                                  ".then(r => console.log(JSON.stringify(r)))",
                                  opt("--payload")], cwd=tmp, capture_output=True, text=True, timeout=40,
                                 env={**os.environ, "REPO_ID": "42", "GITHUB_CASE": state.get("app_scope", ""),
                                      "STORED_APP": json.dumps(state["app_secret"])})
            if run.returncode:
                reply({"StatusCode": 200, "FunctionError": "Unhandled"})
            answer = json.loads(run.stdout)
    else:
        answer = {"verified": True, "repository": "acme/demo"}
    pathlib.Path(args[args.index("--region") - 1]).write_text(json.dumps(answer), encoding="utf-8")
    reply({"StatusCode": 200})

if command == ("lambda", "get-function"):
    # A function made from the template's inline code has a hash no Forge zip has.
    reply({"Configuration": {"FunctionName": function, "LastUpdateStatus": updating.get(function, "Successful"),
                             "CodeSha256": state.get("code", {}).get(function, "inline-bootstrap"), **extra}})

if command == ("lambda", "update-function-code"):
    if state.get("upload_fail") == function:
        fail("An error occurred (ResourceConflictException) when calling the UpdateFunctionCode operation: "
             "An update is in progress for resource")
    data = pathlib.Path(opt("--zip-file").removeprefix("fileb://")).read_bytes()
    (here / f"{function}.zip").write_bytes(data)
    digest = base64.b64encode(hashlib.sha256(data).digest()).decode()
    state.setdefault("code", {})[function] = digest
    updating[function] = "InProgress"
    save()
    reply({"FunctionName": function, "CodeSha256": digest, "LastUpdateStatus": "InProgress"})

if args[:3] == ["lambda", "wait", "function-updated-v2"]:
    if updating.get(function) == "Failed":
        fail("Waiter FunctionUpdatedV2 failed: Waiter encountered a terminal failure state", 255)
    updating[function] = "Successful"
    save()
    sys.exit(0)


def shown(action):
    # An action as AWS shows it, with unknown fields at each level Forge reads.
    definition = {**action["Definition"], "IamActionDefinition": {**action["Definition"]["IamActionDefinition"], **extra},
                  **extra}
    return {**action, "ActionType": "APPLY_IAM_POLICY", "Definition": definition, **extra}


budget = opt("--budget-name")
action = state.get("actions", {}).get(opt("--action-id"))
if command == ("budgets", "describe-budget"):
    spend = {"Amount": str(float(state.get("cost", 0))), "Unit": "USD", **extra}
    reply({"Budget": {"BudgetName": budget, "CalculatedSpend": {"ActualSpend": spend, **extra}, **extra}})

if command == ("budgets", "describe-budget-actions-for-budget"):
    reply({"Actions": [shown(each) for each in state.get("actions", {}).values() if each["BudgetName"] == budget]})

if command == ("budgets", "describe-budget-action"):
    # AWS has finished a reverse or a reset by the time Forge looks again.
    if action["Status"] == "REVERSE_IN_PROGRESS":
        action["Status"] = "REVERSE_SUCCESS"
        if "stack" in action:
            state.setdefault("attached", {})[f"{action['stack']}-timer"] = []
    elif action["Status"] == "RESET_IN_PROGRESS":
        action["Status"] = "STANDBY"
    save()
    reply({"AccountId": opt("--account-id"), "BudgetName": budget, "Action": shown(action)})

if command == ("budgets", "execute-budget-action"):
    kind = opt("--execution-type")
    if kind == "REVERSE_BUDGET_ACTION" and action["Status"] == "EXECUTION_SUCCESS":
        action["Status"] = "REVERSE_IN_PROGRESS"
    elif kind == "RESET_BUDGET_ACTION" and action["Status"] == "REVERSE_SUCCESS" and not state.get("reset_fails"):
        action["Status"] = "RESET_IN_PROGRESS"
    else:
        fail(f"An error occurred (InvalidParameterException) when calling the ExecuteBudgetAction operation: "
             f"Action status {action['Status']} does not allow {kind}")
    save()
    reply({"AccountId": opt("--account-id"), "BudgetName": budget, "ActionId": action["ActionId"], "ExecutionType": kind})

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


def cross_budget(bin_dir: Path, cost: float) -> None:
    """Play AWS Budgets seeing this actual cost: an armed (STANDBY) spend-stop action at or below it
    runs, attaching its deny policy to the timer's role."""
    subprocess.run([str(bin_dir / "aws"), "budgets", "fake-evaluate", "--cost", str(cost)], check=True)
