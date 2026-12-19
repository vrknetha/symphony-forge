"""The board's team facts: each item's one state, the counts, and GitHub's pull request lists.

`board.machine_board` calls `team` once; every surface reads its output and computes nothing of
its own. Keys a later part fills stay null until then.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import shlex
import subprocess
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from forge import repo
from forge.workflows import board_trends, fullrun, releases, status_facts, story, task, time_records

Item = dict[str, Any]

FIX_PATH = ".factory/fixes/"
STATE_PATHS = (".factory/stories", ".factory/fixes")


def landed_fixes(top: Path, landed: str) -> set[str]:
    return repo.command_fact(("landed fix paths", landed), top, lambda: set(repo.git(
        "ls-tree", "-r", "--name-only", landed, "--", FIX_PATH, cwd=top).splitlines()))


def merge_dates(top: Path, landed: str) -> tuple[dict[str, tuple[str, str]], dict[str, tuple[str, str]]]:
    """Keep the newest addition for the queue's age and the first for release membership."""
    log = repo.git("log", "--first-parent", "--diff-filter=A", "--no-renames",
                   "--format=%x00%H %cI%x00", "--name-only", landed, "--", *STATE_PATHS,
                   cwd=top).split("\0")[1:]
    newest, first = {}, {}
    for header, paths in zip(log[::2], log[1::2]):
        commit, date = header.split()
        for path in paths.splitlines():
            if path.endswith(".json"):
                newest.setdefault(path, (commit, date))
                first[path] = (commit, date)
    return newest, first


def unreleased_commits(top: Path, landed: str, merges: dict[str, tuple[str, str]],
                       tagged: str | None = None, previous_tag: str | None = None) -> set[str]:
    tags = [previous_tag] if previous_tag else []
    if tagged is None:
        tags = [tag for tag in repo.git("tag", "--merged", landed, cwd=top).splitlines()
                if releases.VERSION.fullmatch(tag)]
    return (set(repo.git("rev-list", "--first-parent", landed,
                         *(f"^refs/tags/{tag}" for tag in tags), cwd=top).splitlines())
            if tags else {commit for commit, _ in merges.values()})


def task_outcomes(top: Path, landed: str, newest: dict[str, tuple[str, str]]) -> dict[str, str]:
    """Retain only outcome lines; older commits put them before the final Git trailer block."""
    tasks = {path: commit for path, (commit, _) in newest.items() if "/tasks/" in path}
    if not tasks:
        return {}
    outcomes: dict[str, list[str]] = {commit: [] for commit in tasks.values()}
    command = [shutil.which("git") or "git", "log", "--first-parent", "--diff-filter=A",
               "--no-renames", "--grep=^Forge-story-done: ", "--format=%x00%H%n%B",
               landed, "--", STATE_PATHS[0]]
    with subprocess.Popen(command, cwd=top, stdout=subprocess.PIPE, text=True,
                          encoding="utf-8", errors="replace") as result:
        assert result.stdout is not None
        lines = None
        for line in result.stdout:
            if line.startswith("\0"):
                lines = outcomes.get(line[1:].strip())
            elif lines is not None and line.startswith("Forge-story-done: "):
                lines.append(line)
        if result.wait():
            raise subprocess.CalledProcessError(result.returncode, command)
    return {path: "".join(outcomes[commit]) for path, commit in tasks.items()}


def queue_history(top: Path, landed: str, newest: dict[str, tuple[str, str]],
                  first: dict[str, tuple[str, str]], cutoff: datetime) -> Item:
    fixes = landed_fixes(top, landed)
    unreleased = unreleased_commits(top, landed, first)
    omitted = {path for path in fixes if path in first and first[path][0] not in unreleased
               and (at := time_records.when(newest[path][1])) is not None and at < cutoff}
    return {"landed_fixes": fixes, "omitted_fixes": omitted, "merges": first, "unreleased": unreleased}


def machine_next(lines: list[str]) -> dict[str, str | None]:
    """Only the first Next line can be offered as a runnable step."""
    warnings = [line for line in lines if line.endswith(". Please merge one first.")]
    lines = [line for line in lines if line not in warnings]
    line = next((line for line in lines if line.startswith("Next: ")), None)
    command = line.removeprefix("Next: ") if line else ""
    try:
        words = shlex.split(command, comments=True)
    except ValueError:
        words = []
    # Treat shell operators outside quotes as syntax, but allow quoted titles containing them.
    lexer = shlex.shlex(command, posix=False, punctuation_chars=";&|<>`$()")
    lexer.whitespace_split = True
    try:
        syntax = list(lexer)
    except ValueError:
        syntax = [";"]
    unsafe = any(token and all(c in ";&|<>`$()" for c in token) for token in syntax)
    runnable = (len(words) >= 2 and words[0] == "forge" and not unsafe
                and not any(token in ("then", "or") for token in syntax)
                and not re.search(r"<[^>]*>|\$\(|`|[\r\n]", command))
    if runnable:
        from forge.cli import _parser
        try:
            _parser().parse_args(words[1:])
        except repo.Refused:
            runnable = False
    # A trailing shell comment explains the worker; it is not part of the command.
    if runnable:
        command = shlex.join(words) if "#" in command else command
    return {"command": command if runnable else None,
            "line": "\n".join([next((text for text in lines if not text.startswith("Next: ")),
                                     "Nothing in progress."), *warnings]),
            "step": line.removeprefix("Next: ") if line else None}


STORY_STATES = ("done", "building", "approved, not started", "waiting for approval", "planning", "no plan yet")
IN_PROGRESS_STATES = ("building", "in progress", "ready to merge")  # the board page's In progress group
WORK_STATES = ("done", "ready to merge", "in progress", "to do")
FIELDS = "headRefName,headRefOid,state,title,body,mergedAt,mergedBy,author,number,url,isDraft,updatedAt,files"
QUEUE_OPEN = "headRefName,headRefOid,body,url,isDraft,isCrossRepository"
NUMBERS_MERGED = "headRefName,number,state,mergedAt,files"


# The explicit query retains GitHub's own occurrence ids; gh pr list's default rollup does not.
CHECKS_QUERY = """query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    pullRequests(first: 25, states: OPEN, orderBy: {field: CREATED_AT, direction: DESC}) {
      nodes { number headRefName headRefOid title url isDraft body
        commits(last: 1) { nodes { commit { oid statusCheckRollup {
          contexts(first: 100) { pageInfo { hasNextPage } nodes {
            __typename
            ... on CheckRun { databaseId name status conclusion startedAt completedAt
              checkSuite { status conclusion workflowRun { workflow { id name } } } }
            ... on StatusContext { id context state createdAt }
          } }
        } } } }
      }
    }
  }
}"""


