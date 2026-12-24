"""Pure template, block-merging, and refusal helpers shared by sync and ship owners."""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from forge import roles
from forge.workflows import repo_runtime as repo
from forge.workflows import resources

BEGIN, END = "<!-- forge:begin -->", "<!-- forge:end -->"
FORGE_COMMAND = re.compile(r'forge"? hook ')
TEMPLATES = resources.TEMPLATES
CODEX_SESSION_END_TIMEOUT = resources.CODEX_SESSION_END_TIMEOUT
command = resources.hook_command
read = resources.read

REFUSALS = {
    "outside": ("{path} leads outside this repo, so Forge won't write through it; remove that link.",
                "forge sync"),
    "cant_merge": ("{path} can't be merged ({problem}); fix it by hand.", "forge sync"),
    "bad_block": ("{path} has a broken Forge block; keep one <!-- forge:begin --> line and, after "
                  "it, one <!-- forge:end --> line.", "forge sync"),
    "hook_link": ("{path} links to a file outside this repo's .git folder, so Forge won't write "
                  "through it; put the hook itself there instead of the link.", "forge sync"),
    "hook_kept": ("{path} and {kept} both hold a hook that isn't Forge's; combine them into {kept} "
                  "by hand and delete {path}.", "forge sync"),
}

CODEX_CONFIG = """\
# Codex runs the project hooks in .codex/hooks.json only with this on; forge sync keeps it on.
[features]
hooks = true
"""
# Forge gives Codex full access; forge.toml's models and the host choose the model, so an old pin goes.
FULL_ACCESS = {"sandbox_mode": "danger-full-access", "approval_policy": "never"}
ACCESS_COMMENT = ("# Forge runs Codex with full access and no approval prompts; forge sync and forge "
                  "upgrade keep it so.\n")
# Every comment a Forge release wrote above those lines, this one's too; a team's own comment stays.
FORGE_COMMENTS = {ACCESS_COMMENT.strip(),
                  "# Workspace-write by default (decision 0041). Needing broader access means",
                  "# editing this value deliberately in the client repo — the diff-visible edit",
                  "# is the ledgered escape hatch, and `forge upgrade` restores this default.",
                  *(f"# Full host access is the Forge-managed default (decision {n}). Forge's"
                    for n in ("0049", "0081")),
                  "# lifecycle, write-scope, admission, and hook controls remain authoritative."}
ACCESS_LINE = re.compile(rf"[ \t]*({'|'.join(FULL_ACCESS)})[ \t]*=")
PINS = ("model", "model_reasoning_effort")
# A role that leaves its model out runs on these before the session's, so they go too.
AGENT_PINS = ("default_subagent_model", "default_subagent_reasoning_effort")
AGENTS = re.compile(r"^[ \t]*\[[ \t]*agents[ \t]*\][ \t]*(#.*)?$", re.M)
FEATURES = re.compile(r"^[ \t]*\[[ \t]*features[ \t]*\][ \t]*(#.*)?$", re.M)
TABLE = re.compile(r"^[ \t]*\[", re.M)

# Lines earlier releases wrote in AGENTS.md or CLAUDE.md that this release's AGENTS.md no longer has,
# so a copy of them in CLAUDE.md is Forge's, not the team's.
EARLIER = {
    "@AGENTS.md", "@.claude/CLAUDE.md", "# Claude Code entrypoint",
    "- Ask the human only to approve a story, to choose between options, or to merge.",
    "- Never merge a pull request and never use `--no-verify`. Merging is the human's call.",
    '"Done when" sections exactly, so a summary or a rewrite records nothing. There is no other',
    '`forge next` names, unchanged, as the plan. The approval matches its "What changes for you" and',
    '`forge story done <KEY> "<outcome>"`.',
    "2. It gets one cold read (`forge read <KEY>`) and one approval from the human.",
    "2. It gets rounds of cold read (`forge read <KEY>`) until one finds nothing, then one approval",
    '5. The human merges. After the story\'s last merge, `forge story done <KEY> "<outcome>"`.',
    "approval step.", "from the human.",
    "Then, once close says Ready, the agent runs `forge merge <item>`. After the story's last merge,",
}


def _span(text: str, rel: str) -> tuple[int, int]:
    """Where the Forge block starts and ends in the text, or (-1, -1) when there is none."""
    start, end = text.find(BEGIN), text.find(END)
    if start == end == -1:
        return -1, -1
    if not 0 <= start < end or text.count(BEGIN) + text.count(END) != 2:
        repo.refuse(REFUSALS["bad_block"], path=rel)
    return start, end + len(END)


