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

from forge import aws, repo

IPV4 = 0.005  # AWS's hourly charge for the machine's public IPv4 address
DISK = 30 * 0.08 / 730  # 30 GiB of gp3 at about $0.08 per GiB a month, per hour
PRICE_FILTERS = (("instanceType", "m7i.xlarge"), ("operatingSystem", "Linux"), ("tenancy", "Shared"),
                 ("preInstalledSw", "NA"), ("capacitystatus", "Used"))


def template_changed(top: Path, region: str, stack: str, repo_id: str) -> bool:
    """True when the stack's deployed template is not the shipped one. Forge reads the template itself
    because a stack tag would be copied onto every resource, which the setup policy allows only at creation."""
    found, error = aws._aws(top, region, "cloudformation", "get-template", "--stack-name", stack)
    body = found.get("TemplateBody") if isinstance(found, dict) else None
    if isinstance(body, str):  # the AWS CLI hands back a JSON template already read; other text stays text
        try:
            body = json.loads(body)
        except ValueError:
            pass
    if body is None:
        repo.refuse(aws.REFUSALS["create"], stack=stack, detail=error or "AWS sent no template", repo_id=repo_id)
    return body != json.loads((aws.TEMPLATES / "stack.yml").read_text(encoding="utf-8"))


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
        found, error = aws._aws(top, region, "lambda", "get-function", "--function-name", name)
        config = found.get("Configuration") if isinstance(found, dict) else None
        if not isinstance(config, dict):
            repo.refuse(aws.REFUSALS["upload"], function=name, detail=error or "AWS sent no function details")
        same = config.get("CodeSha256") == base64.b64encode(hashlib.sha256(data).digest()).decode()
        status = config.get("LastUpdateStatus")
        if same and status == "Successful":
            continue
        done = {}
        if not same or status == "Failed":  # an update that is still running is only waited for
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


def _action_id(top: Path, region: str, stack: str) -> str:
    """Forge's own spend-stop action: the ID its stack reports. Another action on the same budget, such as
    IT ops' own control, is never read or run, even when it reuses the stack's stop policy."""
    found, error = aws._aws(top, region, "cloudformation", "describe-stacks", "--stack-name", stack)
    try:
        action_id = next(output["OutputValue"] for output in found["Stacks"][0]["Outputs"]
                         if output["OutputKey"] == "SpendStopActionId")
    except (TypeError, KeyError, IndexError, StopIteration):
        action_id = None
    if not isinstance(action_id, str):
        repo.refuse(aws.REFUSALS["stop_stuck"], status=f"unreadable ({error})" if error else "missing", budget=stack)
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
    found, error = aws._aws(top, region, "budgets", "describe-budget-actions-for-budget",
                            "--account-id", account, "--budget-name", budget)
    actions = found.get("Actions") if isinstance(found, dict) else None
    if not isinstance(actions, list):
        repo.refuse(aws.REFUSALS["stop_stuck"], status=f"unreadable ({error})", budget=budget)
    if left := next((a for a in actions if isinstance(a, dict) and a.get("ActionId") == action_id), None):
        repo.refuse(aws.REFUSALS["stop_stuck"], status=left.get("Status") or "unreadable", budget=budget)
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
                repo.refuse(aws.REFUSALS["stop_stuck"], status=status, budget=budget)
            return before, status
        status = _run(top, region, base, "REVERSE_BUDGET_ACTION")
    if stop and status == "REVERSE_SUCCESS":
        status = _run(top, region, base, "RESET_BUDGET_ACTION")
    if status not in (("STANDBY",) if stop else ("STANDBY", "REVERSE_SUCCESS")):
        repo.refuse(aws.REFUSALS["stop_stuck"], status=status, budget=budget)
    return before, status


def _spend(top: Path, region: str, account: str, budget: str) -> float:
    """The budget's actual spend this month, as AWS Budgets reports it."""
    found, error = aws._aws(top, region, "budgets", "describe-budget", "--account-id", account, "--budget-name", budget)
    try:
        return float(found["Budget"]["CalculatedSpend"]["ActualSpend"]["Amount"])
    except (TypeError, KeyError, ValueError):
        repo.refuse(aws.REFUSALS["spend"], budget=budget, detail=error or "AWS sent no actual spend")


def _run(top: Path, region: str, base: tuple[str, ...], step: str) -> str:
    """Ask AWS for one step on the action and return its state when AWS has finished. AWS's own state is
    the answer, so a refused step is not an error here."""
    aws._aws(top, region, "budgets", "execute-budget-action", *base, "--execution-type", step)
    return _settled(top, region, base)


def _settled(top: Path, region: str, base: tuple[str, ...]) -> str:
    """The action's state once AWS has finished a step in progress (up to a minute)."""
    status = "unreadable"
    for _ in range(12):
        found, _ = aws._aws(top, region, "budgets", "describe-budget-action", *base)
        status = (found.get("Action", {}).get("Status") if isinstance(found, dict) else None) or "unreadable"
        if not status.endswith("_IN_PROGRESS"):
            break
        time.sleep(5)
    return status
