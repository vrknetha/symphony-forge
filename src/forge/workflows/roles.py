"""Forge's subagent roles for both hosts, from forge.toml and the host's built-in defaults.

A Codex role whose kind's model belongs to the other family inherits the session's model.
Claude planning uses grill, diagnostics use Sonnet at high effort, and implementation uses its worker settings.
Roles set no tools or permission mode: they inherit the session's.
"""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from forge.git.transport import _common_path, blob_texts, git, root
from forge.state import refuse
from forge.state.item_records import state_path
from forge.state.settings import (
    CLAUDE_GRILL_DEFAULT, DESIGN_DEFAULTS, FAMILIES, design_models, models as get_models, worker_models,
)

REFUSALS = {
    "foreign_role": ("{path} is a role of your own that Forge didn't write, and forge sync writes a "
                     "role of that name; rename or delete your file, then sync again.", "forge sync"),
}

MARK = "Forge writes this role with forge sync from forge.toml's [models]; change forge.toml, not this file."
LOCAL_PREFIX = "forge-local-"
LOCAL_MARK = "Forge writes this temporary local role from forge.local.toml; it is excluded from Git."
LOCAL_EXCLUDES = (f".codex/agents/{LOCAL_PREFIX}*.toml", f".claude/agents/{LOCAL_PREFIX}*.md")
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
    from forge.workflows.plan_records import json_of

    top, path = root(), state_path(item)
    branches = [f"task/{item.replace('/', '-')}"] if "/" in item else [f"fix/{item}", f"forge/{item}"]
    refs = [f"refs/heads/{branch}" for branch in branches]
    tips = blob_texts(top, [f"{ref}:{path}" for ref in refs])
    for ref in refs:
        if json_of(tips.get(f"{ref}:{path}")).get("branch") != ref.removeprefix("refs/heads/"):
            continue
        commits = git("log", "--full-history", "--format=%H", ref, "--", path, cwd=top)
        snapshots = blob_texts(top, [f"{sha}:{path}" for sha in commits.splitlines()])
        return {worker for text in snapshots.values()
                if (worker := json_of(text).get("worker")) in FAMILIES}
    return set()


# Claude must match Terra max on the recorded cases (11 of 13 defects, no more false blocks).
CODEX_BUILD_REVIEW_EXCEPTION = "codex"
FAMILY_NAMES = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}


def _chosen(cfg: dict[str, Any], kind: str, family: str, building: bool = False) -> tuple[str, str]:
    """(model, effort) for a role on this host; "" leaves it out so the session's own applies."""
    models = cfg.get("models", {})
    if building and kind == "design":  # the frontend role builds on the design model
        entry = design_models(cfg, family)
        return entry["model"], "max" if family == "claude" and entry["effort"] == "ultra" else entry["effort"]
    if kind == "explore":
        entry = worker_models(cfg, kind, family)
        effort = entry["effort"]
        return entry["model"], "max" if family == "claude" and effort == "ultra" else effort
    if family == "claude":
        entry = (CLAUDE_GRILL_DEFAULT if kind == "review" else
                 get_models(cfg, "grill", family) if kind in ("design", "grill") else
                 worker_models(cfg, kind, family))
        effort = entry.get("effort", "")
        return entry.get("model", ""), "max" if effort == "ultra" else effort
    if kind == "review" and kind not in models:
        entry = DESIGN_DEFAULTS[family]
        return entry["model"], entry["effort"]
    # A kind with no entry for this family gets none: the role inherits the session's settings.
    entry = models.get(kind, {})
    per_family = kind == "design" or any(host in entry for host in FAMILIES)
    if per_family:
        entry = entry.get(family, {})
    model, effort = entry.get("model", ""), entry.get("effort", "")
    # A per-family entry is already the host's own; a single entry names one model for both hosts.
    return (model if model and (per_family or model_family(model) == family) else ""), effort


def subagent_defaults(cfg: dict[str, Any]) -> dict[str, str]:
    """The Codex build subagent budget, falling back to lite when build leaves it out."""
    for kind in ("build", "lite"):
        entry = get_models(cfg, kind, "codex")
        if entry.get("subagents"):
            return {"model": entry["subagents"], "effort": entry["subagent_effort"]}
    return {}


def _render(name: str, family: str, description: str, instructions: str,
            model: str, effort: str, *, mark: str = MARK) -> str:
    if family == "codex":
        return "".join([
            f"# {mark}\n", f"name = {json.dumps(name)}\n", f"description = {json.dumps(description)}\n",
            f"model = {json.dumps(model)}\n" * bool(model),
            f"model_reasoning_effort = {json.dumps(effort)}\n" * bool(effort),
            f"developer_instructions = {json.dumps(instructions)}\n"])
    return "".join([
        f"---\n# {mark}\n", f"name: {name}\n", f"description: {json.dumps(description)}\n",
        # Quoted, so no value from forge.toml can add a line such as tools to the frontmatter.
        f"model: {json.dumps(model)}\n" * bool(model),
        f"effort: {json.dumps(effort)}\n" * bool(effort),
        f"---\n\n{instructions}\n"])