def machine_prs(top: Path) -> list[Item]:
    """One request for the newest 25 open PRs, cached across command invocations for 60s."""
    _rollup, _when = status_facts.rollup, status_facts.parsed_when

    cache = repo.forge_dir(top) / "checks-cache.json"
    fetched_at = repo.now()
    now = _when(fetched_at)
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        at = _when(saved.get("fetched_at"))
        if now and at and 0 <= (now - at).total_seconds() < 60 and isinstance(saved.get("prs"), list):
            return [{**pr, "checks_fetched_at": saved["fetched_at"]} for pr in saved["prs"]]
    except (OSError, ValueError, AttributeError):
        pass
    done = repo.run("gh", "api", "graphql", "-F", "owner={owner}", "-F", "name={repo}",
                    "-f", f"query={' '.join(CHECKS_QUERY.split())}", cwd=top) if shutil.which("gh") else None
    try:
        response = json.loads(done.stdout) if done and done.returncode == 0 else {}
        prs = response["data"]["repository"]["pullRequests"]["nodes"]
        if response.get("errors") or not isinstance(prs, list) or not all(isinstance(p, dict) for p in prs):
            return []
    except (ValueError, KeyError, TypeError):
        return []  # An expired answer must not hide a failed check while GitHub is unreachable.
    for pr in prs:
        for check in _rollup(pr):
            if check.get("conclusion") != "CANCELLED" or not isinstance(check.get("databaseId"), int):
                continue
            annotations = repo.run("gh", "api", "--paginate", "--slurp",
                f"repos/{{owner}}/{{repo}}/check-runs/{check['databaseId']}/annotations?per_page=100", cwd=top)
            try:
                pages = json.loads(annotations.stdout) if annotations.returncode == 0 else []
                check["timeout"] = any("has exceeded the maximum execution time of" in str(a.get("message", ""))
                                       for page in pages if isinstance(page, list)
                                       for a in page if isinstance(a, dict))
            except (ValueError, TypeError):
                pass  # Without GitHub's annotation, a cancellation is a failure, not a guessed timeout.
    temp = cache.with_name(f"checks-cache-{os.getpid()}.tmp")
    try:
        temp.write_text(json.dumps({"fetched_at": fetched_at, "prs": prs}), encoding="utf-8")
        os.replace(temp, cache)
    except OSError:
        pass  # A read-only/full Git directory must not prevent a view.
    finally:
        temp.unlink(missing_ok=True)
    return [{**pr, "checks_fetched_at": fetched_at} for pr in prs]


def item_key(branch: str, paths: list[str]) -> str | None:
    """An item's own state identifies a Forge branch; its prefix alone does not."""
    for path in paths:
        fix = re.fullmatch(r"\.factory/fixes/([^/]+)\.json", path)
        plan = re.fullmatch(r"\.factory/stories/([^/]+)/story\.json", path)
        part = re.fullmatch(r"\.factory/stories/([^/]+)/tasks/([^/]+)\.json", path)
        if fix and branch == f"fix/{fix[1]}":
            return fix[1]
        if plan and branch == f"story/{plan[1]}":
            return plan[1]
        if part and branch == f"task/{part[1]}-{part[2]}":
            return f"{part[1]}/{part[2]}"
    return None


def through_forge(pr: Item) -> bool:
    branch = str(pr.get("headRefName") or "")
    if not branch.startswith(("story/", "task/", "fix/")):
        return False
    files = pr.get("files")
    if time_records.view_body(pr.get("body") or "") or not isinstance(files, list) or len(files) >= 100:
        return True  # Missing or capped file evidence cannot establish that the state is absent.
    return item_key(branch, [file["path"] for file in files if isinstance(file, dict)
                             and isinstance(file.get("path"), str)]) is not None


def full_weeks(now: datetime, count: int) -> list[datetime]:
    """The Mondays (00:00 UTC) that start the last `count` full weeks, oldest first."""
    now = now.astimezone(timezone.utc)
    monday = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=now.weekday())
    return [monday - timedelta(weeks=n) for n in range(count, 0, -1)]


def _cached(top: Path, name: str, fetch: Any, *, stale: bool = False, seconds: float = 60) -> Any:
    """Serialize readers through the fetch and write, then let waiters reuse the answer."""
    from forge.state.locks import _one_at_a_time
    with ExitStack() as guard:
        try:
            guard.enter_context(_one_at_a_time(repo.forge_dir(top) / f"{name}.lock"))
        except OSError:
            pass  # A read-only Git directory must not prevent a view.
        return _read_cached(top, name, fetch, stale=stale, seconds=seconds)


def _read_cached(top: Path, name: str, fetch: Any, *, stale: bool, seconds: float) -> Any:
    cache = repo.forge_dir(top) / f"{name}.json"
    now = time_records.when(repo.now()) or datetime.now(timezone.utc)
    previous = None
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        previous = saved.get("data")
        at = time_records.when(saved.get("fetched_at"))
        if at and 0 <= (now - at).total_seconds() < seconds and "data" in saved:
            return saved["data"]
    except (OSError, ValueError, AttributeError):
        pass
    if not shutil.which("gh"):
        return previous if stale else None
    data = fetch(now)
    if data is None:
        return previous if stale else None
    temp = cache.with_name(f"{name}-{os.getpid()}.tmp")
    try:
        temp.write_text(json.dumps({"fetched_at": repo.now(), "data": data}), encoding="utf-8")
        os.replace(temp, cache)
    except OSError:
        pass  # A read-only Git directory must not prevent a view.
    finally:
        temp.unlink(missing_ok=True)
    return data


def _listing(top: Path, state: str, *args: str, fields: str = FIELDS, limit: str = "1000") -> list[Item] | None:
    done = repo.run("gh", "pr", "list", "--state", state, "--limit", limit, "--json", fields, *args, cwd=top)
    try:
        rows = json.loads(done.stdout) if done.returncode == 0 else None
    except ValueError:
        return None
    return rows if isinstance(rows, list) and all(isinstance(r, dict) for r in rows) else None


def queue_prs(top: Path, pool: ThreadPoolExecutor, *, numbers: bool) -> tuple[Future[Item | None], Future[list[Item]]]:
    open_fields = QUEUE_OPEN + (",number,state" if numbers else "")
    opened = pool.submit(_listing, top, "open", fields=open_fields)
    github = pool.submit(prs, top, fresh=True, open_read=opened,
                         merged_fields=(NUMBERS_MERGED if numbers else "headRefName") + ",isCrossRepository")

    def checks() -> list[Item]:
        return [] if opened.result() == [] else machine_prs(top)  # Only a successful empty list can skip checks.

    return github, pool.submit(checks)


def recovery_pr_history(top: Path, branches: set[str]) -> dict[str, set[str]]:
    """Check exact heads in batches, beyond recent merges. Omit incomplete answers."""
    found: dict[str, set[str]] = {}
    if not branches or not shutil.which("gh"):
        return found
    names = sorted(branches)
    for offset in range(0, len(names), 150):
        batch = {f"head_{name.encode().hex()}": name for name in names[offset:offset + 150]}
        fields = " ".join(
            f"{alias}: pullRequests(first: 25, headRefName: {json.dumps(name)}) "
            "{ nodes { state isCrossRepository } pageInfo { hasNextPage } }" for alias, name in batch.items())
        query = ("query FinishedFolders($owner: String!, $name: String!) { "
                 "repository(owner: $owner, name: $name) { " + fields + " } }")
        done = repo.run("gh", "api", "graphql", "-F", "query=@-", "-F", "owner={owner}", "-F", "name={repo}",
                        input=query, cwd=top, timeout=10)
        try:
            response = json.loads(done.stdout) if not done.returncode else {}
            pages = response["data"]["repository"]
            if response.get("errors") or not isinstance(pages, dict):
                break
        except (ValueError, TypeError, KeyError):
            break
        for alias, name in batch.items():
            try:
                page = pages[alias]
                rows = page["nodes"]
                if (page["pageInfo"]["hasNextPage"] is False and isinstance(rows, list)
                        and all(row["state"] in ("OPEN", "CLOSED", "MERGED")
                                and type(row["isCrossRepository"]) is bool for row in rows)):
                    found[name] = {row["state"] for row in rows if not row["isCrossRepository"]}
            except (TypeError, KeyError):
                continue
    return found


