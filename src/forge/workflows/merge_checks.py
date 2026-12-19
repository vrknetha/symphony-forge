"""Shared GitHub check-run and timeout helpers for checks and CI timing."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from forge import repo
from forge.git import github

REFUSALS = {
    "connection": ("GitHub did not answer while Forge was checking status.", "forge close {item}"),
    "not_green": ("The checks are not green yet: {reason}.", "forge close {item}"),
}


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
