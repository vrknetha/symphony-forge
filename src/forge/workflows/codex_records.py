"""Shared story path lookups and Codex item-record readers (acyclic leaf)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.adapters.codex import (
    REFUSALS as REFUSALS,
    TOKENS as TOKENS,
    _stop_leftover as _stop_leftover,
)
from forge.adapters.process_control import (
    GROUP as GROUP,
    _alive as _alive,
    _group_alive as _group_alive,
    _legacy_identity as _legacy_identity,
    _stop as _stop,
    _stop_tree as _stop_tree,
    identity as identity,
    kill_driver_group as kill_driver_group,
)
from forge.git.item_records import _item_file as _item_file
from forge.state.locks import (
    _dropped_if_dead as _dropped_if_dead,
    _one_at_a_time as _one_at_a_time,
    _try_lock as _try_lock,
    _unlock as _unlock,
)
from forge.state.run_files import (
    RECORD_REFUSAL as RECORD_REFUSAL,
    append_turn as _append,
    read_record as _json,
    write_record as _record,
)
from forge.workflows import plan_records, read_notes, resources

SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_AMBIGUOUS_DECISION = ("{name} matches more than one decision ({found}); name one as NNNN-slug.",
                       "{next}")


def _decision(top: Path, name: str, next_step: str, called: str = "") -> str:
    """The one decision named NNNN-slug (that exact file) or slug, or "" when there is none."""
    folder = top / "docs" / "decisions"
    if not SLUG.fullmatch(name):
        return ""
    if re.match(r"\d{4}-", name) and (folder / f"{name}.md").is_file():
        return f"docs/decisions/{name}.md"
    found = sorted(f"docs/decisions/{path.name}"
                   for path in folder.glob(f"[0-9][0-9][0-9][0-9]-{name}.md"))
    if len(found) > 1:
        repo.refuse(_AMBIGUOUS_DECISION, name=called or name, found=", ".join(found),
                    next=next_step)
    return found[0] if found else ""


def read_path(top: Path, target: str) -> Path:
    """Specs keep precedence; numbered decision names select a decision with the same slug."""
    spec = top / "docs" / "specs" / f"{target}.md"
    if SLUG.fullmatch(target):
        if spec.is_file():
            return spec
        decision = _decision(top, target, "forge read <NNNN-slug>")
        if decision:
            return top / decision
    repo.refuse(plan_records.STORY_REFUSALS["no_spec"], slug=target)


def story_checkout(key: str, top: Path | None = None) -> Path:
    """The checkout holding a story's planning state: its own worktree, else this checkout."""
    top = top or repo.root()
    for path in (plan_records.stories_here(top).get(key), top):
        if path is not None and repo.read_state(key, path) is not None:
            return path
    repo.refuse(plan_records.STORY_REFUSALS["no_story"], key=key)


def _paths(target: str, top: Path | None = None) -> tuple[Path, Path, Path, bool]:
    """The checkout, doc and notes of a story, spec or decision, and whether it's a story."""
    if plan_records.KEY.fullmatch(target):
        top = story_checkout(target, top)
        return top, top / "plans" / f"{target}.md", top / "plans" / f"{target}.read.md", True
    top = top or repo.root()
    doc = read_path(top, target)
    return top, doc, doc.with_suffix(".read.md"), False


NAMES = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}


def keep_reader_chat(top: Path, target: str, reader: str, chat: str) -> bool:
    """Commit a reader identity without accepting its read or changing its findings."""
    top, _, notes, _ = _paths(target, top)
    fields, body = read_notes._record(plan_records._text(notes))
    identity = {"conversation": chat if reader == "codex" else "",
                "session": chat if reader == "claude" else ""}
    if all(fields.get(key, "") == value for key, value in identity.items()):
        return False
    plan_records._write(notes, read_notes._notes({**fields, **identity}, body))
    rel = notes.resolve().relative_to(top.resolve()).as_posix()
    return repo.commit_state("Keep the reader conversation", rel, top=top)


def record(checkout: Path, item: str, kind: str = "Fix") -> dict[str, Any]:
    """The item's record: its Codex processes, conversation, checkout, approval, the commit its
    last turn started from, and HEAD when a turn last ended. A cold read's (Grill) is its own."""
    saved = _json(_item_file(checkout, item, ".json", kind, create=False))
    if kind == "Grill":
        _, _, notes, _ = _paths(item, checkout)
        fields, _ = read_notes._record(resources.read(notes))
        if not plan_records.KEY.fullmatch(item) and not (fields.get("conversation") or fields.get("session")):
            fields, _ = read_notes._record(plan_records.show(checkout, repo.default_branch(checkout),
                                                             notes.relative_to(checkout).as_posix()) or "")
        chat = {"conversation": fields.get("conversation") or None,
                "claude": {"id": fields["session"], "checkout": str(checkout)}
                if fields.get("session") else None}
    else:
        chat = (repo.read_state(item, checkout) or {}).get("chat", {})
        if not chat and saved.get("conversation") and saved.get("claude"):
            # Earlier releases kept both fallback IDs; the work log records which tool ran last.
            launches = re.findall(rf"^--- forge work {re.escape(item)} at .*$|"
                                  r"^Codex app-server: process \d+$",
                                  resources.read(repo.work_log(checkout, item)), re.M)
            if launches:
                saved["claude" if launches[-1].startswith("Codex ") else "conversation"] = None
    if not (saved.get("native") or saved.get("pending")) and not (
            saved.get("conversation") or (saved.get("claude") or {}).get("id")) and not (
            chat.get("conversation") or (chat.get("claude") or {}).get("id")):
        lines = resources.read(_item_file(checkout, item, ".log", kind, create=False)).splitlines()
        if lines:
            logged = json.loads(lines[-1])
            saved.update({key: logged[key] for key in ("conversation", "claude", "head")
                         if logged.get(key)})
            saved["start"] = logged.get("start") or repo.git("rev-parse", "HEAD", cwd=checkout)
    if (chat.get("conversation") or (chat.get("claude") or {}).get("id")) and (
            chat.get("conversation"), (chat.get("claude") or {}).get("id")) != (
            saved.get("conversation"), (saved.get("claude") or {}).get("id")):
        # Another machine may have committed a replacement since this local record was written.
        saved.update(chat)
    return {**chat, **saved}


def conversation(checkout: Path, item: str, approval: str | None,
                 kind: str = "Fix") -> tuple[str | None, str]:
    """The item's conversation to continue and "", or None and why Forge starts a new one."""
    saved = record(checkout, item, kind)
    if not saved.get("conversation"):
        return None, "Forge has no record of its conversation on this machine"
    return saved["conversation"], ""


def read_name(target: str) -> str:
    name = f"Read · {target}"
    if len(name) <= 60:
        return name
    prefix = name[:59]
    return (prefix.rstrip(" -") if name[59] in " -" else
            prefix.rsplit("-", 1)[0] if "-" in prefix else
            prefix.rsplit(" ", 1)[0]) + "…"
