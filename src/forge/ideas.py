"""Open ideas from Git and the main checkout's ideas file."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from forge import machine, releases, repo, stops, story, task, time_records

STALE_DAYS = 3
MERGED = "merged and waiting for a release"
WAITING = "waiting for your answer"
LATER = "saved for later"
ROADMAP = "on the roadmap, not started"

_IDEAS = "plans/ideas.md"
_DATED = re.compile(r"^- (\d{4}-\d\d-\d\d): (.+)$")
_WAITING = re.compile(r"Waiting for an answer: (.+?) \(question: (.+)\)$")


def _refs(top: Path, landed: str) -> dict[str, str]:
    prefixes = [root + lane for root in ("refs/heads/", "refs/remotes/origin/")
                for lane in ("story/", "task/", "fix/")]
    return dict(line.split() for line in repo.git(
        "for-each-ref", "--no-merged", landed, "--format=%(refname:lstrip=2) %(objectname)",
        *prefixes, cwd=top).splitlines())


def _idea_lines(top: Path, blobs: dict[str, str], refs: list[str], *, working: bool = True) -> list[str]:
    texts = [blobs.get(f"{ref}:{_IDEAS}", "") for ref in refs]
    if working:
        file = machine.main_checkout(top) / _IDEAS
        if file.is_file():
            texts.insert(0, file.read_text(encoding="utf-8"))
    return list(dict.fromkeys(line for text in texts for line in text.splitlines() if _DATED.fullmatch(line)))


def idea_lines(top: Path) -> list[str]:
    landed = story.landed_ref(top)
    refs = [landed, *_refs(top, landed)]
    return _idea_lines(top, repo.blob_texts(top, [f"{ref}:{_IDEAS}" for ref in refs]), refs)


def waiting_title(line: str) -> str | None:
    dated = _DATED.fullmatch(line)
    waiting = _WAITING.fullmatch(dated[2]) if dated else None
    return waiting[1] if waiting else None


def answered_titles(lines: list[str]) -> set[str]:
    return {match[2].removeprefix("Answered: ") for line in lines
            if (match := _DATED.fullmatch(line)) and match[2].startswith("Answered: ")}


def _merges(top: Path, landed: str) -> dict[str, tuple[str, str]]:
    log = repo.git("log", "--first-parent", "--diff-filter=A", "--no-renames",
                   "--format=%x00%H %cI%x00", "--name-only", landed, "--",
                   ".factory/stories", ".factory/fixes", cwd=top).split("\0")[1:]
    merges = {}
    for header, paths in zip(log[::2], log[1::2]):
        commit, date = header.split()
        merges.update({path: (commit, date) for path in paths.splitlines() if path.endswith(".json")})
    return merges


def _start_at(state: dict[str, Any]) -> str:
    return next((step.get("at", "") for step in state.get("steps", []) if step.get("step") == "start"), "")


def _moved(top: Path, landed: str, tips: list[str], dates: list[str], fallback: str) -> str:
    timestamps = [time_records.when(date) for date in dates]
    if tips:
        timestamps.append(time_records.when(repo.git("log", "-1", "--no-merges", "--format=%cI",
                                                     *dict.fromkeys(tips), f"^{landed}", cwd=top)))
    latest = max((value for value in timestamps if value is not None), default=None)
    return latest.isoformat() if latest else fallback


def rows(top: Path, *, landed_paths: set[str] | None = None, tagged: str | None = None,
         previous_tag: str | None = None) -> list[dict[str, Any]]:
    default_ref = story.landed_ref(top)
    landed = tagged or default_ref
    tips = _refs(top, landed)
    paths = landed_paths if landed_paths is not None else set(repo.git(
        "ls-tree", "-r", "--name-only", landed, "--", ".factory/stories", ".factory/fixes", cwd=top).splitlines())
    keys = {path.split("/")[2] for path in paths if path.endswith("/story.json")}
    for ref in tips:
        key = ref.rsplit("/", 1)[1]
        if ref.startswith(("story/", "origin/story/")) and (match := repo.ITEM.fullmatch(key)) and match["key"]:
            keys.add(key)

    fix_paths = {path for path in paths if path.startswith(".factory/fixes/") and path.endswith(".json")}
    for ref in tips:
        if ref.startswith("fix/") and (match := repo.ITEM.fullmatch(ref[4:])) and match["fix"]:
            fix_paths.add(repo.state_path(match["fix"]))
    idea_refs = [landed, *tips]
    specs = [f"{ref}:{_IDEAS}" for ref in idea_refs] + [f"{landed}:plans/roadmap.json"]
    story_refs = {key: [ref for ref in (f"story/{key}", f"origin/story/{key}") if ref in tips]
                  for key in sorted(keys)}
    ref_states: dict[str, dict] = {landed: {}}
    for key, refs in story_refs.items():
        for ref in [landed, *refs]:
            specs.extend((f"{ref}:{repo.state_path(key)}", f"{ref}:plans/{key}.md"))
    for path in sorted(fix_paths):
        ref = landed if path in paths else f"fix/{Path(path).stem}"
        specs.append(f"{ref}:{path}")
    blobs = repo.blob_texts(top, specs)
    if tagged is not None:
        for spec, content in blobs.items():
            if spec.endswith(".json") and not isinstance(json.loads(content), dict):
                raise ValueError(f"{spec} does not contain an object")
    merges = _merges(top, landed)

    def full_ref(ref: str) -> str:
        return ("refs/remotes/" if ref.startswith("origin/") else "refs/heads/") + ref

    for key, refs in story_refs.items():
        rel = repo.state_path(key)
        for ref in [landed, *refs]:
            states = ref_states.setdefault(landed if ref == landed else full_ref(ref), {})
            states[rel] = story.json_of(blobs.get(f"{ref}:{rel}"))
    ref_states[default_ref] = ref_states[landed]
    history = {"docs": blobs, "tips": {full_ref(ref): tip for ref, tip in tips.items()}, "ref_states": ref_states}

    result: list[dict[str, Any]] = []
    story_keys = set()
    unreleased: set[str] | None = None

    def delivery(key: str, title: str, item_paths: list[str]) -> None:
        nonlocal unreleased
        changes = [merges[path] for path in item_paths if path in merges]
        if changes and unreleased is None:
            tags = [previous_tag] if previous_tag else []
            if tagged is None:
                tags = [tag for tag in repo.git("tag", "--merged", landed, cwd=top).splitlines()
                        if releases.VERSION.fullmatch(tag)]
            # Merge records share a first-parent chain. A tag on a later commit covers earlier work.
            unreleased = (set(repo.git("rev-list", "--first-parent", landed,
                                       *(f"^refs/tags/{tag}" for tag in tags), cwd=top).splitlines())
                          if tags else {commit for commit, _ in merges.values()})
        if unreleased is None or not changes or any(commit in unreleased for commit, _ in changes):
            moved = max((date for _, date in changes), key=time_records.when, default="")
            result.append(dict(key=key, title=title, state=MERGED, moved=moved))

    for key, refs in story_refs.items():
        rel = repo.state_path(key)
        landed_state = ref_states[landed][rel]
        ref = story.plan_ref(top, key, history) if refs and landed_state.get("status") != "done" else landed
        if ref == default_ref:
            ref = landed
        record = story.state_of(top, key, ref, history) or landed_state
        if not record:
            continue
        story_keys.add(key)
        title = record.get("title") or key
        status = record.get("status")
        parts = task.rows(task.sections(blobs.get(f"{ref}:plans/{key}.md", "")))
        part_paths = {part: repo.state_path(f"{key}/{part}") for part in parts
                      if repo.ITEM.fullmatch(f"{key}/{part}")}
        done = [path for path in part_paths.values() if path in paths]
        if landed_state.get("status") == "done" or (part_paths and len(done) == len(part_paths)):
            delivery(key, title, done or [rel])
            continue
        if status == "dropped":
            if (record.get("drop") or {}).get("later"):
                result.append(dict(key=key, title=title, state="held", moved=record["drop"].get("at", "")))
            continue
        pending = [part for part, path in part_paths.items() if path not in paths]
        part_refs = {part: [ref for ref in (f"task/{key}-{part}", f"origin/task/{key}-{part}") if ref in tips]
                     for part in pending}
        started = [part for part in pending if part_refs[part]]
        state = "in progress" if done or started else "approved" if status == "approved" else "planned"
        row = dict(key=key, title=title, state=state, moved="", done=len(done), parts=len(part_paths))
        if pending and (status == "approved" or started or done):
            activity = [*refs, *(ref for refs_for_part in part_refs.values() for ref in refs_for_part)]
            row["moved"] = _moved(top, landed, [tips[ref] for ref in activity],
                                  [merges[path][1] for path in done if path in merges],
                                  (record.get("approval") or {}).get("at", _start_at(record)))
            unstarted = next((part for part in pending if not part_refs[part]
                              and all(repo.ITEM.fullmatch(dep) and repo.state_path(dep) in paths
                                      for dep in task.waits_for(
                                          f"{key}/{part}", task.cell_list(parts[part].get("After", ""))))), None)
            row["start"] = f"forge task start {key}/{unstarted}" if unstarted else ""
            if started:
                row["start"] = f"forge land {key}/{started[0]}"
        result.append(row)

    for path in sorted(fix_paths):
        name = Path(path).stem
        branch = f"fix/{name}"
        ref = landed if path in paths else branch
        record = story.json_of(blobs.get(f"{ref}:{path}"))
        if not record or record.get("status") == "dropped":
            continue
        title = record.get("why") or name
        if path in paths:
            delivery(name, title, [path])
        else:
            activity = [tips[ref] for ref in (branch, f"origin/{branch}") if ref in tips]
            moved = _moved(top, landed, activity, [], _start_at(record))
            result.append(dict(key=name, title=title, state="in progress", moved=moved,
                               start=f"forge land {name}", fix=True))

    roadmap = story.json_of(blobs.get(f"{landed}:plans/roadmap.json"))
    for item in roadmap.get("items", []):
        if item["key"] not in story_keys and item.get("status") != "superseded":
            result.append(dict(key=item["key"], title=item.get("title") or item["key"], state=ROADMAP, moved=""))

    open_stories = {row["key"] for row in result if row["key"] in story_keys}
    lines = _idea_lines(top, blobs, idea_refs, working=tagged is None)
    answered = answered_titles(lines)
    for line in lines:
        match = _DATED.fullmatch(line)
        assert match is not None
        date, title = match.groups()
        waiting = _WAITING.fullmatch(title)
        if title.startswith("Answered: ") or (waiting and waiting[1] in answered):
            continue
        if (leading := re.match(r"[A-Z][A-Z0-9-]*", title)) and leading[0] in open_stories:
            continue
        result.append(dict(key=line, title=waiting[1] if waiting else title,
                           state=WAITING if waiting else LATER, moved=date,
                           question=waiting[2] if waiting else ""))
    return result


def stale_rows(items: list[dict[str, Any]]) -> list[tuple[dict[str, Any], int]]:
    now = time_records.when(repo.now())
    stale = []
    for row in items:
        if "start" not in row:
            continue
        moved = time_records.when(row["moved"])
        if now and moved and (days := (now - moved).days) >= STALE_DAYS:
            stale.append((row, days))
    return sorted(stale, key=lambda item: (-item[1], item[0]["title"]))


def daily_notice(top: Path) -> None:
    folder = repo.forge_dir(top)
    stamp = folder / "idea-notice"
    today = repo.now()[:10]
    try:
        if stamp.read_text(encoding="utf-8").strip() == today:
            return
    except FileNotFoundError:
        pass
    stale = stale_rows(rows(top))
    if stale:
        names = ", ".join(row["title"] for row, _ in stale[:3])
        subject = "1 item has" if len(stale) == 1 else f"{len(stale)} items have"
        body = (f"{subject} not moved for {STALE_DAYS} days: {names}. "
                "Run forge next to start, hold or drop each.")
        stops._notify(f"{top.name}: Forge ideas", body)
        with (folder / "runner.log").open("a", encoding="utf-8") as log:
            log.write(body + "\n")
    stamp.write_text(today + "\n", encoding="utf-8")


def release_lines(top: Path, tag: str, tagged: str) -> list[str]:
    listing = repo.run("git", "tag", "--merged", tagged, "--sort=-version:refname", cwd=top)
    # Git can skip a broken ref and still exit successfully.
    if listing.returncode or listing.stderr:
        raise ValueError(listing.stderr.strip() or "Git could not list release tags")
    previous = next((name for name in listing.stdout.splitlines()
                     if name != tag and releases.VERSION.fullmatch(name)), None)
    items = rows(top, tagged=tagged, previous_tag=previous)
    return [f"Open ideas at {tag}:",
            *(f"- {row['title']} is {row['state']}." for row in items if row["state"] != MERGED),
            f"Ships in {tag}:",
            *(f"- {row['title']}" for row in items if row["state"] == MERGED)]


def session_lines(top: Path) -> list[str]:
    items = rows(top)
    counts = Counter(row["state"] for row in items)
    merged = counts.pop(MERGED, 0)
    detail = ", ".join(f"{count} {state}" for state, count in counts.items())
    summary = f"Ideas: {sum(counts.values())} open" + (f" ({detail})" if detail else "")
    summary += f"; {merged} {MERGED}."
    held = [row["title"] for row in items if row["state"] == "held"]
    if held:
        summary += " Held: " + ", ".join(held) + "."
    lines = [summary]
    stale = stale_rows(items)
    lines.extend(f"{row['title']} has not moved for {days} days." for row, days in stale[:3])
    if len(stale) > 3:
        lines.append(f"{len(stale) - 3} more. Run forge next for the list.")
    return lines


def next_lines(top: Path, history: dict | None = None) -> list[str]:
    items = rows(top, landed_paths=set(history["states"]) if history is not None else None)
    lines = []
    merged = []
    for row in items:
        key, title, state = row["key"], row["title"], row["state"]
        if state == "held":
            lines.extend((f"{title} is held for later.", f"Next: forge story drop {key} --undo"))
        elif state == MERGED:
            merged.append(title)
        else:
            progress = f" ({row['done']} of {row['parts']} parts merged)" if row.get("done") else ""
            question = f" Question: {row['question']}" if row.get("question") else ""
            lines.append(f"{title} is {state}{progress}.{question}")

    for row, days in stale_rows(items):
        key, title = row["key"], row["title"]
        if row.get("fix"):
            later = repo.quote(f"Do this later: {title} (kept on fix {key})")
            hold = f'forge fix drop {key} --because "The owner wants it later" then forge start {later}.'
            drop = f'forge fix drop {key} --because "<reason>".'
        else:
            hold = f"forge story drop {key} --later."
            drop = ("not possible once a part has merged; hold it." if row.get("done")
                    else f'forge story drop {key} --because "<reason>".')
        start = row["start"] or "wait for its prerequisites"
        lines.extend((f"{title} has not moved for {days} days.",
                      f"Ask the owner: start, hold or drop? Start: {start}. Hold: {hold} Drop: {drop}"))
    if merged:
        names = ", ".join(merged[:10])
        extra = f", and {len(merged) - 10} more" if len(merged) > 10 else ""
        lines.append(f"Merged and waiting for a release: {names}{extra}.")
    return lines
