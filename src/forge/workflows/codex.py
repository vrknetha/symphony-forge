"""Choose Codex settings and manage worker and reader conversations."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from forge import repo, run_usage
from forge.adapters import live_note
from forge.workflows import lane_state as machine, read_notes, resources, routing
from forge.adapters import codex as transport
from forge.adapters.codex import (
    GOOD as GOOD, OVERRIDES, PROBE as PROBE, QUIET as QUIET, REFUSALS, SDK_PIN as SDK_PIN,
    TOKENS, TURN as TURN, USAGE_FIELDS as USAGE_FIELDS, WANTED as WANTED, _event as _event,
    _stop_leftover as _stop_leftover, fast_said as fast_said, install as install,
    installed as installed, sdk as sdk, sdk_env as sdk_env,
)
from forge.adapters.process_control import GROUP as GROUP
from forge.adapters.process_control import _alive as _alive
from forge.adapters.process_control import _group_alive as _group_alive
from forge.adapters.process_control import _legacy_identity as _legacy_identity
from forge.adapters.process_control import _stop as _stop
from forge.adapters.process_control import _stop_tree as _stop_tree
from forge.adapters.process_control import identity as identity
from forge.adapters.process_control import kill_driver_group as kill_driver_group
from forge.adapters.sdk_env import READY as READY
from forge.git.item_records import _item_file as _item_file
from forge.state.locks import _dropped_if_dead as _dropped_if_dead
from forge.state.locks import _one_at_a_time as _one_at_a_time
from forge.state.locks import _try_lock as _try_lock
from forge.state.locks import _unlock as _unlock
from forge.state.run_files import RECORD_REFUSAL as RECORD_REFUSAL
from forge.state.run_files import append_turn as _append
from forge.state.run_files import read_record as _json
from forge.state.run_files import write_record as _record

# Forge's own Codex hooks as Codex's hooks/list defines them, Codex's defaults for what forge sync
# leaves out included: the driver trusts a hook only when its whole definition is one of these.
# Earlier releases' commands count too: an upgrade's worker runs while the default branch, whose
# hooks Codex reads for every worktree, still holds them.
EARLIER_COMMANDS = ("sh -c 'forge hook {hook} || exit 2' || exit 2",  # v1.0.0 to v1.2.1
                    "sh -c '. \"$(git rev-parse --show-toplevel)/.forge/hooks.sh\" && "
                    "forge hook {hook} || exit 2' || exit 2")  # v1.2.2 to v1.2.8
FORGE_HOOKS = [{"eventName": event[0].lower() + event[1:], "matcher": matcher, "handlerType": "command",
                "command": command, "async": False, "statusMessage": None, "additionalContextLimit": None,
                "timeoutSec": resources.CODEX_SESSION_END_TIMEOUT if event == "SessionEnd" else 600}
               for event, (matcher, hook) in resources.HOSTS[".codex/hooks.json"].items()
               for command in (resources.hook_command(hook), *(old.format(hook=hook) for old in EARLIER_COMMANDS))]


def sdk_problem(*, reuse: bool = False) -> str:
    """Why the pinned SDK can't be used, in one sentence, or "" when it can."""
    cache = machine._repos_file().parent / "codex-sdk-check.json" if reuse else None
    return transport.sdk_problem(cache)


def settings(cfg: dict[str, Any], kind: str) -> dict[str, str]:
    """The kind's models from forge.toml, as the Codex settings its conversation starts with; a
    worker's (Build, Fix, Lite) fall back to Forge's default when forge.toml has none for Codex.

    Other than Forge's fixed quiet settings, everything else comes from Codex's own settings.
    """
    chosen = (repo.worker_models(cfg, kind.lower(), "codex") if kind in ("Build", "Fix", "Lite")
              else repo.models(cfg, kind.lower(), "codex"))
    return {OVERRIDES[key]: value for key, value in chosen.items()}