def queue_listing(top: Path, state: str, fields: str) -> list[Item]:
    if not shutil.which("gh"):
        return []
    return [row for row in _listing(top, state, fields=fields) or [] if isinstance(row.get("headRefName"), str)]


def same_repo_branches(rows: list[Item]) -> set[str]:
    return {row["headRefName"] for row in rows if row.get("isCrossRepository") is not True
            and isinstance(row.get("headRefName"), str)}


def save_open_snapshot(top: Path, opened: list[Item]) -> None:
    """Keep the last successful open pull request list in the existing PR cache."""
    from forge.state.locks import _one_at_a_time
    cache = repo.forge_dir(top) / "prs-cache.json"
    with ExitStack() as guard:
        try:
            guard.enter_context(_one_at_a_time(repo.forge_dir(top) / "prs-cache.lock"))
        except OSError:
            pass
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                saved = {}
        except (OSError, ValueError):
            saved = {}
        saved["open_snapshot"] = opened
        temp = cache.with_name(f"prs-cache-{os.getpid()}.tmp")
        try:
            temp.write_text(json.dumps(saved), encoding="utf-8")
            os.replace(temp, cache)
        except OSError:
            pass
        finally:
            temp.unlink(missing_ok=True)


def cached_open_prs(top: Path) -> list[Item]:
    """Read the last successful open pull request snapshot without calling GitHub."""
    cache = repo._common_path(top) / "forge" / "prs-cache.json"
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(saved, dict):
        return []
    rows = saved.get("open_snapshot")
    if not isinstance(rows, list):
        data = saved.get("data")
        rows = data.get("open") if isinstance(data, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def cached_prs(top: Path) -> Item | None:
    """Read the board's inventory within its usual cache lifetime, without a GitHub request."""
    return _cached(top, "prs-cache", lambda _: None)


def prs(top: Path, *, fresh: bool = False, people: bool = False, merged_fields: str = FIELDS,
        open_read: Future[list[Item] | None] | None = None) -> Item | None:
    """Open pull requests, and the merged ones searched one week at a time for six full weeks and
    this one. Past weeks live a day; open and current-week lists live a minute.
    Only people may use expired records during an outage. Fresh reads can select only the fields
    their caller uses; cached reads always keep the complete board records.
    A caller may share its pending open-list read with its checks query."""
    # ponytail: a week over 1,000 merges shows unknown, search by day if a team needs it.
    def fetch(now: datetime) -> Item | None:
        # Validate each body's revision against GitHub; file lists also require
        # the same immutable PR head. People and other metadata always refresh.
        previous_rows = {}
        if not fresh:
            try:
                previous = json.loads((repo.forge_dir(top) / "prs-cache.json").read_text("utf-8"))["data"]
                previous_rows = {(pr["number"], pr["headRefOid"]): pr
                         for week in previous["weeks"] for pr in week["prs"]
                         if isinstance(pr.get("number"), int) and pr.get("headRefOid")
                         and isinstance(pr.get("files"), list)}
            except (OSError, ValueError, KeyError, TypeError):
                pass
        day_counts = Counter(str(pr.get("mergedAt") or "")[:10] for pr in previous_rows.values())
        # Board restoration and backfill share these windows. The first Monday
        # is at least 42 days ago, including the cutoff on a Sunday (48 days).
        starts = [*full_weeks(now, 6), full_weeks(now + timedelta(weeks=1), 1)[0]]
        def week(start: datetime) -> list[Item] | None:
            def listing(_now: datetime) -> list[Item] | None:
                query = f"merged:{start:%Y-%m-%d}..{start + timedelta(days=6):%Y-%m-%d}"
                if previous_rows:
                    # The last read tells us where pagination would serialize a
                    # busy week. Cover the same seven days in parallel ranges
                    # sized for GitHub's 100-row pages; never truncate a range.
                    ranges, low, count = [], start, 0
                    for offset in range(7):
                        day = start + timedelta(days=offset)
                        size = day_counts.get(f"{day:%Y-%m-%d}", 0)
                        if count and count + size > 100:
                            ranges.append((low, day - timedelta(days=1)))
                            low, count = day, 0
                        count += size
                    ranges.append((low, start + timedelta(days=6)))
                    def metadata(bounds: tuple[datetime, datetime]) -> list[Item] | None:
                        return _listing(top, "merged", "--search",
                                        f"merged:{bounds[0]:%Y-%m-%d}..{bounds[1]:%Y-%m-%d}",
                                        fields=FIELDS.replace(",body", "").removesuffix(",files"))
                    with ThreadPoolExecutor(len(ranges)) as pages:
                        found = list(pages.map(metadata, ranges))
                    if None in found:
                        return None
                    rows = [pr for page in found if page is not None for pr in page]
                    if len(rows) >= 1000:  # Preserve the weekly ceiling and its unknown counts.
                        rows = metadata((start, start + timedelta(days=6)))
                    elif len(ranges) > 1:
                        rows.sort(key=lambda pr: pr.get("number", 0), reverse=True)
                    if rows is None:
                        return None
                    restored, missing = [], []
                    for pr in rows:
                        old = previous_rows.get((pr.get("number"), pr.get("headRefOid")), {})
                        if (pr.get("updatedAt") and pr["updatedAt"] == old.get("updatedAt")
                                and isinstance(old.get("body"), str)):
                            restored.append({**pr, "body": old["body"], "files": old["files"]})
                        else:
                            missing.append(pr)
                    if not missing:
                        return restored
                    if len(missing) == 1 and isinstance(missing[0].get("number"), int):
                        done = repo.run("gh", "pr", "view", str(missing[0]["number"]), "--json", FIELDS, cwd=top)
                        try:
                            record = json.loads(done.stdout) if done.returncode == 0 else None
                        except ValueError:
                            return None
                        if not (isinstance(record, dict) and isinstance(record.get("body"), str)
                                and isinstance(record.get("files"), list)
                                and record.get("number") == missing[0]["number"]
                                and record.get("headRefName") == missing[0].get("headRefName")):
                            return None
                        by_number = {pr["number"]: pr for pr in [*restored, record]}
                        return [by_number[pr["number"]] for pr in rows]
                    updates = [pr.get("updatedAt") for pr in missing]
                    if all(isinstance(at, str) and time_records.when(at) for at in updates):
                        # Several changed bodies need only their updated slice, not every
                        # large historical body in the week. Require every missing row.
                        changed = _listing(top, "merged", "--search",
                                           query + f" updated:{min(updates)}..*")
                        records = {pr.get("number"): pr for pr in changed or []
                                   if isinstance(pr.get("body"), str) and isinstance(pr.get("files"), list)}
                        if all(pr.get("number") in records and
                               records[pr["number"]].get("headRefName") == pr.get("headRefName") for pr in missing):
                            by_number = {pr["number"]: pr for pr in restored}
                            by_number.update(records)
                            return [by_number[pr["number"]] for pr in rows]
                return _listing(top, "merged", "--search", query, fields=merged_fields if fresh else FIELDS)
            return (listing(now) if fresh or start == starts[-1] else
                    _cached(top, f"prs-week-{start:%Y-%m-%d}", listing, seconds=86400))
        opened = (open_read.result() if open_read is not None else
                  _listing(top, "open", fields=FIELDS.removesuffix(",files") + ",isCrossRepository"))
        if opened is not None and fresh:
            save_open_snapshot(top, opened)
        if opened is None and not fresh:
            return None
        with ThreadPoolExecutor(len(starts) + 2) as pool:
            # Repositories that needed older parts before will usually need them
            # again. Refresh that small inventory beside the weekly requests.
            older_read = (pool.submit(merged_before_weeks, top)
                          if any(repo.forge_dir(top).glob("prs-older-*-cache.json")) else None)
            lists = list(pool.map(week, starts))
            if older_read is not None:
                older_read.result()
        if not fresh and (opened is None or None in lists):
            return None
        weeks = []
        for start, found in zip(starts, lists):
            # A capped week need not hold all of its rows, so its counts are unknown.
            weeks.append({"start": start.isoformat(), "prs": found or [],
                          "complete": found is not None and len(found) < 1000})
        open_rows = opened if opened is not None else cached_open_prs(top)
        return {"open": open_rows, "open_complete": opened is not None and len(opened) < 1000,
                "weeks": weeks, **({"available": opened is not None and None not in lists} if fresh else {})}
    if fresh:
        return fetch(time_records.when(repo.now()) or datetime.now(timezone.utc))
    current = repo.command_fact("github prs", top, lambda: _cached(top, "prs-cache", fetch))  # one try a command
    return (_cached(top, "prs-cache", lambda _: None, stale=True)
            if current is None and people else current)


def person(record: Item | str | None = None, name: str | None = None, *, field: str | None = None,
           names: dict | None = None) -> Item:
    """Use a loaded login and keep its name; a login alone is also a visible name."""
    if field:
        actors = record if isinstance(record, dict) else {}
        summary = actors.get("summary") or {}
        event = next((entry for entry in actors.get("events", [])
                      if entry.get("event") == {"started_by": "item started", "approved_by": "plan approved"}[field]), {})
        record = ({"name": summary.get(field), "login": summary.get(field + "_login")}
                  if summary.get(field) or summary.get(field + "_login")
                  else {"name": event.get("by"), "login": event.get("by_login"), "email": event.get("email")})
    record = {"login": record} if isinstance(record, str) else record or {}
    login = record.get("login")
    display = record.get("name") or name or login
    identity = ("login", login.casefold()) if login else (
        ("email", record["email"].casefold()) if record.get("email") else None)
    if names is not None and identity and display:
        display = names.setdefault(identity, display)
    return {"name": display, "login": login}


def merged_before_weeks(top: Path, branches: set[str] | None = None) -> dict[str, Item]:
    """Older merged names, with bodies only for the parts the board still needs.
    The list keeps its original 1,000-PR ceiling and daily lifetime."""
    now = time_records.when(repo.now()) or datetime.now(timezone.utc)
    cutoff = full_weeks(now, 6)[0] - timedelta(days=1)
    def names(_now: datetime) -> list[Item] | None:
        return _listing(top, "merged", "--search", f"merged:*..{cutoff:%Y-%m-%d}",
                        fields="headRefName,number,mergedAt")
    found = {pr["headRefName"]: pr for pr in _cached(
        top, f"prs-older-{cutoff:%Y-%m-%d}-cache", names, seconds=86400) or []
        if isinstance(pr.get("headRefName"), str)}
    if branches is None:
        return found
    needed = {branch: pr for branch, pr in found.items() if branch in branches}
    def read(branch: str) -> tuple[str, Item]:
        if "body" in needed[branch]:
            return branch, needed[branch]  # An unexpired full record from an earlier release.
        def fetch(_now: datetime) -> list[Item] | None:
            # "*..day" rather than "<day": cmd.exe reads "<" in a gh.cmd argument as a redirect.
            return _listing(top, "merged", "--head", branch, "--search", f"merged:*..{cutoff:%Y-%m-%d}")
        rows = _cached(top, f"prs-older-{cutoff:%Y-%m-%d}-{branch.replace('/', '-')}-cache",
                       fetch, seconds=86400) or []
        return branch, next((pr for pr in reversed(rows) if pr.get("headRefName") == branch), needed[branch])
    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(read, sorted(needed)))


