"""Rebuild missing pull-request time stories from the item's own surviving evidence."""
import json
import re
import shutil
import subprocess
import tomllib
from datetime import timedelta
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.workflows import board_facts, time_records
from forge.workflows import plan_records as story

UNREACHABLE = ("Couldn't reach GitHub, so older items' time stories weren't rebuilt; "
               "the next forge close on this machine tries again.")

PAST_PEOPLE = """query PastPeople($owner: String!, $name: String!, $endCursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(first: 100, states: MERGED, after: $endCursor) {
      pageInfo { hasNextPage endCursor }
      nodes { number headRefName mergedAt body
        author { login ... on User { name } }
        mergedBy { login ... on User { name } }
      }
    }
  }
}"""


def people(top: Path) -> list[dict[str, Any]]:
    """Read only the upgrade's surviving identities, including during an outage."""
    return board_facts._cached(top, "past-people", lambda _: None, stale=True) or []


def _past(top: Path) -> list[dict[str, Any]]:
    previous = {pr["headRefName"]: pr for pr in people(top)}

    def fetch(_now: Any) -> list[dict[str, Any]]:
        done = repo.run("gh", "api", "graphql", "--paginate", "-F", "owner={owner}",
                        "-F", "name={repo}", "-f", "query=" + " ".join(PAST_PEOPLE.split()),
                        "--jq", ".data.repository.pullRequests.nodes[]", cwd=top)
        done.check_returncode()
        for line in done.stdout.splitlines():
            pr = json.loads(line)
            branch = pr["headRefName"]
            old = previous.get(branch, {})
            # GitHub can omit a name it supplied before. Preserve that evidence.
            for field in ("author", "mergedBy"):
                actor = pr.get(field) or {}
                before = old.get(field) or {}
                if before.get("login") == actor.get("login") or not actor:
                    actor = {**before, **{key: value for key, value in actor.items() if value}}
                pr[field] = actor
            previous[branch] = {**old, **pr}
        return list(previous.values())

    result = board_facts._cached(top, "past-people", fetch, seconds=0)
    if result is None:
        raise ValueError("The past pull requests could not be read")
    return result


def _json(top: Path, ref: str, path: str) -> dict[str, Any]:
    return story.json_of(story.show(top, ref, path))


def _identity(top: Path, head: str, branch: str) -> tuple[str, dict[str, Any]] | None:
    paths = repo.git("ls-tree", "-r", "--name-only", head, "--", ".factory", cwd=top).splitlines()
    key = board_facts.item_key(branch, paths)
    if key is None:
        return None  # A manually opened PR can use a Forge-looking branch without using Forge.
    state = _json(top, head, repo.state_path(key))
    if not state:
        raise ValueError("The pull request's item state could not be read")
    return key, state


def _checks(top: Path, head: str) -> list[dict[str, Any]]:
    # ponytail: one check-runs request per pushed head in the six-week window; batch through GraphQL if a repo has hundreds.
    # History needs failed attempts too; live readiness reads only the latest attempts.
    done = repo.run("gh", "api", "--paginate", "--method", "GET", "--raw-field", "filter=all",
                    "--raw-field", "per_page=100", "--jq", ".check_runs[]",
                    f"repos/{{owner}}/{{repo}}/commits/{head}/check-runs", cwd=top)
    done.check_returncode()
    text = done.stdout.strip()
    runs = json.loads(text) if text.startswith("[") else [json.loads(line) for line in text.splitlines()]
    if not isinstance(runs, list) or not all(isinstance(run, dict) for run in runs):
        raise ValueError("The check runs could not be read")
    return runs


