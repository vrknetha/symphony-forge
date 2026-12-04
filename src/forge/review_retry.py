"""Prepare a review attempt and select an independent reviewer for a retry."""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

from forge import repo, roles

SPENT = "spent"
STANDARDS = "forge-standards.md"


def fallback_family(top: Path, cfg: dict, built_by: str | None, item: str, engine: str) -> str:
    if cfg.get("reviews"):
        return ""
    return _signed_in_family(top, cfg, built_by, item, {engine, built_by})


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
    roles.review_family(cfg, built_by, item)
    return cfg


def _signed_in_family(top: Path, cfg: dict, built_by: str | None, item: str,
                      excluded: set[str | None]) -> str:
    from forge import antigravity, init

    for family in repo.FAMILIES:
        if family in excluded or cfg["tools"] not in ("both", family):
            continue
        try:
            roles.review_family({**cfg, "reviews": family}, built_by, item)
        except repo.Refused:
            continue
        signed_in = (antigravity.signed_in(top)[0] if family == "antigravity"
                     else init.signed_in(family, top))
        if signed_in:
            return family
    return ""


def command(helper: Path, tmp: Path, tree: Path, out: Path, review_base: str, top: Path,
            item: str, cfg: dict, engine: str, light: bool, prototype: bool,
            signoff: bool) -> tuple[list[str], dict[str, str] | None]:
    argv = [sys.executable, str(helper), "--mode", "branch", "--base", review_base,
            "--engine", "claude" if engine == "antigravity" else engine,
            "--max-priority", "P3",  # the P0-only level applies after scoring
            "--prompt-file", STANDARDS,
            "--json-output", str(out)]
    model = repo.models(cfg, "light_review" if light and engine == "antigravity" else "review", engine)
    if prototype and engine != "antigravity":
        chosen = repo.models(cfg, "light_review", engine)
        model = {**model, **chosen, "effort": chosen.get("effort") or "medium"}
    if engine == "claude" and not model.get("model"):
        model = {"model": "claude-opus-5-5", "effort": "high"}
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
