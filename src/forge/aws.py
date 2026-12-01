"""AWS Actions runners for a private repo: setup checks and entry point."""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from forge import repo

AWS_LABEL = "forge-aws"
TEMPLATES = Path(__file__).parent / "templates" / "aws"
CANONICAL = "099720109477"
UBUNTU = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
HOURLY = 0.198  # m7i.xlarge with its public address and 30 GiB disk; INSTALL looks up the real price
ACCOUNT_REGION = re.compile(r"^(\d{12})/([a-z]{2}(?:-[a-z]+)+-\d)$")
ORIGIN_REPO = re.compile(
    r"^(?:(?:https?|ssh)://(?:[^/@]+@)?(?P<url_host>[^/:@]+)(?::[0-9]+)?/"
    r"|[^@/:]+@(?P<ssh_host>[^/:@]+):)"
    r"(?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)
NON_LINUX_RUNNER = re.compile(r"^(?:windows|macos)(?:$|-)", re.I)
NON_LINUX_CMD = re.compile(
    r"(?i)(?:^|[\s;&|])(?:powershell(?:\.exe)?|cmd(?:\.exe)?\s+/c|pwsh(?:\.exe)?\b[^\n]*\.ps1|\S+\.(?:bat|cmd|ps1))(?=$|[\s;&|\"'])"
)

REFUSALS = {
    "retired": (
        "forge.toml has aws_runners, which this Forge release no longer reads.",
        'in a settings fix, remove aws_runners; to use AWS, set runners = "aws" and put its account '
        'and region in aws_account = "<12-digit account>/<region>"',
    ),
    "no_account": (
        'forge.toml has runners = "aws" but no aws_account, so Forge does not know which AWS account pays.',
        'ask the owner, then add it in a settings fix: aws_account = "<12-digit account>/<region>"',
    ),
    "bad_setting": (
        'forge.toml\'s aws_account must be "<12-digit account>/<region>", not {value!r}.',
        "ask the owner to fix aws_account in a settings fix",
    ),
    "other_runner": (
        "forge.toml sets test_runner to {runner}, so test jobs would not use AWS.",
        'ask the owner to set test_runner = "forge-aws" or remove it, in a settings fix',
    ),
    "not_linux": (
        "forge.toml uses {detail}, and AWS runners run Linux (Ubuntu 24.04) jobs only.",
        "use Linux tests and a Linux runner before turning on AWS runners",
    ),
    "public_repo": (
        "{owner_repo} is public. GitHub says self-hosted runners should almost never be used for "
        "public repositories, because anyone can open a pull request against them. AWS runners "
        "work for private repos only.",
        "use a private repo",
    ),
    "gh_failed": (
        "Forge could not read if {owner_repo} is private: {detail}. It refuses to go on.",
        "gh auth login",
    ),
    "no_aws": (
        "Forge needs the AWS CLI version 2 signed in on this laptop.",
        "aws login",
    ),
    "no_node": (
        "Forge needs Node.js on this laptop: the GitHub App setup runs in Node.",
        "install Node.js 22 or later, then run forge lanes --runners setup again",
    ),
    "moved_account": (
        "This repo's AWS runners are still in account {account} ({region}), so setup in {new} would leave them running.",
        "set aws_account back, then run forge lanes --runners off.",
    ),
    "no_budget": (
        "The first setup needs a monthly budget and an email address for AWS's budget email.",
        "forge lanes --runners setup --budget <dollars a month> --email <address>",
    ),
    "bad_limit": (
        "--max-machines must be 1, 2, 3 or 4, not {limit}.",
        "forge lanes --runners setup --max-machines 2",
    ),
    "template": (
        "AWS did not accept Forge's stack template: {detail}.",
        "ask IT ops for the permission set from Forge's setup policy (forge/templates/aws/forge-setup-policy.json)",
    ),
    "quota": (
        "This AWS account allows {have} On-Demand Standard vCPUs in {region}, and {limit} machines need {need}.",
        "ask IT ops to raise the EC2 quota L-1216C47A (Running On-Demand Standard instances) to {need} vCPUs "
        "in {region}, or choose fewer machines with --max-machines",
    ),
    "setup_policy": (
        "The IAM simulation of Forge's setup policy does not show that every Forge role must carry its "
        "permissions boundary ({detail}).",
        "ask IT ops for iam:SimulateCustomPolicy and the permission set from Forge's setup policy "
        "(forge/templates/aws/forge-setup-policy.json)",
    ),
    "image": (
        "Forge could not confirm Canonical's Ubuntu 24.04 image in {region}: {detail}.",
        "ask IT ops for ssm:GetParameter and ec2:DescribeImages in the Forge setup permission set",
    ),
    "create": (
        "AWS did not make the stack {stack}: {detail}.",
        "ask IT ops for the permission set from Forge's setup policy (forge/templates/aws/forge-setup-policy.json), "
        "then run forge lanes --runners setup again",
    ),
    "boundary": (
        "The permissions boundary {name} in AWS is not the text Forge ships, so Forge does not count this "
        "stack as verified.",
        "ask IT ops who changed it and to put back the text from Forge's stack template, then run "
        "forge lanes --runners setup again",
    ),
    "wrong_account": (
        "This AWS sign-in is account {account} in {region}; forge.toml names "
        "{expected_account}/{expected_region}, which pays for this repo's runners.",
        "sign in to {expected_account}, or ask the owner to change aws_account",
    ),
}


def runners(top: Path, args: Any, cfg: dict[str, Any]) -> int:
    """`forge lanes --runners setup|status|off` when forge.toml has runners = "aws"."""
    if args.runners == "setup":
        return setup(top, args, cfg)
    saved = _record(top)
    if saved:  # ponytail: the STATUS and OFF parts replace this line with the real status and turn-off
        print(f"This repo's AWS stack {saved['stack']} is in {saved['account']} ({saved['region']}). This Forge "
              f"release cannot report on it or remove it; to remove it, run aws cloudformation delete-stack "
              f"--stack-name {saved['stack']} --region {saved['region']}")
        return 0
    print("Nothing created yet.")
    return 0


def _origin_repo(top: Path) -> tuple[str, str] | None:
    """Return the GitHub hostname and owner/repo from the checkout's origin remote."""
    done = repo.run("git", "remote", "get-url", "origin", cwd=top)
    if done.returncode != 0:
        return None
    match = ORIGIN_REPO.fullmatch(done.stdout.strip())
    return (match["url_host"] or match["ssh_host"], match["slug"]) if match else None


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "no details"


def setup(top: Path, args: Any, cfg: dict[str, Any]) -> int:
    """Check every precondition before creating any AWS or GitHub resource."""
    setting = cfg["aws_account"]
    if not setting:
        repo.refuse(REFUSALS["no_account"])
    match = ACCOUNT_REGION.fullmatch(setting)
    if not match:
        repo.refuse(REFUSALS["bad_setting"], value=setting)
    expected_account, expected_region = match[1], match[2]
    saved = _record(top)
    if saved and (saved["account"], saved["region"]) != (expected_account, expected_region):
        repo.refuse(REFUSALS["moved_account"], account=saved["account"], region=saved["region"],
                    new=f"{expected_account} ({expected_region})")
    limit = getattr(args, "max_machines", None)
    if limit is not None and limit not in range(1, 5):
        repo.refuse(REFUSALS["bad_limit"], limit=limit)

    test_runner = cfg["test_runner"]
    if test_runner and test_runner != AWS_LABEL:
        repo.refuse(REFUSALS["other_runner"], runner=test_runner)

    runner = cfg["runner"]
    if NON_LINUX_RUNNER.match(runner):
        repo.refuse(REFUSALS["not_linux"], detail=f"runner {runner}")
    for key in ("test", "fast_test"):
        if cfg[key] and NON_LINUX_CMD.search(cfg[key]):
            repo.refuse(REFUSALS["not_linux"], detail=f"a non-Linux {key} command")

    origin = _origin_repo(top)
    if origin is None:
        repo.refuse(REFUSALS["gh_failed"], owner_repo=top.name,
                    detail="origin remote does not point to a GitHub repository")
    origin_host, origin_slug = origin
    gh_env = {key: value for key, value in os.environ.items() if key != "GH_REPO"}
    gh_done = repo.run("gh", "api", f"repos/{origin_slug}", "--hostname", origin_host, cwd=top, env=gh_env)
    if gh_done.returncode != 0:
        repo.refuse(REFUSALS["gh_failed"], owner_repo=origin_slug,
                    detail=_last_line(gh_done.stderr or gh_done.stdout))
    try:
        info = json.loads(gh_done.stdout)
    except ValueError:
        repo.refuse(REFUSALS["gh_failed"], owner_repo=origin_slug,
                    detail=_last_line(gh_done.stdout or gh_done.stderr))
    if not isinstance(info, dict) or not isinstance(info.get("private"), bool):
        repo.refuse(REFUSALS["gh_failed"], owner_repo=origin_slug,
                    detail="unexpected GitHub response")
    full_name = info.get("full_name")
    if not isinstance(full_name, str) or full_name.casefold() != origin_slug.casefold():
        repo.refuse(REFUSALS["gh_failed"], owner_repo=origin_slug,
                    detail=f"GitHub answered for {full_name or 'another repo'}, not {origin_slug}")
    if not info["private"]:
        repo.refuse(REFUSALS["public_repo"], owner_repo=full_name)

    if shutil.which("aws") is None:
        repo.refuse(REFUSALS["no_aws"])
    version = repo.run("aws", "--version", cwd=top)
    if version.returncode != 0 or not (version.stdout + version.stderr).strip().startswith("aws-cli/2."):
        repo.refuse(REFUSALS["no_aws"])

    if shutil.which("node") is None:
        repo.refuse(REFUSALS["no_node"])

    identity = repo.run("aws", "sts", "get-caller-identity", "--output", "json", cwd=top)
    if identity.returncode != 0:
        repo.refuse(REFUSALS["no_aws"])
    try:
        caller = json.loads(identity.stdout)
    except ValueError:
        repo.refuse(REFUSALS["no_aws"])
    account = caller.get("Account") if isinstance(caller, dict) else None
    if not isinstance(account, str) or not account:
        repo.refuse(REFUSALS["no_aws"])

    region = (getattr(args, "region", None) or os.environ.get("AWS_REGION")
              or os.environ.get("AWS_DEFAULT_REGION") or "")
    if not region:
        configured = repo.run("aws", "configure", "get", "region", cwd=top)
        region = configured.stdout.strip() if configured.returncode == 0 else ""
    if account != expected_account or region != expected_region:
        repo.refuse(REFUSALS["wrong_account"], account=account, region=region or "no region",
                    expected_account=expected_account, expected_region=expected_region)
    print(f"AWS account {account}, region {region}.")
    return _make_stack(top, args, cfg, account, region, str(info["id"]))


def _record(top: Path) -> dict[str, str] | None:
    """The account, region and name of the stack this clone made; a clean turn-off removes it."""
    try:
        return json.loads((repo.forge_dir(top) / "aws-stack.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _aws(top: Path, region: str, *args: str) -> tuple[Any, str]:
    """One AWS CLI call in the sponsor region: its JSON reply, or None and AWS's last error line."""
    done = repo.run("aws", *args, "--region", region, "--output", "json", cwd=top)
    if done.returncode != 0:
        return None, _last_line(done.stderr or done.stdout)
    try:
        return json.loads(done.stdout or "{}"), ""
    except ValueError:
        return None, "AWS sent a reply Forge cannot read"


def _boundary_text(params: dict[str, str]) -> Any:
    """The shipped boundary, with CloudFormation's Fn::Sub filled in as AWS would."""
    def sub(node: Any) -> Any:
        if isinstance(node, dict) and set(node) == {"Fn::Sub"}:
            return re.sub(r"\$\{(!?)([\w:]+)\}",
                          lambda m: "${" + m[2] + "}" if m[1] else params[m[2]], node["Fn::Sub"])
        if isinstance(node, dict):
            return {key: sub(value) for key, value in node.items()}
        return [sub(value) for value in node] if isinstance(node, list) else node
    template = json.loads((TEMPLATES / "stack.yml").read_text(encoding="utf-8"))
    return sub(template["Resources"]["Boundary"]["Properties"]["PolicyDocument"])


def _make_stack(top: Path, args: Any, cfg: dict[str, Any], account: str, region: str, repo_id: str) -> int:
    """Make the repo's one stack after read-only checks; a stack already there is not made again."""
    stack = f"forge-runners-{repo_id}"
    found, error = _aws(top, region, "cloudformation", "describe-stacks", "--stack-name", stack)
    if found is None and "does not exist" not in error:
        repo.refuse(REFUSALS["create"], stack=stack, detail=error)
    params = ({p["ParameterKey"]: p["ParameterValue"] for p in found["Stacks"][0].get("Parameters", [])}
              if found else {})
    if found:
        # ponytail: an existing stack is left as it is; the INSTALL part compares and updates it.
        print(f"The AWS stack {stack} is already in {account} ({region}), so setup made no second one.")
    else:
        if not (args.budget and args.budget >= 1 and args.email and "@" in args.email):
            repo.refuse(REFUSALS["no_budget"])
        limit = args.max_machines or 2
        template = f"file://{TEMPLATES / 'stack.yml'}"
        checked, error = _aws(top, region, "cloudformation", "validate-template", "--template-body", template)
        if checked is None:
            repo.refuse(REFUSALS["template"], detail=error)
        quota, error = _aws(top, region, "service-quotas", "get-service-quota", "--service-code", "ec2",
                            "--quota-code", "L-1216C47A")
        have = quota.get("Quota", {}).get("Value") if isinstance(quota, dict) else None
        if not isinstance(have, (int, float)) or have < 4 * limit:
            repo.refuse(REFUSALS["quota"], have=f"{have:g}" if isinstance(have, (int, float)) else f"no readable ({error})",
                        region=region, limit=limit, need=4 * limit)
        _simulate(top, region, account, stack)
        image = _image(top, region)
        params = {"RepoId": repo_id, "ImageId": image, "MachineLimit": str(limit), "BudgetAmount": str(args.budget),
                  "BudgetEmail": args.email, "SpendStop": str(cfg.get("aws_spend_stop", 0)),
                  "RunnersEnabled": "true", "BoxesEnabled": "false"}
        stop = cfg.get("aws_spend_stop")
        print(f"Estimate: up to {limit} machines at about ${HOURLY} an hour each: a 3-hour batch costs about "
              f"${limit * HOURLY * 3:.2f}, and a month with every place busy about ${limit * HOURLY * 730:.0f}. "
              "AWS can add other charges, and its cost data comes some hours late.")
        print(f"Budget email at ${args.budget} a month to {args.email}. "
              f"Spend stop: {f'${stop} a month' if stop else 'none'}.")
        made, error = _aws(top, region, "cloudformation", "create-stack", "--stack-name", stack,
                           "--template-body", template, "--capabilities", "CAPABILITY_NAMED_IAM",
                           "--parameters", json.dumps([{"ParameterKey": k, "ParameterValue": v} for k, v in params.items()]),
                           "--tags", json.dumps([{"Key": "forge-stack", "Value": stack},
                                                 {"Key": "forge-repo-id", "Value": repo_id}]))
        if made is None:
            repo.refuse(REFUSALS["create"], stack=stack, detail=error)
        waited, error = _aws(top, region, "cloudformation", "wait", "stack-create-complete", "--stack-name", stack)
        if waited is None:
            repo.refuse(REFUSALS["create"], stack=stack, detail=error)
        (repo.forge_dir(top) / "aws-stack.json").write_text(
            json.dumps({"account": account, "region": region, "stack": stack}), encoding="utf-8")
        print(f"Open AWS's confirmation email to {args.email} and choose its link while signed in to this account; "
              "AWS sends no budget email until you do (the link expires in 12 hours).")
        print(f"Made the AWS stack {stack} in {account} ({region}).")
    _check_boundary(top, region, account, stack, params)
    print("AWS runners are not ready yet: this Forge release starts no machines, so keep test_runner unset.")
    return 0


def _simulate(top: Path, region: str, account: str, stack: str) -> None:
    """Prove with IAM's own simulator that the shipped setup policy makes roles only with the boundary."""
    policy = json.dumps(json.loads((TEMPLATES / "forge-setup-policy.json").read_text(encoding="utf-8")))
    role, boundary = f"arn:aws:iam::{account}:role/{stack}-timer", f"arn:aws:iam::{account}:policy/{stack}-boundary"
    context = json.dumps([{"ContextKeyName": "iam:PermissionsBoundary", "ContextKeyValues": [boundary],
                           "ContextKeyType": "string"}])
    for action, resource, with_boundary, allowed in (
            ("iam:CreateRole", role, True, True), ("iam:PutRolePolicy", role, True, True),
            ("iam:CreateRole", role, False, False), ("iam:PutRolePolicy", role, False, False),
            ("iam:DeleteRolePermissionsBoundary", role, True, False),
            ("iam:CreatePolicyVersion", boundary, True, False)):
        answer, error = _aws(top, region, "iam", "simulate-custom-policy", "--policy-input-list", json.dumps([policy]),
                             "--action-names", action, "--resource-arns", resource,
                             *(("--context-entries", context) if with_boundary else ()))
        results = answer.get("EvaluationResults") if isinstance(answer, dict) else None
        decision = results[0].get("EvalDecision") if isinstance(results, list) and results else error or "no answer"
        if (decision == "allowed") != allowed:
            repo.refuse(REFUSALS["setup_policy"],
                        detail=f"{action} {'with' if with_boundary else 'without'} the boundary: {decision}")


def _image(top: Path, region: str) -> str:
    """Canonical's current Ubuntu 24.04 image in the sponsor region, checked by its owner."""
    found, error = _aws(top, region, "ssm", "get-parameter", "--name", UBUNTU)
    image = found.get("Parameter", {}).get("Value") if isinstance(found, dict) else None
    if not isinstance(image, str) or not image.startswith("ami-"):
        repo.refuse(REFUSALS["image"], region=region, detail=error or "no image id")
    found, error = _aws(top, region, "ec2", "describe-images", "--image-ids", image)
    images = found.get("Images") if isinstance(found, dict) else None
    owner = images[0].get("OwnerId") if isinstance(images, list) and images else None
    if owner != CANONICAL:
        repo.refuse(REFUSALS["image"], region=region,
                    detail=f"{image} belongs to {owner}, not Canonical ({CANONICAL})" if owner else error or "no image")
    return image


def _check_boundary(top: Path, region: str, account: str, stack: str, params: dict[str, str]) -> None:
    """The boundary's default version in AWS must be the shipped text before Forge trusts the stack."""
    name = f"{stack}-boundary"
    arn = f"arn:aws:iam::{account}:policy/{name}"
    policy, _ = _aws(top, region, "iam", "get-policy", "--policy-arn", arn)
    version = policy.get("Policy", {}).get("DefaultVersionId") if isinstance(policy, dict) else None
    found, _ = (_aws(top, region, "iam", "get-policy-version", "--policy-arn", arn, "--version-id", version)
                if version else (None, ""))
    document = found.get("PolicyVersion", {}).get("Document") if isinstance(found, dict) else None
    if isinstance(document, str):
        try:
            document = json.loads(unquote(document))
        except ValueError:
            document = None
    expected = _boundary_text({**params, "AWS::Partition": "aws", "AWS::Region": region,
                               "AWS::AccountId": account, "AWS::StackName": stack})
    if document != expected:
        repo.refuse(REFUSALS["boundary"], name=name)