def record(checkout: Path, item: str, kind: str = "Fix") -> dict[str, Any]:
    """The item's record: its Codex processes, conversation, checkout, approval, the commit its
    last turn started from, and HEAD when a turn last ended. A cold read's (Grill) is its own."""
    saved = _json(_item_file(checkout, item, ".json", kind, create=False))
    if kind == "Grill":
        from forge.workflows import story
        _, _, notes, _ = story._paths(item, checkout)
        fields, _ = read_notes._record(resources.read(notes))
        if not story.KEY.fullmatch(item) and not (fields.get("conversation") or fields.get("session")):
            fields, _ = read_notes._record(story.show(checkout, repo.default_branch(checkout),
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


def remember(checkout: Path, item: str, saved: dict[str, Any] | None = None) -> None:
    """Keep the worker's identity in its existing committed state, before it can start work."""
    if repo.merge_open(checkout):
        return  # The local chat record is already saved. Git cannot commit a path during a merge.
    saved = record(checkout, item) if saved is None else saved
    state = repo.read_state(item, checkout) or {}
    chat = state.get("chat", {})
    if (chat.get("conversation"), (chat.get("claude") or {}).get("id")) == (
            saved.get("conversation"), (saved.get("claude") or {}).get("id")):
        return
    state["chat"] = {key: saved.get(key) for key in
                     ("conversation", "claude", "start", "head", "approval")}
    if state["chat"]["claude"]:
        state["chat"]["claude"] = {key: value for key, value in state["chat"]["claude"].items()
                                  if key != "checkout"}
    repo.commit_state(f"{item} is {state['status']}", repo.write_state(item, state, checkout),
                      top=checkout)


_CHAT_TEMP_PREFIX = "forge-chats-"


def chat_checkout(path: Path) -> bool:
    return path.name == "item" and path.parent.name.startswith(_CHAT_TEMP_PREFIX)


def _clear_complete_chat(top: Path, owner: Path, admin: Path, head: str) -> None:
    from forge import land
    from forge.workflows import run_records, task

    if (owner.parent.parent.resolve() != Path(tempfile.gettempdir()).resolve()
            or owner.resolve() == top.resolve() or (admin / "locked").exists()
            or time.time() - (owner / ".git").stat().st_mtime < 60):
        return
    lease = owner.parent / ".sync"
    if lease.exists() and (lease.is_symlink() or lease.stat().st_size or not _dropped_if_dead(lease)):
        return
    if any(Path(folder).resolve() == owner.resolve() for run in machine.entries(read_only=True)
           if (folder := run.get("checkout_root") or run.get("repo"))):
        return
    ref = repo.git("rev-parse", "--symbolic-full-name", "HEAD", cwd=owner)
    if not run_records.saved_commit(top, head) or not task._removable(owner, ref, head):
        return
    # Moving a busy checkout back can rewrite .git and restart the 60-second grace period.
    if run_records._checkout_in_use(owner):
        return
    with land.worktree_cleanup(top, ref.removeprefix("refs/heads/").partition("/")[2]) as allowed:
        if not allowed: return
        removed = task._remove_finished(top, owner, ref, head, None, restore_lock=False)
    if removed is not None and not removed.returncode:
        owner.parent.rmdir()


def clear_incomplete_chat_checkouts(top: Path) -> None:
    """Recover interrupted chat worktrees, including completed checkouts left by sync."""
    for admin in (repo._common_path(top) / "worktrees").glob("item*"):
        try:
            if admin.is_symlink():
                continue
            backlink = (admin / "gitdir").read_text(encoding="utf-8").strip()
            gitfile = admin / backlink  # Git can store relative links.
            owner = gitfile.parent
            if (gitfile.name != ".git" or not chat_checkout(owner)
                    or owner.is_symlink() or owner.parent.is_symlink()):
                continue
            with _one_at_a_time(admin.parent / ".forge-chats"):
                if (admin / "gitdir").read_text(encoding="utf-8").strip() != backlink:
                    continue
                lock = admin / "locked"
                if lock.is_file() and (lock.read_text(encoding="utf-8").strip() != "initializing"
                                       or time.time() - lock.stat().st_mtime < 60):
                    continue  # Git writes the link before HEAD while adding the worktree.
                head = repo.run("git", "rev-parse", "--verify", f"worktrees/{admin.name}/HEAD^{{commit}}",
                                cwd=top)
                if gitfile.is_symlink():
                    continue
                if gitfile.exists():
                    kind, _, target = gitfile.read_text(encoding="utf-8").strip().partition(": ")
                    if kind != "gitdir" or (owner / target).resolve() != admin.resolve():
                        continue
                if head.returncode == 0:
                    _clear_complete_chat(top, owner, admin, head.stdout.strip())
                    continue
                if owner.is_dir():
                    if any(path != gitfile for path in owner.iterdir()):
                        continue
                    gitfile.unlink(missing_ok=True)
                    owner.rmdir()
                shutil.rmtree(admin)
                owner.parent.rmdir()
        except (OSError, ValueError, subprocess.SubprocessError, repo.Refused):
            continue  # Another process may have finished removing the worktree.


def preserve_chats(top: Path) -> None:
    """Move earlier-release local bindings into their owning branches during upgrade's sync."""
    from forge.workflows import story
    threads = repo.forge_dir(top) / "threads"
    paths = sorted({path.with_suffix(".json") for path in threads.rglob("*")
                    if path.suffix in (".json", ".log")})
    if not paths:
        return
    trees = {branch: tree for branch, tree in story.worktrees(top).items()
             if branch != repo.default_branch(top)}
    refs = set(repo.git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=top).splitlines())
    with (tempfile.TemporaryDirectory(prefix=_CHAT_TEMP_PREFIX) as temporary,
          (Path(temporary) / ".sync").open("xb") as lease):
        if not _try_lock(lease):
            raise OSError("Could not protect the temporary chat checkout")

        def keep(path: Path, folder: str, item: str) -> None:
            if folder not in ("fix", "task", "read"):
                return
            saved = _json(path)
            branch = (f"story/{item}" if folder == "read" and story.KEY.fullmatch(item) else
                      f"{folder}/{item.replace('/', '-')}" if folder != "read" else "")
            if folder == "fix":
                choices = [branch, f"forge/{item}"]
                branch = next((name for name in choices if name in trees),
                              next((name for name in choices if name in refs), branch))
            recorded = saved.get("checkout") or (saved.get("claude") or {}).get("checkout")
            owner = trees.get(branch) if branch else next((tree for tree in trees.values()
                                                           if str(tree) == recorded), None)
            added = False
            recovered = None
            if owner is None and folder == "read" and not branch:
                rel = f"docs/specs/{item}.md"
                notes = f"docs/specs/{item}.read.md"
                landed_notes = story.show(top, repo.default_branch(top), notes) or ""
                binding = saved
                if not (binding.get("conversation") or (binding.get("claude") or {}).get("id")):
                    lines = resources.read(path.with_suffix(".log")).splitlines()
                    binding = json.loads(lines[-1]) if lines else saved
                fields, _ = read_notes._record(landed_notes)
                if (fields.get("conversation") or fields.get("session")) and (
                        fields.get("conversation") or None, fields.get("session") or None) == (
                        binding.get("conversation"), (binding.get("claude") or {}).get("id")):
                    return  # The landed binding already recovers this chat without an owner search.
                landed = story.show(top, repo.default_branch(top), rel)
                begun = saved.get("head") or saved.get("start")
                if not begun:
                    lines = resources.read(path.with_suffix(".log")).splitlines()
                    begun = json.loads(lines[-1]).get("start") if lines else None
                if not begun and binding.get("conversation"):
                    # Earlier-release logs omit the commit; Codex captured it when the chat began.
                    begun = run(top, item, "Grill", "", "", "read-only",
                                binding["conversation"], read=True, echo=False).get("start")
                    if not begun:
                        repo.refuse(REFUSALS["chat_origin"], item=item)
                ancestry = repo.run("git", "merge-base", "--is-ancestor", begun,
                                    repo.default_branch(top), cwd=top).returncode if begun else None
                if (fields.get("conversation") or fields.get("session")) and ancestry == 0:
                    return  # A newer landed binding supersedes this machine's old record.
                owning = set()
                if ancestry == 1:
                    owning = set(repo.git("for-each-ref", f"--contains={begun}",
                                          "--format=%(refname:short)", "refs/heads", cwd=top).splitlines())
                matches = [name for name, tree in trees.items()
                           if (tree / rel).is_file() and (name in owning or resources.read(tree / rel) != landed
                               or resources.read(tree / notes) != landed_notes)]
                matches += [name for name in sorted(refs - trees.keys())
                            if name.startswith(("fix/", "forge/", "story/", "task/"))
                            and (text := story.show(top, name, rel)) is not None and (name in owning or text != landed
                                or (story.show(top, name, notes) or "") != landed_notes)]
                if len(matches) > 1:
                    repo.refuse(REFUSALS["chat_owner"], item=item)
                branch = matches[0] if matches else ""
                owner = trees.get(branch)
                if branch in owning and not (
                        saved.get("conversation") or (saved.get("claude") or {}).get("id")):
                    branch_notes = (resources.read(owner / notes) if owner else
                                    story.show(top, branch, notes) or "")
                    if branch_notes == landed_notes and (
                            story.show(top, begun, notes) or "") == landed_notes:
                        recovered = binding
            if owner is None and branch in refs and not (owner := story.missing_worktree(top, branch)):
                owner = Path(temporary) / "item"
                repo.git("worktree", "add", "-q", str(owner), branch, cwd=top)
                added = True
            if owner is None and folder == "read" and not branch and (
                    top / "docs/specs" / f"{item}.md").is_file():
                owner = top  # A landed spec's notes travel with the upgrade fix to the default branch.
            if owner is None or not owner.is_dir():
                if owner is not None:
                    print(f"Warning: The checkout for {item}'s chat no longer exists. "
                          "Its saved chat record stays on this machine.")
                return
            try:
                kind = "Grill" if folder == "read" else "Fix"
                if folder == "read":
                    if not branch and not (owner / "docs/specs" / f"{item}.md").is_file():
                        return  # A renamed or deleted spec no longer owns this reader record.
                    checkout, _, notes, _ = story._paths(item, owner)
                    rel = notes.relative_to(checkout).as_posix()
                else:
                    rel = repo.state_path(item)
                if not (owner / rel).resolve().is_relative_to(owner.resolve()):
                    from forge.workflows import sync
                    repo.refuse(sync.REFUSALS["outside"], path=rel)
                if folder == "read":
                    fields, _ = read_notes._record(resources.read(notes))
                    if not recovered and (fields.get("conversation") or fields.get("session")):
                        return
                elif not (state := repo.read_state(item, owner)) or state.get("chat"):
                    return
                running = _json(_item_file(owner, item, ".lock", kind))
                if running and _alive(running) is not False:
                    command = "read" if kind == "Grill" else "work"
                    if not running.get("saves_chat"):  # an earlier release keeps it only here
                        repo.refuse(REFUSALS["old_run"], item=item, command=command)
                    print(f"Left {item}'s chat alone: forge {command} {item} is running and keeps it.")
                    return
                with hold(owner, item, kind):
                    saved = recovered or record(owner, item, kind)
                    if not (saved.get("conversation") or (saved.get("claude") or {}).get("id")):
                        return
                    if repo.git("status", "--porcelain", "--", rel, cwd=owner):
                        repo.refuse(REFUSALS["chat_dirty"], path=owner / rel)
                    if folder == "read":
                        reader = fields.get("reader", "").split(" ")[0]
                        if recovered or reader not in story.NAMES:
                            reader = "codex" if saved.get("conversation") else "claude"
                        chat = (saved.get("conversation") if reader == "codex" else
                                (saved.get("claude") or {}).get("id"))
                        if chat:
                            repo._work_branch(owner)
                            story.keep_reader_chat(owner, item, reader, chat)
                    else:
                        remember(owner, item)
            finally:
                if added:
                    repo.git("worktree", "remove", str(owner), cwd=top)

        for path in paths:
            folder, item = path.relative_to(threads).as_posix().removesuffix(".json").split("/", 1)
            try:
                keep(path, folder, item)
            except repo.Refused as refused:
                # Generated files are already written; the record stays in .git/forge untouched.
                what, command = ("reader", "read") if folder == "read" else ("worker", "work")
                print(f"Warning: {refused}\nThe earlier {what} conversation for {item} stays on "
                      f"this machine only; run forge {command} {item} on its own branch before "
                      "removing .git/forge to keep it.")


def archive(checkout: Path, item: str, kind: str, thread: str) -> bool:
    """Ask Codex to archive one recorded conversation through the same SDK driver as a turn."""
    return bool(run(checkout, item, kind, "", "", "read-only", thread,
                    archive_thread=True, echo=False).get("archived"))


def attach(top: Path, item: str, pr: dict[str, Any]) -> bool:
    """Attach a pull request to the item's recorded Codex conversation, if it has one."""
    match = re.fullmatch(r"https://github\.com/([^/]+)/([^/]+)/pull/\d+/?", pr["url"])
    thread = _json(_item_file(top, item, ".json", "Fix")).get("conversation")
    if match is None or not thread:
        return False
    root = repo.forge_dir(top).resolve().parent.parent
    result = run(top, item, "Fix", "", "", "read-only", thread, echo=False,
                 attach_request={"identity": ["github.com", *match.groups(), pr["number"]],
                                 "payload": {"url": pr["url"], "root": str(root),
                                             "headBranch": pr["headRefName"]}})
    return bool(result.get("attached"))


def conversation(checkout: Path, item: str, approval: str | None,
                 kind: str = "Fix") -> tuple[str | None, str]:
    """The item's conversation to continue and "", or None and why Forge starts a new one."""
    saved = record(checkout, item, kind)
    if not saved.get("conversation"):
        return None, "Forge has no record of its conversation on this machine"
    return saved["conversation"], ""


def recover(checkout: Path, item: str) -> None:
    """After a crash, once its Codex processes are stopped: a turn whose end Forge never logged
    gets an end line with the status Codex now reports, or "lost" when Codex reports none. That
    includes a turn Codex started before Forge logged its "started" line, found as a turn of the
    conversation the log hasn't got. While Codex says a turn still runs, or doesn't answer,
    refuse: two turns never run for one item."""
    turns = _item_file(checkout, item, ".log", "Fix")
    lines = resources.read(turns).splitlines()
    last = json.loads(lines[-1]) if lines else {"status": None}
    path = _item_file(checkout, item, ".json", "Fix")
    saved = record(checkout, item)
    pending = saved.get("pending") or {}
    # Older releases could leave a native round handout here after Claude finished.
    if "kind" not in pending:
        pending = None
    if "status" in last and not pending:
        return
    conversation = saved["conversation"] if "status" in last else last["conversation"]
    said = run(checkout, item, (pending or last)["kind"], "", "", "read-only", conversation,
               read=True)
    if "read" not in said:
        repo.refuse(REFUSALS["unread"], item=item, command="work", log=repo.work_log(checkout, item))
    reported = dict(said["read"])
    if "status" in last:
        logged = {(entry.get("conversation"), entry.get("turn"))
                  for entry in map(json.loads, lines)}
        unlogged = [turn for turn in reported if (conversation, turn) not in logged]
        if not unlogged:  # the crash came before Codex started the turn
            _record(path, pending=None)
            return
        last = {"conversation": conversation, "turn": unlogged[-1], "kind": pending["kind"],
                "started": None, **({"note": pending["note"]} if "note" in pending else {})}
    if reported.get(last["turn"]) == "inProgress":
        repo.refuse(REFUSALS["running"], item=item, command="work")
    status = reported.get(last["turn"]) or "lost"
    begun = pending or saved
    _append(turns, {**last, "continued": begun.get("continued"),
                    "fresh_start": begun.get("fresh_start"), "status": status,
                    "ended": repo.now(), **dict.fromkeys(TOKENS)})
    if pending:  # the turn started, so the next one's changes count from where it started
        _record(path, start=pending["start"], continued=pending["continued"],
                fresh_start=pending["fresh_start"], pending=None)
    print(f"Forge never saw the last turn end; Codex reports it {status}." if status != "lost" else
          "Forge never saw the last turn end, and Codex reports no status for it: it is logged "
          "as lost.", flush=True)


def _codex_trust(top: Path, config: Path) -> tuple[bool, str]:
    """Trusted only on an exact trusted [projects] entry for the checkout or its main checkout (each
    as given or as its real path); a missing, untrusted or unreadable entry fails closed, and a
    parent folder's entry never counts. Returns the verdict and the fix: the entry that blocks, or
    the main checkout's entry to add."""
    common = Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=top))
    keys = {str(folder) for folder in (top, common.parent)} | {os.path.realpath(f) for f in (top, common.parent)}
    try: levels = {key: project.get("trust_level") for key, project in tomllib.loads(resources.read(config)).get("projects", {}).items() if key in keys}
    except (tomllib.TOMLDecodeError, AttributeError): levels = {}
    blocking = next((key for key, level in sorted(levels.items()) if level != "trusted"), None)
    if blocking: return False, (f'set trust_level = "trusted" under [projects.{json.dumps(blocking)}] in {config}; '
                                "a parent folder's entry does not count")
    return bool(levels), ("open Codex here and trust the project, or add trust_level = \"trusted\" under "
                          f"[projects.{json.dumps(os.path.realpath(common.parent))}] in {config}, the main checkout, which "
                          "covers every worktree Forge makes; a parent folder's entry does not count")


