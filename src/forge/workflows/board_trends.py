"""Pace, go-live and weekly trends for the board's team facts.

board_facts calls `facts` once per board with the weekly merged pull request searches.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.workflows import board_merge_usage, time_records

Item = dict[str, Any]
WEEK = timedelta(weeks=1)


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


def _split(prs: list[Item]) -> Item:
    through = sum(map(through_forge, prs))
    return {"through": through, "around": len(prs) - through}


def _day(at: date) -> str:
    return f"{at.day} {at:%B}"


def facts(top: Path, history: Item, counts: Item, items: list[Item],
          github: Item | None, names: dict | None = None) -> tuple[Item, str]:
    """The team keys `pace`, `go_live`, `trends` and `around_forge`, and the sentence's go-live
    clause. Pace and go-live read git; trends and the around-Forge list need GitHub."""
    now = time_records.when(repo.now()) or datetime.now(timezone.utc)
    starts = full_weeks(now, 6)
    parts, fixes = [], []
    for rel, at in history["dates"].items():
        when = time_records.when(at)
        if when and rel.startswith(".factory/stories/") and "/tasks/" in rel:
            parts.append(when)
        elif (when and rel.startswith(".factory/fixes/")
              and history["states"].get(rel, {}).get("kind") != "story-done"):
            fixes.append(when)

    def tally(times: list[datetime], start: datetime) -> int:
        return sum(start <= at < start + WEEK for at in times)

    weeks = [{"week_start": start.date().isoformat(), "parts": tally(parts, start), "fixes": tally(fixes, start)}
             for start in starts]
    per = [week["parts"] for week in weeks]
    rate3, rate6 = Fraction(sum(per[3:]), 3), Fraction(sum(per), 6)
    pace = {"weeks": weeks, "parts_per_week_3": round(float(rate3), 2), "parts_per_week_6": round(float(rate6), 2)}

    remaining = sum(counts["parts"][state] for state in ("to do", "in progress", "ready to merge"))
    no_plan = [row["title"] for row in items if row["kind"] == "story" and row.get("state") == "no plan yet"]
    earliest = latest = None
    if not parts or min(parts) >= starts[3] or not rate3:
        status, clause = "not enough history", "Not enough history to estimate go-live"
    elif not remaining:
        status, clause = "done", "Planned work is done"
    else:
        earliest, latest = sorted(now.date() + timedelta(days=math.ceil(remaining / rate * 7))
                                  for rate in (rate3, rate6))
        status, clause = (("about", f"Planned work can go live about {_day(earliest)}; the two pace estimates agree")
                          if earliest == latest else
                          ("range", f"Planned work can go live between {_day(earliest)} and {_day(latest)}"))
    if no_plan:
        clause += f"; unknown: {len(no_plan)} {'story has' if len(no_plan) == 1 else 'stories have'} no plan yet"
    go_live = {"status": status, "earliest": earliest and earliest.isoformat(),
               "latest": latest and latest.isoformat(), "remaining_parts": remaining,
               "no_plan": {"count": len(no_plan), "titles": no_plan}}

    trends = around = None
    if github:
        found = [{**week, "prs": [pr for pr in week["prs"] if pr.get("state", "MERGED") == "MERGED"]}
                 for week in github["weeks"]]
        full = found[:6]
        # Grouped by login, which is unique; the display name is only the label.
        author = lambda pr: person(pr.get("author"), names=names)
        identity = lambda pr: ((author(pr)["login"] or "").casefold() or None, None if author(pr)["login"] else (
            ((pr.get("author") or {}).get("email") or author(pr)["name"] or "Unknown").casefold()))
        people = {identity(pr): author(pr)["name"] or "Unknown"
                  for week in full if week["complete"] for pr in week["prs"]}
        trends = {"weeks": [week["start"][:10] for week in full],
                  "team": [_split(week["prs"]) if week["complete"] else None for week in full],
                  "people": [{"name": name, "login": who[0], "weeks": [
                      _split([pr for pr in week["prs"] if identity(pr) == who])
                      if week["complete"] else None for week in full]}
                      for who, name in sorted(people.items(), key=lambda entry: (entry[1].casefold(),
                                                                                 str(entry[0])))]}
        # Last week's and this week's searches hold the last 7 days; a capped one leaves it unknown.
        if all(week["complete"] for week in found[-2:]):
            around = sorted(({"title": pr.get("title"), "author": author(pr)["name"] or "Unknown",
                              "author_login": author(pr)["login"], "merged_at": pr.get("mergedAt"),
                              "url": pr.get("url")} for week in found[-2:] for pr in week["prs"]
                             if not through_forge(pr) and (at := time_records.when(pr.get("mergedAt")))
                             and at >= now - WEEK),
                            key=lambda pr: time_records.when(pr["merged_at"]), reverse=True)
    return {"pace": pace, "go_live": go_live, "trends": trends, "around_forge": around,
            "heaviest_merges": board_merge_usage.facts(github, now)}, clause + "."
