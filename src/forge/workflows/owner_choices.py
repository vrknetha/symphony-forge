"""Handle owner choices and show unanswered choices before routine advice."""
import json
import re
import shlex
from pathlib import Path

from forge import score, time_records
from forge.workflows import repo_runtime as repo


def policy_pending(state: dict, result: dict | None = None) -> bool:
    """The grant covers this review only until the next worker turn starts."""
    return state.get("auto_more_round") == {
        "review": (result or state.get("review") or {}).get("id"), "round": state.get("round", 0)}


from forge.workflows.stop_records import review_choices as review_choices, split_fix as split_fix


def review_limit(top: Path, item: str, state: dict, result: dict, cfg: dict,
                 base: str, rounds: int, *, fresh: bool) -> tuple[list[tuple[int, dict]], dict | None, bool]:
    """Name ordinary follow-ups and stop only for findings that still need a choice."""
    from forge.workflows import review
    from forge.workflows.review_history import _history  # pyright: ignore[reportPrivateUsage] -- shared review history reader

    serious = review.blocking(result)
    if not serious:
        return serious, None, False
    fix = "/" not in item
    if fix:
        rounds = sum(bool(review.blocking(old)) for old in _history(top, item, base, result, state=state, bind=review.bound_review))
    at_limit = rounds >= (1 if fix else cfg["task_review_rounds"])
    preserved = {n for n, f in serious if score.severity(f) == "P1"
                 and score.identity("", f["title"])[1].startswith(("test:", "simpler:"))}
    limit_stop = at_limit and bool(preserved) and (not fix or rounds >= 2)
    changed = False
    if at_limit:
        for number, finding in serious:
            if (number not in preserved and not finding.get("required_done_when")
                    and not score.holds(finding, "P0")):
                finding["follow_up"] = score.ROUND_LIMIT_FOLLOW_UP
                changed = True
        serious = review.blocking(result)
    if not serious or (rounds < 2 and not limit_stop):
        return serious, None, changed
    if not limit_stop and cfg["auto_more_round"] and all(not score.holds(f, "P0") and score.priority(f) == "P1" and
                         re.search(r"^[ \t]*Raise:[ \t]*Functional\b", f["body"], re.I | re.M)
                         for _, f in serious):
        if not state.get("auto_more_round"):
            state["auto_more_round"] = {"review": result["id"], "round": state.get("round", 0)}
            if (state.get("stop") or {}).get("choice"):
                state.pop("stop")  # An answer to the old stop cannot release the next one.
            print("Applied the owner's policy: one more round for functional findings.", flush=True)
            return serious, None, True
        if policy_pending(state, result):
            return serious, None, changed
    if fresh and state.get("stop"):
        return serious, None, changed
    at = repo.now()
    stopped = {"file": serious[0][1]["file"], "at": at,
               "wait_id": repo.record_event(top, item, "owner wait start", reason="review loop", at=at)}
    state["stop"] = stopped
    return serious, stopped, changed


from forge.workflows.plan_scope import code_files as code_files


def size_choice(top: Path, item: str, state: dict, files: list[str]) -> None:
    """Record the fix scope and any size stop in the first published fix commit."""
    from forge import githooks

    if not files:
        return
    state["scope"] = files = sorted({path.replace("\\", "/") for path in files})
    if state.get("allow_large"):
        return
    code = code_files(top, files)
    if len(code) <= githooks.LIMIT:
        return
    question = f"Allow this fix to change {len(code)} code files: {', '.join(code)}?"
    state["stop"] = {"question": question, "predicted_files": code, "at": repo.now(),
                     "wait_id": repo.record_event(top, item, "owner wait start", reason="size", question=question)}


def require_size(top: Path, state: dict) -> None:
    stop = state.get("stop") or {}
    if stop.get("predicted_files") and not state.get("allow_large"):
        raise repo.Refused(stop["question"], f'cd {repo.quote(str(top))} && forge fix allow-large "<reason>"')


