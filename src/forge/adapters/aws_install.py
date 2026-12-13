"""AWS runner setup on a stack that may exist: the deployed template, the price, the function code
and lifting a spend stop that is raised or removed."""
from __future__ import annotations

import base64
import hashlib
import json
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

import forge
from forge.git import transport
from forge.state import refuse
from forge.state.settings import RETIRED_AWS_RUNNERS

_ROOT = Path(forge.__file__).parent
TEMPLATES = (_ROOT if __package__ == "forge.adapters" else Path(__file__).parent) / "templates" / "aws"
SETUP_POLICY_PATH = str((TEMPLATES / "forge-setup-policy.json").resolve())
GITHUB_APP = _ROOT / "templates" / "github_app.mjs"
HOURLY = 0.198  # m7i.xlarge with its public address and 30 GiB disk, when the price lookup fails
REFUSALS = {
    "retired": RETIRED_AWS_RUNNERS,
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
        "ask IT ops for the permission set from Forge's setup policy "
        f"({SETUP_POLICY_PATH}, with REPO_ID replaced by {{repo_id}})",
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
        f"({SETUP_POLICY_PATH}, with REPO_ID replaced by {{repo_id}})",
    ),
    "image": (
        "Forge could not confirm Canonical's Ubuntu 24.04 image in {region}: {detail}.",
        "ask IT ops for ssm:GetParameter and ec2:DescribeImages in the Forge setup permission set",
    ),
    "create": (
        "AWS did not make the stack {stack}: {detail}.",
        "ask IT ops for the permission set from Forge's setup policy "
        f"({SETUP_POLICY_PATH}, with REPO_ID replaced by {{repo_id}}), "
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


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "no details"


def _aws(top: Path, region: str, *args: str) -> tuple[Any, str]:
    """One AWS CLI call in the sponsor region: its JSON reply, or None and AWS's last error line."""
    done = transport.run("aws", *args, "--region", region, "--output", "json", cwd=top)
    if done.returncode != 0:
        return None, _last_line(done.stderr or done.stdout)
    try:
        return json.loads(done.stdout or "{}"), ""
    except ValueError:
        return None, "AWS sent a reply Forge cannot read"


IPV4 = 0.005  # AWS's hourly charge for the machine's public IPv4 address
DISK = 30 * 0.08 / 730  # 30 GiB of gp3 at about $0.08 per GiB a month, per hour
PRICE_FILTERS = (("instanceType", "m7i.xlarge"), ("operatingSystem", "Linux"), ("tenancy", "Shared"),
                 ("preInstalledSw", "NA"), ("capacitystatus", "Used"))


def template_changed(top: Path, region: str, stack: str, repo_id: str) -> bool:
    """True when the stack's deployed template is not the shipped one. Forge reads the template itself
    because a stack tag would be copied onto every resource, which the setup policy allows only at creation."""
    found, error = _aws(top, region, "cloudformation", "get-template", "--stack-name", stack)
    body = found.get("TemplateBody") if isinstance(found, dict) else None
    if isinstance(body, str):  # the AWS CLI hands back a JSON template already read; other text stays text
        try:
            body = json.loads(body)
        except ValueError:
            pass
    if body is None:
        refuse(REFUSALS["create"], stack=stack, detail=error or "AWS sent no template", repo_id=repo_id)
    return body != json.loads((TEMPLATES / "stack.yml").read_text(encoding="utf-8"))


def hourly(top: Path, region: str) -> float:
    """The machine's On-Demand Linux price in the sponsor region from AWS Pricing (us-east-1), plus the
    address and disk; the $0.198 estimate when the lookup fails."""
    filters = [f"Type=TERM_MATCH,Field={key},Value={value}" for key, value in (*PRICE_FILTERS, ("regionCode", region))]
    found, error = _aws(top, "us-east-1", "pricing", "get-products", "--service-code", "AmazonEC2",
                            "--filters", *filters)
    try:
        for text in found["PriceList"]:
            for term in json.loads(text)["terms"]["OnDemand"].values():
                for dimension in term["priceDimensions"].values():
                    if (price := float(dimension["pricePerUnit"]["USD"])) > 0:
                        return price + IPV4 + DISK
    except (TypeError, KeyError, ValueError, AttributeError):
        pass
    print(f"Forge could not look up the AWS price ({error or 'no price for m7i.xlarge'}), "
          f"so it uses about ${HOURLY} an hour.")
    return HOURLY


def _package(code: str) -> bytes:
    """A zip with the same bytes on every laptop: the function's index.js and the shipped handlers,
    App module and guest script that exist in this release, with fixed dates and modes."""
    shipped = [*TEMPLATES.glob("*.mjs"), *TEMPLATES.glob("*.sh"), GITHUB_APP]
    files = {"index.js": code.encode(), **{path.name: path.read_bytes() for path in shipped if path.exists()}}
    with tempfile.SpooledTemporaryFile() as out:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as packed:
            for name in sorted(files):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.external_attr = 0o644 << 16
                packed.writestr(info, files[name])
        out.seek(0)
        return out.read()


def sync_code(top: Path, region: str, repo_id: str) -> None:
    """Upload each function's code only when AWS holds a different hash, and wait for AWS to confirm it.
    A failed upload refuses; the next setup compares again and uploads only what is still different."""
    template = json.loads((TEMPLATES / "stack.yml").read_text(encoding="utf-8"))
    for resource in template["Resources"].values():
        if resource["Type"] != "AWS::Lambda::Function":
            continue
        name = resource["Properties"]["FunctionName"]["Fn::Sub"].replace("${RepoId}", repo_id)
        data = _package(resource["Properties"]["Code"]["ZipFile"])
        found, error = _aws(top, region, "lambda", "get-function", "--function-name", name)
        config = found.get("Configuration") if isinstance(found, dict) else None
        if not isinstance(config, dict):
            refuse(REFUSALS["upload"], function=name, detail=error or "AWS sent no function details")
        same = config.get("CodeSha256") == base64.b64encode(hashlib.sha256(data).digest()).decode()
        status = config.get("LastUpdateStatus")
        if same and status == "Successful":
            continue
        done = {}
        if not same or status == "Failed":  # an update that is still running is only waited for
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "code.zip"
                path.write_bytes(data)
                done, error = _aws(top, region, "lambda", "update-function-code", "--function-name", name,
                                       "--zip-file", f"fileb://{path}")
        if done is not None:
            done, error = _aws(top, region, "lambda", "wait", "function-updated-v2", "--function-name", name)
        if done is None:
            refuse(REFUSALS["upload"], function=name, detail=error)
        print(f"Uploaded Forge's code to {name}.")


def _action_id(top: Path, region: str, stack: str) -> str:
    """Forge's own spend-stop action: the ID its stack reports. Another action on the same budget, such as
    IT ops' own control, is never read or run, even when it reuses the stack's stop policy."""
    found, error = _aws(top, region, "cloudformation", "describe-stacks", "--stack-name", stack)
    try:
        action_id = next(output["OutputValue"] for output in found["Stacks"][0]["Outputs"]
                         if output["OutputKey"] == "SpendStopActionId")
    except (TypeError, KeyError, IndexError, StopIteration):
        action_id = None
    if not isinstance(action_id, str):
        refuse(REFUSALS["stop_stuck"], status=f"unreadable ({error})" if error else "missing", budget=stack)
    return action_id


def lift_stop(top: Path, region: str, account: str, budget: str, stop: float) -> str:
    """Before an update that raises or removes the stop, settle the action at the new amount, because a
    stack update does not undo an action that ran. Returns the action's ID for the check after a removal."""
    action_id = _action_id(top, region, budget)
    _settle(top, region, account, budget, action_id, stop)
    return action_id


def stop_settled(top: Path, region: str, account: str, budget: str, stop: float, lifting: bool) -> None:
    """On every setup with a stop, after any update, settle the action again: AWS can run it at the old
    amount while the update is in progress, and an earlier setup can stop between a reverse and its reset.
    Starts are restored only when AWS shows the action as STANDBY."""
    before, after = _settle(top, region, account, budget, _action_id(top, region, budget), stop)
    if after == "EXECUTION_SUCCESS":
        print(f"New machines stay blocked: AWS's actual spend this month has already reached the spend stop of ${stop}.")
    elif lifting or before != after:
        print("New machines can start again: AWS shows the spend stop's action as STANDBY.")


def stop_removed(top: Path, region: str, account: str, budget: str, action_id: str) -> None:
    """After the update that removes the stop, its action must be gone from the budget."""
    found, error = _aws(top, region, "budgets", "describe-budget-actions-for-budget",
                            "--account-id", account, "--budget-name", budget)
    actions = found.get("Actions") if isinstance(found, dict) else None
    if not isinstance(actions, list):
        refuse(REFUSALS["stop_stuck"], status=f"unreadable ({error})", budget=budget)
    if left := next((a for a in actions if isinstance(a, dict) and a.get("ActionId") == action_id), None):
        refuse(REFUSALS["stop_stuck"], status=left.get("Status") or "unreadable", budget=budget)
    print("New machines can start again: AWS shows no spend stop on the budget.")


def _settle(top: Path, region: str, account: str, budget: str, action_id: str, stop: float) -> tuple[str, str]:
    """Reverse an action that ran (which detaches the deny policy) and, for a stop that stays, reset it,
    because AWS runs a reversed action again only after a reset. A stop that stays keeps its block when the
    budget's actual spend has already reached it. A removed stop is not reset, so it cannot run again at the
    old amount before the stack deletes it. Each step waits for AWS to finish the one before; an action
    that never ran is already STANDBY. Returns the action's state before and after."""
    base = ("--account-id", account, "--budget-name", budget, "--action-id", action_id)
    before = status = _settled(top, region, base)
    if status not in ("STANDBY", "REVERSE_SUCCESS"):
        if stop and _spend(top, region, account, budget) >= stop:
            if status != "EXECUTION_SUCCESS":
                refuse(REFUSALS["stop_stuck"], status=status, budget=budget)
            return before, status
        status = _run(top, region, base, "REVERSE_BUDGET_ACTION")
    if stop and status == "REVERSE_SUCCESS":
        status = _run(top, region, base, "RESET_BUDGET_ACTION")
    if status not in (("STANDBY",) if stop else ("STANDBY", "REVERSE_SUCCESS")):
        refuse(REFUSALS["stop_stuck"], status=status, budget=budget)
    return before, status


def _spend(top: Path, region: str, account: str, budget: str) -> float:
    """The budget's actual spend this month, as AWS Budgets reports it."""
    found, error = _aws(top, region, "budgets", "describe-budget", "--account-id", account, "--budget-name", budget)
    try:
        return float(found["Budget"]["CalculatedSpend"]["ActualSpend"]["Amount"])
    except (TypeError, KeyError, ValueError):
        refuse(REFUSALS["spend"], budget=budget, detail=error or "AWS sent no actual spend")


def _run(top: Path, region: str, base: tuple[str, ...], step: str) -> str:
    """Ask AWS for one step on the action and return its state when AWS has finished. AWS's own state is
    the answer, so a refused step is not an error here."""
    _aws(top, region, "budgets", "execute-budget-action", *base, "--execution-type", step)
    return _settled(top, region, base)


def _settled(top: Path, region: str, base: tuple[str, ...]) -> str:
    """The action's state once AWS has finished a step in progress (up to a minute)."""
    status = "unreadable"
    for _ in range(12):
        found, _ = _aws(top, region, "budgets", "describe-budget-action", *base)
        status = (found.get("Action", {}).get("Status") if isinstance(found, dict) else None) or "unreadable"
        if not status.endswith("_IN_PROGRESS"):
            break
        time.sleep(5)
    return status
