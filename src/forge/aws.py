"""AWS Actions runners for a private repo: setup checks and entry point."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from forge import repo

AWS_LABEL = "forge-aws"
TEMPLATES = Path(__file__).parent / "templates" / "aws"
CANONICAL = "099720109477"
UBUNTU = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
HOURLY = 0.198  # m7i.xlarge with its public address and 30 GiB disk, when the price lookup fails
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
        "ask IT ops for the permission set from Forge's setup policy (forge/templates/aws/forge-setup-policy.json, with REPO_ID replaced by {repo_id})",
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
        "(forge/templates/aws/forge-setup-policy.json, with REPO_ID replaced by {repo_id})",
    ),
    "image": (
        "Forge could not confirm Canonical's Ubuntu 24.04 image in {region}: {detail}.",
        "ask IT ops for ssm:GetParameter and ec2:DescribeImages in the Forge setup permission set",
    ),
    "create": (
        "AWS did not make the stack {stack}: {detail}.",
        "ask IT ops for the permission set from Forge's setup policy (forge/templates/aws/forge-setup-policy.json, with REPO_ID replaced by {repo_id}), "
        "then run forge lanes --runners setup again",
    ),
    "rolled_back": (
        "AWS could not make the stack {stack} ({status}): {failed}.",
        "fix that cause, remove the rolled-back stack (it holds no resources) with aws cloudformation delete-stack "
        "--stack-name {stack_id} --region {region}, then run forge lanes --runners setup again",
    ),
    "stack_state": (
        "The AWS stack {stack} is {status}, so setup cannot use it now: {failed}.",
        "wait until AWS finishes the change, then run forge lanes --runners setup again; if the state stays, "
        "ask IT ops to look at the stack's events",
    ),
    "role_boundary": (
        "The role {role} in AWS does not carry the permissions boundary {name}, so Forge does not count this "
        "stack as verified.",
        "ask IT ops who changed it and to put the boundary back, then run forge lanes --runners setup again",
    ),
    "boundary": (
        "The permissions boundary {name} in AWS is not the text Forge ships, so Forge does not count this "
        "stack as verified.",
        "ask IT ops who changed it and to put back the text from Forge's stack template, then run "
        "forge lanes --runners setup again",
    ),
    "upload": (
        "Forge could not check or upload its code for {function}: {detail}.",
        "run forge lanes --runners setup again",
    ),
    "email_fixed": (
        "AWS cannot change the email of the budget {budget} through its stack, so setup keeps {email}.",
        "run forge lanes --runners setup without --email; to send the budget email elsewhere, change the "
        "budget's alert in the AWS Budgets console",
    ),
    "stop_stuck": (
        "AWS shows the spend stop's action as {status}, not STANDBY, so new machines may still not start.",
        "wait a few minutes, then run forge lanes --runners setup again; if it stays, ask IT ops to look at "
        "the budget action of {budget}",
    ),
    "spend": (
        "Forge could not read the actual spend of the budget {budget}, so it keeps the spend stop's block: {detail}.",
        "run forge lanes --runners setup again; if it stays, ask IT ops for budgets:ViewBudget on {budget}",
    ),
    "wrong_account": (
        "This AWS sign-in is account {account} in {region}; forge.toml names "
        "{expected_account}/{expected_region}, which pays for this repo's runners.",
        "sign in to {expected_account}, or ask the owner to change aws_account",
    ),
    "app": (
        "Forge could not verify the GitHub App: {detail}",
        "check the App and install it on this repo only, then run forge lanes --runners setup again",
    ),
}


def runners(top: Path, args: Any, cfg: dict[str, Any]) -> int:
    """`forge lanes --runners setup|status|off` when forge.toml has runners = "aws"."""
    if args.runners == "setup":
        return setup(top, args, cfg)
    saved = _record(top)
    if saved:  # ponytail: the STATUS and OFF parts replace this line with the real status and turn-off
        print(f"This repo's AWS stack {saved['stack']} is in {saved['account']} ({saved['region']}). This Forge "
              "release cannot report on it or remove it yet; a later release's forge lanes --runners off does.")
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
    if origin_host.lower() != "github.com":
        repo.refuse(REFUSALS["app"], detail="AWS runner App setup uses github.com.")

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
    if type(info.get("id")) is not int or info["id"] <= 0:
        repo.refuse(REFUSALS["gh_failed"], owner_repo=origin_slug, detail="GitHub did not send a repo number")
    return _make_stack(top, args, cfg, account, region, str(info["id"]), full_name,
                       (info.get("owner") or {}).get("type", ""))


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


def _make_stack(top: Path, args: Any, cfg: dict[str, Any], account: str, region: str, repo_id: str,
                slug: str, owner_type: str) -> int:
    """Make the repo's one stack after read-only checks, or update it when its settings, template or
    code differ from what this repo asks for; an unchanged stack gets no write."""
    from forge import aws_install
    stack = f"forge-runners-{repo_id}"
    found, error = _aws(top, region, "cloudformation", "describe-stacks", "--stack-name", stack)
    if found is None and "does not exist" not in error:
        repo.refuse(REFUSALS["create"], stack=stack, detail=error)
    current = ({p["ParameterKey"]: p["ParameterValue"] for p in found["Stacks"][0].get("Parameters", [])}
               if found else {})
    if found:
        status = found["Stacks"][0].get("StackStatus", "")
        if status == "CREATE_IN_PROGRESS":
            _wait(top, region, stack)
        elif status not in ("CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE"):
            repo.refuse(REFUSALS["rolled_back" if status == "ROLLBACK_COMPLETE" else "stack_state"], stack=stack,
                        stack_id=found["Stacks"][0]["StackId"], status=status, region=region,
                        failed=_failed(top, region, stack))
        print(f"The AWS stack {stack} is already in {account} ({region}), so setup made no second one.")
    elif not (args.budget and args.budget >= 1 and args.email and "@" in args.email):
        repo.refuse(REFUSALS["no_budget"])
    stop = cfg.get("aws_spend_stop") or 0
    # The image stays as pinned at the first setup; BoxesEnabled stays as the box use set it.
    params = {"RepoId": repo_id, "MachineLimit": "2", "BoxesEnabled": "false", **current,
              "RunnersEnabled": "true", "SpendStop": str(stop),
              **({"MachineLimit": str(args.max_machines)} if args.max_machines else {}),
              **({"BudgetAmount": str(args.budget)} if args.budget else {}),
              **({"BudgetEmail": args.email} if args.email else {})}
    if found and args.email and args.email != current.get("BudgetEmail"):
        # CloudFormation replaces a budget to change its email, and the budget's fixed name stops that.
        repo.refuse(REFUSALS["email_fixed"], budget=stack, email=current.get("BudgetEmail"))
    limit = int(params["MachineLimit"])
    template = f"file://{TEMPLATES / 'stack.yml'}"
    changed = not found or params != current or aws_install.template_changed(top, region, stack, repo_id)
    if changed:
        _prechecks(top, region, account, repo_id, limit)
    params["ImageId"] = _image(top, region, current.get("ImageId", "") if found else None)
    if found:
        _save_record(top, account, region, stack)
    price = aws_install.hourly(top, region)
    print(f"Estimate: up to {limit} machines at about ${price:.3f} an hour each: a 3-hour batch costs about "
          f"${limit * price * 3:.2f}, and a month with every place busy about ${limit * price * 730:.0f}. "
          "AWS can add other charges, and its cost data comes some hours late.")
    print(f"Budget email at ${params['BudgetAmount']} a month to {params['BudgetEmail']}. "
          f"Spend stop: {f'${stop} a month' if stop else 'none'}.")
    write = ("--stack-name", stack, "--template-body", template, "--capabilities", "CAPABILITY_NAMED_IAM",
             "--parameters", json.dumps([{"ParameterKey": k, "ParameterValue": v} for k, v in params.items()]))
    lifting = False
    if not found:
        # Only a new stack gets tags: an update without --tags keeps the stack's tags, the sponsor's too.
        made, error = _aws(top, region, "cloudformation", "create-stack", *write, "--tags", json.dumps(
            [{"Key": "forge-stack", "Value": stack}, {"Key": "forge-repo-id", "Value": repo_id}]))
        if made is None:
            repo.refuse(REFUSALS["create"], stack=stack, detail=error, repo_id=repo_id)
        _save_record(top, account, region, stack)
        _wait(top, region, stack)
        print(f"Open AWS's confirmation email to {args.email} and choose its link while signed in to this account; "
              "AWS sends no budget email until you do (the link expires in 12 hours).")
        print(f"Made the AWS stack {stack} in {account} ({region}).")
    elif changed:
        old_stop = int(float(current.get("SpendStop", "0")))
        lifting = bool(old_stop) and (not stop or stop > old_stop)
        lifted = aws_install.lift_stop(top, region, account, stack, stop) if lifting else ""
        made, error = _aws(top, region, "cloudformation", "update-stack", *write)
        if made is None:
            repo.refuse(REFUSALS["create"], stack=stack, detail=error, repo_id=repo_id)
        _wait(top, region, stack, "stack-update-complete")
        print(f"Updated the AWS stack {stack} in {account} ({region}).")
        if lifted and not stop:
            aws_install.stop_removed(top, region, account, stack, lifted)
    if found and stop:
        aws_install.stop_settled(top, region, account, stack, stop, lifting)
    aws_install.sync_code(top, region, repo_id)
    _check_boundary(top, region, account, stack, params)
    _check_roles(top, region, account, stack, params)
    _verify_app(top, region, stack, slug, owner_type)
    print("AWS runners are not ready yet: this Forge release starts no machines, so keep test_runner unset.")
    return 0


def _verify_app(top: Path, region: str, stack: str, slug: str, owner_type: str) -> None:
    secret_id = f"{stack}-app"
    found, _ = _aws(top, region, "secretsmanager", "get-secret-value", "--secret-id", secret_id)
    try:
        app = json.loads(found["SecretString"])
    except (TypeError, KeyError, ValueError):
        repo.refuse(REFUSALS["app"], detail="AWS did not return the App secret. Check access to Secrets Manager.")
    if app == {}:
        if os.name == "nt":
            repo.refuse(REFUSALS["app"], detail="Create the App from macOS or Linux so Forge can pipe its key to AWS.")
        stacks, _ = _aws(top, region, "cloudformation", "describe-stacks", "--stack-name", stack)
        try:
            webhook = next(row["OutputValue"] for row in stacks["Stacks"][0]["Outputs"]
                           if row["OutputKey"] == "WebhookUrl")
        except (TypeError, KeyError, IndexError, StopIteration):
            repo.refuse(REFUSALS["app"], detail="AWS did not return the webhook address.")
        print("GitHub allows up to 100 Apps per user or organization.", flush=True)
        created = subprocess.run(["node", str(TEMPLATES.parent / "github_app.mjs"), slug, owner_type, webhook],
                                 cwd=top, stdout=subprocess.PIPE, text=True, check=False)
        try:
            app = json.loads(created.stdout) if created.returncode == 0 else None
        except ValueError:
            app = None
        if app is None:
            repo.refuse(REFUSALS["app"], detail="GitHub App registration did not finish.")
        saved = repo.run("aws", "secretsmanager", "put-secret-value", "--secret-id", secret_id,
                         "--secret-string", "file:///dev/stdin", "--region", region, "--output", "json",
                         cwd=top, input=created.stdout)
        if saved.returncode != 0:
            repo.refuse(REFUSALS["app"], detail="AWS did not save the App key. Check access to Secrets Manager.")
    app_slug = app.get("slug", "") if isinstance(app, dict) else ""
    if not isinstance(app_slug, str) or not re.fullmatch(r"[A-Za-z0-9-]+", app_slug):
        repo.refuse(REFUSALS["app"], detail="The AWS App secret has no GitHub App name.")

    deadline = None
    with tempfile.TemporaryDirectory() as folder:
        result = Path(folder) / "installation.json"
        while True:
            reply, _ = _aws(top, region, "lambda", "invoke", "--function-name", f"{stack}-webhook",
                            "--cli-binary-format", "raw-in-base64-out", "--payload",
                            '{"action":"verify-installation"}', str(result))
            try:
                checked = json.loads(result.read_text(encoding="utf-8")) if reply and not reply.get("FunctionError") else {}
            except (OSError, ValueError):
                checked = {}
            if not isinstance(checked, dict):
                checked = {}
            verified_repo = checked.get("repository")
            if (checked.get("verified") is True and isinstance(verified_repo, str)
                    and verified_repo.casefold() == slug.casefold()):
                print(f"Verified the GitHub App can reach only {slug}.")
                return
            if checked.get("pending") is not True:
                repo.refuse(REFUSALS["app"], detail=checked.get("error") or "AWS did not confirm access to this repo.")
            if deadline is None:
                deadline = time.monotonic() + 600
                print(f"Open https://github.com/apps/{app_slug}/installations/new. "
                      f"Choose Only select repositories and select {slug}.", flush=True)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                repo.refuse(REFUSALS["app"], detail="The App installation is still pending.")
            time.sleep(min(10, remaining))


def _prechecks(top: Path, region: str, account: str, repo_id: str, limit: int) -> None:
    """The read-only checks before a create or update: the template, the vCPU quota and the setup policy."""
    template = f"file://{TEMPLATES / 'stack.yml'}"
    checked, error = _aws(top, region, "cloudformation", "validate-template", "--template-body", template)
    if checked is None:
        repo.refuse(REFUSALS["template"], detail=error, repo_id=repo_id)
    quota, error = _aws(top, region, "service-quotas", "get-service-quota", "--service-code", "ec2",
                        "--quota-code", "L-1216C47A")
    have = quota.get("Quota", {}).get("Value") if isinstance(quota, dict) else None
    if not isinstance(have, (int, float)) or have < 4 * limit:
        repo.refuse(REFUSALS["quota"], have=f"{have:g}" if isinstance(have, (int, float)) else f"no readable ({error})",
                    region=region, limit=limit, need=4 * limit)
    _simulate(top, region, account, repo_id)


def _simulate(top: Path, region: str, account: str, repo_id: str) -> None:
    """Prove with IAM's own simulator that this repo's setup policy makes roles only with this repo's
    boundary, changes the boundary and role tags, deletions and instance profiles only through
    CloudFormation, and tags the budget. An answer that is not a decision fails."""
    text = (TEMPLATES / "forge-setup-policy.json").read_text(encoding="utf-8").replace("REPO_ID", repo_id)
    policy = json.dumps(json.loads(text))
    stack = f"forge-runners-{repo_id}"
    role, boundary = f"arn:aws:iam::{account}:role/{stack}-timer", f"arn:aws:iam::{account}:policy/{stack}-boundary"
    budget = f"arn:aws:budgets::{account}:budget/{stack}"

    def context(key: str, value: str) -> tuple[str, ...]:
        return ("--context-entries", json.dumps([{"ContextKeyName": key, "ContextKeyValues": [value],
                                                  "ContextKeyType": "stringList" if key == "aws:CalledVia" else "string"}]))
    with_boundary = context("iam:PermissionsBoundary", boundary)
    other_boundary = context("iam:PermissionsBoundary", f"arn:aws:iam::{account}:policy/forge-runners-0-boundary")
    via_stack = context("aws:CalledVia", "cloudformation.amazonaws.com")
    denied = {"implicitDeny", "explicitDeny"}
    checks = [
        ("iam:CreateRole", role, with_boundary, "with the boundary", {"allowed"}),
        ("iam:PutRolePolicy", role, with_boundary, "with the boundary", {"allowed"}),
        ("iam:CreateRole", role, (), "without the boundary", denied),
        ("iam:PutRolePolicy", role, (), "without the boundary", denied),
        ("iam:CreateRole", role, other_boundary, "with another repo's boundary", denied),
        ("iam:DeleteRolePermissionsBoundary", role, with_boundary, "on a Forge role", {"explicitDeny"}),
        ("budgets:TagResource", budget, (), "on this repo's budget", {"allowed"}),
        ("budgets:TagResource", f"{budget}/action/forge-check", (), "on this repo's budget action", {"allowed"})]
    for action in ("iam:CreatePolicyVersion", "iam:SetDefaultPolicyVersion", "iam:DeletePolicyVersion"):
        checks += [(action, boundary, (), "on the boundary outside CloudFormation", {"explicitDeny"}),
                   (action, boundary, via_stack, "on the boundary through CloudFormation", {"allowed"})]
    # A role without the boundary (no iam:PermissionsBoundary here) changes only through the stack.
    profile = f"arn:aws:iam::{account}:instance-profile/{stack}-machine"
    for action, resource, what in (("iam:TagRole", role, "a Forge role without the boundary"),
                                   ("iam:UntagRole", role, "a Forge role without the boundary"),
                                   ("iam:DeleteRole", role, "a Forge role without the boundary"),
                                   ("iam:AddRoleToInstanceProfile", profile, "the Forge instance profile")):
        checks += [(action, resource, (), f"on {what} outside CloudFormation", denied),
                   (action, resource, via_stack, f"on {what} through CloudFormation", {"allowed"})]
    for action, resource, entries, label, wanted in checks:
        answer, error = _aws(top, region, "iam", "simulate-custom-policy", "--policy-input-list", json.dumps([policy]),
                             "--action-names", action, "--resource-arns", resource, *entries)
        results = answer.get("EvaluationResults") if isinstance(answer, dict) else None
        decision = results[0].get("EvalDecision") if isinstance(results, list) and results else None
        if decision not in wanted:
            repo.refuse(REFUSALS["setup_policy"], repo_id=repo_id,
                        detail=f"{action} {label}: {decision or error or 'no answer'}")


def _save_record(top: Path, account: str, region: str, stack: str) -> None:
    (repo.forge_dir(top) / "aws-stack.json").write_text(
        json.dumps({"account": account, "region": region, "stack": stack}), encoding="utf-8")


def _wait(top: Path, region: str, stack: str, until: str = "stack-create-complete") -> None:
    """Wait for the stack's creation or update; a change that fails names the resource that failed."""
    waited, _ = _aws(top, region, "cloudformation", "wait", until, "--stack-name", stack)
    if waited is None:
        found, _ = _aws(top, region, "cloudformation", "describe-stacks", "--stack-name", stack)
        stacks = found.get("Stacks") if isinstance(found, dict) else None
        status = (stacks[0].get("StackStatus") if isinstance(stacks, list) and stacks else None) or "not made"
        # The removal step names the exact stack AWS showed (its ID holds the account and region),
        # so a shell signed in elsewhere cannot delete a same-named stack.
        repo.refuse(REFUSALS["rolled_back" if status == "ROLLBACK_COMPLETE" else "stack_state"], stack=stack,
                    stack_id=stacks[0].get("StackId") if status == "ROLLBACK_COMPLETE" else stack,
                    status=status, region=region, failed=_failed(top, region, stack))


