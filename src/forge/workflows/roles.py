"""Forge's subagent roles for both hosts, from forge.toml and the host's built-in defaults.

A Codex role whose kind's model belongs to the other family inherits the session's model.
Claude planning uses grill, diagnostics use Sonnet at high effort, and implementation uses its worker settings.
Roles set no tools or permission mode: they inherit the session's.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable

from forge import repo

REFUSALS = {
    "foreign_role": ("{path} is a role of your own that Forge didn't write, and forge sync writes a "
                     "role of that name; rename or delete your file, then sync again.", "forge sync"),
}

MARK = "Forge writes this role with forge sync from forge.toml's [models]; change forge.toml, not this file."
INVESTIGATE = "Within scope, test your assumptions, find the cause of failures and try another approach if the first fails. "
BUILD = ("Build only the assigned task in this checkout. Follow AGENTS.md and the standards page. "
         + INVESTIGATE +
         "Follow the brief's test mode for what to write and run, and its rule for when to ask. "
         "A file outside the task's Scope that the change needs you may change; name it and why in your handoff. "
         "Run permitted tests in the foreground, commit your own work "
         "with a short plain-English message, and never commit to the default branch, skip the git "
         "hooks, push or merge.")
READ_ONLY = ("Change no files: report what you found with exact paths, symbols and evidence, and "
             "leave the change to a building role.")
# role: (kind, description, instructions)
ROLES = {
    "worker": ("build", "Builds a bounded Forge task or fix end to end.", BUILD),
    "coder": ("build", "Builds server-side APIs, data and business logic for a bounded task.",
              BUILD + " Trace every caller of what you change and keep validation and error handling."),
    "fixer": ("lite", "Builds a bounded Forge fix end to end.", BUILD),
    "frontend": ("design", "Builds frontend screens and interaction for a bounded task.",
                 BUILD + " Keep keyboard access, labels and contrast, and handle loading, error and "
                         "empty states."),
    "tester": ("build", "Writes and fixes automated tests for a bounded task.",
               BUILD + " When automated tests apply, test behaviour at the boundary the user touches, never internals, and never "
                       "weaken a test to hide a defect."),
    "refactorer": ("build", "Makes behaviour-preserving refactors for a bounded task.",
                   BUILD + " Preserve behaviour and validation. Existing tests must pass unchanged."),
    "explorer": ("explore", "Explores the codebase and traces dependencies without changing files.",
                 "Answer the question you were handed by reading the repo. " + READ_ONLY),
    "reader": ("grill", "Cold reads a plan for blocking defects without changing files.",
               "Cold read the plan you were handed against the repo rules and standards. Report "
               "only blocking defects with distinct text and new evidence; do not repeat settled "
               "findings. If there are none, return exactly No findings. " + READ_ONLY),
    "planner": ("design", "Turns an approved story into bounded tasks with their tests.",
                "Split the approved story into the fewest tasks that each prove Done-when items end "
                "to end, naming each task's Scope and tests. Plan in plain English. " + READ_ONLY),
    "architect": ("design", "Weighs design choices against the repo's decisions and standards.",
                  "Give one recommendation, its reason and how sure you are, choosing the fewest "
                  "moving parts that meet Done-when, and name any new moving part. " + READ_ONLY),
    "debugger": ("review", "Finds the root cause of a hard failure.",
                 INVESTIGATE + "Use the brief's test mode. Report evidence and the smallest fix "
                 "with the check that would fail without it. " + READ_ONLY),
    "security": ("review", "Checks trust boundaries, validation, permissions and secrets.",
                 "Check where input enters, that every data access checks permission, and that "
                 "secrets and personal data stay out of code and logs; state the evidence and the "
                 "smallest safe change. " + READ_ONLY),
    "performance": ("review", "Measures performance problems and finds the smallest fix.",
                    "Measure before you claim, find the cause, and propose the smallest correct "
                    "change with the measurement that proves it. " + READ_ONLY),
}


def worker_test_step(place: str, base: str, incoming: str) -> str:
    """Give full briefs, continued briefs and commit reminders the same instructions."""
    handback = (" Then run `forge test --handback` in the foreground against the committed change. "
                "It checks the committed proof list, applicable UI rules and standalone lint. "
                "Fix and commit its failures, then rerun `forge test --handback` before handback. "
                "If no standalone lint can be identified, leave lint on its existing check path.")
    if place == "sample":
        return ("commit your work on this branch first, then walk each demo step in a browser and "
                "record its result in the `Proof list:`; do not add or run automated tests or CI "
                "while `sample_data = true`." + handback)
    if place == "local":
        return ("commit your work on this branch first, then run the change's related tests through "
                "`forge test` in the foreground once, at the end of your turn. Wait for it to finish; "
                "rerun only what failed. Run tests only through `forge test`: it runs forge.toml's "
                "`fast_test`, or `test` when none is set, in the machine's one test lane with `{base}` as the "
                "merge base with `origin/<default branch>`, on at most two test processes; a picker "
                "run of five or fewer related test files skips the lane's wait unless the test "
                "command or pytest config has a doctest option. It always runs, including uncommitted "
                "changes. Then commit any fixes. The nightly full run covers the rest." + handback)
    resolution = ""
    if incoming:
        resolution = (f"Replace `<resolution-commit>` with the first merge on the first-parent history after {base} "
                      f"with {incoming} as its other parent. Find it with "
                      f'`git log --first-parent --merges --reverse --format="%H %P" {base}..HEAD`. '
                      "Use that merge commit as the base for every run. ")
        base = "<resolution-commit>"
    return (f"commit your work first, then run `forge test --round {base}` in the foreground "
            f"from a clean checkout. {resolution}Wait for it to finish. Fix and commit any failures, "
            "then rerun against the same base before handing back this round. Each run has 120 seconds "
            "after admission. If no tests are selected, no test command starts. Leave tests that time "
            "out or cannot be selected safely to pull request CI. "
            "`forge test --change` runs separate lint and type checks on this machine. "
            "Checks that share a script with tests run in CI." + handback)


def model_family(model: str) -> str:
    if model.startswith("gemini"):
        return "antigravity"
    return "claude" if re.match(r"claude|opus|sonnet|haiku|fable", model) else "codex"


def earlier_builders(item: str) -> set[str]:
    """Find past worker choices in Git, since each round replaces the worker in the state."""
    from forge.workflows.story import json_of

    top, path = repo.root(), repo.state_path(item)
    branches = [f"task/{item.replace('/', '-')}"] if "/" in item else [f"fix/{item}", f"forge/{item}"]
    refs = [f"refs/heads/{branch}" for branch in branches]
    tips = repo.blob_texts(top, [f"{ref}:{path}" for ref in refs])
    for ref in refs:
        if json_of(tips.get(f"{ref}:{path}")).get("branch") != ref.removeprefix("refs/heads/"):
            continue
        commits = repo.git("log", "--full-history", "--format=%H", ref, "--", path, cwd=top)
        snapshots = repo.blob_texts(top, [f"{sha}:{path}" for sha in commits.splitlines()])
        return {worker for text in snapshots.values()
                if (worker := json_of(text).get("worker")) in repo.FAMILIES}
    return set()


# Claude must match Terra max on the recorded cases (11 of 13 defects, no more false blocks).
CODEX_BUILD_REVIEW_EXCEPTION = "codex"
FAMILY_NAMES = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}


def signed_in(top: Path, family: str) -> bool | None:
    from forge.workflows import antigravity, init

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
        family = CODEX_BUILD_REVIEW_EXCEPTION if built_by == "codex" else "codex"
    if cfg.get("_merge_reviewer"):
        return require(family, bool(selected))
    earlier = earlier_builders(item) if selected or built_by in repo.FAMILIES else set()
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
        name = FAMILY_NAMES[family]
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
        name = FAMILY_NAMES[family]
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
        name = FAMILY_NAMES[family]
        problems.append(f"{name} is signed out." if status is False else
                        f"Forge could not check the sign-in for {name}.")
    detail = " ".join(problems) or f'tools = "{cfg["tools"]}" excludes every other reader.'
    repo.refuse((f"{FAMILY_NAMES[here]} wrote this plan. No independent reader is available. {detail}",
                 "Check the allowed tools and run forge doctor. " + retry))


def read_family(cfg: dict[str, Any], here: str, recorded: str,
                available: Callable[[str], bool] | None = None) -> tuple[str, bool]:
    from forge.workflows import agent_tools

    configured = cfg.get("reviews")
    if configured == here:
        name = FAMILY_NAMES[here]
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


def _chosen(cfg: dict[str, Any], kind: str, family: str, building: bool = False) -> tuple[str, str]:
    """(model, effort) for a role on this host; "" leaves it out so the session's own applies."""
    models = cfg.get("models", {})
    if building and kind == "design":  # the frontend role builds on the design model
        entry = repo.design_models(cfg, family)
        return entry["model"], "max" if family == "claude" and entry["effort"] == "ultra" else entry["effort"]
    if kind == "explore":
        entry = repo.worker_models(cfg, kind, family)
        effort = entry["effort"]
        return entry["model"], "max" if family == "claude" and effort == "ultra" else effort
    if family == "claude":
        entry = (repo.CLAUDE_GRILL_DEFAULT if kind == "review" else
                 repo.models(cfg, "grill", family) if kind in ("design", "grill") else
                 repo.worker_models(cfg, kind, family))
        effort = entry.get("effort", "")
        return entry.get("model", ""), "max" if effort == "ultra" else effort
    if kind == "review" and kind not in models:
        entry = repo.DESIGN_DEFAULTS[family]
        return entry["model"], entry["effort"]
    # A kind with no entry for this family gets none: the role inherits the session's settings.
    entry = models.get(kind, {})
    per_family = kind == "design" or any(host in entry for host in repo.FAMILIES)
    if per_family:
        entry = entry.get(family, {})
    model, effort = entry.get("model", ""), entry.get("effort", "")
    # A per-family entry is already the host's own; a single entry names one model for both hosts.
    return (model if model and (per_family or model_family(model) == family) else ""), effort