def details(top: Path) -> list[Item]:
    """The last 25 merged pull requests with their files and checks, for the success numbers,
    cached for a minute like the lists."""
    return _cached(top, "prs-details-cache", lambda now: _listing(
        top, "merged", fields="headRefName,state,mergedAt,files,statusCheckRollup",
        limit="25")) or []


def clean(text: str) -> str:  # safe inside double quotes in POSIX, PowerShell and cmd
    return " ".join(re.sub(r"[^A-Za-z0-9 .,:;/_=()-]", " ", text).split())


def _config(top: Path) -> Item:
    try:
        return repo.config(top)
    except repo.Refused:
        # Optional run notices must not hide next's unreadable-worktree report.
        return {}


def full_workflow(cfg: Item) -> str | None:
    """The workflow whose scheduled and manual runs are Forge's full test run, if the repo has one."""
    return cfg.get("full_suite_workflow") or ("forge.yml" if repo.test_place(cfg) == "ci" else None)


def nightly_full_run(top: Path, now: datetime) -> Item | None:
    """Show the current overdue nightly run and only trust GitHub's first-attempt receipt."""
    cfg = _config(top)
    if not fullrun.fallback_eligible(top, cfg):
        return None
    now = now.astimezone(timezone.utc)
    slot = (now - timedelta(hours=3)).replace(hour=3, minute=0, second=0, microsecond=0)
    if now < slot + timedelta(minutes=30):
        return None
    end = slot + timedelta(days=1)
    branch = repo.default_branch(top)
    workflow = "forge.yml"
    period = f"{slot:%Y-%m-%dT%H:%M:%SZ}..{end:%Y-%m-%dT%H:%M:%SZ}"
    fallback = fullrun.FALLBACK_PATH.rsplit("/", 1)[-1]
    recovery = "Check GitHub Actions. If no full test run appears, start the full test workflow there."

    def read_runs(name: str, event: str) -> list[tuple[datetime, int, Item]] | None:
        runs = []
        for page in range(1, 11):
            response = repo.run("gh", "api", f"repos/{{owner}}/{{repo}}/actions/workflows/{name}/runs",
                                "--method", "GET", "--raw-field", f"event={event}",
                                "--raw-field", f"branch={branch}", "--raw-field", f"created={period}",
                                "--raw-field", "per_page=100", "--raw-field", f"page={page}", cwd=top)
            if response.returncode:
                return None
            try:
                data = json.loads(response.stdout)
                rows = data.get("workflow_runs")
                count = data.get("total_count")
            except (ValueError, AttributeError):
                return None
            if (type(count) is not int or count < 0 or not isinstance(rows, list)
                    or len(rows) < min(100, max(0, count - (page - 1) * 100))):
                return None
            for row in rows:
                if not isinstance(row, dict):
                    return None
                at = time_records.when(row.get("created_at"))
                run_id = row.get("id")
                if (at is None or type(run_id) is not int or run_id <= 0
                        or not isinstance(row.get("head_branch"), str) or not isinstance(row.get("event"), str)):
                    return None
                if row["head_branch"] == branch and row["event"] == event and slot <= at < end:
                    runs.append((at, run_id, row))
            if count <= page * 100:
                return runs
        return None

    def valid_url(value: Any) -> str | None:
        if not isinstance(value, str) or not value.startswith("https://") or "\n" in value:
            return None
        return value

    def actions_url(run: Item | None = None) -> str | None:
        run_url = valid_url((run or {}).get("html_url"))
        if run_url and re.search(r"/actions/runs/\d+$", run_url):
            return re.sub(r"/actions/runs/\d+$", "/actions", run_url)
        response = repo.run("gh", "repo", "view", "--json", "url", "--jq", ".url", cwd=top)
        base = valid_url(response.stdout.strip()) if response.returncode == 0 else None
        return base.rstrip("/") + "/actions" if base else None

    def fetch(_now: datetime) -> Item:
        with ThreadPoolExecutor(3) as pool:
            scheduled = pool.submit(read_runs, workflow, "schedule")
            manual = pool.submit(read_runs, workflow, "workflow_dispatch")
            fallback_runs = pool.submit(read_runs, fallback, "schedule")
            reads = (scheduled.result(), manual.result())
            checks = fallback_runs.result()
        first = min(checks, key=lambda row: row[:2])[2] if checks else None
        confirmed_id = None
        pending = bool(first and first.get("run_attempt") == 1
                       and first.get("status") in ("queued", "in_progress", "waiting", "requested"))
        if first:
            response = repo.run("gh", "api",
                                f"repos/{{owner}}/{{repo}}/actions/runs/{first['id']}/attempts/1/jobs", cwd=top)
            try:
                jobs = json.loads(response.stdout).get("jobs") if response.returncode == 0 else None
                steps = [step for job in jobs if isinstance(job, dict)
                         for step in job.get("steps", []) if isinstance(step, dict)] if isinstance(jobs, list) else []
                confirmed_id = next((int(match[1]) for step in steps if step.get("conclusion") == "success"
                                     and isinstance(step.get("name"), str)
                                     and (match := re.fullmatch(r"Confirmed full run (\d+)", step["name"]))
                                     and int(match[1]) > 0), None)
            except (ValueError, AttributeError, TypeError):
                pass

        if not confirmed_id and any(reads):
            return {}
        actions = actions_url(first)
        if confirmed_id and actions:
            return {"title": "Nightly full test run started", "detail": "Forge confirmed the full test run.",
                    "url": f"{actions}/runs/{confirmed_id}", "link_label": "View the full test run"}
        notice = {"title": "Forge could not confirm the nightly full test run", "detail": recovery,
                  "url": actions, "link_label": "Open GitHub Actions"}
        if not confirmed_id and (first is None or pending) and all(rows is not None for rows in reads):
            notice["title"] = "Nightly full tests are overdue"
            if pending:
                notice["detail"] = "The fallback check is still running."
        return notice

    key = hashlib.sha256(f"{workflow}\0{branch}".encode()).hexdigest()[:12]
    return _cached(top, f"nightly-full-run-{key}-cache", fetch, seconds=60) or None


