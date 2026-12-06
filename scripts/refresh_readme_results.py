"""Refresh Forge's self-build results from merged GitHub pull requests."""
import argparse
import json
import re
import subprocess
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median

from forge import repo, story, time_records

RESULTS = r"^## Results so far\n.*?(?=^## |\Z)"
HISTORY = r"^## How it went\n(.*?)(?=^(?:## |Proof list:|Functional check:|<!-- forge:)|\Z)"


def measurements(pull, merged):
    history = re.search(HISTORY, pull["body"], re.M | re.S)
    if not history:
        return None, None
    body = history[1]
    start = re.search(r"^Started: (.+)$", body, re.M)
    minutes = None
    if start:
        try:
            elapsed = merged - datetime.fromisoformat(start[1])
        except (ValueError, TypeError):
            pass
        else:
            if elapsed >= timedelta():
                minutes = elapsed.total_seconds() / 60

    rounds = re.findall(r"^Rounds? (?:\d+–)?(\d+):", body, re.M)
    unknown = re.search(r"^(?:Round unknown|Earlier rounds):", body, re.M)
    return minutes, max(map(int, rounds)) if rounds and not unknown else None


def shares(records):
    rounds = [count for _, count in records if count is not None]
    if not rounds:
        return "—", "—"
    one = rounds.count(1)
    two = one + rounds.count(2)
    return tuple(f"{hits / len(rounds):.0%} ({hits} of {len(rounds)})" for hits in (one, two))


def merged_pulls(*filters):
    limit = 1000
    result = subprocess.run(
        ["gh", "pr", "list", "-R", "vrknetha/symphony-forge", "--base", "main", "--state", "merged",
         *filters, "--limit", str(limit), "--json", "body,headRefName,isCrossRepository,mergedAt"],
        check=True, stdout=subprocess.PIPE, encoding="utf-8",
    )
    pulls = json.loads(result.stdout)
    if len(pulls) >= limit:
        raise SystemExit("GitHub reached its search limit. Leave the README as it is.")
    return [pull for pull in pulls if not pull["isCrossRepository"]]


def part_touches(pull):
    managed = re.findall(r"<!-- forge:begin -->(.*?)<!-- forge:end -->", pull["body"], re.S)
    if len(managed) != 1:
        return None
    history = time_records.HISTORY_SECTION.findall(managed[0])
    if len(history) != 1:
        return None
    merged = re.findall(r"^Merged: (.+)$", history[0], re.M)
    touches = re.findall(r"^Human touches: (.*)$", history[0], re.M)
    actual_merge = time_records.when(pull["mergedAt"])
    if (len(merged) == len(touches) == 1 and re.fullmatch(r"[0-9]+", touches[0])
            and actual_merge is not None and time_records.when(merged[0]) == actual_merge):
        return int(touches[0])
    return None


def story_touches(window_branches, start, end):
    if not window_branches:
        return [], 0
    top = Path.cwd()
    ref = repo.git("rev-parse", "--verify", "refs/remotes/origin/main", cwd=top)
    paths = repo.git("ls-tree", "--name-only", f"{ref}:plans", cwd=top).splitlines()
    keys = [path[:-3] for path in paths if re.fullmatch(r"[A-Z][A-Z0-9-]*\.md", path)]
    blobs = repo.blob_texts(top, [f"{ref}:{path}" for key in keys
                                 for path in (f"plans/{key}.md", repo.state_path(key))])
    plans = []
    for key in keys:
        state = story.json_of(blobs.get(f"{ref}:{repo.state_path(key)}"))
        if not state.get("approval"):
            continue
        try:
            parts = story.parse(blobs[f"{ref}:plans/{key}.md"], key=key)["tasks"]
        except ValueError:
            continue
        branches = [f"task/{key}-{part['id']}" for part in parts]
        plans.append((branches, state.get("human_touches")))

    owners = Counter(branch for branches, _ in plans for branch in branches)
    by_branch = {}
    totals = []
    completed = 0
    for branches, count in plans:
        if not window_branches.intersection(branches):
            continue
        for branch in branches:
            if branch not in by_branch:
                # Exact lookup finds older parts and exposes any reuse of the same branch.
                by_branch[branch] = [pull for pull in merged_pulls("--head", branch)
                                     if pull["headRefName"] == branch]
        matches = [by_branch[branch] for branch in branches]
        if not all(matches):
            continue
        last = max(datetime.fromisoformat(pull["mergedAt"]).astimezone(UTC).date()
                   for pulls in matches for pull in pulls)
        if not start <= last <= end:
            continue
        completed += 1
        if type(count) is not int or count < 0 or any(owners[branch] != 1 for branch in branches):
            continue
        counts = [part_touches(pulls[0]) if len(pulls) == 1 else None for pulls in matches]
        if all(value is not None for value in counts):
            totals.append(count + sum(counts))
    return totals, completed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "end", nargs="?", type=date.fromisoformat, default=datetime.now(UTC).date() - timedelta(days=1),
        help="last UTC date to include (default: yesterday)",
    )
    end = parser.parse_args().end
    start = end - timedelta(days=8)
    readme = Path("README.md")
    original = readme.read_text(encoding="utf-8")
    if len(re.findall(RESULTS, original, re.M | re.S)) != 1:
        raise SystemExit("README.md must contain exactly one 'Results so far' section.")

    groups = {"fix": [], "task": []}
    window_branches = set()
    for pull in merged_pulls("--search", f"merged:{start}..{end}"):
        kind, _, name = pull["headRefName"].partition("/")
        merged = datetime.fromisoformat(pull["mergedAt"]).astimezone(UTC)
        if kind in groups and name and start <= merged.date() <= end:
            groups[kind].append(measurements(pull, merged))
            if kind == "task":
                window_branches.add(pull["headRefName"])
    touches, completed = story_touches(window_branches, start, end)
    middle = str(median(touches)).removesuffix(".0") if touches else "—"

    lines = [
        "## Results so far", "",
        f"Forge's own repository, {start} to {end} (UTC).",
        "The counts include fixes and story parts that merged in these nine days.", "",
        "| Work | Merged | Median start to merge | Merged in one round | Merged within two rounds |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for label, records in zip(("Fixes", "Story parts"), groups.values()):
        times = [minutes for minutes, _ in records if minutes is not None]
        cycle = f"{median(times):.0f} min ({len(times)} of {len(records)})" if times else "—"
        one, two = shares(records)
        lines.append(f"| {label} | {len(records)} | {cycle} | {one} | {two} |")
    total = groups["fix"] + groups["task"]
    one, two = shares(total)
    lines.extend([
        f"| Total | {len(total)} | — | {one} | {two} |", "",
        f"Median human touches per story: {middle} ({len(touches)} of {completed} stories).",
        "A story counts when its last approved part merges in these nine days.",
        "The median uses stories with complete touch counts.", "",
        "Times use the recorded Forge start and the GitHub merge time. Round counts use Forge's pull request summaries.",
        "Each result shows how many records it uses. A dash means there is no value to report.", "", "",
    ])
    updated = re.sub(RESULTS, lambda _: "\n".join(lines), original, flags=re.M | re.S)
    if updated != original:
        readme.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    main()
