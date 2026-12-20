"""Shared GitHub check-run and timeout helpers for checks and CI timing."""
from __future__ import annotations

import json
import re
import subprocess
import time
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

from forge import repo
from forge.git import github
from forge.git.item_records import branch_item
from forge.workflows import event_log, slack_post

ENABLE = "let-the-agent-merge"
REFUSALS = {
    "mixed_removal": ("Removed checks: {names}. Close refuses check removal with other changes.",
                      "land the removal in its own fix. Change only the checks list and test_place, "
                      "and keep only the changes from forge sync in the workflows and AGENTS.md. "
                      "Then close this change."),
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


def required(top: Path, default: str, head: str = "HEAD") -> list[str] | None:
    """A check removal travels alone, apart from its records and synced check guidance."""
    from forge.workflows import fullrun_ships as fullrun, prcheck_ships as prcheck, selection
    from forge.workflows import sync_output as sync
    from forge.workflows import plan_records as story

    after = story.show(top, head, "forge.toml")
    landed = story.show(top, f"origin/{default}", "forge.toml")
    if after == landed:
        return None
    base = repo.git("merge-base", f"origin/{default}", head, cwd=top)
    before = story.show(top, base, "forge.toml")
    old, new = (tomllib.loads(text or "") for text in (before, after))
    previous, current = old.get("checks", []), new.get("checks", [])
    removed = sorted(set(previous) - set(current))
    if not removed:
        return None
    files = repo.git("diff", "--name-only", "--no-renames", "-z",
                     base, head, cwd=top).split("\0")
    workflows = (selection.WORKFLOW_PATH, selection.REVIEW_WORKFLOW_PATH, fullrun.FALLBACK_PATH)
    others = [path for path in files if path and path not in ("forge.toml", *workflows)
              and not path.startswith(event_log.BOOKKEEPING)]
    affected_workflows = [workflow for workflow in workflows if workflow in files]
    sync_agents = others == ["AGENTS.md"] and repo.test_place(old) != repo.test_place(new)
    if affected_workflows or sync_agents:
        cfg = repo._config_text(after or "")
        if sync_agents and sync.synced(top, cfg, base, head, ["AGENTS.md"]):
            others.remove("AGENTS.md")
        if affected_workflows:
            shipped = {**prcheck.ships(top, cfg), **fullrun.ships(top, cfg)}
            for workflow in affected_workflows:
                expected = shipped.get(workflow)
                if workflow == fullrun.FALLBACK_PATH and expected == "":
                    expected = None
                if story.show(top, head, workflow) != expected:
                    others.append(workflow)
    for config in (old, new):
        for key in ("checks", "test_place"):
            config.pop(key, None)
    if others or old != new or set(current) - set(previous):
        repo.refuse(REFUSALS["mixed_removal"], names=", ".join(removed))
    landed = tomllib.loads(landed or "")
    return [name for name in landed.get("checks", []) if name in current]


def replay_file(top: Path, branch: str) -> Path:
    return repo.forge_dir(top) / f"pending-replay-{branch.replace('/', '-')}.json"


def replay_backup_ref(branch: str, original: str) -> str:
    return f"refs/forge/replayed/{branch}/{original}"


def push_replay(top: Path, branch: str, tags: list[str]) -> bool:
    path = replay_file(top, branch)
    if not path.exists():
        return False
    pending = json.loads(path.read_text(encoding="utf-8"))
    original = pending["original"]
    # Earlier review rounds cite commits that the replay drops. This tag lets another machine
    # read them. It is made here, since a fetch that prunes tags would remove an unpushed one.
    kept = f"refs/tags/forge-replayed/{branch}/{original}"
    repo.git("update-ref", kept, original, cwd=top)
    from forge import runner_claim
    if claim := runner_claim.active_for(branch):
        runner_claim.push_branch(top, claim, tags, replay_kept=kept, replay_lease=pending["lease"])
        repo.git("update-ref", "-d", replay_backup_ref(branch, original), cwd=top)
        path.unlink(missing_ok=True)
        return True
    published = repo.run("git", "push", "--no-progress", "--porcelain", "--atomic", "-u",
                         f"--force-with-lease=refs/heads/{branch}:{pending['lease']}",
                         "origin", branch, *tags, kept, cwd=top)
    if published.returncode:
        repo.git("reset", "--keep", original, cwd=top)
    repo.git("update-ref", "-d", replay_backup_ref(branch, original), cwd=top)
    path.unlink()
    if published.returncode:
        item = (branch_item(branch, top) or (branch, {}))[0]
        repo.refuse(("Git refused the replayed push, so Forge restored the original commits in this checkout.",
                     "check the remote branch and reconcile {branch}, then forge close {item}"),
                    branch=branch, item=item)
    slack_post.announce_if_created(top, branch, published.stdout)
    return True


def reconcile(top: Path, branch: str) -> None:
    from forge import runner_claim
    if claim := runner_claim.active_for(branch):
        runner_claim.verify_remote_head(top, claim)
        return
    if replay_file(top, branch).exists():
        return  # Its captured lease protects the old remote history until the final push.
    target = f"refs/remotes/origin/{branch}"
    found = repo.run("git", "ls-remote", "--exit-code", "origin", f"refs/heads/{branch}", cwd=top)
    if found.returncode == 2:  # This branch has not been published yet.
        return
    if found.returncode:
        raise subprocess.CalledProcessError(found.returncode, found.args, found.stdout, found.stderr)
    repo.git("fetch", "-q", "origin", f"+refs/heads/{branch}:{target}", cwd=top)
    if not repo.run("git", "merge-base", "--is-ancestor", target, "HEAD", cwd=top).returncode:
        return
    same = repo.git("rev-parse", "HEAD^{tree}", cwd=top) == repo.git(
        "rev-parse", f"{target}^{{tree}}", cwd=top)
    print("The local and remote branches diverged, as after an amended or rebased commit. "
          + ("Their trees are the same." if same else "Their trees differ."), flush=True)
    merged = repo.run("git", "merge", "--no-edit", target, cwd=top)
    if merged.returncode:
        files = repo.git("diff", "--name-only", "--diff-filter=U", cwd=top).splitlines()
        if files:
            item = (branch_item(branch, top) or (branch, {}))[0]
            repo.refuse(("The merge of the remote branch conflicts in {files}.",
                         "in {path}, resolve the conflicts and commit the merge, then forge close {item}"),
                        files=", ".join(files), path=top, item=item)
        repo.refuse(("The merge of the remote branch failed: {problem}",
                     "in {path}, finish or abort the merge, then retry this command"),
                    problem=merged.stderr.strip(), path=top)
    required(top, repo.default_branch(top))


def blocked_in_ci(top: Path, state: dict) -> bool:
    return (state.get("review") or {}).get("status") == "blocked" and repo.config(top)["test_place"] == "ci"