def full_run_repaired(top: Path, run: Item, why: str) -> bool:
    """Check for a repair that landed after this failure's run started."""
    started = time_records.when(run["created_at"])
    if not started:
        return False
    landed = story.landed_ref(top)
    paths = repo.git("log", "--first-parent", "--diff-filter=A", "--no-renames",
                     f"--since={started.isoformat()}", "--format=", "--name-only",
                     landed, "--", FIX_PATH, cwd=top).splitlines()
    url = run.get("url") or ""
    number = re.search(r"/actions/runs/([0-9]+)$", url)
    reference = rf"(?:\bGitHub run\s+|{re.escape(url.removesuffix(number[1]))}){number[1]}\b" if number else None
    for path in set(filter(None, paths)):
        fix = story.json_of(story.show(top, landed, path))
        reason = fix.get("why") or ""
        if fix.get("kind") == "fix" and (
                reason == why or reason.startswith(why + ": ")
                or reference and re.search(reference, f"{reason}\n{fix.get('done_when', '')}", re.IGNORECASE)):
            return True
    return False


def finished_full_run(top: Path, run: Item, *, strict: bool = False) -> Item | None:
    """The latest successful or failed attempt of a workflow run, including a full test run.
    With strict, an attempt GitHub cannot return raises ValueError with what GitHub said."""
    if run.get("conclusion") in ("success", "failure"):
        return run
    for attempt in range(run["run_attempt"] - 1 if type(run.get("run_attempt")) is int else 0, 0, -1):
        got = repo.run("gh", "api", f"repos/{{owner}}/{{repo}}/actions/runs/{run.get('id')}/attempts/{attempt}", cwd=top)
        try:
            conclusion, read = (json.loads(got.stdout).get("conclusion"), True) if got.returncode == 0 else (None, False)
        except (ValueError, AttributeError):
            conclusion, read = None, False
        if strict and not read:
            raise ValueError(got.stderr.strip() or got.stdout.strip() or "no readable answer")
        if conclusion in ("success", "failure"):
            return {**run, "conclusion": conclusion, "run_attempt": attempt, "earlier": True}
    return None


def run_failure(top: Path, run: Item, branch: str, *, full: bool) -> Item:
    def read(_now: datetime) -> Item | None:
        attempt = ["--attempt", str(run["run_attempt"])] if run.get("earlier") else []
        log = repo.run("gh", "run", "view", str(run["id"]), *attempt, "--log-failed", cwd=top, timeout=60)
        if log.returncode != 0:
            return None
        lines = log.stdout.splitlines()
        steps: dict[tuple[str, str], list[str]] = {}
        for line in lines:
            fields = line.split("\t", 2)
            if len(fields) == 3:
                job, step, message = fields
                steps.setdefault((job, step), []).append(message.partition(" ")[2])
        refusal = (f"The full run must use the latest commit on {branch}. Next: "
                   f"git switch {branch} && git pull, then forge test --full.")
        tests = sorted({found[1] for line in lines if (found := re.search(
            r"(?:FAILED|ERROR|-) (\S+?::[^\s\[]+(?:\[.*?\])?|\S+\.py)(?= - |$)", line))})
        # The generated result step repeats the suite's failure. Other failed steps
        # must account for themselves, even when gh omits step names.
        suite_steps = dict(steps)
        suite_steps.pop(("full-suite-result", "Report full test result"), None)
        unnamed_report = ("full-suite-result", "UNKNOWN STEP")
        report = suite_steps.get(unnamed_report, [])
        if "  FULL_RESULT: failure" in report and any('test "$state" = success' in line for line in report):
            del suite_steps[unnamed_report]
        return {"jobs": sorted({job for job, _ in steps}), "tests": tests,
                "outdated": bool(suite_steps) and not tests and all(
                    refusal in messages and not any(line.startswith("Full run command:") for line in messages)
                    for messages in suite_steps.values())}

    if type(run.get("id")) is int and type(run.get("run_attempt")) is int and run["run_attempt"] > 0:
        logged = _cached(top, f"run-{run['id']}-{run['run_attempt']}-full-result", read, seconds=math.inf)
    else:
        logged = read(datetime.now(timezone.utc)) if run.get("id") else None
    detail = logged or {"jobs": [], "tests": [], "outdated": False}
    return {**detail, "outdated": full and detail["outdated"]}