def require_trust(top: Path) -> None:
    """Refuse unless the user's Codex config trusts the checkout or its main repo: in a project it
    doesn't trust, Codex lists and runs no project hook, Forge's own included."""
    config = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    trusted, fix = _codex_trust(top, config)
    if not trusted:
        repo.refuse(REFUSALS["untrusted"], fix=fix)


def fast_needed(top: Path, item: str, kind: str, cfg: dict[str, Any]) -> bool:
    if cfg["codex_fast"] != "needed":
        return cfg["codex_fast"] == "always"
    if kind not in ("Build", "Fix", "Lite"):
        return False
    state = repo.read_state(item, top) or {}
    if state.get("kind") == "fix" or state.get("round", 0) > 1:
        return True
    if "/" not in item:
        return False
    from forge import nextstep
    from forge.state import item_records
    from forge.workflows import plan_records, plan_scope

    # Tier selection needs current plans and scopes, not board history or GitHub inventory.
    landed = plan_records.landed_ref(top)
    listing = repo.git("ls-tree", "-r", "--name-only", landed, "--", ".factory/stories", cwd=top)
    keys = set(re.findall(r"^\.factory/stories/([^/]+)/story\.json$", listing, re.M))
    refs = repo.git("for-each-ref", "--format=%(refname)", "refs/heads/story/",
                    "refs/remotes/origin/story/", cwd=top).splitlines()
    keys.update(ref.split("/story/", 1)[1] for ref in refs)
    trees = plan_records.worktrees(top)
    key, tid = item.split("/", 1)
    scope = plan_records.cell_list(item_records.rows(item_records.sections(plan_records._plan(top, key))).get(tid, {}).get("Scope", ""))
    for key in sorted(keys):
        if plan_records.json_of(plan_records.show(top, landed, repo.state_path(key))).get("status") == "done":
            continue
        ref = plan_records.plan_ref(top, key)
        if plan_records.json_of(plan_records.show(top, ref, repo.state_path(key))).get("status") == "done":
            continue
        parts = item_records.rows(item_records.sections(plan_records._plan(top, key)))
        for tid, spec in parts.items():
            other = f"{key}/{tid}"
            if other == item:
                continue
            after = plan_scope.waits_for(other, plan_scope.after_parts(top, key, spec, parts))
            overlaps = any(plan_records._overlap(a, b) for a in scope
                           for b in plan_records.cell_list(spec.get("Scope", "")))
            if item in after or overlaps:
                waiting = nextstep._task(top, key, tid, trees, set())
                if waiting.get("status") != "merged" and (item in after or not waiting):
                    return True
    return False


