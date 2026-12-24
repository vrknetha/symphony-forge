"""Low-level stop, failure, and desktop-notice helpers for runner state."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.git.item_records import _item_file
from forge.state.locks import _one_at_a_time
from forge.state.run_files import read_record
from forge.workflows import event_log, plan_records

_notify = event_log._notify

KEY = re.compile(r"^[A-Z][A-Z0-9]*-[A-Z0-9]+-\d+$")
IN_CLOSE = ("reviewing", "fixing", "waiting for checks", "ready")
_MARKER = re.compile(r"(?m)^<!-- forge:runner-stop (\{[^\n]*\}) -->\n")


def display_question(record: dict[str, Any]) -> dict[str, Any]:
    q = record["question"]
    return {"text": q["text"], "accepted": q["first_accepted_at"] is not None,
            "recipient_login": record.get("recipient_login")}


def stop_body(body: str, stop: dict[str, Any] | None) -> str:
    def update(block: re.Match[str]) -> str:
        current = _MARKER.sub("", block[0])
        if stop is None:
            return current
        encoded = json.dumps(stop, ensure_ascii=True).replace("<", r"\u003c").replace(">", r"\u003e")
        return current.removesuffix("<!-- forge:end -->") + f"<!-- forge:runner-stop {encoded} -->\n<!-- forge:end -->"

    return re.sub(r"<!-- forge:begin -->.*?<!-- forge:end -->", update, body, count=1, flags=re.S)


def classify(message: str, tree: Path) -> str:
    from forge.workflows import runner_log

    if (repo.git("ls-files", "-u", cwd=tree) or "conflicts in " in message
            or "Resolve the merge conflicts" in message):
        return "conflict"
    if repo.git("status", "--porcelain", cwd=tree):
        return "dirty"
    if runner_log._transient(message) or "Uncommitted files block the merge" in message:
        return "routine"
    if ("pins Forge " in message and "the default branch pins Forge " in message
            or "checks need a new run after merging" in message):
        return "routine"
    return "owner"


def payload(record: dict[str, Any]) -> dict[str, Any]:
    out = {key: record[key] for key in ("head", "kind", "reason", "next_step", "recipient_login")}
    if question := record.get("question"):
        # Delivery times and checkout paths belong only to the sending machine.
        text = re.sub(r"""(?<!\w)(?:[A-Za-z]:[\\/]|/|~/|\\\\)[^\s"'<>]+""",
                      "[local path]", question["text"])
        out["question"] = {"text": text, "accepted": question["first_accepted_at"] is not None}
    return out


def split_fix(state: dict[str, Any]) -> bool:
    return bool(state.get("split_fix") or (state.get("stacked_on") and
                state.get("why", "").startswith(("Review findings split from ", "Sign-off findings: "))))


def review_choices(state: dict[str, Any], *, stuck: bool = False) -> str:
    if stuck:
        return "switch|same|narrow" if split_fix(state) else "switch|same|narrow|split"
    return "more|accept" if split_fix(state) else "more|split|accept"


def parked(top: Path, item: str, tree: Path | None = None, *, signature: str | None = None) -> bool:
    """Whether this item was already told to the owner with the same signature."""
    data = _read(_path(top))
    if data.get("runner_stops", {}).get(item, {}).get("kind") == "routine":
        return False
    recorded = data["told"].get(item) if signature is None else signature
    return recorded is not None and recorded == _sig(top, item, tree)