def replace_outdated_run(top: Path, run: Item) -> bool:
    """Remember a successful dispatch across calls, even before GitHub lists the replacement."""
    def dispatch(_now: datetime) -> bool | None:
        result = repo.run("gh", "workflow", "run", run["file"], "--ref", run["branch"],
                          cwd=top, timeout=60, retry_github=False)
        return True if result.returncode == 0 else None

    return bool(_cached(top, f"run-{run['id']}-replacement", dispatch, seconds=math.inf))


def failed_schedules(top: Path, *, refresh_outdated: bool = False) -> list[Item]:
    """Failed scheduled workflows and manual full runs on the default branch.
    Read each run list once and one log per failed workflow, kept ten minutes.
    The full run (`full_run`) is read from its own list, and its newest finished run decides."""
    branch = repo.default_branch(top)
    cfg = _config(top)
    workflow = cfg.get("full_suite_workflow") or "forge.yml"
    full = full_workflow(cfg)
    ways = ("schedule", "workflow_dispatch")
    fallback_file = fullrun.FALLBACK_PATH.rsplit("/", 1)[-1]
    fetched = False

    def file_of(run: Item) -> str:
        return str(run.get("path") or run.get("workflow_id")).rsplit("/", 1)[-1].removesuffix("@" + branch)

    def fetch(now: datetime) -> list[Item] | None:
        nonlocal fetched
        fetched = True
        # ponytail: the newest 100 scheduled runs of all workflows; a frequent schedule can crowd out a daily one.
        # Separate query fields avoid cmd.exe interpreting an ampersand in a gh.cmd argument.
        def own(event: str) -> Any:
            return repo.run("gh", "api", f"repos/{{owner}}/{{repo}}/actions/workflows/{workflow}/runs",
                            "--method", "GET", "--raw-field", f"event={event}",
                            "--raw-field", f"branch={branch}", "--raw-field", "per_page=100", cwd=top)
        with ThreadPoolExecutor(3) as pool:
            manual_read = pool.submit(own, "workflow_dispatch")
            scheduled_read = pool.submit(own, "schedule") if full else None
            done = repo.run("gh", "api", "repos/{owner}/{repo}/actions/runs", "--method", "GET",
                            "--raw-field", "event=schedule", "--raw-field", f"branch={branch}",
                            "--raw-field", "per_page=100", cwd=top)
            lists = [read.result() for read in (manual_read, scheduled_read) if read]
        try:
            runs = json.loads(done.stdout).get("workflow_runs") if done.returncode == 0 else None
        except (ValueError, AttributeError):
            return None
        if not isinstance(runs, list) or not all(isinstance(run, dict) for run in runs):
            return None
        for read in lists:
            try:
                more = json.loads(read.stdout).get("workflow_runs", []) if not read.returncode else []
            except (ValueError, AttributeError):
                more = []
            if isinstance(more, list) and all(isinstance(run, dict) for run in more):
                runs += more
        # One entry per run: the full workflow's own lists repeat runs of the shared one.
        runs = list({run.get("id", id(run)): run for run in runs}.values())
        runs.sort(key=lambda run: run.get("created_at", ""), reverse=True)

        latest: dict[Any, Item] = {}
        outdated: dict[Any, Item] = {}
        active = set()
        for run in runs:  # newest first
            if file_of(run) == fallback_file:
                continue
            workflow_id = run.get("workflow_id")
            if workflow_id in latest:  # a newer run decided it: read no attempts for this one
                continue
            if full and file_of(run) == full and run.get("event", "schedule") not in ways:
                continue
            if run.get("status") in ("queued", "in_progress", "waiting", "pending", "requested"):
                active.add(workflow_id)
            if (run := finished_full_run(top, run)) is None:
                continue
            if full and file_of(run) == full and run["conclusion"] == "failure":
                run = {**run, **run_failure(top, run, branch, full=True)}
                if run["outdated"]:
                    outdated.setdefault(workflow_id, {**run, "replacement_active": workflow_id in active})
                    continue
            latest[workflow_id] = run

        def failure(run: Item) -> Item:
            detail = run if "outdated" in run else run_failure(top, run, branch, full=False)
            return {"workflow": str(run.get("name") or "workflow"), "branch": branch,
                    "event": run.get("event", "schedule"), "file": file_of(run),
                    "id": run.get("id"), "jobs": detail["jobs"], "tests": detail["tests"],
                    "outdated": detail["outdated"], "replacement_active": run.get("replacement_active", False),
                    "url": run.get("html_url"), "created_at": run.get("created_at")}
        with ThreadPoolExecutor(4) as pool:
            failed = list(pool.map(failure, [*outdated.values(),
                                           *(run for run in latest.values() if run["conclusion"] == "failure")]))
        return sorted(failed, key=lambda run: (run["workflow"], run["file"]))
    # The full run is part of the name: a changed setting reads GitHub again, and an earlier release's list is not reused.
    named = hashlib.sha256(f"{workflow}\0{full or ''}\0outdated".encode()).hexdigest()[:12]
    cache = f"failed-runs-{named}-cache"
    runs = _cached(top, cache, fetch, seconds=600) or []
    # Another checkout may have started the replacement since the cached list was read.
    if refresh_outdated and not fetched and any(run.get("outdated") for run in runs):
        runs = _cached(top, cache, fetch, seconds=0) or []
    return [{**run, "full_run": bool(full) and run["file"] == full and run["event"] in ways}
            for run in runs if "workflow" in run and run["file"] != fallback_file]


def merged_prs(github: Item | None) -> list[Item]:
    return [pr for week in (github or {}).get("weeks", []) for pr in week["prs"]
            if pr.get("state", "MERGED") == "MERGED" and isinstance(pr.get("headRefName"), str)]


def work_state(row: Item) -> str:
    return ("done" if row["stage"] in ("merged", "done") else "ready to merge" if row["stage"] == "ready"
            else "to do" if row["stage"] == "unstarted" else "in progress")


def _entry(row: Item, reason: str, detail: str | None, since: Any, now: datetime) -> Item:
    at = time_records.when(since)
    return {"id": row["id"], "kind": row["kind"], "title": row["title"], "reason": reason, "detail": detail,
            "since": since if at else None, "seconds": max(0, (now - at).total_seconds()) if at else None}


def failed_runs(top: Path, items: dict[str, Item], best: dict[str, Any], now: datetime) -> list[Item]:
    """The failed full test run, if the repo has one: a repo with no full run asks GitHub for nothing.
    `fixing` is true while an unfinished fix names the run, as `forge next` matches it."""
    if full_workflow(_config(top)) is None:
        return []
    fixes = [state.get("why") or "" for rel, (state, _) in best.items() if rel.startswith(".factory/fixes/")
             and items.get(rel.removeprefix(".factory/fixes/").removesuffix(".json"), {}).get("state", "done") != "done"]
    return [{**_entry({"id": f"run:{run['file']}", "kind": "run",
                       "title": f"The latest full test run on {run['branch']} failed"}, "failed run",
                      "; ".join(run["jobs"]) or None, run["created_at"], now),
             "url": run["url"], "fixing": any(f"({clean(run['file'])})" in why for why in fixes)}
            for run in failed_schedules(top) if run["full_run"] and not run.get("outdated")]


def busy(check: Item) -> bool:
    """A check run that has not finished."""
    return (check.get("status") in ("QUEUED", "IN_PROGRESS", "WAITING", "PENDING", "REQUESTED")
            or check.get("state") in ("PENDING", "EXPECTED"))