def worker_question(top: Path, item: str, pr: dict | None) -> str | None:
    from forge.workflows import codex_records as codex, status_facts

    saved = codex.record(top, item)
    if pr is None:
        return saved.get("question")  # No shared answer: keep a failed or interrupted local round's question.
    from forge.workflows import board_reads

    recorded = board_reads.wait_records(top, item, pr.get("body") or "")
    asked = [event for event in recorded if event["open"] and event.get("event") == "worker question"]
    if asked:
        return asked[-1].get("question")
    return (None if saved.get("question_id") in {event.get("id") for event in recorded if not event["open"]}
            else saved.get("question"))


def signoff_question(top: Path, result: dict, *, sample_data: bool) -> str:
    from forge import review

    acceptance = (("this accepts a P0 if one remains. A person declared only sample data and no back end, "
                   "so owner acceptance is allowed here. " if sample_data else "")
                  + "the findings stay in the item's Known issues with your reason, and sign-off continues.")
    return review.stop_question(top, "client-signoff", {
        "why": "Client sign-off", "done_when": "The prototype matches the client's answers", "review": result},
        accept=acceptance)


from forge.workflows.close_remote import _pull_request as _pull_request, branch_pr as branch_pr


def _refresh_record(top: Path, item: str, state: dict, pr: dict | None = None,
                    *, runner_stop: dict | None | object = False) -> str:
    from forge import owner_touches
    from forge.pr_block import bounded_body
    from forge.workflows import close_remote

    if close_remote.blocked_in_ci(top, state):
        return (pr or {}).get("body") or ""
    pr = pr or _pull_request(top, state.get("branch") or repo.current_branch(top))
    if not pr:
        return ""
    if runner_stop is False and (repo.forge_dir(top) / "backfill-pending").exists() and not time_records.from_body(pr.get("body") or ""):
        return pr.get("body") or ""  # A partial local record would make the retry skip older evidence.
    ended_at = pr.get("mergedAt") if pr.get("state") == "MERGED" else None
    if ended_at:
        state = {**state, "status": "merged", "touch_merge": owner_touches.merge_status(top, item, pr)}
    if runner_stop is False:
        body = time_records.refresh_record(top, item, state, pr.get("body") or "", ended_at=ended_at)
    else:
        from forge.workflows import stop_records as runner_recovery

        body = runner_recovery.stop_body(pr.get("body") or "", runner_stop)
    if not ended_at and runner_stop is False:
        body = bounded_body(body)
    elif len(body.encode("utf-8")) > 65536:
        repo.refuse(("GitHub refused to update this pull request, so this command stopped.\n{problem}",
                     "{action}, then retry this command"),
                    problem="the pull request description is too long",
                    action="shorten the notes outside How it went")
    if body != (pr.get("body") or ""):
        path = repo.forge_dir(top) / f"pr-body-{item.replace('/', '-')}.md"
        path.write_bytes(body.encode("utf-8"))
        close_remote.gh(top, "pr", "edit", str(pr["number"]), "--body-file", str(path), item=item)
    return body