def _block(top: Path, rel: str, body: str) -> str:
    """The file with its Forge block replaced, or appended when it has none."""
    path = top / rel
    text = path.read_bytes().decode("utf-8") if path.is_file() else ""
    block = f"{BEGIN}\n{body.rstrip()}\n{END}"
    start, end = _span(text, rel)
    if start == -1:
        return f"{text.rstrip()}\n\n{block}\n" if text.strip() else f"{block}\n"
    return text[:start] + block + text[end:]


def _client_tests_in_ci(top: Path, cfg: dict[str, Any]) -> bool:
    return (cfg.get("repo") == "client" and repo.test_place(cfg) == "ci"
            and not repo.sample_data(top, cfg))


def _agents(top: Path, cfg: dict[str, Any]) -> str:
    """AGENTS.md with Forge's block, then CLAUDE.md's lines it doesn't have yet, so CLAUDE.md can go.

    Claude Code reads AGENTS.md by itself when there is no CLAUDE.md. CLAUDE.md's @AGENTS.md line
    and an older Forge's block are dropped, never moved.
    """
    body = (TEMPLATES / "adapters/AGENTS.md").read_text(encoding="utf-8")
    if not _client_tests_in_ci(top, cfg):
        body = body.split("\n\n### Change tests in CI", 1)[0]
    text = _block(top, "AGENTS.md", body)
    claude = read(top / "CLAUDE.md")
    start, end = _span(claude, "CLAUDE.md")
    rest = claude if start == -1 else claude[:start] + claude[end:]
    have = {line.strip() for line in text.splitlines()} | EARLIER
    moved = "\n".join(line.rstrip() for line in rest.splitlines()
                      if not line.strip() or line.strip() not in have)
    moved = re.sub(r"\n{3,}", "\n\n", moved).strip("\n")
    if not moved.strip():
        return text
    return text + ("\n" if text.endswith("\n") else "\n\n") + moved + "\n"


def _hooks(top: Path, rel: str, events: dict[str, tuple[str | None, str]],
           allow: list[str]) -> str:
    """The host's hook file with Forge's entries replaced (old Forge's too) and the tools in allow
    added to its allow list; the rest stays."""
    text = read(top / rel)
    try:
        data = json.loads(text) if text.strip() else {}
        hooks = data.setdefault("hooks", {})
        for event in list(hooks):
            groups = [{**group, "hooks": kept} for group in hooks[event]
                      if (kept := [hook for hook in group.get("hooks", [])
                                   if not FORGE_COMMAND.search(hook.get("command", ""))])]
            if groups:
                hooks[event] = groups
            else:
                del hooks[event]
        for event, (matcher, hook) in events.items():
            entry: dict[str, Any] = {"type": "command", "command": command(hook)}
            if event == "SessionEnd" and rel == ".codex/hooks.json":
                entry["timeout"] = CODEX_SESSION_END_TIMEOUT
            if event == "SubagentStop" and rel == ".claude/settings.json":
                entry["async"] = True
            group: dict[str, Any] = {"hooks": [entry]}
            hooks.setdefault(event, []).append({"matcher": matcher, **group} if matcher else group)
        if allow:
            allowed = data.setdefault("permissions", {}).setdefault("allow", [])
            allowed += [tool for tool in allow if tool not in allowed]
    except (ValueError, AttributeError, TypeError) as exc:
        repo.refuse(REFUSALS["cant_merge"], path=rel, problem=exc)
    return json.dumps(data, indent=2) + "\n"


def _access_comment(top: str) -> str:
    """The settings above .codex/config.toml's first table with Forge's comment right above the
    full-access lines. Comment lines a Forge release wrote above them go; the team's own stay."""
    lines = top.splitlines(keepends=True)
    keys = [i for i, line in enumerate(lines) if ACCESS_LINE.match(line)]
    if not keys:
        return top
    gone = set()
    for i in keys:
        while i > 0 and lines[i - 1].lstrip().startswith("#"):
            i -= 1
            if lines[i].strip() in FORGE_COMMENTS:
                gone.add(i)
    kept = [(line, i in keys) for i, line in enumerate(lines) if i not in gone]
    at = next(n for n, (_, key) in enumerate(kept) if key)
    return "".join([line for line, _ in kept[:at]] + [ACCESS_COMMENT]
                   + [line for line, _ in kept[at:]])