def rebuild(top: Path, pr: dict[str, Any], *, pushed_head: str = "", read_checks: bool = True) -> tuple[str, dict[str, Any], dict[str, Any]] | None:
    """Fetch the original branch into FETCH_HEAD, even after a squash and branch deletion."""
    if pushed_head:
        head = pushed_head  # First publication just pushed this original history from this checkout.
    else:
        fetched = repo.run("git", "fetch", "-q", "--no-tags", "origin", f"refs/pull/{pr['number']}/head", cwd=top)
        fetched.check_returncode()
        head = repo.git("rev-parse", "FETCH_HEAD", cwd=top)
    identity = _identity(top, head, pr["headRefName"])
    if identity is None:
        return None
    key, state = identity
    paths = [repo.state_path(key)]
    if origin := state.get("from_fix"):
        paths.append(repo.state_path(origin))
    starts = repo.git("log", "--reverse", "--diff-filter=A", "--format=%H", head, "--", *paths,
                      cwd=top).splitlines()
    if not starts:
        raise ValueError("The item's start commit could not be read")
    start = starts[0]
    commits = [start, *repo.git("rev-list", "--reverse", "--ancestry-path", f"{start}..{head}", cwd=top).splitlines()]
    meta = repo.run("git", "log", "--no-walk", "--stdin",
                    "--format=%H%x00%cI%x00%s%x00%aN%x00%aE%x1e",
                    input="\n".join(commits) + "\n", cwd=top)
    meta.check_returncode()
    fields_by_commit = {}
    for record in meta.stdout.split("\x1e"):
        record = record.strip("\r\n")
        if record:
            sha, *fields = record.split("\0")
            fields_by_commit[sha] = fields
    history = [(commit, fields_by_commit[commit], next((one for path in paths
                                    if (one := _json(top, commit, path))), {})) for commit in commits]
    # State timestamps survive rewrites and a fix's move to its task path.
    saved_start = min((at for _, _, one in history for step in one.get("steps", [])
                       if step.get("step") == "start" and (at := time_records.when(step.get("at")))),
                      default=None)
    keys = "|".join(re.escape(name) for name in (key, origin) if name)
    review_subject = re.compile(rf"^Review of (?:{keys}): (blocked|clean)\b")
    reviews = [one for _, (_, subject, _, _), one in history if review_subject.match(subject)]
    # Close pushes each reviewed work head before the review and its result commit afterwards.
    work_heads = {(one.get("review") or {}).get("commit"): number
                  for number, one in enumerate(reviews, 1)}
    events, timings, clean = [], [], []
    number, last_green = 0, None
    for commit, (at, subject, author, email), one in history:
        if commit == start:
            events.append({"id": f"rebuilt-start-{commit}", "item": key, "event": "item started",
                           "at": saved_start.isoformat() if saved_start else at, "by": author, "email": email})
        reviewed = review_subject.match(subject)
        if reviewed:
            last_green = None
            number += 1
            result = one.get("review") or {}
            events.append({"id": f"rebuilt-review-{commit}", "item": key, "event": "review result",
                           "at": at, "round": number, "review_round": number,
                           "commit": result.get("commit"), "rebuilt_commit": commit,
                           "outcome": reviewed[1], "findings": result.get("findings")})
            # A review commit gives an outcome, never the time spent on the review.
            timings.append({"item": key, "step": "review", "round": number,
                            "start": at, "outcome": reviewed[1], "rebuilt_commit": commit})
        eligible = ((one.get("review") or {}).get("status") == "clean"
                    and one.get("status") in ("waiting for checks", "ready"))
        if eligible:
            clean.append({"commit": commit, "at": at, "outcome": "clean"})
        if not reviewed and commit not in work_heads and commit != head:
            continue
        settings = tomllib.loads(story.show(top, commit, "forge.toml") or "")
        required = settings.get("checks", [])
        runs = _checks(top, commit) if read_checks and repo.test_place(settings) == "ci" else []
        runs = [run for run in runs if run.get("head_sha", commit) == commit]
        if pushed_head and runs:  # First publication can be the only read when close skips the wait.
            from forge.workflows import checks
            checks.observe(top, key, commit, required, runs)
        named = [run for run in runs if any(run.get("name") == want
                 or str(run.get("name") or "").startswith(want + " (") for want in required)]
        began = [time_records.when(run.get("started_at")) for run in named]
        ended = [time_records.when(run.get("completed_at")) for run in named]
        complete = (all(any(run.get("name") == want or str(run.get("name") or "").startswith(want + " (")
                            for run in named) for want in required) and named
                    and all(began) and all(ended))
        if complete:
            a, b = min(began), max(ended)
            if b >= a:
                latest = {}
                for run in sorted(named, key=lambda run: run.get("completed_at") or ""):
                    latest[run.get("name")] = run
                green = all(run.get("conclusion") == "success" for run in latest.values())
                timings.append({"item": key, "step": "CI wait", "round": work_heads.get(commit, number),
                                "start": a.isoformat(), "seconds": (b - a).total_seconds(),
                                "outcome": "passed" if green else "unknown"})
                if eligible and green:
                    last_green = max(b, time_records.when(at))
    if "/" in key or pr.get("headRefName", "").startswith("story/"):
        approval_path = repo.state_path(key.split("/")[0])
        approved = repo.git("log", "-1", "--format=%H%x00%cI%x00%aN%x00%aE", "-F",
                            "--grep=Approve the plan: ", head, "--", approval_path, cwd=top)
        if approved:
            commit, at, author, email = approved.split("\0")
            events.append({"id": f"rebuilt-approval-{commit}", "item": key, "event": "plan approved",
                           "approved_at": at, "by": author, "email": email})
    merged_at = pr.get("mergedAt")
    if merged_at:
        state = {**state, "status": "merged"}
        if last_green and time_records.when(merged_at) >= last_green:
            events.append({"id": f"rebuilt-merge-wait-{head}", "item": key, "event": "owner wait start",
                           "reason": "merge", "at": last_green.isoformat(), "round": number})
        events.append({"id": f"rebuilt-finished-{head}", "item": key, "event": "item finished", "at": merged_at})
    # Approval happened before the item started: do not extend the item's unknown span to it.
    began = next(event["at"] for event in events if event["event"] == "item started")
    state = {**state, "steps": [{"step": "start", "at": began},
                               *[s for s in state.get("steps", []) if s.get("step") != "start"]]}
    record = {"events": events, "timings": timings, "state": state,
              "clean_reviews": clean, "rebuilt": True, "start_checked": True, "ended_at": merged_at}
    if origin:
        previous = repo.run("gh", "pr", "list", "--head", f"fix/{origin}", "--state", "all",
                            "--json", "body", cwd=top)
        previous.check_returncode()
        for old in json.loads(previous.stdout):
            if shared := time_records.from_body(old.get("body") or ""):
                record = time_records.merged(record, shared)
    return key, state, record