def share_wait(top: Path, item: str, state: dict, push: bool = False, *,
               question: tuple[str, str] | None = None, clear_question: str | None = None) -> None:
    """Publish a person wait: on the pull request once open, or in branch state before one exists."""
    import subprocess
    from forge import checks
    from forge.workflows import stop_records as stops
    from forge.workflows import close_remote

    if close_remote.blocked_in_ci(top, state):
        return
    branch = state.get("branch") or repo.current_branch(top)
    current = repo.read_state(item, top) or state
    what = "answered question clearance" if clear_question else "worker question"
    if clear_question and (current.get("worker_question") or {}).get("wait_id") == clear_question:
        current.pop("worker_question", None)
        repo.commit_state(f"Clear the answered question for {item}", repo.write_state(item, current, top), top=top)
        state.pop("worker_question", None)
        push = True
    if pr := branch_pr(top, state):
        if push:
            checks.push_after_checks(top, branch)
            stops.clear_failure(top, f"share-wait:{item}", remove_matching=f"for {item} ({branch}):")
        _refresh_record(top, item, state, pr)
        return
    if question:
        current["worker_question"] = {"question": question[0], "wait_id": question[1], "at": repo.now()}
        repo.commit_state(f"{item} waits for an answer", repo.write_state(item, current, top), top=top)
        state["worker_question"], push = current["worker_question"], True
    if push and repo.run("git", "remote", "get-url", "origin", cwd=top).returncode == 0:
        try:
            checks.push_after_checks(top, branch)
            stops.clear_failure(top, f"share-wait:{item}", remove_matching=f"for {item} ({branch}):")
        except (repo.Refused, subprocess.CalledProcessError) as exc:
            stops.share_wait_failed(top, item, branch, what, exc)


def answer_command(top: Path, item: str, state: dict, command: str) -> bool:
    """End only the Question blocks answered by this command, here or on another machine."""
    from forge import owner_touches
    from forge.workflows import codex_records as codex, status_facts
    from forge.workflows import plan_records

    pr = branch_pr(top, state) or {}
    question = worker_question(top, item, pr)
    if not question:
        return False
    blocks = [block.strip() for block in re.split(r"\n(?=Question:)", question)]
    remaining = [block for block in blocks if not re.search(r"\b" + re.escape(command) + r"\b", block)]
    if len(remaining) == len(blocks):
        return False
    question_id = codex.record(top, item).get("question_id")
    from forge.workflows import board_reads

    waits = [wait for wait in board_reads.wait_records(top, item, pr.get("body") or "")
             if wait["open"] and wait.get("event") == "worker question" and wait.get("question") == question]
    for wait in waits:
        repo.record_event(top, item, "owner wait end", wait_id=wait["id"])
    source = waits[-1]["id"] if waits else question_id or question
    owner_touches.capture(top, item, state, f"worker-answer:{item}:{source}")
    unanswered = "\n\n".join(remaining) or None
    identity = repo.record_event(top, item, "worker question", question=unanswered) if unanswered else None
    codex._record(codex._item_file(top, item, ".json", "Build"), question=unanswered, question_id=identity)
    if plan_records.unbuilt_fix(item, state, top):
        state["status"] = "started"
    return True


def documents(top: Path, trees: dict[str, Path]) -> list[str]:
    """Use the latest read of each document, rather than inherited copies in older worktrees."""
    from forge import review
    from forge.workflows import plan_records, read_notes, read_notes as story

    latest, signoff, lines = {}, None, []
    for path in sorted(set(trees.values()) | {top}):
        for folder in ("specs", "decisions"):
            for notes in (path / "docs" / folder).glob("*.read.md"):
                record, _ = read_notes._record(notes.read_text(encoding="utf-8"))
                doc = notes.with_name(notes.name.removesuffix(".read.md") + ".md")
                fields = read_notes._record(plan_records._text(doc))[0]
                rank = (record.get("read_at", ""), int(record.get("round") or 0), bool(record.get("loop_choice")),
                        fields.get("status") == "confirmed", path == top)
                rel = notes.relative_to(path).as_posix()
                if rel not in latest or rank > latest[rel][0]:
                    latest[rel] = rank, path, notes
        saved = json.loads(plan_records._text(path / ".factory/client-signoff.json") or "{}")
        if saved.get("review"):
            rank = (len(saved.get("rounds") or [saved["review"]]), bool(saved.get("choice")),
                    not saved.get("stop"), path == top)
            if signoff is None or rank > signoff[0]:
                signoff = rank, path, saved
    for _, path, notes in latest.values():
        text = notes.read_text(encoding="utf-8")
        doc = notes.with_name(notes.name.removesuffix(".read.md") + ".md")
        if not doc.is_file():
            continue
        record, findings = read_notes._record(text)
        content = doc.read_text(encoding="utf-8")
        fields, body = read_notes._record(content)
        cfg = repo.config(path) if (path / "forge.toml").is_file() else repo.DEFAULTS
        if read_notes.stopped(record, findings, cfg["cold_read_rounds"]):
            lines += story.read_loop(doc.stem, content, text, path)
        elif (doc.parent.name == "specs" and fields.get("status") == "draft" and read_notes.passed(record, findings)
              and record.get("read_hash") == repo.git("hash-object", "--", str(doc), cwd=path)):
            title = re.search(r"^# (.+)$", body, re.M)
            lines += [f"{review.plain(title[1]) if title else doc.stem} is ready for confirmation.", "Confirm this spec?",
                      f'Next: cd {repo.quote(str(path))} && forge spec confirm {doc.stem} --by "<name>"']
    if signoff is not None:
        _, path, saved = signoff
        if saved.get("stop"):
            lines += ["Client sign-off needs your choice.",
                      signoff_question(path, saved["review"], sample_data=repo.sample_data(path)),
                      f"Next: cd {repo.quote(str(path))} && {plan_records.SIGNOFF_CHOICE}"]
    return lines


