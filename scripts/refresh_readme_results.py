"""Refresh Forge's self-build results from merged GitHub pull requests."""
import argparse
import json
import re
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median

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

    limit = 1000  # GitHub search returns at most 1,000 results.
    result = subprocess.run(
        ["gh", "pr", "list", "-R", "vrknetha/symphony-forge", "--base", "main", "--state", "merged",
         "--search", f"merged:{start}..{end}", "--limit", str(limit),
         "--json", "body,headRefName,isCrossRepository,mergedAt"],
        check=True, stdout=subprocess.PIPE, encoding="utf-8",
    )
    pulls = json.loads(result.stdout)
    if len(pulls) >= limit:
        raise SystemExit("GitHub reached its search limit. Leave the README as it is.")

    groups = {"fix": [], "task": []}
    for pull in pulls:
        kind, _, name = pull["headRefName"].partition("/")
        merged = datetime.fromisoformat(pull["mergedAt"]).astimezone(UTC)
        if kind in groups and name and not pull["isCrossRepository"] and start <= merged.date() <= end:
            groups[kind].append(measurements(pull, merged))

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
        "Times use the recorded Forge start and the GitHub merge time. Round counts use Forge's pull request summaries.",
        "Each result shows how many records it uses. A dash means there is no value to report.", "", "",
    ])
    updated = re.sub(RESULTS, lambda _: "\n".join(lines), original, flags=re.M | re.S)
    if updated != original:
        readme.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    main()