def needs_you(top: Path, rows: list[Item], readiness: dict[str, Item], person_waits: dict[str, list[Item]],
              best: dict[str, Any], github: Item | None, now: datetime, runs: list[Item],
              maps: list[Item] | None = None, history: Item | None = None,
              story_waits: Any = None) -> list[Item]:
    """Every item waiting on a person, oldest first, as `nextstep.person_waits` decides it: the
    waits each part's and fix's row worked out, failed checks idle a day or more, each story's plan approval or blocking problem,
    and the failed full test run."""
    found = []
    for row in rows:
        waits = []
        if row["kind"] == "story":
            blocker = readiness.get(row["id"], {}).get("blocker")
            if blocker or row.get("state") == "waiting for approval":
                waits = (story_waits(row["id"], row["state"], blocker)
                         if story_waits is not None else list(person_waits.get(row["id"], [])))
        elif row.get("state") in ("in progress", "ready to merge"):
            waits = list(person_waits.get(row["id"], []))
            ci = row["gates"]["ci"]  # red whatever the stage; idle and settled, as `blocked` counts idle
            if ci["status"] == "red" and not ci.get("running") and (row["idle_seconds"] or 0) >= 86400:
                row["needs_person"] = True  # the item page agrees with this list
                waits.append({"reason": "checks failed", "since": row["idle_since"],
                              "detail": f"Checks failed, no activity for {time_records.plain(row['idle_seconds'])}"})
        found += [_entry(row, wait["reason"], wait["detail"], wait["since"], now) for wait in waits]
    from forge import work_queue

    rows_by_id = {row["id"]: row for row in rows}
    branches = {}
    for row in rows:
        state = best.get(repo.state_path(row["id"]), ({}, None))[0]
        branch = state.get("branch") or (f"task/{row['id'].replace('/', '-')}" if row["kind"] == "task"
                                         else f"{row['kind']}/{row['id']}")
        branches[branch] = row["id"]
    open_prs = github.get("open", []) if github is not None else cached_open_prs(top)
    visible = work_queue.visible_stops(top, branches, open_prs, history=history)
    entries_by_id = {entry["id"]: entry for entry in found if entry.get("id") in rows_by_id}
    part_titles = {part["id"]: part.get("title") or part["id"]
                   for entry in (maps or []) for part in entry.get("parts", [])}
    for item, stop in visible.items():
        row = rows_by_id.get(item)
        if row is not None and row["state"] == "done":
            continue
        if row is None:
            parent = rows_by_id.get(item.split("/", 1)[0]) if "/" in item else None
            if parent is not None and parent["state"] == "done":
                continue
            row = {"id": item, "kind": "task" if "/" in item else ("story" if story.KEY.fullmatch(item) else "fix"),
                   "title": part_titles.get(item, item)}
        entry = entries_by_id.get(item)
        if entry is None:
            reason = "owner question" if stop.get("question") else stop.get("kind") or "owner"
            entry = _entry(row, reason, stop.get("reason"), None, now)
            if stop.get("next_step"):
                entry["next_step"] = stop["next_step"]
            found.append(entry)
            entries_by_id[item] = entry
        elif not stop.get("question") and (stop.get("kind") == "manual"
                                           or "closed without merging" in (stop.get("reason") or "")):
            entry["reason"] = stop.get("kind") or entry["reason"]
            if stop.get("reason"):
                entry["detail"] = stop["reason"]
            if stop.get("next_step"):
                entry["next_step"] = stop["next_step"]
        if question := stop.get("question"):
            entry["question"] = question["text"]
            entry["question_accepted"] = question["accepted"]
            entry["recipient_login"] = stop.get("recipient_login")
            if stop.get("next_step"):
                if entry["reason"] in ("owner question", "worker question", "approval", "review loop"):
                    entry["next_step"] = stop["next_step"]
                else:
                    entry["question_next_step"] = stop["next_step"]
    found += runs
    for entry in found:
        entry["waited_seconds"] = entry.pop("seconds")
    return sorted(found, key=lambda entry: (entry["since"] is None, time_records.when(entry["since"]) or now))


def blocked(top: Path, rows: list[Item], best: dict[str, Any], maps: list[Item], now: datetime) -> list[Item]:
    """Started work idle a day or more, and the
    unfinished part the most unfinished parts wait on, longest-standing first."""
    found = []
    for row in rows:
        if row["kind"] == "story" or row.get("state") not in ("in progress", "ready to merge"):
            continue
        if row["idle_seconds"] is not None and row["idle_seconds"] >= 86400:
            found.append({**_entry(row, "stalled", f"No activity for {time_records.plain(row['idle_seconds'])}",
                                   None, now), "seconds": row["idle_seconds"]})
    states = {row["id"]: row.get("state") for row in rows}
    parts = [part for entry in maps if states.get(entry["id"]) in ("building", "approved, not started")
             for part in entry["parts"] if part["status"] != "Merged"]
    waiting: dict[str, list[str]] = {}
    for part in parts:
        for other in part["waits_for"]:
            waiting.setdefault(other, []).append(part["id"])
    most, top_part = 0, None
    for part in parts:  # in plan order, so a tie goes to the earlier part
        seen, stack = set(), [part["id"]]
        while stack:
            for dependant in waiting.get(stack.pop(), []):
                if dependant not in seen:
                    seen.add(dependant)
                    stack.append(dependant)
        if len(seen - {part["id"]}) > most:
            most, top_part = len(seen - {part["id"]}), part
    if top_part:
        state = best.get(repo.state_path(top_part["id"]), ({}, None))[0]
        story_state = best.get(repo.state_path(top_part["id"].split("/")[0]), ({}, None))[0]
        since = next((step.get("at") for step in state.get("steps", []) if step.get("step") == "start"),
                     (story_state.get("approval") or {}).get("at"))
        found.append(_entry({**top_part, "kind": "task"}, "blocks the most",
                            f"{most} unfinished part{'s wait' if most != 1 else ' waits'} on it", since, now))
    for entry in found:
        entry.pop("since")
    return sorted(found, key=lambda entry: (entry["seconds"] is None, -(entry["seconds"] or 0)))


def _parts(text: str) -> dict[str, dict[str, str]]:
    return {name.strip("` "): spec for name, spec in task.rows(task.sections(text)).items()}


def read_history(notes: str, past_notes: dict[str, str]) -> list[Item]:
    read_rounds, seen = [], set()
    while notes:
        record, _ = story._record(notes)
        try:
            seconds = float(record["seconds"])
        except (KeyError, ValueError):
            seconds = None
        read_rounds.append({**record, "seconds": seconds})
        previous = record.get("notes_seen")
        if not previous or previous in seen:
            break
        seen.add(previous)
        notes = past_notes.get(previous, "")
    return read_rounds


def part_identity(top: Path, key: str, tid: str, plan: str, where: Path | str, history: Item
                  ) -> tuple[str, str | None]:
    parts = _parts(plan)
    removed = tid not in parts
    if removed:
        path = f"plans/{key}.md"
        state_path = repo.state_path(f"{key}/{tid}")
        if state_path in history["dates"]:
            commit = task._merge_commit(history["landed"], f"{key}/{tid}", top)
            parts = _parts(story.show(top, commit, path) or "") if commit else {}
        if tid not in parts and where != history["landed"]:
            saved = where / path if isinstance(where, Path) else None
            text = (saved.read_text(encoding="utf-8") if saved and saved.is_file()
                    else history["docs"].get(f"{where}:{path}", ""))
            parts = _parts(text)
    if tid not in parts:
        return "A part with no name yet", None
    position = f"Part {list(parts).index(tid) + 1} of {len(parts)}"
    return parts[tid].get("Name") or "A part with no name yet", position + (" · Removed from plan" if removed else "")