def first(top: Path, lines: list[str], prs: list[dict] | None = None) -> list[str]:
    """Move complete existing question blocks, with their commands, ahead of routine advice.

    The report already decides which choices are pending and supplies their exact wording.
    This pass changes only order and adds elapsed time from the shared wait history.
    """
    from forge.workflows import board_reads, plan_records, read_notes, status_facts

    choices, rest = [], []
    index = 0
    while index < len(lines):
        line = lines[index]
        pending = (" is waiting for approval" in line or "asked a question. Ask the human:" in line
                   or line.startswith("Forge stopped ") or "Forge asks the owner." in line
                   or "is ready for confirmation." in line or line == "Client sign-off needs your choice."
                   or line.startswith("Close stopped ") and "round limit" in line)
        if not pending:
            rest.append(line)
            index += 1
            continue
        block = [line]
        index += 1
        while index < len(lines):
            block.append(lines[index])
            index += 1
            if block[-1].startswith("Next: "):
                if index < len(lines) and lines[index].startswith("Next: in Codex,"):
                    block.append(lines[index])
                    index += 1
                break
        command = block[-1]
        target = re.search(r"forge (?:close|work|read|spec confirm|decision accept) ([A-Za-z0-9/-]+)", command)
        plan = re.search(r"plans/([A-Z0-9-]+)\.md", command)
        size = re.search(r"The fix ([a-z0-9-]+)\.", line)
        item = target[1] if target else plan[1] if plan else size[1] if size else ""
        branches = {f"fix/{item}", f"forge/{item}", f"task/{item.replace('/', '-')}"}
        pr = next((pr for pr in prs or [] if pr.get("headRefName") in branches), {})
        body = pr.get("body") or ""
        from forge.workflows import board_reads

        waits = [event for event in board_reads.wait_records(top, item, body) if event["open"]] if item else []
        location = re.match(r"Next: cd (.+?) && ", command)
        where = (Path(shlex.split(location[1])[0]) if location else next(
            (path for branch, path in plan_records.worktrees(top).items() if branch in branches or branch == f"story/{item}"), top))
        branch = pr.get("headRefName") or (f"task/{item.replace('/', '-')}" if "/" in item else f"fix/{item}")
        if item:
            try:
                state = repo.read_state(item, where) or board_reads.remote_state(top, item, branch, pr)
            except repo.Refused as exc:
                from forge.state import item_records
                if not item_records.is_conflict_refusal(exc):
                    raise
                state = board_reads.remote_state(top, item, branch, pr)
        else:
            state = {}
        stop = state.get("stop") or {}
        if item == "client-signoff":
            stop = json.loads(plan_records._text(where / ".factory/client-signoff.json") or "{}").get("owner_wait") or {}
        reason = ("approval" if plan else "sign-off" if item == "client-signoff" else
                  "confirmation" if "spec confirm" in command else "read" if "cold read" in line else
                  "size" if stop.get("predicted_files") else "stuck" if "question" in stop else "review loop")
        selected = next((event for event in reversed(waits) if event.get("id") == stop.get("wait_id")), None)
        if selected is None:
            selected = next((event for event in reversed(waits) if event.get("reason") == reason
                             or event.get("event") == "worker question" and event.get("question") in block), None)
        since = selected.get("at") if selected else stop.get("at")
        if since is None and item and (plan or reason in ("read", "confirmation")):
            candidates = ([where / f"plans/{item}.read.md"] if plan or item.isupper() else
                          [where / f"docs/{folder}/{item}.read.md" for folder in ("specs", "decisions")])
            notes = next((path.read_text(encoding="utf-8") for path in candidates if path.is_file()), "")
            since = read_notes._record(notes)[0].get("read_at")
        if since is None and reason == "sign-off":
            events = status_facts.event_history(top)[1].get(item, [])
            since = next((event.get("at") for event in reversed(events)
                          if event.get("event") == "run end" and event.get("kind") == "review"), None)
        started, now = time_records.when(since), time_records.when(repo.now())
        wait = (f"Waited {time_records.plain((now - started).total_seconds())}."
                if started and now else "Wait time is not recorded.")
        choices += [wait, *block]
    return choices + rest