def read_name(target: str) -> str:
    name = f"Read · {target}"
    if len(name) <= 60:
        return name
    prefix = name[:59]
    return (prefix.rstrip(" -") if name[59] in " -" else
            prefix.rsplit("-", 1)[0] if "-" in prefix else
            prefix.rsplit(" ", 1)[0]) + "…"


def run(checkout: Path, item: str, kind: str, name: str, prompt: str, sandbox: str,
        thread: str | None = None, fresh: str = "first turn", approval: str | None = None,
        read: bool = False, note: str | None = None, echo: bool = True,
        archive_thread: bool = False, model: str | None = None,
        effort: str | None = None, fresh_prompt: str | None = None,
        design: bool = False, attach_request: dict[str, Any] | None = None,
        round_number: int | None = None, read_result: dict[str, Any] | None = None,
        on_thread: Callable[[str], None] | None = None,
        coordinator_notes: Callable[[], list[str]] | None = None,
        same_thread: bool = False, ephemeral: bool = False,
        usage_activity: str | None = None, usage_role: str | None = None) -> dict[str, Any]:
    """Run the prompt as one turn in the checkout: on the conversation `thread` when Codex can
    resume it, else on a new one, and name the conversation `name`. A new one gets `fresh_prompt`
    when supplied. `fresh` says why it starts, and the conversation is recorded with the story's
    `approval`. With `read`, run no turn: read back each turn of `thread` with its status, returned
    as "read" ([] when Codex has no such conversation). With `attach_request`, send that attachment
    request instead of a turn.

    `kind` is Build, Lite, Fix or Grill; its models come from the checkout's forge.toml, read now.
    `sandbox` is the SDK's name for it: "full-access" or "read-only". Full-access turns route
    approval requests to Forge for acceptance; read-only turns use "never" and decline requests.
    Events go to the terminal and the item's work log.
    The item's record gets the driver's identity as soon as it starts, before Codex does, then the
    app-server's, the conversation with its checkout and approval and the turn about to start
    (pending until its "started" line is logged), the commit the turn starts from, and HEAD when
    the turn ends. The driver waits for each of the
    app-server and the conversation to be on record before it goes on. The item's turn log gets a
    "started" line when the turn starts, and an end line only when Codex reports the end. Returns
    the conversation and turn ids, and the status, final text and token usage Codex reported;
    status, text and usage are None when it reported no end.
    """
    if not (read or archive_thread or attach_request):  # every turn: work and read
        require_trust(checkout)
    config = routing.routed(checkout, repo.config(checkout, ref="HEAD" if repo.merge_open(checkout) else None))
    chosen = (repo.design_models(config, "codex") if design else None)
    options: dict[str, Any] = {}
    if not (archive_thread or attach_request):
        options.update(settings(config, kind))
        if chosen:
            options.update({OVERRIDES[key]: value for key, value in chosen.items()})
        if kind in ("Build", "Fix", "Lite"):
            options["features.multi_agent"] = True
    if model is not None:
        options["model"] = model
    if effort is not None:
        options["model_reasoning_effort"] = effort
    fast = None if read or archive_thread or attach_request else fast_needed(checkout, item, kind, config)
    request = transport.request(
        checkout, kind, name, prompt, sandbox, config=options, hooks=FORGE_HOOKS, thread=thread,
        read=read, archive=archive_thread, ephemeral=ephemeral, fast=fast, attach=attach_request,
        same_thread=same_thread, fresh_prompt=fresh_prompt,
    )
    log = repo.work_log(checkout, item)
    command = {"Grill": "read", "Ask": "ask"}.get(kind, "work")
    activity = (contextlib.nullcontext({}) if read or archive_thread or attach_request is not None
                else read_notes.record_run(checkout, item, command, read_result, family="codex",
                                     model=request["config"].get("model"),
                                     effort=request["config"].get("model_reasoning_effort"),
                                     **({"round": round_number} if round_number is not None else {})))

    def prepare(request: dict[str, Any]) -> None:
        if coordinator_notes:
            from forge.workflows import round_notes

            notes = coordinator_notes()
            for key in ("prompt", "fresh_prompt"):
                if key in request:
                    request[key] = round_notes.append(request[key], notes)

    def save_thread(conversation: str, record: Path) -> None:
        if kind in ("Build", "Fix", "Lite") and os.environ.get("FORGE_BOX_GUEST") != "1":
            remember(checkout, item, _json(record))
        if on_thread is not None:
            on_thread(conversation)

    usage_tracker = (
        run_usage.CodexTracker(checkout, item, usage_activity,
                               role=usage_role or "primary",
                               starter_name=run_usage.starter(checkout))
        if usage_activity and not (read or archive_thread or attach_request is not None) else None
    )
    return transport.turn(
        checkout, item, kind, command, log, request=request, fresh=fresh, approval=approval,
        note=note, echo=echo, activity=activity, prepare=prepare, on_thread=save_thread,
        env=machine.worker_env() if command == "work" else {**os.environ, "FORGE_WORKER": "1"},
        agent_started=machine.agent_started, listen=live_note.listen,
        record_event=repo.record_event, worker_step=repo.worker_step,
        usage_tracker=usage_tracker,
    )