@contextlib.contextmanager
def track_refusal(top: Path, item: str, tree: Path):
    """Keep the reason from the current command for the owner and builder."""
    from forge.workflows import refusals as refusals_mod, runner_log as mainred

    path = _path(top)
    message = ""
    try:
        yield
    except repo.Refused as error:
        logs = []
        if error.entry in (refusals_mod.CLOSE["tests_failed"], refusals_mod.CLOSE["stuck"],
                           refusals_mod.CLOSE["hotspot"]):
            logs = [(repo.read_state(item, tree) or {}).get("tests", "")]
        elif error.entry is refusals_mod.CHECKS["red"]:
            logs = [log for _, log in _failing(repo.current_branch(tree))]
        elif error.entry is refusals_mod.MERGE["retest_failed"]:
            logs = [str(error).replace("The combined change failed its tests.", "Failed tests:", 1)]
        # Worker questions have their own record so answers on another machine can clear them.
        if error.entry not in (refusals_mod.CHECKS["wait_ended"], refusals_mod.CHECKS["evidence_pending"],
                               refusals_mod.CLOSE["question"],
                               refusals_mod.WORKER["question"]):
            named = []
            proof = []
            for log in logs:
                lines = mainred.clean_log(log).splitlines()
                for line, following in zip(lines, lines[1:]):
                    if line == "Failed tests:" and following.startswith("- "):
                        named.append(following)
                proof.extend(line for line in lines if line.startswith("Done-when proof:"))
            message = str(error)
            if evidence := named or proof:
                _, separator, step = message.partition("\nNext: ")
                message = evidence[0] + separator + step
            elif error.entry in (refusals_mod.CLOSE["stuck"], refusals_mod.CLOSE["hotspot"]):
                message = ""
        raise
    except subprocess.CalledProcessError as error:
        problem, step = refusals_mod.CLI["failed"]
        command = " ".join(map(str, error.cmd[:2]))
        detail = (error.stderr or error.stdout or f"exit code {error.returncode}").strip()
        message = str(repo.Refused(problem.format(command=command, problem=detail), step))
        raise
    finally:
        with contextlib.suppress(OSError), _one_at_a_time(path):
            data = _read(path)
            refusals = data.setdefault("refusals", {})
            if message:
                refusals[item] = [_sig(top, item, tree), message]
                _write(path, data)
            elif refusals.pop(item, None):
                _write(path, data)


def _path(top: Path) -> Path:
    return repo.forge_dir(top) / "runner.json"