def subagent_defaults(cfg: dict[str, Any]) -> dict[str, str]:
    """The Codex build subagent budget, falling back to lite when build leaves it out."""
    for kind in ("build", "lite"):
        entry = repo.models(cfg, kind, "codex")
        if entry.get("subagents"):
            return {"model": entry["subagents"], "effort": entry["subagent_effort"]}
    return {}


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    wanted = {}
    for name, (kind, description, instructions) in ROLES.items():
        building = instructions.startswith(BUILD)
        model, effort = _chosen(cfg, kind, "codex", building)
        if name in ("worker", "fixer") and not model:  # the built-in model forge work names
            model, effort = repo.worker_models(cfg, kind, "codex").values()
        if building and (budget := subagent_defaults(cfg)):
            model, effort = budget["model"], budget["effort"]
        wanted[f".codex/agents/{name}.toml"] = "".join([
            f"# {MARK}\n", f"name = {json.dumps(name)}\n", f"description = {json.dumps(description)}\n",
            f"model = {json.dumps(model)}\n" * bool(model),
            f"model_reasoning_effort = {json.dumps(effort)}\n" * bool(effort),
            f"developer_instructions = {json.dumps(instructions)}\n"])
        model, effort = _chosen(cfg, kind, "claude", building)
        wanted[f".claude/agents/{name}.md"] = "".join([
            f"---\n# {MARK}\n", f"name: {name}\n", f"description: {json.dumps(description)}\n",
            # Quoted, so no value from forge.toml can add a line such as tools to the frontmatter.
            f"model: {json.dumps(model)}\n" * bool(model),
            f"effort: {json.dumps(effort)}\n" * bool(effort),
            f"---\n\n{instructions}\n"])
    return wanted


def refuse_foreign(top: Path, rels: list[str]) -> None:
    """Refuse before sync writes anything when it would overwrite a role file Forge didn't write."""
    for rel in rels:
        path = top / rel
        if rel.startswith((".codex/agents/", ".claude/agents/")) and path.is_file() and MARK not in (
                path.read_text(encoding="utf-8")):
            repo.refuse(REFUSALS["foreign_role"], path=rel)
