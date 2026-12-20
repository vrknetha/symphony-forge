"""Run one step of a local story's plan for the background runner."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import Any, BinaryIO

from forge import agent_tools, antigravity, approval, box_rounds, codex, design, nextstep, repo, roles, routing, story, worker
from forge.workflows import runner_env as runner

from forge.workflows import task_records as task

from forge.workflows import lane_state as machine

QUESTION = "### Question for the owner"
APPROVAL = "The plan is ready for your approval."
DESIGN_QUESTION = "Can you add the screen design and link it in the plan?"
EVIDENCE = "<Evidence, edge cases and the tests that prove item 1.>"


def eligible(key: str, folder: Path, lock_path: Path) -> bool:
    state = repo.read_state(key, folder) or {}
    if state.get("status") in ("done", "dropped"):
        return False
    try:
        if lock_path.stat().st_size:
            return True  # An interrupted edit can temporarily remove the approval sections.
    except FileNotFoundError:
        pass
    return approval.waiting_digest(key, folder) is not None


def _needs_owner(key: str, question: str, step: str = "") -> int:
    print(f"The plan for {key} needs you.\n{question}")
    if step:
        print(step)
    return 1


def _turn(key: str, folder: Path, step: str, family: str, cfg: dict, resumed: bool) -> str:
    if pending := box_rounds.pending_plan(folder, key):
        return box_rounds.recover_plan(folder, key, *pending)
    template = (story.TEMPLATES / "plan-run.md").read_text(encoding="utf-8")
    write, answer = template.split("\n<!-- answer -->\n")
    prompt = (write if step == "write" else answer).replace("<KEY>", key)
    if step == "write":
        fetched = repo.run("git", "fetch", "-q", "--prune", "origin", cwd=folder)
        owned = task._started(story.landed_ref(folder), folder)
        paths = [f"- {item}: {', '.join(scope)}" for item, scope in sorted(owned.items())
                 if scope and item.split("/", 1)[0] != key]
        if fetched.returncode:
            paths.insert(0, "The fetch failed. This list uses the refs already in this checkout.")
        prompt = prompt.replace("<OWNED_PATHS>", "\n".join(paths) or "None.")
    if resumed:
        prompt += "\nA previous turn stopped. Finish the work in the checkout and keep any edits already there.\n"
    chosen = repo.design_models(cfg, family)
    paths = (f"plans/{key}.md", f"plans/{key}.read.md")
    result = box_rounds.plan_turn(folder, key, cfg, family, chosen, prompt, paths)
    if result is not None:
        return result
    driver = agent_tools.tool(family)
    if problem := driver.health():
        if driver.route == "cli":
            repo.refuse((problem, antigravity.INSTALL))
        refusal = "sdk" if family == "codex" else "claude_sdk"
        repo.refuse(worker.REFUSALS[refusal], problem=problem, top=repo.quote(folder))
    with machine.agent_slot(folder, "work", key, **chosen):
        return planner(key, folder, family, cfg, chosen, prompt)


def planner(key: str, folder: Path, family: str, cfg: dict, chosen: dict, prompt: str) -> str:
    kind = roles.ROLES["planner"][0]
    driver = agent_tools.tool(family)
    if family == "claude":
        models = ["--model", chosen["model"], "--effort", chosen["effort"]]
        return driver.start(folder, key, prompt, models=models, budget=repo.subagent_budget(cfg, kind))
    if family == "antigravity":
        return driver.start(folder, key, prompt, chosen=chosen, kind=kind)
    result = driver.start(folder, key, prompt, kind="Build", name=f"Plan · {key}",
                          usage_activity=None, **chosen)
    if result["status"] != "completed":
        raise ValueError(f"The planner's turn ended with status {result['status']}.")
    return result["text"] or ""


def _mark(lock: BinaryIO, value: str) -> None:
    lock.seek(0)
    lock.truncate()
    lock.write(value.encode("ascii"))
    lock.flush()


def _draft(text: str) -> bool:
    return "<!--" in text or EVIDENCE in text


def _step(top: Path, key: str, folder: Path, lock: BinaryIO) -> int:
    plan, notes, state = f"plans/{key}.md", f"plans/{key}.read.md", repo.state_path(key)
    lock.seek(0)
    resumed, _, base = lock.read().decode("ascii").partition(" ")
    dirty = repo.git("status", "--porcelain", "--untracked-files=all", "--", plan, notes, state, cwd=folder)
    head = repo.git("rev-parse", "HEAD", cwd=folder)
    if resumed and head != base:
        last = repo.git("log", "-1", "--format=%s", "--", plan, notes, state, cwd=folder)
        if last == f"{resumed.title()} the plan for {key}":
            _mark(lock, "")
            resumed = ""
    if dirty and not resumed:
        return 3
    if not eligible(key, folder, Path(lock.name)):
        return 3
    doc = folder / plan
    text = doc.read_text(encoding="utf-8")
    history = repo.git("log", "-2", "--format=%H%x09%s", "--", plan, cwd=folder).splitlines()
    last, _, last_subject = history[0].partition("\t")
    previous = history[1].partition("\t")[0] if len(history) > 1 else ""
    own_turn = last_subject in (f"Write the plan for {key}", f"Answer the plan for {key}")
    previous_text = story.show(folder, previous, plan) if previous else ""
    if not own_turn and previous_text and _owner_replied(previous_text, text):
        from forge import owner_touches

        saved = repo.read_state(key, folder) or {}
        owner_touches.capture(folder, key, saved, f"plan-answer:{last}")
        repo.write_state(key, saved, folder)
    if resumed:
        step = resumed
    elif QUESTION in text.splitlines():
        last_record = repo.git("log", "-1", "--format=%H", "--", plan, state, cwd=folder)
        if own_turn and last_record == last:
            question = text.partition(QUESTION + "\n")[2].split("\n##", 1)[0].strip()
            return _needs_owner(key, question)
        step = "write"
    elif _draft(text) or (previous and not own_turn
                         and QUESTION in (story.show(folder, previous, plan) or "").splitlines()):
        step = "write"
    else:
        advice: dict[str, list[str]] = {}
        nextstep._report(top, story_lines_by_key=advice)
        lines = advice.get(key, [])
        if f"Next: forge read {key}" in lines:
            step = "read"
        elif any(line.startswith("Next: give finding ") and line.endswith(f", then forge read {key}")
                 for line in lines):
            step = "answer"
        elif choice := next((line for line in lines if line.startswith(f"Next: forge read {key} --resolve ")), ""):
            return _needs_owner(key, story.read_question(text, (folder / notes).read_text(encoding="utf-8")), choice)
        elif any(" is waiting for approval" in line for line in lines):
            return _needs_owner(key, APPROVAL)
        else:
            return 3

    cfg = routing.routed(folder, repo.config(folder))
    family = repo.worker_family(cfg, design=False)
    if step == "read":
        try:
            design.check(folder, text)
        except repo.Refused:
            return _needs_owner(key, DESIGN_QUESTION)
        result = subprocess.run(
            runner._child_cmd(["read", key]), cwd=folder,
            env=runner._runner_env({"FORGE_RUNNER": "1", "FORGE_RUNNER_AS": family}),
            stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        print(result.stderr, end="")
        if (folder / notes).is_file():
            repo.commit_state(f"Save the cold read of {key}", notes, state, top=folder)
        # The next pass reads the persisted stop and sends the question.
        stopped = f"of the cold read of {key} stopped with open notes" in result.stderr
        return 0 if stopped else result.returncode

    with codex.hold(folder, key, "Build"):
        _mark(lock, f"{step} {head}")
        result = _turn(key, folder, step, family, cfg, bool(resumed))
    question = worker.questions(result)
    current = doc.read_text(encoding="utf-8")
    if question and QUESTION not in current.splitlines():
        story._write(doc, current.rstrip() + f"\n\n{QUESTION}\n\n{question}\n")
    elif not question and QUESTION in current.splitlines():
        story._write(doc, re.sub(r"^" + QUESTION + r"$", "### Owner's answer", current, flags=re.M))
    paths = [plan, state]
    if (folder / notes).is_file():
        paths.append(notes)
    changed = repo.commit_state(f"{step.title()} the plan for {key}", *paths, top=folder)
    _mark(lock, "")
    if question:
        return _needs_owner(key, question)
    if step == "write" and _draft(current):
        print(f"The planner left draft text in the plan for {key}.")
        return 1
    if step == "answer" and story.undisposed(story._record((folder / notes).read_text(encoding="utf-8"))[1]):
        print(f"The planner left a blocking note without a disposition in the plan for {key}.")
        return 1
    if not changed:
        print(f"The planner made no changes to {key}.")
        return 1
    return 0


def _owner_replied(previous: str, current: str) -> bool:
    """An owner edit answers a planner question when its section gains a reply."""
    def section(text: str) -> str:
        lines = text.splitlines()
        try:
            start = lines.index(QUESTION) + 1
        except ValueError:
            return ""
        end = next((index for index in range(start, len(lines))
                    if re.match(r"^#{1,3}[ \t]+", lines[index])), len(lines))
        return "\n".join(lines[start:end]).strip()

    old, new = section(previous), section(current)
    return bool(old and new.startswith(old + "\n") and new[len(old):].strip())


def pick_up(top: Path, key: str, source: Any = None) -> Path:
    """Pick up a story checkout under its planning lock."""
    with (repo.forge_dir(top) / f"plan-{key}.lock").open("a+b") as lock:
        if not codex._try_lock(lock):
            raise repo.Refused("Forge is still checking the plan turn.", f"forge read {key}")
        try:
            return story.pick_up_plan(top, key, source)
        finally:
            codex._unlock(lock)


def run_read(args: Any) -> int:
    """Pick up a worktree-less story under its plan lock and run pre-read checks and cold read."""
    picked_up = False
    top: Path | None = None
    if story.KEY.fullmatch(args.target):
        root = repo.root()
        if not (os.environ.get("FORGE_RUNNER") == "1" and story.stories_here(root).get(args.target)):
            before = story.stories_here(root).get(args.target)
            top = pick_up(root, args.target)
            picked_up = before is None and story.stories_here(root).get(args.target) == top
    top, doc, notes, is_story = story._paths(args.target, top)
    repo._work_branch(top)  # pyright: ignore[reportPrivateUsage] -- shared branch guard moved from story.read
    if not (args.resolve or args.reason):
        if picked_up:
            try:
                story.check_read(args.target, top)
            except (repo.Refused, ValueError):
                pass
            else:
                print(f"Picked up {args.target} in {top}. The cold read already passed.\nNext: forge next")
                return 0
        if is_story and (status := collect(args.target, top)):
            return status
        routing.refresh_reviews(top, args.target)
    config = routing.routed_reviews(top, repo.config(top), backup=is_story)
    with ExitStack() as stack:
        return story._read(args, top, doc, notes, is_story, config, stack)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if not 1 <= len(sys.argv[1:]) <= 2:
        return 3
    key = sys.argv[1]
    source = sys.argv[2] if len(sys.argv) == 3 else None
    if not story.KEY.fullmatch(key):
        return 3
    top = repo.root()
    try:
        return _locked_step(top, key, None, source=source)
    except (repo.Refused, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1


def collect(key: str, folder: Path) -> int:
    """Finish the interrupted plan step before starting its cold read."""
    if not box_rounds.pending_plan(folder, key):
        return 0
    return _locked_step(repo.root(), key, folder, collect=True)


def _locked_step(top: Path, key: str, folder: Path | None, *,
                 collect: bool = False, source: Any = None) -> int:
    with (repo.forge_dir(top) / f"plan-{key}.lock").open("a+b") as lock:
        if not codex._try_lock(lock):
            if collect:
                raise repo.Refused("Forge is still checking the plan turn.", f"forge read {key}")
            return 3
        try:
            if folder is None:
                try:
                    folder = story.pick_up_plan(top, key, source)
                except repo.Refused as exc:
                    if exc.entry is story.REFUSALS["no_story"]:
                        return 3
                    raise
            if collect and not box_rounds.pending_plan(folder, key):
                return 0
            return _step(top, key, folder, lock)
        finally:
            codex._unlock(lock)


COMMANDS = [
    {"words": "read", "run": "run_read", "changes_state": True,
     "help": "Run a round of the cold read of a story doc, spec or decision",
     "args": [(('target',), {"help": "a story key, spec slug or decision slug"}),
              (('--resolve',), {"choices": ["accept", "more", "split"]}),
              (('--reason',), {})],
     "position": 90,
     "listing": '| `forge read <KEY or spec or decision>` | Reads a story doc, spec or decision. At the round limit, open story notes become checks for the builders. Specs and decisions keep open notes as accepted risks. An earlier high-harm stop still takes `--resolve more`, `split` or `accept` with `--reason "<human\'s choice>"`. |'},
]