def _failed(top: Path, region: str, stack: str) -> str:
    """The first resource that failed, from the stack's events (AWS lists the newest first)."""
    found, error = _aws(top, region, "cloudformation", "describe-stack-events", "--stack-name", stack)
    events = found.get("StackEvents") if isinstance(found, dict) else None
    failed = [event for event in events or [] if isinstance(event, dict)
              and str(event.get("ResourceStatus", "")).endswith("_FAILED")]
    if not failed:
        return f"AWS named no failed resource ({error})" if error else "AWS named no failed resource"
    first = failed[-1]
    return f"{first.get('LogicalResourceId')} failed: {first.get('ResourceStatusReason') or 'no reason given'}"


def _image(top: Path, region: str, pinned: str | None) -> str:
    """Verify ownership of the pinned image, or resolve Canonical's current image on first setup."""
    image, error = pinned, ""
    if pinned is None:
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


def _check_roles(top: Path, region: str, account: str, stack: str, params: dict[str, str]) -> None:
    """Every role the stack made must carry this stack's boundary in AWS, not only in the template."""
    template = json.loads((TEMPLATES / "stack.yml").read_text(encoding="utf-8"))
    boundary = f"arn:aws:iam::{account}:policy/{stack}-boundary"
    for res in template["Resources"].values():
        if res["Type"] != "AWS::IAM::Role" or (res.get("Condition") == "HasSpendStop" and params.get("SpendStop", "0") == "0"):
            continue
        role = res["Properties"]["RoleName"]["Fn::Sub"].replace("${RepoId}", params["RepoId"])
        found, _ = _aws(top, region, "iam", "get-role", "--role-name", role)
        carried = found.get("Role", {}).get("PermissionsBoundary", {}).get("PermissionsBoundaryArn") if isinstance(found, dict) else None
        if carried != boundary:
            repo.refuse(REFUSALS["role_boundary"], role=role, name=f"{stack}-boundary")
