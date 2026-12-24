"""Shared per-item status lines and resolve refusal helper (below close and nextstep)."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.git.item_records import _item_file as _codex_item_file
from forge.workflows import (
    ask_tool, board_reads as board, codex_records as codex, event_log, journey,
    owner_choices, refusals, review_records, status_facts, task_records as task,
)
from forge.workflows.plan_records import _plan, unbuilt_fix

STATUS = {
    "started": ("{label} is started; its worker hasn't run yet.", "forge land {item}"),
    "working": ("A worker is building {label}.", "wait for it to finish, then forge close {item}"),
    "reviewing": ("{label} is being reviewed.", "wait for the review, then forge close {item}"),
    "fixing": ("Close stopped on {label}: {reason}.", "forge work {item}"),
    "waiting for checks": ("{label} is waiting for its checks.", "forge close {item}"),
    "checks failed": ("{label}'s checks failed.", "forge work {item}"),
    "conflict": ("{label} has a merge conflict.", "forge work {item}"),
    "ready": ("{label} is ready to merge.",
              "merge its pull request, then forge next"),
}


def _item(item: str, label: str, state: dict[str, Any], top: Path,
          path: Path | None, prs: dict[str, dict[str, Any]] | None,
          refusals_by_path: dict[Path, str], statuses: dict[str, str] | None = None, *,
          resolved: bool = False, plan_text: str | None = None) -> list[str]:
    if held := board._native_round(top, item, label, "Build"):
        wait = journey.wait_line(top, item, state, journey.started(top, item, state, "build"),
                                 {}, "unknown", "build")
        return held[:1] + ([wait] if wait else []) + held[1:]
    pr = (prs or {}).get(state.get("branch", "")) or {}
    if not resolved:
        state = board.at_ref(top, item, state, pr)
    if state.get("status") == "dropped":
        return []
    checks = board._checks(pr, board._report_config(path or top, refusals_by_path)["checks"])[0] if pr else "unknown"
    status, receipt = board._item_readiness(item, state, top, checks, pr=pr)
    status = status or "started"
    if statuses is not None:
        statuses[item] = "hotspot" if state.get("stop") and not state["stop"].get("choice") else status
    if state.get("stop") and not state["stop"].get("choice"):
        stop = state["stop"]
        if "question" in stop:
            shown = stop["question"] if stop.get("predicted_files") else ask_tool.format_stuck_question(stop["question"], item=item, tool=stop.get("tool") or state.get("tool") or "", can_split=not owner_choices.split_fix(state))
            return [f"Forge stopped {label}. Ask the human:", shown,
                    f'Next: cd {repo.quote(str(path or top))} && forge fix allow-large "<reason>"' if stop.get("predicted_files")
                    else "Next: " + refusals.CLOSE["stuck"][1].format(item=item, choices=owner_choices.review_choices(state, stuck=True))]
        return [f"Close stopped {label}: its review reached the round limit with open findings.",
                review_records.stop_question(path or top, item, state),
                "Next: " + refusals.CLOSE["hotspot"][1].format(item=item, choices=owner_choices.review_choices(state))]
    if question := owner_choices.worker_question(top, item, pr):
        hint = ask_tool.worker_question_instruction(question, target=item)
        return [f"The worker on {label} asked a question. Ask the human:", question, *([hint] if hint else []),
                "Next: " + refusals.CLOSE["question"][1].format(item=item)]
    if not path and status not in ("ready", "merged", "done", "conflict"):  # its checkout is on another machine
        if pr or status_facts._commit(top, f"refs/remotes/origin/{state.get('branch', '')}"):
            return [f"{label} has no checkout on this machine.", f"Next: forge work {item}"]
        starter = board._starters(top).get(repo.state_path(item)) or "the person who started it"
        return [f"{label} was started by {starter} and runs on their machine."]
    if receipt.get("tidied") is True:
        return []
    if status == "ready" and (not path or receipt.get("shared")) and repo.merge_setting(top) == "agent" and (
            not path or repo.git("rev-parse", "HEAD", cwd=path) == receipt["commit"]):
        return [f"{label} is ready to merge.", f"Next: forge merge {item}"]
    if status == "ready" and path and receipt.get("shared"):
        if repo.merge_setting(top) == "agent":
            return [f"{label} is ready to merge, but this worktree is behind its pull request.",
                    f"Next: git -C {repo.quote(str(path))} pull, then forge close {item}"]
        if repo.git("rev-parse", "HEAD", cwd=path) == receipt["commit"]:
            return [f"{label} was closed clean on another machine; close it here to check it again.",
                    f"Next: forge close {item}"]
    if status == "merged" and path:
        if receipt.get("review") == "clean" and repo.merge_setting(top) == "agent":
            return [f"{label} is merged; Forge needs to finish tidying up.",
                    f"Next: forge merge {item}"]
        return [f"{label} is merged; clean up its worktree.",
                f"Next: git worktree remove {repo.quote(str(path))}"]
    sentence, step = STATUS.get(status, ("{label} is {status}.", "forge close {item}"))
    # forge work holds the item's lock, recording its own process, until its round ends.
    lock = _codex_item_file(top, item, ".lock", "Build")
    runs = board.active_runs(top, item, round_number=state.get("round"))
    if status == "working" and (resume := board.stopped_worker(top, item, state, runs)):
        sentence, step = "{label}'s worker has stopped.", resume
    if (status not in ("merged", "done") and any(run.get("kind") == "test" for run in runs)
            and not any(run.get("kind") in ("work", "worker", "review") for run in runs)
            and event_log.lock_alive(lock) is False):
        sentence, step = "Tests are running for {label}.", "wait for them to finish, then forge next"
    switch = (state.get("why"), state.get("done_when")) == (
        owner_choices.MERGE_SWITCH_WHY, 'The default branch\'s forge.toml sets merge = "agent".')
    if status == "started" and path and state.get("kind") == "fix" and not unbuilt_fix(item, state, path):
        sentence, step = "{label} has a work commit.", "forge close {item}"
    if status == "ready" and owner_choices.merger(top, state) == "agent":
        sentence, step = "{label} is ready to merge.", "forge merge {item}"
    if status == "started" and state.get("kind") == "story-done":  # Forge made the change already
        sentence, step = "{label} records a finished story's outcome.", "forge close {item}"
    if status == "started" and switch:
        sentence, step = "{label} is started.", "the repo owner runs forge merge enable in their own terminal"
    values = {"item": item, "label": label, "status": status,
              "reason": str(state.get("reason") or "it has serious findings or red checks").rstrip(".")}
    if status == "fixing":
        findings = [f.get("title", "a serious finding") for _, f in
                    review_records.blocking(state.get("review") or {}) if isinstance(f, dict)]
        if findings:
            values["reason"] = "; ".join(findings)
    if status == "ready" and not pr.get("url") and state.get("branch") and shutil.which("gh"):
        # The bulk list missed it (GitHub can time out on it); ask for this branch's link alone.
        view = repo.run("gh", "pr", "view", state["branch"], "--json", "url", "--jq", ".url", cwd=top)
        pr = {"url": view.stdout.strip()} if view.returncode == 0 and view.stdout.strip() else pr
    stop = state.get("stop") or {}
    answered = ([f"The repo's default answered the review loop stop on {label}: narrow it to its "
                 "Done-when lines; follow-up fixes own the open findings: "
                 f"{', '.join(stop.get('fixes') or []) or 'none'}."] if stop.get("by") == "default" else [])
    if status == "ready" and (url := pr.get("url")):
        next_step = (step.format(**values) if step == "forge merge {item}"
                     else f"merge {url}, then forge next")
        return answered + [f"{label} is ready to merge: {url}", f"Next: {next_step}"]
    built = ""
    if step in ("forge work {item}", "forge land {item}"):
        built = _builder(item, state, path or top, refusals_by_path,
                         plan_text=plan_text if path is None else None)
        if not built and state.get("tool"):
            built = f"  # {state['tool'].title()} builds it"
    wait = journey.wait_line(top, item, state, journey.started(top, item, state, "build"),
                             pr, checks, "build")
    return answered + [sentence.format(**values), *([wait] if wait else []),
                       f"Next: {step.format(**values)}{built}"]


def _builder(item: str, state: dict[str, Any], folder: Path, refusals: dict[Path, str], *,
             plan_text: str | None = None) -> str:
    """Show the model source for an explicit Claude frontend choice or local settings."""
    cfg = board._report_config(folder, refusals)
    tool = state.get("tool")
    if "local" not in cfg and tool != "claude":
        return ""
    # Keep in step with forge work's choice of design and kind in worker.work.
    key, _, name = item.partition("/")
    if name:
        plan_file = folder / "plans" / f"{key}.md"
        doc = (plan_text if plan_text is not None else
               plan_file.read_text(encoding="utf-8") if plan_file.is_file() else _plan(folder, key))
        design = repo.user_facing(cfg, task.rows(task.sections(doc)).get(name, {}))
    else:
        design = state.get("fix_kind") == "ui"
    claude_frontend = design and tool == "claude"
    if not claude_frontend and "local" not in cfg:
        return ""
    later = (design or repo.worker(cfg, "build", design, tool)[0] == "codex") and bool(
        codex.record(folder, item).get("start") or state.get("status", "started") != "started")
    if claude_frontend:
        _, _, reason = repo.worker(cfg, "fix" if later else "build", design, tool)
        return f"  # Claude builds it ({reason})"
    kind = "fix" if later else "build" if name else "lite"
    if not name and state.get("fix_kind"):
        kind = "build" if state["fix_kind"] == "backend" else "lite"
    sources = repo.setting_sources(cfg, kind, design)
    return f"  # {repo.worker(cfg, kind, design, tool)[0].title()} builds it ({sources})"


def resolve_refusal(item: str, state: dict[str, Any], top: Path, stuck: bool, choice: str | None = None) -> tuple[str, str]:
    """The refusal of --resolve on an item with no open stop; its next step is the one forge next gives."""
    stop = state.get("stop")
    if stop and not stop.get("choice"):
        if choice == "split" and owner_choices.split_fix(state):
            return ("This fix already came from a split.",
                    refusals.CLOSE["stuck" if stuck else "hotspot"][1])
        return (refusals.CLOSE["bad_choice"][0], refusals.CLOSE["stuck"][1]) if stuck else refusals.CLOSE["bad_choice"]
    lines = _item(item, item, state, top, top, {}, {})
    step = (lines[-1].removeprefix("Next: ").split("  # ")[0]) if lines else "forge next"
    return (refusals.CLOSE["chosen_already" if stop else "no_stop"][0], step)