def share_stop(top: Path, item: str, record: dict, *, clear: bool = False) -> bool:
    """An older local checkout can only clear its own published stop."""
    from forge.workflows import pr_lookup, stop_records

    pr = pr_lookup._pull_request(top, record["branch"])
    if not pr or pr["state"] != "OPEN":
        return False
    body = pr.get("body") or ""
    public = stop_records.payload(record)
    if clear:
        if stop_records.stop_body(body, public) != body:
            return False  # Another runner changed the published record.
    else:
        if pr.get("headRefOid") != record["head"]:
            return False
    updated = _refresh_record(top, item, {}, pr, runner_stop=None if clear else public)
    return not clear and bool(stop_records._MARKER.search(updated))


MERGE_SWITCH_WHY = "Let the agent merge this repo's ready pull requests."


def merger(top: Path, state: dict) -> str:
    """"human" for adoption and the merge switch's fix, else the repo's merge setting."""
    return "human" if state.get("kind") == "adopt" or state.get("why") == MERGE_SWITCH_WHY else repo.merge_setting(top)


SWITCH_WORKER = {"claude": "codex", "codex": "claude", "antigravity": "claude"}


def _item_title(top: Path, item: str, state: dict) -> tuple[str, str, str]:
    """A short title and the why and done-when lines for a new pull request."""
    from forge.workflows import review_records as review

    if "/" in item:
        _, doc, row = review.task(top, item)
        story_title = re.search(r"^# (.+)$", (top / "plans" / f"{item.split('/')[0]}.md").read_text(encoding="utf-8"), re.M)
        title = f"{story_title[1]}: {row.get('name', '')}" if story_title else row.get("name", "")
        why, summary = doc.get("Why", ""), row.get("what it delivers", "")
    else:
        why, summary = state.get("why", ""), state.get("done_when", "")
        first = re.split(r"[.!?]([\"')\]]?)(?=\s|$)", why, maxsplit=1)
        title = " ".join("".join(first[:2]).split())
        if len(title) > 70:
            title = title[:title.rfind(" ", 0, 71) if " " in title[:71] else 70].rstrip(",;:.!?")
    return " ".join(title.split()) or item, " ".join(why.split()), " ".join(summary.split())


