"""Prepare a review attempt and select an independent reviewer for a retry."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from forge import autoreview, machine, repo, roles

SPENT = "spent"
STANDARDS = "forge-standards.md"


def _named_backup(top: Path, cfg: dict, built_by: str | None, item: str,
                  primary: str, family: str) -> str:
    from forge import antigravity, box_rounds, init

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
            roles.review_family({**cfg, "reviews": family}, built_by, item)
            executable = os.environ.get(f"{family.upper()}_BIN") or family
            if family != "antigravity" and not shutil.which(executable):
                repo.refuse(repo.REFUSALS["missing_tool"], tool=name)
        except repo.Refused as error:
            reason = str(error).partition("\n")[0].rstrip(".")
            action = f"install {name} or check its installation with forge doctor, {retry}"
        else:
            signed_in = (antigravity.signed_in(top)[0] if family == "antigravity"
                         else init.signed_in(family, top, executable=executable))
            if signed_in is True:
                return family
            if signed_in is False:
                reason, action = "it is signed out", f"sign in to {name}, {retry}"
            else:
                reason, action = "Forge could not check its sign-in", f"check sign-in for {name} with forge doctor, {retry}"
    repo.refuse(unavailable, name=name, reason=reason, action=action)


def close_config(top: Path, cfg: dict, state: dict, item: str, requested: str | None,
                 skip: dict | None, merge_reviewer: str | None) -> dict:
    family = merge_reviewer or requested or state.get("reviewer")
    if family:
        cfg = {**cfg, "reviews": family}
    if merge_reviewer:
        cfg["_merge_reviewer"] = True
    if skip or (not family and (state.get("review") or {}).get("skipped")):
        return cfg

    built_by = state.get("worker")
    selected = cfg.get("reviews")
    if selected and not (requested or merge_reviewer) and os.environ.get("FORGE_RUNNER") == "1":
        builders = roles.earlier_builders(item) | {built_by}
        if selected in builders:
            alternative = _signed_in_family(top, cfg, built_by, item, builders)
            if not alternative:
                name = roles.FAMILY_NAMES[selected]
                repo.refuse((f"{name} built {item}. No independent reviewer is signed in and available.",
                             f"ask the owner to choose an eligible reviewer with forge close {item} --reviewer <family>"))
            return {**cfg, "reviews": alternative}
    roles.review_family(cfg, built_by, item, (lambda _: True) if cfg["boxes"] == "ssh" else None)
    return cfg


def _signed_in_family(top: Path, cfg: dict, built_by: str | None, item: str,
                      excluded: set[str | None]) -> str:
    from forge import antigravity, box_rounds, init

    for family in repo.FAMILIES:
        if family in excluded or cfg["tools"] not in ("both", family):
            continue
        try:
            roles.review_family({**cfg, "reviews": family}, built_by, item,
                                (lambda _: True) if cfg["boxes"] == "ssh" else None)
        except repo.Refused:
            continue
        if box_rounds.candidate(top, cfg, family, "", operation="review", problems=[]):
            return family
        signed_in = (antigravity.signed_in(top)[0] if family == "antigravity"
                     else init.signed_in(family, top, executable=os.environ.get(f"{family.upper()}_BIN")))
        if signed_in:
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


def command(helper: Path, tmp: Path, tree: Path, out: Path, review_base: str, top: Path,
            item: str, engine: str, model: dict[str, str], signoff: bool) -> tuple[list[str], dict[str, str] | None]:
    argv = [sys.executable, str(helper), "--mode", "branch", "--base", review_base,
            "--engine", "claude" if engine == "antigravity" else engine,
            "--max-priority", "P3",  # the P0-only level applies after scoring
            "--prompt-file", STANDARDS,
            "--json-output", str(out)]
    env = launcher = None
    if engine == "antigravity":
        argv += ["--claude-bin", sys.executable]
        env = {"FORGE_REVIEW_ENGINE": engine,
               "FORGE_REVIEW_CONTEXT": json.dumps({
                   "top": str(top), "item": item, "spent": str(tmp / SPENT),
                   "model": model.get("model") or "default", "effort": model.get("effort") or "",
               })}
    else:
        if model.get("model"):
            argv += ["--model", f"{engine}={model['model']}"]
        if effort := model.get("effort"):
            argv += ["--thinking", f"{engine}={effort}"]
        launcher = _launcher(tmp / "bin", tree, engine)
        if launcher:
            argv += [f"--{engine}-bin", str(launcher)]
    argv[1:1] = [str(Path(__file__).with_name("review_process.py")),
                 str(tree),
                 str(top),
                 str(launcher) if os.name == "nt" and launcher else "",
                 "parallel" if signoff else "serial"]
    return argv, env


def _launcher(folder: Path, tree: Path, engine: str) -> Path | None:
    """A `codex` or `claude` for the helper that runs the real one inside the reviewed checkout."""
    real = shutil.which(os.environ.get(f"{engine.upper()}_BIN") or engine)
    if not real:
        return None  # the helper then finds no such engine itself and says so
    command = [real]
    if os.name == "nt" and engine == "codex" and Path(real).suffix.lower() == ".cmd":
        # npm's shim merely runs this entry point with Node. Bypass cmd.exe here too.
        entry = Path(real).parent / "node_modules/@openai/codex/bin/codex.js"
        node = Path(real).with_name("node.exe")
        if entry.is_file():
            command = [str(node) if node.is_file() else shutil.which("node.exe") or "node.exe", str(entry)]
    # ponytail: the old launcher also carried the Windows elevated-sandbox setting through the
    # helper's --ignore-user-config; port it when a Windows review can't run its read-only shell.
    folder.mkdir()
    script = folder / f"{engine}_in_tree.py"
    from forge.codex import QUIET
    from forge.review_process import LAUNCHER
    (folder.parent / SPENT).mkdir()
    quiet = [arg for key, value in QUIET.items() for arg in ("-c", f"{key}={json.dumps(value)}")]
    script.write_text(LAUNCHER.format(engine=engine, tree=str(tree), real=command, quiet=quiet,
                                      spent=str(folder.parent / SPENT)), encoding="utf-8")
    if os.name == "nt":
        return script
    launcher = folder / engine
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


def placement(top: Path, cfg: dict, built_by: str | None, item: str, signoff: bool) -> tuple[str, dict | None]:
    from forge import box_rounds

    remote = None
    problems: list[str] = []

    def available(family: str) -> bool:
        nonlocal remote
        remote = box_rounds.candidate(top, cfg, family, "", operation="review", problems=problems)
        return remote is not None

    try:
        family = roles.review_family(cfg, built_by, item, available if not signoff else None)
    finally:
        if remote is None and problems:
            print(f"Forge will run this review on this laptop because {problems[0]}.", flush=True)
    return family, remote


def run(tmp: Path, tree: Path, out: Path, saved: Path, review_base: str,
        top: Path, item: str, cfg: dict, engine: str, built_by: str | None,
        selected: dict[str, str], light: bool, prototype: bool, signoff: bool, *,
        remote: dict | None, source: str, base: str,
        paths: tuple[str, ...]) -> tuple[list[dict], str, str]:
    from forge import antigravity, box_rounds, checks, review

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
                        argv, env = command(review.helper(), workspace, tree, out, review_base,
                                            top, item, engine, model, signoff)
                    return autoreview.findings(*autoreview.capture(
                        argv, tree, out, selected, top, item, ran["run_id"],
                        env={**os.environ, **env} if env else None), signoff)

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
                    add_usage(autoreview.spent(workspace / SPENT))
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
                    checks.evidence_pending(item, f"the review from {roles.FAMILY_NAMES[engine]} is missing")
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
