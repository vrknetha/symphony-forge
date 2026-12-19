"""Shared GitHub check-run and timeout helpers for checks and CI timing."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from forge import repo
from forge.git import github

ENABLE = "let-the-agent-merge"
REFUSALS = {
    "connection": ("GitHub did not answer while Forge was checking status.", "forge close {item}"),
    "not_green": ("The checks are not green yet: {reason}.", "forge close {item}"),
    "red": ("Checks failed on the pull request: {names}.", "forge work {item}"),
    "evidence_pending": ("Evidence is pending: {reason}.", "forge {command} {item}"),
    "wait_ended": ("The check wait ended: {reason}. No decision is needed. "
                   "Run forge land again to resume without restarting checks.", "forge land {item}"),
    "item_locked": ("Another land run is working on {item}.", "wait for it to end, then forge land {item}"),
    "red_default": ("The full run {run} failed. Hold this task.",
                    "merge the repair fix that forge next shows. Forge starts the full suite on the default branch "
                    "after that fix merges, and this task continues when the suite passes."),
    "pending": ("GitHub has not finished merging the pull request for {item}.", "check the pull request, then forge merge {item}"),
    "retest_failed": ("The combined change failed its tests.\n{tests}", "forge work {item}"),
    "dirty_retest": ("The worktree has uncommitted changes:\n{files}",
                     "commit or set aside these changes, then forge merge {item}"),
}


def evidence_pending(item: str, reason: str, command: str = "close") -> None:
    repo.refuse(REFUSALS["evidence_pending"], reason=reason, command=command, item=item)


def write(top, args, observed, item, evidence, *, receipt=None):
    """After an interrupted write, ask GitHub before sending it again."""
    if receipt is not None and receipt.is_file():
        return None
    for delay in (1, 2, 4, None):
        done = repo.run("gh", *args, cwd=top, retry_github=False)
        if not done.returncode:
            break
        said = (done.stderr + done.stdout).casefold()
        if not github.DIAL_FAILURE.search(done.stderr) and not any(
                marker.casefold() in said for marker in repo.NETWORK):
            return done
        try:
            accepted = observed()
        except (ValueError, TypeError, AttributeError):
            accepted = None
        if accepted:
            done = None
            break
        if accepted is None or delay is None:
            evidence_pending(item, f"confirmation of {evidence} is missing")
        time.sleep(delay)
    if receipt is not None:
        receipt.parent.mkdir(exist_ok=True)
        receipt.touch()
    return done


def timeout_limit(top: Path, sha: str) -> int | None:
    """The generated test job's limit at the checked commit, when available locally."""
    if not sha:
        return None
    workflow = repo.run("git", "show", f"{sha}:.github/workflows/forge.yml", cwd=top)
    job = re.search(r"(?ms)^  tests:[ \t]*\n(.*?)(?=^  \S|\Z)", workflow.stdout)
    cap = re.search(r"(?m)^    timeout-minutes: (\d+)[ \t]*$", job[1]) if job else None
    return int(cap[1]) if cap else None


def cancelled_at_limit(run: dict[str, Any], limit: int | None) -> bool:
    """GitHub can cancel a test job rather than mark it timed out at its time limit."""
    name = str(run.get("name", ""))
    if (limit is None or run.get("status") != "completed" or run.get("conclusion") != "cancelled"
            or not (name == "tests" or name.startswith("tests (")
                    or re.fullmatch(r"test group \d+ of \d+", name))):
        return False
    seconds = _job_runtime_seconds(run)
    if seconds is None:
        return False
    return abs(seconds - limit * 60) <= 60


def _job_runtime_seconds(job: dict[str, Any]) -> float | None:
    """Return elapsed runner time only when GitHub confirms the job actually ran."""
    if not (job.get("runner_id") or any(step.get("started_at") for step in job.get("steps", []))):
        return None
    try:
        return (datetime.fromisoformat(job["completed_at"])
                - datetime.fromisoformat(job["started_at"])).total_seconds()
    except (KeyError, ValueError, TypeError):
        return None


def _action_job(top: Path, item: str, run: dict[str, Any]) -> dict[str, Any] | None:
    """Read the Actions job linked by a check run, if GitHub supplied one."""
    url = str(run.get("details_url", run.get("detailsUrl", "")))
    job_id = re.search(r"/actions/runs/\d+/job/(\d+)(?:\?|$)", url)
    if not job_id:
        return None
    jobs = _ask(top, item, "[.]", f"repos/{{owner}}/{{repo}}/actions/jobs/{job_id[1]}")
    return jobs[0] if jobs else None


def _ask(top: Path, item: str, field: str, endpoint: str, *options: str,
         paginate: bool = True) -> list[dict[str, Any]]:
    # --paginate with "<field>[]" prints one JSON object per line across all pages.
    done = repo.run("gh", "api", *(["--paginate"] if paginate else []),
                    "--jq", f"{field}[]", *options, endpoint, cwd=top, timeout=60)
    if done.returncode == github.CONNECTION_FAILED:
        repo.refuse(REFUSALS["connection"], item=item)
    try:
        text = done.stdout.strip()
        found = (json.loads(text) if text.startswith("[")
                 else [json.loads(line) for line in text.splitlines() if line.strip()]
                 ) if done.returncode == 0 else None
    except ValueError:
        found = None
    if not isinstance(found, list) or not all(isinstance(entry, dict) for entry in found):
        said = (done.stderr.strip() or done.stdout.strip() or "no readable answer").splitlines()[-1]
        reason = said if said.startswith("GitHub did not answer.") else f"GitHub did not answer: {said.rstrip('.')}"
        repo.refuse(REFUSALS["not_green"], reason=reason.rstrip("."),
                    item=item)
    return found