def _role_settings(path: Path, family: str) -> tuple[str | None, str | None]:
    """Read (model, effort) from a role file, or (None, None) when missing or unreadable."""
    if not path.is_file():
        return None, None
    text = path.read_text(encoding="utf-8")
    if family == "codex":
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return None, None
        model, effort = data.get("model"), data.get("model_reasoning_effort")
        return (model if isinstance(model, str) else None,
                effort if isinstance(effort, str) else None)
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not match:
        return None, None
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if line.startswith("#") or ": " not in line:
            continue
        key, raw = line.split(": ", 1)
        raw = raw.strip()
        if raw.startswith('"'):
            try:
                value = json.loads(raw)
                if isinstance(value, str):
                    fields[key] = value
                    continue
            except ValueError:
                pass
        fields[key] = raw.strip('"')
    return fields.get("model"), fields.get("effort")


def _ensure_excluded(top: Path) -> None:
    exclude = _common_path(top) / "info" / "exclude"
    current = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    lines = set(current.splitlines())
    missing = [pattern for pattern in LOCAL_EXCLUDES if pattern not in lines]
    if missing:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        prefix = f"{current.rstrip()}\n" if current.strip() else ""
        exclude.write_text(prefix + "".join(f"{pattern}\n" for pattern in missing), encoding="utf-8")


def _role_targets(top: Path) -> list[Path]:
    """Return working-tree roots where the coordinating host or subagent discovers roles."""
    common = _common_path(top)
    main = common.parent.resolve()
    top_root = top.resolve()
    targets: list[Path] = []
    cwd = Path.cwd().resolve()
    if _common_path(cwd) == common:
        caller = next((folder for folder in (cwd, *cwd.parents) if (folder / ".git").exists()), None)
        if caller is not None:
            targets.append(caller)
    if main != common and (main / ".git").exists() and main not in targets:
        targets.append(main)
    if top_root.is_dir() and top_root not in targets:
        targets.append(top_root)
    return targets


def native_role(top: Path, role: str, family: str, chosen: dict[str, str],
                *, has_local: bool) -> tuple[str, Path | None]:
    """Return the effective native role and coordinating local role path (excluded from Git) when a
    forge.local.toml override disagrees with a target checkout's committed role file."""
    rel_dir, ext = (".codex/agents", "toml") if family == "codex" else (".claude/agents", "md")
    local_name = f"{LOCAL_PREFIX}{role}"
    targets = _role_targets(top)
    paths = [target / rel_dir / f"{local_name}.{ext}" for target in targets]
    wanted = (chosen.get("model") or None, chosen.get("effort") or None)
    if has_local and any(_role_settings(target / rel_dir / f"{role}.{ext}", family) != wanted for target in targets):
        for local_path in paths:
            if local_path.is_file() and LOCAL_MARK not in local_path.read_text(encoding="utf-8"):
                refuse(REFUSALS["foreign_role"], path=local_path.as_posix())
        _ensure_excluded(top)
        _, description, instructions = ROLES[role]
        text = _render(local_name, family, description, instructions,
                       wanted[0] or "", wanted[1] or "", mark=LOCAL_MARK)
        for local_path in paths:
            local_path.parent.mkdir(parents=True, exist_ok=True)
            if not local_path.is_file() or local_path.read_text(encoding="utf-8") != text:
                local_path.write_text(text, encoding="utf-8")
        return local_name, paths[0]
    for local_path in paths:
        if local_path.is_file() and LOCAL_MARK in local_path.read_text(encoding="utf-8"):
            local_path.unlink(missing_ok=True)
    return role, None


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    wanted = {}
    for name, (kind, description, instructions) in ROLES.items():
        building = instructions.startswith(BUILD)
        model, effort = _chosen(cfg, kind, "codex", building)
        if name in ("worker", "fixer") and not model:  # the built-in model forge work names
            model, effort = worker_models(cfg, kind, "codex").values()
        if building and (budget := subagent_defaults(cfg)):
            model, effort = budget["model"], budget["effort"]
        wanted[f".codex/agents/{name}.toml"] = _render(name, "codex", description, instructions, model, effort)
        model, effort = _chosen(cfg, kind, "claude", building)
        wanted[f".claude/agents/{name}.md"] = _render(name, "claude", description, instructions, model, effort)
    return wanted


def refuse_foreign(top: Path, rels: list[str]) -> None:
    """Refuse before sync writes anything when it would overwrite a role file Forge didn't write."""
    for rel in rels:
        path = top / rel
        if rel.startswith((".codex/agents/", ".claude/agents/")) and path.is_file() and MARK not in (
                path.read_text(encoding="utf-8")):
            refuse(REFUSALS["foreign_role"], path=rel)
