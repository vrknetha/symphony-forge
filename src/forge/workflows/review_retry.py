"""Prepare a review attempt and select an independent reviewer for a retry."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sys
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from forge import repo, run_usage
from forge.adapters import autoreview as transport, review_process
from forge.adapters.autoreview import SPENT, STANDARDS as STANDARDS, _launcher as _launcher
from forge.state.run_files import write_record
from forge.workflows import autoreview, roles
from forge.workflows import lane_state as machine

command = partial(transport.command, antigravity_script=Path(review_process.__file__))


def signed_in(top: Path, family: str) -> bool | None:
    from forge.workflows import antigravity, resources as init

    if family == "antigravity":
        return antigravity.signed_in(top)[0]
    executable = os.environ.get(f"{family.upper()}_BIN") or family
    return init.signed_in(family, top, executable=executable)


def review_family(cfg: dict[str, Any], built_by: str | None, item: str,
                  available: Callable[[str], bool] | None = None,
                  *, check_installed: bool = True) -> str:
    """Select the reviewer for this build and honor explicit family exclusions."""
    from forge.workflows import agent_tools

    selected = cfg.get("reviews")
    tools = cfg["tools"]
    def require(family: str, explicit: bool) -> str:
        if not check_installed or (available and available(family)):
            return family
        return _require_reviewer(family, tools, explicit)

    if not selected and tools == "both" and not built_by:
        # Old work without a builder record has no family to exclude.
        if not check_installed:
            return "codex"
        if available:
            for family in ("codex", "claude"):
                if available(family):
                    return family
        return "codex" if not agent_tools.tool("codex", cli=True).health() else "claude"
    family = selected or tools
    if family == "both":
        family = roles.CODEX_BUILD_REVIEW_EXCEPTION if built_by == "codex" else "codex"
    if cfg.get("_merge_reviewer"):
        return require(family, bool(selected))
    earlier = roles.earlier_builders(item) if selected or built_by in repo.FAMILIES else set()
    unbuilt = [candidate for candidate in repo.FAMILIES if candidate not in earlier and candidate != built_by]
    conflict = bool(selected and (family == built_by or family in earlier))
    override = bool(cfg.get("_reviewer_reason") and family in earlier and family != built_by)
    if built_by in repo.FAMILIES and (earlier - {built_by}) and (check_installed or conflict or not unbuilt):
        top = repo.root()
        def _usable(candidate: str) -> bool:
            if available is not None and available(candidate):
                return True
            return not agent_tools.tool(candidate, cli=True).health() and signed_in(top, candidate) is not False
        has_unbuilt = any(_usable(candidate) for candidate in unbuilt) if (check_installed or conflict) else False
        if not has_unbuilt:
            candidates = [candidate for candidate in dict.fromkeys((family, *repo.FAMILIES))
                          if candidate != built_by]
            for candidate in candidates[:-1]:
                try:
                    return require(candidate, True)
                except repo.Refused:
                    pass
            return require(candidates[-1], True)
    if conflict and not override:
        name = roles.FAMILY_NAMES[family]
        hint = (f"ask the owner to choose another family with forge close {item} --reviewer <family>"
                + (f' or pass forge close {item} --reviewer {family} --reason "<why>" if no third family can review'
                   if family in earlier and family != built_by else ""))
        repo.refuse((f"{name} built {item}, so Forge will not let {name} review it.", hint))
    return require(family, bool(selected))


def _require_reviewer(family: str, tools: str, selected: bool) -> str:
    from forge.workflows import agent_tools

    driver = agent_tools.tool(family, cli=True)
    if message := driver.health():
        if family == "antigravity":
            from forge.workflows import antigravity
            repo.refuse((message, antigravity.INSTALL))
        name = roles.FAMILY_NAMES[family]
        if not selected:
            repo.refuse(repo.REFUSALS["tool_missing"], tool=tools, name=name)
        repo.refuse(repo.REFUSALS["missing_tool"], tool=name)
    return family


def plan_reader(top: Path, target: str, cfg: dict[str, Any], here: str, recorded: str,
                paths: tuple[str, ...], retry: str, conflict: bool) -> tuple[str, bool, dict[str, Any] | None]:
    from forge.workflows import agent_tools, box_rounds

    if not conflict:
        remote = box_rounds.read_candidate(top, target, cfg, here, recorded, paths, retry)
        reader, gone = (remote["tool"], False) if remote else read_family(cfg, here, recorded)
        return reader, gone, remote

    problems = []
    for family in dict.fromkeys((cfg.get("review_backup"), *repo.FAMILIES)):
        if not family or family == here or cfg["tools"] not in ("both", family):
            continue
        remote = box_rounds.read_candidate(top, target, {**cfg, "reviews": family}, here, recorded, paths, retry)
        if remote:
            return family, False, remote
        driver = agent_tools.tool(family)
        if problem := driver.health():
            problems.append(problem)
            continue
        if driver.route != "cli" and (problem := agent_tools.tool(family, cli=True).health()):
            problems.append(problem)
            continue
        status = signed_in(top, family)
        if status:
            return family, False, None
        name = roles.FAMILY_NAMES[family]
        problems.append(f"{name} is signed out." if status is False else
                        f"Forge could not check the sign-in for {name}.")
    detail = " ".join(problems) or f'tools = "{cfg["tools"]}" excludes every other reader.'
    repo.refuse((f"{roles.FAMILY_NAMES[here]} wrote this plan. No independent reader is available. {detail}",
                 "Check the allowed tools and run forge doctor. " + retry))


def read_family(cfg: dict[str, Any], here: str, recorded: str,
                available: Callable[[str], bool] | None = None) -> tuple[str, bool]:
    from forge.workflows import agent_tools

    configured = cfg.get("reviews")
    if configured == here:
        name = roles.FAMILY_NAMES[here]
        repo.refuse((f"{name} wrote this plan, so Forge will not let {name} read it.",
                     "set reviews in forge.local.toml to another family"))
    if available is not None:
        selected = configured or cfg["tools"]
        order = ((selected,) if selected != "both" else tuple(dict.fromkeys(
            family for family in (recorded, "codex", "claude")
            if family in ("codex", "claude") and (family != here or family == recorded))))
        host_reader = next((family for family in order if available(family)), "")
        if host_reader or selected != "both" or here != "antigravity":
            return host_reader, False
    if configured == "antigravity":
        return configured, False
    installed = {family: not agent_tools.tool(family, native=here == family).health()
                 for family in ("claude", "codex")}
    gone = recorded in installed and not installed[recorded]
    other = "claude" if here == "codex" else "codex"
    if here == "antigravity" and not installed["codex"]:
        other = "claude"
    if configured or cfg["tools"] != "both":
        return configured or cfg["tools"], gone
    if here == "antigravity" and not any(installed.values()):
        return ("antigravity" if available is None or available("antigravity") else ""), False
    if available is not None:
        return "", False
    if recorded in installed and not gone:
        return recorded, gone
    if not installed[other]:
        repo.refuse(repo.REFUSALS["tool_missing"], tool="both",
                    name=agent_tools.tool(other).private_sdk)
    return other, gone


def _named_backup(top: Path, cfg: dict, built_by: str | None, item: str,
                  primary: str, family: str) -> str:
    from forge.workflows import box_rounds

    name = roles.FAMILY_NAMES[family]
    retry = f"then forge close {item}"
    change = f"change review_backup in forge.toml, {retry}"
    unavailable = ("Backup reviewer {name} cannot review because {reason}.", "{action}")
    if family == primary:
        reason, action = "it is already the primary reviewer", change
    elif cfg["tools"] not in ("both", family):
        reason, action = f'it is excluded by tools = "{cfg["tools"]}"', change
    elif family == built_by:
        reason, action = "it built the current round", change
    elif family in roles.earlier_builders(item):
        reason, action = "it built an earlier round", change
    else:
        if box_rounds.candidate(top, cfg, family, "", operation="review", problems=[]):
            return family
        try:
            review_family({**cfg, "reviews": family}, built_by, item)
        except repo.Refused as error:
            reason = str(error).partition("\n")[0].rstrip(".")
            action = f"install {name} or check its installation with forge doctor, {retry}"
        else:
            status = signed_in(top, family)
            if status is True:
                return family
            if status is False:
                reason, action = "it is signed out", f"sign in to {name}, {retry}"
            else:
                reason, action = "Forge could not check its sign-in", f"check sign-in for {name} with forge doctor, {retry}"
    repo.refuse(unavailable, name=name, reason=reason, action=action)


def close_config(top: Path, cfg: dict, state: dict, item: str, requested: str | None,
                 skip: dict | None, merge_reviewer: str | None,
                 *, check_installed: bool = True, reviewer_reason: str | None = None) -> dict:
    family = merge_reviewer or requested or state.get("reviewer")
    if family:
        cfg = {**cfg, "reviews": family}
    if merge_reviewer:
        cfg["_merge_reviewer"] = True
    if requested and reviewer_reason and reviewer_reason.strip():
        cfg["_reviewer_reason"] = reviewer_reason.strip()
    if skip or (not family and (state.get("review") or {}).get("skipped")):
        return cfg

    built_by = state.get("worker")
    selected = cfg.get("reviews")
    if selected and not (requested or merge_reviewer) and os.environ.get("FORGE_RUNNER") == "1":
        if not check_installed:
            return cfg
        builders = roles.earlier_builders(item) | {built_by}
        if selected in builders:
            alternative = _signed_in_family(top, cfg, built_by, item, builders)
            if not alternative:
                name = roles.FAMILY_NAMES[selected]
                repo.refuse((f"{name} built {item}. No independent reviewer is signed in and available.",
                             f"ask the owner to choose an eligible reviewer with forge close {item} --reviewer <family>"))
            return {**cfg, "reviews": alternative}
    review_family(cfg, built_by, item, (lambda _: True) if cfg["boxes"] == "ssh" else None,
                        check_installed=check_installed)
    return cfg


def _signed_in_family(top: Path, cfg: dict, built_by: str | None, item: str,
                      excluded: set[str | None]) -> str:
    from forge.workflows import box_rounds

    for family in repo.FAMILIES:
        if family in excluded or cfg["tools"] not in ("both", family):
            continue
        try:
            review_family({**cfg, "reviews": family}, built_by, item,
                                (lambda _: True) if cfg["boxes"] == "ssh" else None)
        except repo.Refused:
            continue
        if box_rounds.candidate(top, cfg, family, "", operation="review", problems=[]):
            return family
        if signed_in(top, family):
            return family
    return ""


def _model(cfg: dict, engine: str, light: bool, prototype: bool) -> dict[str, str]:
    model = repo.models(cfg, "light_review" if light and engine == "antigravity" else "review", engine)
    if prototype and engine != "antigravity":
        chosen = repo.models(cfg, "light_review", engine)
        model = {**model, **chosen, "effort": chosen.get("effort") or "medium"}
    if engine == "claude" and not model.get("model"):
        model = {"model": "claude-opus-5-5", "effort": "high"}
    return model


def placement(top: Path, cfg: dict, built_by: str | None, item: str, signoff: bool) -> tuple[str, dict | None]:
    from forge.workflows import box_rounds

    remote = None
    problems: list[str] = []

    def available(family: str) -> bool:
        nonlocal remote
        remote = box_rounds.candidate(top, cfg, family, "", operation="review", problems=problems)
        return remote is not None

    try:
        family = review_family(cfg, built_by, item, available if not signoff else None)
    finally:
        if remote is None and problems:
            print(f"Forge will run this review on this laptop because {problems[0]}.", flush=True)
    return family, remote


def run(tmp: Path, tree: Path, out: Path, saved: Path, review_base: str,
        top: Path, item: str, cfg: dict, engine: str, built_by: str | None,
        selected: dict[str, str], light: bool, prototype: bool, signoff: bool, *,
        remote: dict | None, source: str, base: str,
        paths: tuple[str, ...], round_number: int | None = None,
        helper: Callable[[], Path]) -> tuple[list[dict], str, str]:
    from forge.workflows import agent_tools, antigravity, box_rounds, merge_checks

    backup = None if signoff else cfg.get("review_backup")
    switched, workspace = False, tmp
    pending = saved.with_suffix(".pending")
    selection = f"{source} {base} {engine} {backup or ''} "
    if not signoff and pending.is_file():
        previous = pending.read_text(encoding="utf-8")
        if previous.startswith(selection) and (other := previous.removeprefix(selection)) in roles.FAMILY_NAMES:
            switched, engine = True, other
            workspace = tmp / "fallback"
            workspace.mkdir()
            _, remote = placement(top, {**cfg, "reviews": engine}, built_by, item, False)
        pending.unlink()
    first_reason = ""
    argv, env = None, None
    model = _model(cfg, engine, light, prototype)
    connection_retries, connection_delay, capacity_batches = 0, 30, 1
    with contextlib.ExitStack() as local_lane:
        attempt, delay = 1, 30
        while True:
            with repo.record_run(top, item, "review", family=engine) as ran:
                ran.update(dict.fromkeys(autoreview.TOKENS))
                log = repo.forge_dir(top) / f"review-{ran['run_id']}.log"
                role = "retry" if (attempt > 1 or connection_retries > 0 or switched) else "primary"
                spent = {}
                out.unlink(missing_ok=True)

                def add_usage(usage):
                    if isinstance(usage.get("chat"), str):
                        spent.setdefault("chat", usage["chat"])
                    for key in autoreview.TOKENS:
                        if type(usage.get(key)) is int:
                            spent[key] = spent.get(key, 0) + usage[key]

                def capture():
                    nonlocal remote, argv, env
                    if remote is not None:
                        result = box_rounds.review_attempt(top, tree, item, remote, source, base,
                                                           review_base, model, paths, log, ran["run_id"])
                        if result is not None:
                            if isinstance(result.get("refused"), str):
                                raise repo.Refused(result["refused"], "")
                            code, last, raw = (result.get(key) for key in ("code", "last", "raw"))
                            if (type(code) is not int or not isinstance(last, str)
                                    or (raw is not None and not isinstance(raw, str))
                                    or not isinstance(result.get("selected"), dict)
                                    or not isinstance(result.get("spent"), dict)):
                                raise repo.Refused("Forge received an invalid Linux review result.", f"forge close {item}")
                            selected.update({key: value for key, value in result["selected"].items()
                                             if key in ("model", "effort") and isinstance(value, str)})
                            add_usage(result["spent"])
                            out.unlink(missing_ok=True)
                            if raw is not None:
                                out.write_text(raw, encoding="utf-8")
                            return autoreview.findings(code, last, raw, signoff)
                        remote = None
                    if argv is None:
                        local_lane.close()
                        local_lane.enter_context(machine.agent_slot(top, "review", item))
                        argv, env = command(helper(), workspace, tree, out, review_base,
                                            top, item, engine, model, signoff)
                    if engine != "antigravity" and (workspace / SPENT).is_dir():
                        # Pass owning run metadata via file because Autoreview strips unknown env vars.
                        write_record(
                            workspace / SPENT / "context.json",
                            forge_dir=str(repo.forge_dir(top)),
                            item=item,
                            run_id=ran["run_id"],
                            round=round_number if type(round_number) is int else (
                                (repo.read_state(item, top) or {}).get("round", 0)),
                            role=role,
                            starter=run_usage.starter(top),
                            src_root=str(Path(autoreview.__file__).resolve().parents[2]),
                        )
                    attempt_env = (
                        {**env, "FORGE_REVIEW_CONTEXT": json.dumps({
                            **json.loads(env["FORGE_REVIEW_CONTEXT"]),
                            "run_id": ran["run_id"],
                            "round": round_number,
                            "role": role,
                        })}
                        if env and "FORGE_REVIEW_CONTEXT" in env else env
                    )
                    return agent_tools.tool(engine, cli=True).read_only(
                        top, item, "", review=True, argv=argv, tree=tree, out=out,
                        selected=selected, run_id=ran["run_id"], env=attempt_env, signoff=signoff)

                git_config = (antigravity.clean_git(workspace, checkout=tree)
                              if switched and engine == "antigravity" else contextlib.nullcontext())
                try:
                    with git_config:
                        try:
                            findings, reason = capture()
                        except repo.Refused as error:
                            if not switched:
                                raise
                            findings, reason = [], str(error).partition("\n")[0]
                    unreadable = engine == "antigravity" and reason.startswith(autoreview.UNREADABLE_ANTIGRAVITY_REPLY)
                    if unreadable and out.is_file():
                        reply = log.with_suffix(".reply.txt")
                        shutil.copyfile(out, reply)
                        print(f"Raw Antigravity reply: {reply}", file=sys.stderr)
                    elif out.is_file():
                        shutil.copyfile(out, saved)
                    ran["outcome"] = "failed" if reason else "completed"
                finally:
                    (workspace / SPENT / "context.json").unlink(missing_ok=True)
                    usage, attempts = autoreview.collect(workspace / SPENT)
                    add_usage(usage)
                    autoreview.record_attempts(
                        top, item, attempts, run_id=ran["run_id"],
                        round_number=round_number, role=role,
                        fallback_model=selected.get("model"))
                    ran.update(selected, **spent)
            if not reason:
                break
            dotted_trust_failure = reason == autoreview.CODEX_DOTTED_TRUST_FAILURE
            if not signoff and engine == "codex" and (dotted_trust_failure or re.search(
                    r"unknown configuration field `projects\.[^`]+` for -c/--config", reason)):
                cause = (reason if dotted_trust_failure
                         else "Codex could not read the review folder's trust setting")
                repo.refuse(("{cause}.", "use a compatible Codex binary, then forge close {item}"),
                            cause=cause, item=item)
            other = ""
            if (not signoff and not switched and not unreadable and "invalid body" not in reason
                    and not reason.startswith(antigravity.REVIEW_TOOL_REFUSED)
                    and re.search(r"usage[ _]limit|resource[ _]exhausted|"
                                  r"quota\b.*\b(?:exhaust\w*|exceed\w*|depleted)|"
                                  r"exceed\w*\b.*\bquota", reason, re.I)):
                if backup:
                    other = _named_backup(top, cfg, built_by, item, engine, backup)
                elif not cfg.get("reviews") or engine == "antigravity":
                    excluded = {engine, built_by} | roles.earlier_builders(item)
                    other = _signed_in_family(top, cfg, built_by, item, excluded)
                if other:
                    print(f"{roles.FAMILY_NAMES[engine]} reached a quota or usage limit. "
                          f"Switching to {roles.FAMILY_NAMES[other]}.", file=sys.stderr)
            interruption = "" if other else autoreview.interruption(reason, log)
            if (not other and not interruption and not switched and not unreadable
                    and not (engine == "antigravity" and reason.startswith(antigravity.REVIEW_TOOL_REFUSED))
                    and re.search(r"\b429\b|rate limit|too many requests|usage limit|usage_limit_reached", reason, re.I)):
                print(f"Review service rate limit. Waiting {delay} seconds before trying again.", file=sys.stderr)
                time.sleep(delay)
                delay = min(delay * 2, 120)
                continue
            if interruption:
                if connection_retries == 3:
                    if interruption == "capacity" and engine == "codex" and not switched and not signoff and capacity_batches == 1:
                        capacity_batches = 2
                        connection_retries, connection_delay = 0, 30
                        continue
                    if switched:
                        pending.write_text(selection + engine, encoding="utf-8")
                    merge_checks.evidence_pending(item, f"the review from {roles.FAMILY_NAMES[engine]} is missing")
                problem = (f"{roles.FAMILY_NAMES[engine]} is at capacity"
                           if interruption == "capacity" else "Review connection failed")
                print(f"{problem}. Waiting {connection_delay} seconds before trying again.", file=sys.stderr)
                time.sleep(connection_delay)
                connection_retries += 1
                connection_delay = min(connection_delay * 2, 120)
                continue
            if not other:
                if switched:
                    break
                print(f"Autoreview run {attempt} did not finish: {reason}.", file=sys.stderr)
                if signoff:
                    break
                invalid_antigravity_body = (
                    unreadable and re.search(r"\bfinding \d+ has invalid body$", reason))
                if attempt == 1 and (not backup or invalid_antigravity_body):
                    first_reason = reason
                    attempt += 1
                    continue
                if backup:
                    other = _named_backup(top, cfg, built_by, item, engine, backup)
                else:
                    if engine == "antigravity":
                        if not unreadable or not first_reason.startswith(autoreview.UNREADABLE_ANTIGRAVITY_REPLY):
                            break
                    elif "invalid body" not in reason:
                        break
                    if cfg.get("reviews") and not unreadable:
                        break
                    excluded = {engine, built_by} | roles.earlier_builders(item)
                    if not (other := _signed_in_family(top, cfg, built_by, item, excluded)):
                        break
            switched, engine = True, other
            connection_retries, connection_delay = 0, 30
            selected.clear()
            workspace = tmp / "fallback"
            workspace.mkdir()
            local_lane.close()
            _, remote = placement(top, {**cfg, "reviews": engine}, built_by, item, False)
            model = _model(cfg, engine, light, prototype)
            argv, env = None, None
    if reason:
        if saved.is_file():
            print(f"Raw Autoreview output: {saved}", file=sys.stderr)
        if backup and switched:
            log = repo.forge_dir(top) / f"review-{ran['run_id']}.log"
            print(f"Backup review output: {log}", file=sys.stderr)
            repo.refuse(("Backup reviewer {name} did not finish: {reason}.",
                         "check the backup review output above, then forge close {item}"),
                        name=roles.FAMILY_NAMES[engine], reason=reason, item=item)
        if not signoff:
            repo.refuse(("Autoreview did not finish a review twice in a row: {reason}.",
                         "check Autoreview's output above, then forge close {item}"), reason=reason, item=item)
    return findings, reason, engine