def team(top: Path, history: Item, items: dict[str, Item], maps: list[Item], best: dict[str, Any],
         completed: dict[str, Item], github: Item | None, readiness: dict[str, Item],
         person_waits: dict[str, list[Item]], names: dict | None = None,
         story_waits: Any = None) -> Item:
    """Give every row its `state` and return the board's `team` facts."""
    stories = "\0".join(rel for rel in best if rel.startswith(".factory/stories/"))
    approvals: dict[str, list[Any]] = {}
    for rel, state, _ in history["copies"]:
        if rel.endswith("/story.json") and (state.get("approval") or state.get("status") == "approved"):
            approvals.setdefault(rel.split("/")[2], []).append((state.get("approval") or {}).get("hash"))

    def approved(key: str) -> bool:
        """Approved for the current plan, as forge next's approval gate checks it: an edit to what
        the approval binds needs a new approval. A state from before approvals had a hash counts."""
        hashes = approvals.get(key, [])
        if not hashes or None in hashes:
            return bool(hashes)
        tree = history.get("worktrees", {}).get(f"story/{key}")
        doc = tree / "plans" / f"{key}.md" if tree else None
        text = doc.read_text(encoding="utf-8") if doc and doc.is_file() else story._plan(top, key, history=history)
        return story.approval_hash(text) in hashes

    def story_state(key: str, row: Item | None) -> str:
        if key in completed or row is None:
            return "done"  # a story left out of the rows finished more than seven days ago
        if approved(key) and row["gates"]["plan_read"]["status"] != "blocked":  # story.gate, as forge next
            return "building" if f".factory/stories/{key}/tasks/" in stories else "approved, not started"
        if row["gates"]["plan_read"]["status"] == "passed":  # story.gate, as forge next checks it
            return "waiting for approval"
        if repo.state_path(key) in best or any(doc.endswith(f":plans/{key}.md") for doc in history["docs"]):
            return "planning"
        return "no plan yet"

    def merged_plan(key: str, children: dict[str, Item]) -> set[str]:
        # A draft or an active plan read can change the next action while the approved work is merged.
        for ref in dict.fromkeys((story.plan_ref(top, key, history), history["landed"])):
            saved = story.state_of(top, key, ref, history)
            text = history["docs"].get(f"{ref}:plans/{key}.md", "")
            approval = saved.get("approval") or {}
            digest = approval.get("hash")
            approved_here = (digest == story.approval_hash(text) if digest
                             else bool(approval) or saved.get("status") == "approved")
            if approved_here:
                ids = {f"{key}/{tid}" for tid in _parts(text)}
                return ids if all(repo.state_path(item) in history["states"]
                                  or children.get(item, {}).get("state") == "done" for item in ids) else set()
        return set()

    counts: Item = {"stories": dict.fromkeys(STORY_STATES, 0), "parts": dict.fromkeys(WORK_STATES, 0),
                    "fixes": dict.fromkeys(WORK_STATES, 0), "finished_last_7_days": {"parts": 0, "fixes": 0}}
    plans = {entry["id"]: entry for entry in maps}
    cutoff = (time_records.when(repo.now()) or datetime.now(timezone.utc)) - timedelta(days=7)

    def recent(row: Item) -> bool:
        return row["state"] == "done" and (at := time_records.when(row["merged_at"])) is not None and at >= cutoff

    for key in dict.fromkeys([*plans, *(k for k, r in items.items() if r["kind"] == "story")]):
        row = items.get(key)
        state = story_state(key, row)
        children = {child["id"]: child for child in (row or {}).get("children", [])}
        for child in children.values():
            child["state"] = work_state(child)
        approved_merged = merged_plan(key, children) if row and state != "done" and key in approvals else set()
        plan = plans.get(key, {})
        if row and approved_merged:
            state = "done"
            row.update(stage="merged", status="All approved parts merged")
            plan["stage"] = "merged"
        if row:
            row["state"] = state
        counts["stories"][state] += 1
        label = ("Story finished" if state == "done" else "Story in progress" if state == "building"
                 else f"Story {state}")
        for child in children.values():
            if child["stage"] == "merged":
                child["story_status"] = "All approved parts merged" if approved_merged else label
        counts["finished_last_7_days"]["parts"] += sum(map(recent, children.values()))
        if state not in ("done", "building", "approved, not started"):
            continue  # parts of a story not yet approved are not counted
        if approved_merged:
            counts["parts"]["done"] += len(approved_merged)
            continue
        for part in plan.get("parts", []):
            child = children.get(part["id"])
            counts["parts"][child["state"] if child else "done" if part["status"] == "Merged" else "to do"] += 1
    for rel, (state, _) in best.items():
        name = rel.removeprefix(".factory/fixes/").removesuffix(".json")
        if not rel.startswith(".factory/fixes/") or state.get("kind") == "story-done":
            continue
        row = items.get(name)
        if row:
            row["state"] = work_state(row)
            counts["fixes"][row["state"]] += 1
            counts["finished_last_7_days"]["fixes"] += recent(row)
        else:
            counts["fixes"]["done"] += 1  # a fix left out of the rows finished more than seven days ago
    later, clause = board_trends.facts(top, history, counts, list(items.values()), github, names)
    now = time_records.when(repo.now()) or datetime.now(timezone.utc)
    rows = [row for parent in items.values() for row in (parent, *parent["children"])]
    waiting = needs_you(top, rows, readiness, person_waits, best, github, now,
                        failed_runs(top, items, best, now), maps, history, story_waits=story_waits)
    slow = blocked(top, rows, best, maps, now)
    work = [counts[kind][state] for state in ("in progress", "ready to merge") for kind in ("parts", "fixes")]
    building = counts["stories"]["building"]
    sentence = (f"{building} {'story' if building == 1 else 'stories'} building, {sum(work[:2])} parts and fixes "
                f"in progress, {sum(work[2:])} ready to merge, {len(waiting)} need{'s' if len(waiting) == 1 else ''} "
                f"you, {len(slow)} blocked or slow; {clause[0].lower()}{clause[1:]}")
    return {"sentence": sentence, "counts": counts, "needs_you": waiting,
            "nightly_full_run": nightly_full_run(top, now),
            # The page's In progress group: an item that needs you or is blocked sits in that group instead.
            "in_progress": [{key: row[key] for key in ("id", "title", "kind", "state")}
                            for row in items.values() if row.get("state") in IN_PROGRESS_STATES
                            and row["id"] not in {entry["id"] for entry in [*waiting, *slow]}], "blocked": slow,
            **later}


def worktree_changed_files(path: Path) -> set[str] | None:
    """Return `.factory` paths changed in `path`, or None if the worktree vanished mid-scan."""
    try:
        return set(repo.git("diff", "HEAD", "--name-only", "--no-renames", "-z",
                            "--", ".factory", cwd=path).split("\0"))
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (subprocess.CalledProcessError, repo.Refused):
        if not (path / ".git").exists():
            return None
        raise