def stuck_round(top: Path, item: str, state: dict, cfg: dict) -> None:
    """Stop after two rounds leave the same test failure or P0; a choice buys one more round."""
    from forge.workflows import ask_tool, refusals, review_records as review

    if (stop := state.get("stop")) and "question" in stop:
        if not stop.get("choice"):
            repo.refuse(refusals.CLOSE["stuck"], item=item, question=stop["question"] if stop.get("predicted_files") else ask_tool.format_stuck_question(stop["question"], item=item, tool=stop.get("tool") or state.get("tool") or "", can_split=not split_fix(state)), choices=review_choices(state, stuck=True))
    elif state.get("stop") and not state["stop"].get("choice"):
        repo.refuse(refusals.CLOSE["hotspot"], item=item,
                    question=review.stop_question(top, item, state),
                    **{"round": sum(step["step"] == "review" for step in state.get("steps", [])),
                       **state["stop"]}, choices=review_choices(state))
    stop = state.get("stop") or {}
    keys = ["close's tests failing"] if state.get("tests") else []
    for _, finding in review.blocking(state.get("review") or {}):
        if score.holds(finding, "P0"):
            file, title = score.identity(finding["file"], finding["title"])
            keys.append(f"the open P0 {title} in {file}")
    stuck = state.get("stuck") or {}
    closed = next((e["id"] for e in reversed(time_records.read(top, "events"))
                   if e.get("item") == item and e.get("event") == "close result"), None)
    if stuck and (stuck.get("close") == closed or stuck.get("round") == state.get("round")):
        if "question" in stop:
            state.pop("stop")
        return
    before = stuck.get("keys") or {}
    counts = {key: before.get(key, 0) + 1 for key in keys}
    same = [key for key, count in counts.items() if count >= 2]
    if "question" in stop:
        state.pop("stop")
    elif same and not (stop.get("choice") == "more" and stop.get("worker_round") == state.get("round")):
        stuck_stop(top, item, state, cfg, "\n".join(f"Two rounds in a row left {key}." for key in same))
    state["stuck"] = {"keys": counts, "head": repo.git("rev-parse", "HEAD", cwd=top), "close": closed,
                      "round": state.get("round")}


def stuck_stop(top: Path, item: str, state: dict, cfg: dict, what: str) -> None:
    """Stop the item and refuse with a question the coordinator can ask the owner as it is."""
    from forge.workflows import ask_tool, refusals

    title, _, delivers = _item_title(top, item, state)
    tool = state.get("tool") or state.get("worker") or repo.worker(cfg, "build", False)[0]
    since = (state.get("stuck") or {}).get("head") or f"origin/{repo.default_branch(top)}"
    tried = repo.git("log", "--first-parent", "--no-merges", "--format=%s", f"{since}..HEAD",
                     "--", ".", ":(exclude).factory", cwd=top).splitlines()
    other = SWITCH_WORKER.get(tool, "claude")
    choices = [f"switch this item to {other.title()}", f"keep {tool.title()} for one more round",
               "or narrow it" if split_fix(state) else "or narrow or split it"]
    question = (f"{title} is stuck. It should deliver: {delivers}\n{what}\n"
                f"The worker tried: {'; '.join(dict.fromkeys(tried)) or 'no new commits'}.\n"
                f"Choose one: {'; '.join(choices)}.")
    state.update(stop={"question": question, "tool": tool, "at": repo.now()}, status="hotspot")
    state["stop"]["wait_id"] = repo.record_event(top, item, "owner wait start", reason="stuck")
    repo.write_state(item, state, top)
    repo.commit_state(f"{item} is stuck; Forge asks the owner", repo.state_path(item), top=top)
    share_wait(top, item, state, push=True)
    repo.refuse(refusals.CLOSE["stuck"], item=item, question=ask_tool.format_stuck_question(question, item=item, tool=tool, can_split=not split_fix(state)), choices=review_choices(state, stuck=True))
