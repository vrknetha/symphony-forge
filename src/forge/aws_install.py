"""AWS runner setup on a stack that may exist: the template fingerprint, the price, the function code
and lifting a spend stop that is raised or removed."""
from __future__ import annotations

import base64
import hashlib
import json
import tempfile
import time
import zipfile
from pathlib import Path

from forge import aws, repo

IPV4 = 0.005  # AWS's hourly charge for the machine's public IPv4 address
DISK = 30 * 0.08 / 730  # 30 GiB of gp3 at about $0.08 per GiB a month, per hour
PRICE_FILTERS = (("instanceType", "m7i.xlarge"), ("operatingSystem", "Linux"), ("tenancy", "Shared"),
                 ("preInstalledSw", "NA"), ("capacitystatus", "Used"))


def fingerprint() -> str:
    """The shipped template's hash, kept as a stack tag so a rerun knows if the template changed."""
    return hashlib.sha256((aws.TEMPLATES / "stack.yml").read_bytes()).hexdigest()


def hourly(top: Path, region: str) -> float:
    """The machine's On-Demand Linux price in the sponsor region from AWS Pricing (us-east-1), plus the
    address and disk; the $0.198 estimate when the lookup fails."""
    filters = [f"Type=TERM_MATCH,Field={key},Value={value}" for key, value in (*PRICE_FILTERS, ("regionCode", region))]
    found, error = aws._aws(top, "us-east-1", "pricing", "get-products", "--service-code", "AmazonEC2",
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
          f"so it uses about ${aws.HOURLY} an hour.")
    return aws.HOURLY


def _package(code: str) -> bytes:
    """A zip with the same bytes on every laptop: the function's index.js and the shipped handlers,
    App module and guest script that exist in this release, with fixed dates and modes."""
    shipped = [*aws.TEMPLATES.glob("*.mjs"), *aws.TEMPLATES.glob("*.sh"), aws.TEMPLATES.parent / "github_app.mjs"]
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
    template = json.loads((aws.TEMPLATES / "stack.yml").read_text(encoding="utf-8"))
    for resource in template["Resources"].values():
        if resource["Type"] != "AWS::Lambda::Function":
            continue
        name = resource["Properties"]["FunctionName"]["Fn::Sub"].replace("${RepoId}", repo_id)
        data = _package(resource["Properties"]["Code"]["ZipFile"])
        found, _ = aws._aws(top, region, "lambda", "get-function", "--function-name", name)
        deployed = found.get("Configuration", {}).get("CodeSha256") if isinstance(found, dict) else None
        if deployed == base64.b64encode(hashlib.sha256(data).digest()).decode():
            continue
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "code.zip"
            path.write_bytes(data)
            done, error = aws._aws(top, region, "lambda", "update-function-code", "--function-name", name,
                                   "--zip-file", f"fileb://{path}")
        if done is not None:
            done, error = aws._aws(top, region, "lambda", "wait", "function-updated-v2", "--function-name", name)
        if done is None:
            repo.refuse(aws.REFUSALS["upload"], function=name, detail=error)
        print(f"Uploaded Forge's code to {name}.")


def lift_stop(top: Path, region: str, account: str, budget: str) -> None:
    """Before a raised or removed spend stop reaches the stack, reverse a stop action that ran (which
    detaches the deny policy) and reset it, because a stack update does not undo it and AWS runs a
    reversed action again only after a reset. An action that never ran is already STANDBY."""
    base = ("--account-id", account, "--budget-name", budget)
    found, error = aws._aws(top, region, "budgets", "describe-budget-actions-for-budget", *base)
    actions = found.get("Actions") if isinstance(found, dict) else None
    if not isinstance(actions, list):
        repo.refuse(aws.REFUSALS["stop_stuck"], status=f"unreadable ({error})", budget=budget)
    for action in actions:
        status, action_id = action.get("Status"), action.get("ActionId")
        steps = {"STANDBY": (), "REVERSE_SUCCESS": ("RESET_BUDGET_ACTION",)}.get(
            status, ("REVERSE_BUDGET_ACTION", "RESET_BUDGET_ACTION"))
        for step in steps:  # AWS's own state below is the answer, so a refused step is not an error here
            aws._aws(top, region, "budgets", "execute-budget-action", *base, "--action-id", action_id,
                     "--execution-type", step)
        if steps:
            status = _settled(top, region, base, action_id)
        if status != "STANDBY":
            repo.refuse(aws.REFUSALS["stop_stuck"], status=status, budget=budget)
    if actions:
        print("New machines can start again: AWS shows the spend stop's action as STANDBY.")


def _settled(top: Path, region: str, base: tuple[str, ...], action_id: str) -> str:
    """The action's state once AWS has finished a reverse or reset (up to a minute)."""
    status = "unreadable"
    for _ in range(12):
        found, _ = aws._aws(top, region, "budgets", "describe-budget-action", *base, "--action-id", action_id)
        status = (found.get("Action", {}).get("Status") if isinstance(found, dict) else None) or "unreadable"
        if not status.endswith("_IN_PROGRESS"):
            break
        time.sleep(5)
    return status