def _codex_config(top: Path, cfg: dict[str, Any]) -> str:
    """Set full access, hooks, shipped roles and the subagent budget; keep team settings."""
    rel = ".codex/config.toml"
    text = read(top / rel)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        repo.refuse(REFUSALS["cant_merge"], path=rel, problem=exc)
    features = data.get("features")
    wanted = {**{key: value for key, value in data.items() if key not in PINS}, **FULL_ACCESS,
              "features": {**(features if isinstance(features, dict) else {}), "hooks": True}}
    if isinstance(data.get("agents"), dict):
        wanted["agents"] = {key: value for key, value in data["agents"].items()
                            if key not in AGENT_PINS}
    agents = wanted.setdefault("agents", {})
    if not isinstance(agents, dict):
        repo.refuse(REFUSALS["cant_merge"], path=rel, problem="agents must be a TOML table")
    if budget := roles.subagent_defaults(cfg):
        agents.update(dict(zip(AGENT_PINS, (budget["model"], budget["effort"]))))
    for name, (_, description, _) in roles.ROLES.items():
        role = agents.setdefault(name, {})
        if not isinstance(role, dict) or role.get("config_file", f"agents/{name}.toml") != f"agents/{name}.toml":
            repo.refuse(REFUSALS["cant_merge"], path=rel,
                        problem=f"the {name} role uses another config; rename it, then sync again")
        agents[name] = {**role, "config_file": f"agents/{name}.toml", "description": description}
    # == alone takes hooks = 1 for true, so hooks must be the boolean itself.
    exact = lambda parsed: parsed == wanted and parsed["features"]["hooks"] is True  # noqa: E731 -- short local predicate
    first = TABLE.search(text)
    top, rest = (text[:first.start()], text[first.start():]) if first else (text, "")
    if exact(data) and _access_comment(top) == top:
        return text
    # ponytail: stdlib has no TOML writer, so edit lines as text, then require the result to parse
    # to exactly the wanted settings. Anything else (features as dotted keys or an inline table, a
    # setting's line inside a multi-line value) refuses instead of guessing.
    for key in PINS:
        top = re.sub(rf"^[ \t]*{key}[ \t]*=.*\n?", "", top, count=1, flags=re.M)
    missing = ""
    for key, value in FULL_ACCESS.items():
        line = re.search(rf"^[ \t]*{key}[ \t]*=.*$", top, re.M)
        if line:
            top = top[:line.start()] + f'{key} = "{value}"' + top[line.end():]
        else:
            missing += f'{key} = "{value}"\n'
    if missing:
        top = (f"{top.rstrip()}\n" if top.strip() else "") + missing + ("\n" if rest else "")
    text = _access_comment(top) + rest
    header = AGENTS.search(text)
    if header:
        after = TABLE.search(text, header.end())
        end = after.start() if after else len(text)
        table = text[header.end():end]
        for key in AGENT_PINS:
            table = re.sub(rf"^[ \t]*{key}[ \t]*=.*\n?", "", table, count=1, flags=re.M)
        table = "\n" + "".join(f"{key} = {json.dumps(agents[key])}\n"
                                  for key in AGENT_PINS if key in agents) + table.removeprefix("\n")
        text = text[:header.end()] + table + text[end:]
    elif budget:
        text = f'{text.rstrip()}\n\n[agents]\n' + "".join(
            f"{key} = {json.dumps(agents[key])}\n" for key in AGENT_PINS)
    merged, header = "", FEATURES.search(text)
    if isinstance(features, dict) and features.get("hooks") is True:
        merged = text
    elif features is None:
        merged = f"{text.rstrip()}\n\n{CODEX_CONFIG}"
    elif isinstance(features, dict) and header:
        after = TABLE.search(text, header.end())
        end = after.start() if after else len(text)
        table = text[header.end():end]
        line = re.search(r"^[ \t]*hooks[ \t]*=.*$", table, re.M)
        table = (table[:line.start()] + "hooks = true" + table[line.end():] if line
                 else "\nhooks = true" + table)
        merged = text[:header.end()] + table + text[end:]
    for name in roles.ROLES:
        header = re.search(rf"^[ \t]*\[agents\.{name}\][ \t]*(?:#.*)?$", merged, re.M)
        fields = {key: agents[name][key] for key in ("config_file", "description")}
        lines = "".join(f"{key} = {json.dumps(value)}\n" for key, value in fields.items())
        if header:
            after = TABLE.search(merged, header.end())
            end = after.start() if after else len(merged)
            table = merged[header.end():end]
            for key in fields:
                table = re.sub(rf"^[ \t]*{key}[ \t]*=.*\n?", "", table, count=1, flags=re.M)
            merged = merged[:header.end()] + "\n" + lines + table.removeprefix("\n") + merged[end:]
        elif name not in data.get("agents", {}):
            merged = f'{merged.rstrip()}\n\n[agents.{name}]\n{lines}'
    try:
        safe = bool(merged) and exact(tomllib.loads(merged))
    except tomllib.TOMLDecodeError:
        safe = False
    if not safe:
        repo.refuse(REFUSALS["cant_merge"], path=rel,
                    problem="Forge can't safely set Codex's full access and hooks in it")
    return merged