def seed(body: str, record: dict[str, Any]) -> str:
    """Add evidence inside Forge's section; the usual history writer renders and bounds it."""
    managed = time_records.MANAGED_BLOCK.search(body)
    previous = time_records.HISTORY_SECTION.search(managed[0]) if managed else None
    if previous and not time_records.from_body(body):
        # Keep rendered prose, not provenance comments inside the new JSON comment.
        legacy = re.sub(r"<!--.*?-->", "", previous["content"], flags=re.S)
        record = {**record, "legacy_text": record.get("legacy_text") or legacy.strip()}
    marker = "<!-- forge:time-record " + time_records.record_json(record) + " -->\n"
    if "<!-- forge:begin -->" not in body:
        body = body.rstrip() + "\n\n<!-- forge:begin -->\n<!-- forge:end -->\n"
    def replace(block: re.Match[str]) -> str:
        text = re.sub(r"<!-- forge:time-record \{.*?\} -->\n?", "", block[0], flags=re.S)
        text, count = time_records.HISTORY_SECTION.subn(
            lambda section: section[0].rstrip() + "\n\n" + marker, text, count=1)
        return text if count else text.removesuffix("<!-- forge:end -->") + "## How it went\n\n" + marker + "<!-- forge:end -->"
    return time_records.MANAGED_BLOCK.sub(replace, body, count=1)