def _read(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    stopped_list = [x for x in raw.get("stopped", []) if isinstance(x, str)]
    told_raw = raw.get("told", {})
    told_map = {k: v for k, v in told_raw.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(told_raw, dict) else {}
    return {**raw, "stopped": stopped_list, "told": told_map}


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def _branch_item(branch: str, tree: Path) -> tuple[str, str] | None:
    if branch.startswith("fix/"):
        item = branch.removeprefix("fix/")
        try:
            return (item, "fix") if repo.read_state(item, tree) is not None else None
        except repo.Refused as exc:
            from forge.state import item_records
            if not item_records.is_conflict_refusal(exc):
                raise
            return (item, "fix") if (tree / repo.state_path(item)).is_file() else None
    if branch.startswith("task/"):
        name = branch.removeprefix("task/")
        for at in (n for n, char in enumerate(name) if char == "-"):
            item = f"{name[:at]}/{name[at + 1:]}"
            if (tree / ".factory/stories" / name[:at] / "tasks" / f"{name[at + 1:]}.json").is_file():
                return item, "task"
    return None


def _worktree(top: Path, item: str) -> Path:
    trees = plan_records.worktrees(top)
    if f"story/{item}" in trees:
        return trees[f"story/{item}"]
    for branch, tree in trees.items():
        if branch.startswith("story/"):
            continue
        found = _branch_item(branch, tree)
        if found and found[0] == item:
            return tree
    return top


def _sig(top: Path, item: str, tree: Path | None = None) -> str:
    location = tree if tree is not None else _worktree(top, item)
    head = ""
    state_text = ""
    if location.is_dir():
        command = ["rev-parse", "HEAD"]
        if KEY.fullmatch(item):
            command = ["log", "-1", "--format=%H", "--", f"plans/{item}.md",
                       f"plans/{item}.read.md", repo.state_path(item)]
        head = repo.run("git", *command, cwd=location).stdout.strip()
        state_file = location / repo.state_path(item)
        if state_file.is_file():
            with contextlib.suppress(OSError):
                state_text = state_file.read_text(encoding="utf-8")
    saved = read_record(_item_file(top, item, ".json", "Fix", create=False))
    chat = (repo.read_state(item, top) or {}).get("chat", {})
    question = saved.get("question") or chat.get("question") or ""
    payload = json.dumps([head, state_text, question], sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def stop_reason(top: Path, item: str, tree: Path | None = None) -> str:
    saved = _read(_path(top)).get("refusals", {}).get(item)
    return saved[1] if saved and saved[0] == _sig(top, item, tree) else ""


def stopped(top: Path, item: str) -> bool:
    """Whether the owner has stopped this item."""
    return item in _read(_path(top))["stopped"]


def add(top: Path, item: str) -> None:
    """Record that the owner stopped this item."""
    path = _path(top)
    with _one_at_a_time(path):
        data = _read(path)
        if item not in data["stopped"]:
            data["stopped"].append(item)
            _write(path, data)


def lift(top: Path, item: str, *, keep_stop: bool = False, notice: str | None = None) -> None:
    """Clear the parked notice and its report history, optionally keeping a manual stop."""
    path = _path(top)
    with _one_at_a_time(path):
        data = _read(path)
        if notice is not None and data["told"].get(item) != notice:
            return
        changed = False
        if data.get("runner_stops", {}).pop(item, None):
            changed = True
        if item in data["stopped"] and not keep_stop:
            data["stopped"] = [x for x in data["stopped"] if x != item]
            changed = True
        if item in data["told"]:
            data["told"].pop(item, None)
            data.get("stop_messages", {}).pop(item, None)
            data.get("stop_recipients", {}).pop(item, None)
            changed = True
        if item not in data["stopped"] and data.get("reported", {}).pop(item, None):
            changed = True
        if changed:
            _write(path, data)


def share_wait_failed(top: Path, item: str, branch: str, what: str, exc: Exception) -> None:
    """Record a failed pre-PR wait push so the VM surfaces a checked recovery step."""
    problem = (exc.problem if isinstance(exc, repo.Refused) else
               (getattr(exc, "stderr", "") or str(exc))).strip().splitlines()[0]
    retry = f"forge close {item}"
    step = (f"{exc.step}, then {retry}" if isinstance(exc, repo.Refused) and exc.step and retry not in exc.step
            else exc.step if isinstance(exc, repo.Refused) and exc.step else retry)
    msg = f"Could not publish the {what} for {item} ({branch}): {problem}\nNext: {step}"
    head = repo.run("git", "rev-parse", "HEAD", cwd=top).stdout.strip()
    failure(top, msg, source=f"share-wait:{item}", identity=f"{branch}:{head}")
    print(f"Warning: {msg}", file=sys.stderr, flush=True)


def pending_failure(top: Path, source: str) -> bool:
    return source in _read(_path(top)).get("last_failure", {})


def failure(top: Path, message: str, *, source: str = "", identity: str = "") -> None:
    """Save a terminal result even if the runner exits before a chat reads it."""
    path = _path(top)
    with _one_at_a_time(path):
        data = _read(path)
        if source:
            seen = data.setdefault("last_failure", {})
            if seen.get(source) == identity:
                return
            seen[source] = identity
        data.setdefault("failures", []).append(message)
        _write(path, data)


def clear_failure(top: Path, source: str, *, remove_matching: str = "") -> None:
    """Allow a new failure report after recovery, optionally removing recovered failure lines."""
    path = _path(top)
    if source not in _read(path).get("last_failure", {}) and not remove_matching:
        return
    with _one_at_a_time(path):
        data = _read(path)
        changed = data.get("last_failure", {}).pop(source, None) is not None
        if remove_matching and data.get("failures"):
            kept = [msg for msg in data["failures"] if remove_matching not in msg]
            if len(kept) != len(data["failures"]):
                data["failures"], changed = kept, True
        if changed:
            _write(path, data)


def shown_count(directory: Path, session_id: object, count: int) -> int:
    """Read and update the per-session stop count file without importing full stop reporting."""
    previous = 0
    if isinstance(session_id, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", session_id):
        shown = directory / f"shown-{session_id}.json"
        try:
            previous = json.loads(shown.read_text(encoding="utf-8")).get("count", 0)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError):
            previous = count
        if previous != count:
            _write(shown, {"count": count})
            cutoff = time.time() - timedelta(days=7).total_seconds()
            for old in directory.glob("shown-*.json"):
                with contextlib.suppress(OSError):
                    if old.stat().st_mtime < cutoff:
                        old.unlink()
    return previous


CASE_REPORT = "Forge test cases: "


def _failing(branch: str) -> list[tuple[str, str]]:
    try:  # gh exits non-zero when a check fails, so read what it printed either way
        checks = json.loads(repo.run("gh", "pr", "checks", branch, "--json", "name,bucket,link").stdout)
    except ValueError:  # no pull request yet
        return []
    failing = []
    for check in checks if isinstance(checks, list) else []:
        if check.get("bucket") == "fail":
            job = re.search(r"/job/(\d+)", check.get("link") or "")
            log = ""
            if job:
                view = repo.run("gh", "run", "view", "--job", job[1], "--log-failed")
                log = view.stdout
                if view.returncode:
                    download = repo.run("gh", "api", f"repos/{{owner}}/{{repo}}/actions/jobs/{job[1]}/logs")
                    if download.returncode == 0:
                        log = download.stdout
            lines = log.splitlines()
            start = next((n for n in range(len(lines) - 1, -1, -1)
                          if "Failed tests:" in lines[n]), len(lines))
            end = next((n + 1 for n in range(start, len(lines))
                        if "Full test log:" in lines[n]), start)
            picked = sorted(set(range(max(0, len(lines) - 30), len(lines))) | set(range(start, end)) |
                            {n for n, line in enumerate(lines)
                             if CASE_REPORT in line or "Done-when proof:" in line})
            failing.append((check.get("name", "a check"), "\n".join(lines[n] for n in picked)))
    return failing


def _still_waiting(top: Path, item: str, landed: str) -> bool:
    from forge.workflows import design, task_records

    tree = _worktree(top, item)
    if plan_records.KEY.fullmatch(item) and repo.current_branch(tree) == f"story/{item}":
        return design.waiting_digest(item, tree) is not None
    if task_records._merged(landed, item, top):
        return False
    if "/" in item and (task_records._dropped(item.split("/", 1)[0], top, None) or task_records.part_removed(top, item)):
        return False
    state = repo.read_state(item, tree)
    if state:
        return state.get("status") != "dropped"
    if "/" in item:
        key, part = item.split("/", 1)
        plan = plan_records._plan(top, key)
        return bool(plan and part in task_records.rows(task_records.sections(plan)))
    return False


def _stop_log(path: Path, data: dict[str, Any]) -> dict[str, str]:
    from forge import runner_log

    with contextlib.suppress(OSError):
        return runner_log.messages(path.parent, data)
    return {}


def _notice_step(top: Path, item: str, lines: list[str]) -> str:
    from forge.workflows import codex_records as codex

    for line in reversed(lines):
        if line.startswith("Next: "):
            return line
    if codex.record(top, item).get("question"):
        return f'Next: forge work {item} --note "<answer>"'
    return "Next: forge next"


def _notice_body(top: Path, item: str, code: int, lines: list[str]) -> str:
    from forge.workflows import ask_tool, codex_records as codex, review_records as review

    if code and (message := stop_reason(top, item)):
        return message
    if plan_records.KEY.fullmatch(item):
        marker = f"The plan for {item} needs you."
        for index in range(len(lines) - 1, -1, -1):
            if lines[index] == marker:
                return "\n".join(lines[index + 1:]).strip() or marker
    question = codex.record(top, item).get("question")
    if isinstance(question, str) and question.strip():
        return ask_tool.format_worker_question(question.strip(), target=item)
    tree = _worktree(top, item)
    state = repo.read_state(item, tree) or {}
    stop = state.get("stop") or {}
    if stop and not stop.get("choice"):
        if isinstance(stop.get("question"), str) and stop["question"].strip():
            return (stop["question"].strip() if stop.get("predicted_files")
                    else ask_tool.format_stuck_question(stop["question"].strip(), item=item,
                                                        tool=stop.get("tool") or state.get("tool") or "",
                                                        can_split=not split_fix(state)))
        if reason := review.stop_question(tree, item, state).strip():
            return reason
    tail = lines
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip().startswith(("Stopped:", "Stopped after ")):
            tail = lines[i + 1:]
            break
    next_line = ""
    refusal = ""
    for raw in tail:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("Next: "):
            next_line = line
            continue
        if not refusal:
            refusal = line
    if not refusal:
        refusal = next((raw.strip() for raw in lines if raw.strip()), f"{item} needs you.")
    if next_line and next_line not in refusal:
        return f"{refusal}\n{next_line}"
    return refusal


def _stop_message(top: Path, item: str, signature: str | None, log: dict[str, str]) -> str:
    if signature is None:
        return f"You stopped this item.\nNext: forge land {item}"
    if item in log:
        return log[item]
    return f"{_notice_body(top, item, 1, [])}\n{_notice_step(top, item, [])}"


def open_list(top: Path, data: dict[str, Any] | None = None) -> list[tuple[str, str, str]]:
    """Read the runner's open owner stops and their next steps."""
    path = repo._common_path(top) / "forge" / "runner.json"
    if data is None:
        data = _read(path)
    stopped, told = data["stopped"], data["told"]
    if not (stopped or told):
        return []
    landed = repo.transport.landed_ref(top)
    log = _stop_log(path, data)
    rows = []
    for item in dict.fromkeys([*told, *stopped]):
        if (repo.ITEM.fullmatch(item)
                and (item in stopped or parked(top, item, signature=told[item]))
                and _still_waiting(top, item, landed)):
            message = _stop_message(top, item, None if item in stopped else told[item], log)
            lines = message.splitlines()
            reason = "\n".join(line for line in lines if not line.startswith("Next: ")).strip()
            step = next((line for line in reversed(lines) if line.startswith("Next: ")), "Next: forge next")
            rows.append((item, reason or f"{item} needs you.", step))
    return rows
