"""Describe configured turns without checking readiness or contacting a host."""
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.adapters.review_process import CLAUDE_FILE_TOOLS
from forge.state import item_records as task
from forge.workflows import agent_tools, plan_records as story, read_notes, resources as sync, roles, routing, sync_helpers
from forge.workflows import codex_records as codex

NAMES = roles.FAMILY_NAMES


def _turn(family: str, cfg: dict, here: str | None, *, build: bool) -> str:
    name = NAMES[family]
    background = agent_tools.access(family, build=build)
    native = here is None or repo.route(cfg, family, command="work" if build else "read", item="") == "native"
    if not native or family == "antigravity" or (build and family == "codex" and cfg["codex_fast"] == "off"):
        return f"{name} runs in the background. {background}"
    session = "this session" if here else "a matching session"
    text = (f"{name} runs as a native agent in {session}. Session and project permissions control "
            "file reads and writes, shell network access, built-in web and connected tools.")
    if family == "codex" and sync_helpers.FULL_ACCESS["sandbox_mode"] == "danger-full-access":
        text += " Where applied, Forge gives Codex full host access"
        text += " without approval prompts." if sync_helpers.FULL_ACCESS["approval_policy"] == "never" else "."
    if here and cfg["boxes"] != "ssh":
        return text
    return f"{text} Background runs use different permissions. {background}"


def _builds(top: Path, cfg: dict, key: str, state: dict, here: str | None) -> str:
    def turn(design: bool) -> str:
        return _turn(repo.worker_family(cfg, design), cfg, here, build=True)

    if state.get("tool"):
        return "For this item, " + _turn(state["tool"], cfg, here, build=True)
    if repo.worker_family(cfg, True) == repo.worker_family(cfg, False):
        return turn(False)
    plan, _, part = key.partition("/")
    if part:
        row = task.rows(task.sections(sync.read(top / "plans" / f"{plan}.md"))).get(part)
        if row:
            return "Split by task. For this item, " + turn(repo.user_facing(cfg, row))
    if state.get("branch", "").startswith(("fix/", "forge/")):
        return "Split by task. For this item, " + turn(state.get("fix_kind") == "ui")
    return f"Split by task. For user-facing work, {turn(True)} For other work, {turn(False)}"


def _review_access(family: str) -> str:
    if family == "codex":
        return ("Autoreview's read-only sandbox allows checkout reads and limited host file reads. "
                "It blocks file writes, shell network access and connected tools. Built-in web search is enabled.")
    if family == "claude":
        return (f"Autoreview's restricted file tools ({CLAUDE_FILE_TOOLS}) read only the checkout. "
                "Built-in web search is enabled. Shell commands, file writes and connected tools are disabled.")
    return agent_tools.access(family, build=False)


def _reviews(cfg: dict, key: str, state: dict) -> str:
    def profile(family: str) -> str:
        return f"{NAMES[family]} runs in the background. {_review_access(family)}"

    if state.get("reviewer"):
        cfg = {**cfg, "reviews": state["reviewer"]}
    selected, builder = cfg.get("reviews"), state.get("worker")
    # Ask for the configured choice even when the executable is missing.
    from forge.workflows import review_retry
    try:
        family = (selected if selected and not key else
                  review_retry.review_family(cfg, builder, key, available=lambda _: True))
    except repo.Refused:
        family = selected
        text = profile(family) + " This tool built this item. Choose another reviewer."
    else:
        text = profile(family)
    if selected:
        text += (" Forge normally excludes current and earlier builders from named reviews. "
                 "The runner can switch to an eligible signed-in tool.")
    elif cfg["tools"] == "both":
        text += " By default Codex can review its own work."
        if not builder:
            text += " With no recorded builder, Claude Code takes over if Codex is unavailable."
            if cfg.get("review_backup") != "claude":
                text += " " + _review_access("claude")
    if backup := cfg.get("review_backup"):
        if backup in (family, builder) or cfg["tools"] not in ("both", backup):
            text += f" {NAMES[backup]} is configured as backup but is ineligible for this review."
        else:
            text += (" A backup must be allowed, signed in and different from the reviewer and all builders. "
                     "Configured backup: " + profile(backup))
    elif cfg["tools"] == "both" and (not selected or selected == "antigravity"):
        text += " At a usage limit, another allowed, signed-in tool that did no build round can serve as backup."
    return text


def _reads(top: Path, cfg: dict, key: str, here: str | None) -> str:
    text = "" if cfg["tools"] == "antigravity" else "A coordinator must start the read. "
    selected = cfg.get("reviews")
    if selected:
        return (text + f"{NAMES[selected]} runs in the background only when another tool coordinates. "
                + agent_tools.access(selected, build=False))
    if cfg["tools"] != "both":
        return text + _turn(cfg["tools"], cfg, here, build=False)
    plan = key.partition("/")[0]
    saved = ""
    if story.KEY.fullmatch(plan):
        notes, _ = read_notes._record(sync.read(top / "plans" / f"{plan}.read.md"))
        saved = ("codex" if notes.get("conversation") else "claude" if notes.get("session")
                 else notes.get("reader", "").partition(" ")[0])
        if not saved:
            chat = codex.record(top, plan, "Grill")
            saved = "codex" if chat.get("conversation") else "claude" if chat.get("claude") else ""
    text += "An available saved reader takes priority. "
    if saved in ("codex", "claude"):
        text += f"Saved for this plan: {_turn(saved, cfg, here, build=False)} If unavailable, use the session default. "
    if here == "antigravity":
        return text + "With Antigravity coordinating, " + " If unavailable, ".join(
            _turn(family, cfg, here, build=False) for family in ("codex", "claude", "antigravity"))
    sessions = [here] if here else ["codex", "claude"]
    from forge.workflows import review_retry
    for session in sessions:
        reader, _ = review_retry.read_family(cfg, session, "", available=lambda _: True)
        text += (f"With {NAMES[session]} coordinating, {NAMES[reader]} runs in the background. "
                 f"{agent_tools.access(reader, build=False)} ")
    if not here:
        text += ("Antigravity coordinators try Codex, then Claude Code, then Antigravity. "
                 + _turn("antigravity", cfg, here, build=False))
    return text.strip()


def report(top: Path, cfg: dict[str, Any], item: tuple[str, dict[str, Any]] | None = None) -> str:
    from forge.workflows import ask

    key, state = item or ("", {})
    here = repo.coordinator()
    work = routing.routed(top, cfg, default_ref=story.landed_ref(top))
    try:
        reviews = routing.routed_reviews(top, cfg, backup=True)
    except repo.Refused as error:
        review = read = f"Cannot determine access. {str(error).splitlines()[0]}"
    else:
        review = _reviews(reviews, key, state)
        read = _reads(top, reviews, key, here)
    family, _, _ = ask._choose(work, None, None)
    source = ("configured model" if work["models"].get("ask", {}).get("model")
              else "session default for Codex" if here == "codex" else "session default outside Codex")
    remote = (" Forge tries remote Linux first, with local fallback. Access applies on the machine running the tool."
              if cfg["boxes"] == "ssh" else "")
    return "\n".join((
        "Host access",
        f"  Builds: {_builds(top, work, key, state, here)}{remote}",
        f"  Reviews: {review}{remote}",
        f"  Cold reads: {read}{remote}",
        f"  Asks: {NAMES[family]} ({source}) in the background on this machine. "
        f"{agent_tools.access(family, build=False)} --model overrides this choice for one call.",
    ))