def failed(top: Path) -> None:
    try:
        (repo.forge_dir(top) / "backfill-pending").touch()
    except OSError:
        pass
    repo.command_fact("backfill warning", top, lambda: print(UNREACHABLE))


def run(top: Path) -> None:
    """A bounded rebuild. Retries keep the same batch until it is published."""
    from forge.workflows import close_remote, owner_choices

    pending = repo.forge_dir(top) / "backfill-pending"
    repaired = pending.with_name("start-repair-done")
    try:
        pending.touch()
        if not shutil.which("gh"):
            return  # Leave the retry in place, quietly, until GitHub is available.
        github = board_facts.prs(top, fresh=True)
        if github is None or not github["open_complete"] or not all(week["complete"] for week in github["weeks"]):
            raise ValueError("The pull requests could not all be read")
        cutoff = time_records.when(repo.now()) - timedelta(days=42)
        prs = [*github["open"], *[pr for pr in board_facts.merged_prs(github)
                                if time_records.when(pr.get("mergedAt")) and time_records.when(pr["mergedAt"]) >= cutoff]]
        prs.sort(key=lambda pr: pr.get("mergedAt") or "", reverse=True)
        eligible = []
        for pr in {pr["number"]: pr for pr in prs}.values():
            body = pr.get("body") or ""
            shared = time_records.from_body(body)
            history = time_records.HISTORY_SECTION.search(body)
            if not pr.get("headRefName", "").startswith(("fix/", "task/", "story/")) or (
                    shared and (shared.get("start_checked") or not shared.get("rebuilt"))
                    and not (history and "nothing running" in re.sub(r"<!--.*?-->", "", history[0], flags=re.S))):
                continue
            eligible.append(pr)
        # Save the selection before fetching so a retry cannot take another 20.
        if repaired.exists():
            batch = json.loads(repaired.read_text("utf-8") or "[]")
        else:
            batch = [pr["number"] for pr in eligible if not pr.get("mergedAt")]
            batch.extend(pr["number"] for pr in [pr for pr in eligible if pr.get("mergedAt")][:20])
            repaired.write_text(json.dumps(batch), "utf-8")
        for pr in eligible:
            if pr["number"] not in batch:
                continue
            shared = time_records.from_body(pr.get("body") or "")
            rebuilt = rebuild(top, pr, read_checks=not pr.get("mergedAt"))
            if rebuilt is None:
                continue
            key, state, record = rebuilt
            if shared:
                record = time_records.merged(record, shared)
            owner_choices._refresh_record(top, key, state, {**pr, "body": seed(pr.get("body") or "", record)})
        repaired.write_text("[]", "utf-8")  # Finish the batch before unrelated reads can fail.
        _past(top)
        fetched = repo.fetch_tags(cwd=top)
        fetched.check_returncode()
        # The board reads its own known issues and releases when opened; doing
        # that here would fetch every historical PR on a fresh checkout.
        pending.unlink(missing_ok=True)
    except (repo.Refused, subprocess.CalledProcessError, OSError, ValueError, KeyError, TypeError) as error:
        if isinstance(error, repo.Refused) and error.entry is close_remote.REFUSALS["publish"]:
            raise
        failed(top)


def upgrade_fix(top: Path, item: str, state: dict[str, Any]) -> bool:
    if state.get("kind") != "fix":
        return False
    starts = repo.git("log", "--reverse", "--diff-filter=A", "--format=%H", "HEAD", "--",
                      repo.state_path(item), cwd=top).splitlines()
    if not starts:
        return False
    commits = repo.git("log", "--first-parent", "--no-merges", "--format=%H",
                       f"{starts[0]}..HEAD", "--", "forge.toml", cwd=top).splitlines()
    return any(repo._pin(story.show(top, f"{commit}^", "forge.toml") or "")
               != repo._pin(story.show(top, commit, "forge.toml") or "") for commit in commits)
