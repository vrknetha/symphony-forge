"""Shipped host hooks, AGENTS.md, and Codex config owned by githooks."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from forge.state import refuse
from forge.workflows import resources, sync_helpers

SYNC_REFUSALS = {
    "outside": sync_helpers.REFUSALS["outside"],
    "cant_merge": sync_helpers.REFUSALS["cant_merge"],
}
ALLOW = {".claude/settings.json": ["Bash", "Edit", "Write", "WebFetch", "WebSearch"]}
SKILLS_JSON_REFUSAL = (
    ".agents/skills.json is not valid JSON, so Forge can't add its entry safely.",
    "fix the file, then forge sync",
)


def _antigravity_skills(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = None
    except (OSError, UnicodeError):
        refuse(SKILLS_JSON_REFUSAL)
    try:
        data = {} if text is None else json.loads(text)
    except (ValueError, RecursionError):
        refuse(SKILLS_JSON_REFUSAL)
    if not isinstance(data, dict) or not isinstance(data.get("entries", []), list):
        refuse(SKILLS_JSON_REFUSAL)
    entries = data.setdefault("entries", [])
    skill_path = ".codex/skills"
    if text is not None and any(isinstance(entry, dict) and entry.get("path") == skill_path
                                for entry in entries):
        return text
    entries.append({"path": skill_path})
    return json.dumps(data, indent=2) + "\n"


def _antigravity_hooks(top: Path) -> str:
    path = top / resources.ANTIGRAVITY_HOOKS
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        group = data.setdefault("forge-chat", {})

        def kept(handlers: Any, action: str) -> list[dict]:
            if not isinstance(handlers, list) or any(not isinstance(h, dict) for h in handlers):
                raise ValueError("expected a list of hook handlers")
            owned = (resources.hook_command(action), resources.hook_command(action, antigravity=True))
            return [h for h in handlers if h.get("command") not in owned]

        def handler(action: str) -> dict[str, str]:
            return {"type": "command", "command": resources.hook_command(action, antigravity=True)}

        group["SessionStart"] = kept(group.get("SessionStart", []), "context") + [handler("context")]
        group["PreInvocation"] = kept(group.get("PreInvocation", []), "approval") + [handler("approval")]
        tools = group.get("PreToolUse", [])
        if not isinstance(tools, list):
            raise ValueError("expected a list of tool matchers")
        preserved = []
        for entry in tools:
            match = entry.get("matcher")
            handlers = kept(entry["hooks"], "deny") if match in ("run_command", "manage_task") else entry["hooks"]
            if handlers or set(entry) != {"matcher", "hooks"} or match not in ("run_command", "manage_task"):
                preserved.append({**entry, "hooks": handlers})
        group["PreToolUse"] = preserved + [
            {"matcher": tool, "hooks": [handler("deny")]} for tool in ("run_command", "manage_task")
        ]
    except (OSError, ValueError, AttributeError, TypeError, KeyError, RecursionError) as exc:
        refuse(SYNC_REFUSALS["cant_merge"], path=resources.ANTIGRAVITY_HOOKS, problem=exc)
    return json.dumps(data, indent=2) + "\n"


def ships(top: Path, cfg: dict[str, Any], *, husky: str | None = None) -> dict[str, str]:
    hooks = {resources.ANTIGRAVITY_SKILLS: _antigravity_skills(top / resources.ANTIGRAVITY_SKILLS),
             resources.ANTIGRAVITY_HOOKS: _antigravity_hooks(top)}
    # None discovers the folder; an empty string means the caller already found none.
    folder = resources.husky_folder(top) if husky is None else top / husky if husky else None
    if folder:
        if not folder.resolve().is_relative_to(top.resolve()):
            refuse(SYNC_REFUSALS["outside"], path=folder)
        for hook in ("pre-commit", "pre-push"):
            path = folder / hook
            current = resources.read(path)
            hook_cmd = (f'. "$(git rev-parse --show-toplevel)/{resources.LAUNCHER}" && '
                        f'forge_husky "$0" {hook} <start> "$@"; exit $?')
            owned = {resources.hook_command(hook), *(hook_cmd.replace("<start>", str(start)) for start in (2, 3))}
            lines = [line for line in current.splitlines(keepends=True) if line.rstrip("\r\n") not in owned]
            header = lines.pop(0).rstrip("\n") + "\n" if lines and lines[0].startswith("#!") else ""
            check = hook_cmd.replace("<start>", "3" if header else "2") + "\n"
            hooks[(folder.resolve().relative_to(top.resolve()) / hook).as_posix()] = header + check + "".join(lines)
    return {
        **hooks,
        "AGENTS.md": sync_helpers._agents(top, cfg),
        **({"CLAUDE.md": ""} if (top / "CLAUDE.md").exists() or (top / "CLAUDE.md").is_symlink()
           else {}),  # a dangling link counts too
        **{rel: sync_helpers._hooks(top, rel, events, ALLOW.get(rel, [])) for rel, events in resources.HOSTS.items()},
        ".codex/config.toml": sync_helpers._codex_config(top, cfg),
    }