def hold(checkout: Path, item: str, kind: str, *, notes: bool = False) -> contextlib.AbstractContextManager[None]:
    from forge.workflows import round_notes

    return round_notes.hold(checkout, item, kind, notes=notes)


def _take(lock: Path, me: dict[str, Any], *, notes: bool = False) -> tuple[dict[str, Any], bool | None] | None:
    from forge.workflows import round_notes

    return round_notes.acquire(lock, me, notes=notes)


def tidy(checkout: Path) -> list[str]:
    """For forge doctor, whatever the workers, since a record exists only where Codex ran: under
    each item's lock, clear what a crashed call left. An item whose lock is held is running, and
    is left alone. A line for each item stopped or left alone."""
    threads = repo.forge_dir(checkout) / "threads"
    bases = sorted({path.with_suffix("") for path in threads.rglob("*.*")})
    me = (identity(os.getpid()) or {"pid": os.getpid()}) if bases else {}
    said = []
    for base in bases:
        folder, item = base.relative_to(threads).as_posix().split("/", 1)
        command = "read" if folder == "read" else "work"
        lock = base.with_suffix(".lock")
        held = _take(lock, me)
        if held:
            said.append(f"forge {command} {item} is running as process {held[0].get('pid')}, so "
                        "doctor leaves its Codex process alone.")
            continue
        try:
            stopped, unknown = _stop_leftover(base.with_suffix(".json"))
            if stopped:
                said.append(f"Stopped the Codex processes that a crashed forge {command} {item} "
                            "left.")
            if unknown:
                said.append(f"Process {unknown}, which a crashed forge {command} {item} left, may "
                            "still be running Codex, and Forge can't read its start time and "
                            "command to be sure, so doctor leaves it alone; stop it if it runs.")
        finally:
            lock.unlink(missing_ok=True)
    return said
