"""Codex workers, Forge's side: the pinned Codex SDK in its own environment, checked and installed,
a kind's models as Codex settings, one turn run through codex_turn.py, and each item's record and
lock, so one forge work or read runs per item and no Codex process outlives it.

Forge never imports the SDK. It runs the environment's own Python to probe it and to drive a turn,
so the SDK and the Codex program it bundles (about 300 MB) stay out of Forge's own install.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from forge import machine, repo, routing, sync

if os.name == "nt":
    import msvcrt
else:
    import fcntl

# The one SDK version Forge drives. Moving it is a deliberate change that reruns the contract and
# smoke tests.
SDK_PIN = "0.171.0"
# Written last by the install, so a half-finished install never looks ready.
READY = "forge-sdk-ready"
# Loads the SDK and makes its client, which starts no server, to see it has the approval handler
# Forge replaces. Then runs its bundled Codex program with --version (a missing program, a failing
# one or a hang raises), and prints both package versions and what the program said.
PROBE = ("import importlib.metadata as m, subprocess, sys, openai_codex, openai_codex.client, "
         "codex_cli_bin; "
         "hasattr(openai_codex.client.CodexClient(), '_approval_handler') or "
         "sys.exit('the SDK client has no _approval_handler for Forge to replace'); "
         "said = subprocess.run([codex_cli_bin.bundled_codex_path(), '--version'], "
         "capture_output=True, text=True, timeout=30, check=True).stdout.split(); "
         "print(*(f'{name} {m.version(name)}' "
         "for name in ('openai-codex', 'openai-codex-cli-bin')), ' '.join(said), sep=', ')")
WANTED = f"openai-codex {SDK_PIN}, openai-codex-cli-bin {SDK_PIN}, codex-cli {SDK_PIN}"
# Both packages at the pin, and the program's output ending in it.
GOOD = re.compile(re.escape(f"openai-codex {SDK_PIN}, openai-codex-cli-bin {SDK_PIN}, ")
                  + rf"(.* )?{re.escape(SDK_PIN)}")

# The driver the SDK's Python runs for one turn, in a process group of its own, so the driver, the
# app-server it starts and whatever that starts can be stopped together.
TURN = Path(__file__).with_name("codex_turn.py")
GROUP = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
         else {"start_new_session": True})
# The Codex setting each key of a kind's [models] entry overrides. The app-server reads a dotted
# key as a path, as `codex -c` does, so it sets one setting inside [agents] and keeps the rest.
OVERRIDES = {"model": "model", "effort": "model_reasoning_effort",
             "subagents": "agents.default_subagent_model",
             "subagent_effort": "agents.default_subagent_reasoning_effort"}
QUIET = {"model_verbosity": "low", "model_reasoning_summary": "none",
         "memories.use_memories": False, "skills.bundled.enabled": False,
         "developer_instructions": "Write no progress commentary. Write only the final handoff and any question."}
# Forge's own Codex hooks as Codex's hooks/list defines them, Codex's defaults for what forge sync
# leaves out included: the driver trusts a hook only when its whole definition is one of these.
# Earlier releases' commands count too: an upgrade's worker runs while the default branch, whose
# hooks Codex reads for every worktree, still holds them.
EARLIER_COMMANDS = ("sh -c 'forge hook {hook} || exit 2' || exit 2",  # v1.0.0 to v1.2.1
                    "sh -c '. \"$(git rev-parse --show-toplevel)/.forge/hooks.sh\" && "
                    "forge hook {hook} || exit 2' || exit 2")  # v1.2.2 to v1.2.8
FORGE_HOOKS = [{"eventName": event[0].lower() + event[1:], "matcher": matcher, "handlerType": "command",
                "command": command, "async": False, "statusMessage": None, "additionalContextLimit": None,
                "timeoutSec": sync.CODEX_SESSION_END_TIMEOUT if event == "SessionEnd" else 600}
               for event, (matcher, hook) in sync.HOSTS[".codex/hooks.json"].items()
               for command in (sync.command(hook), *(old.format(hook=hook) for old in EARLIER_COMMANDS))]

REFUSALS = {
    "chat_owner": ("More than one worktree holds docs/specs/{item}.md, so sync can't tell which "
                   "branch owns its earlier reader chat.", ""),
    "chat_origin": ("Codex has no starting commit for the earlier reader chat of "
                    "docs/specs/{item}.md, so sync can't tell which branch owns it.", ""),
    "chat_dirty": ("The chat record at {path} has uncommitted changes, so sync left it alone.",
                   "commit or undo those changes, then forge sync"),
    "install": ("uv {step} failed while installing the Codex SDK: {said}", "forge doctor --fix"),
    "untrusted": ("Codex doesn't trust this project, so it would skip Forge's hooks; Forge starts "
                  "no Codex turn here.", "{fix}"),
    # One line: the review in Codex's /hooks is the next step, so the refusal has no Next line.
    "hook": ("Codex doesn't trust the project's {hook} in {path} and it isn't Forge's, so Forge "
             "started no Codex turn; review it in Codex's /hooks, then run forge {command} {item} "
             "again.", ""),
    "handler": ("Forge couldn't put in its handler that declines every Codex request, so it "
                "started no conversation.", "forge doctor --fix"),
    "start": ("Codex didn't start within two minutes, so Forge stopped it; its log is {log}.",
              "forge {command} {item}"),
    "driver": ("Forge can't read the start time and command of its Codex driver, process {pid}, "
               "so it stopped the driver before any conversation.", "forge {command} {item}"),
    "server": ("Forge can't read the start time and command of the Codex app-server, process "
               "{pid}, so it stopped Codex before any conversation.", "forge {command} {item}"),
    "old_run": ("forge {command} {item} is running on an earlier Forge release, which doesn't save "
                "its own chat, so sync can't move that chat yet.",
                "let forge {command} {item} finish, then forge sync"),
    "busy": ("forge {command} {item} is already running as process {pid}, and only one runs per "
             "item; wait for it to finish.", "forge {command} {item}"),
    "unknown": ("Forge can't read the start time and command of process {pid}, so it can't tell "
                "who holds {lock}; it counts it as held.",
                "delete {lock} once no forge {command} runs on {item}"),
    "leftover": ("Process {pid}, which an earlier forge {command} {item} left, may still be "
                 "running Codex, and Forge can't read its start time and command to be sure, so "
                 "it counts it as running.", "stop process {pid} if it runs, then forge {command} "
                 "{item}"),
    "running": ("Codex says the last turn of {item} is still running, so Forge starts no second "
                "one.", "wait for it to end in the Codex app, then forge {command} {item}"),
    "unread": ("Codex didn't say how the last turn of {item} ended, so Forge starts no second one; "
               "its log is {log}.", "forge {command} {item}"),
    "record": ("Forge couldn't update {record} because another program kept it open.",
               "close whatever reads {record}, then run the command again"),
}
# The token counts an end line carries, blank when Codex reports none.
TOKENS = ("input_tokens", "cached_input_tokens", "output_tokens")


def sdk_env() -> Path:
    """The SDK's environment, with the user's other app data. XDG_DATA_HOME moves it."""
    data = (os.environ.get("XDG_DATA_HOME") or os.environ.get("LOCALAPPDATA")
            or Path.home() / ".local" / "share")
    return Path(data) / "forge" / "codex-sdk" / f"openai-codex-{SDK_PIN}"


def _python(env: Path) -> Path:
    return env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def sdk_problem(*, reuse: bool = False) -> str:
    """Why the pinned SDK can't be used, in one sentence, or "" when it can."""
    env = sdk_env()
    if not installed():
        return f"The Codex SDK {SDK_PIN} isn't installed in {env}."
    if reuse:
        cache = machine._repos_file().parent / "codex-sdk-check.json"
        cache.parent.mkdir(parents=True, exist_ok=True)
        with _one_at_a_time(cache):
            marker = env / READY
            try:
                stamp = marker.stat().st_mtime_ns
            except FileNotFoundError:
                return sdk_problem()
            key = [str(marker.resolve()), stamp]
            saved = _json(cache)
            if saved.get("marker") == key and isinstance(saved.get("problem"), str):
                return saved["problem"]
            problem = sdk_problem()
            _record(cache, marker=key, problem=problem)
            return problem
    done = repo.run(str(_python(env)), "-c", PROBE)
    said = (done.stdout.strip() or done.stderr.strip()
            or f"it exited with status {done.returncode} without output").splitlines()[-1]
    if done.returncode or not GOOD.fullmatch(said):
        return f"The Codex SDK in {env} should be {WANTED}, but its Python says: {said}"
    return ""


def install() -> None:
    """Install the pinned SDK with uv into a fresh environment; the ready marker goes in last."""
    env = sdk_env()
    print(f"Installing the Codex SDK {SDK_PIN} into {env} with uv (about 300 MB).", flush=True)
    (env / READY).unlink(missing_ok=True)
    shutil.rmtree(env, ignore_errors=True)
    env.parent.mkdir(parents=True, exist_ok=True)
    for step in (["venv", "--python", "3.11", str(env)],
                 ["pip", "install", "--python", str(_python(env)), f"openai-codex=={SDK_PIN}"]):
        done = repo.run("uv", *step)
        if done.returncode:
            repo.refuse(REFUSALS["install"], step=step[0],
                        said=(done.stderr or done.stdout or f"exit code {done.returncode}").strip())
    (env / READY).write_text(SDK_PIN + "\n", encoding="utf-8")
    print(f"Installed the Codex SDK {SDK_PIN} in {env}.")


def settings(cfg: dict[str, Any], kind: str) -> dict[str, str]:
    """The kind's models from forge.toml, as the Codex settings its conversation starts with; a
    worker's (Build, Fix, Lite) fall back to Forge's default when forge.toml has none for Codex.

    Other than Forge's fixed quiet settings, everything else comes from Codex's own settings.
    """
    chosen = (repo.worker_models(cfg, kind.lower(), "codex") if kind in ("Build", "Fix", "Lite")
              else repo.models(cfg, kind.lower(), "codex"))
    return {OVERRIDES[key]: value for key, value in chosen.items()}


def installed() -> bool:
    """Whether the pinned SDK, which is how Forge runs Codex, is installed."""
    return _python(sdk_env()).is_file() and sync.read(sdk_env() / READY).strip() == SDK_PIN


def record(checkout: Path, item: str, kind: str = "Fix") -> dict[str, Any]:
    """The item's record: its Codex processes, conversation, checkout, approval, the commit its
    last turn started from, and HEAD when a turn last ended. A cold read's (Grill) is its own."""
    saved = _json(_item_file(checkout, item, ".json", kind))
    if kind == "Grill":
        from forge import story
        _, _, notes, _ = story._paths(item, checkout)
        fields, _ = story._record(sync.read(notes))
        if not story.KEY.fullmatch(item) and not (fields.get("conversation") or fields.get("session")):
            fields, _ = story._record(story.show(checkout, repo.default_branch(checkout),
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
                                  sync.read(repo.work_log(checkout, item)), re.M)
            if launches:
                saved["claude" if launches[-1].startswith("Codex ") else "conversation"] = None
    if not (saved.get("native") or saved.get("pending")) and not (
            saved.get("conversation") or (saved.get("claude") or {}).get("id")) and not (
            chat.get("conversation") or (chat.get("claude") or {}).get("id")):
        lines = sync.read(_item_file(checkout, item, ".log", kind)).splitlines()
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


def preserve_chats(top: Path) -> None:
    """Move earlier-release local bindings into their owning branches during upgrade's sync."""
    from forge import story
    threads = repo.forge_dir(top) / "threads"
    paths = sorted({path.with_suffix(".json") for path in threads.rglob("*")
                    if path.suffix in (".json", ".log")})
    if not paths:
        return
    trees = {branch: tree for branch, tree in story.worktrees(top).items()
             if branch != repo.default_branch(top)}
    refs = set(repo.git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=top).splitlines())
    with tempfile.TemporaryDirectory(prefix="forge-chats-") as temporary:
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
                    lines = sync.read(path.with_suffix(".log")).splitlines()
                    binding = json.loads(lines[-1]) if lines else saved
                fields, _ = story._record(landed_notes)
                if (fields.get("conversation") or fields.get("session")) and (
                        fields.get("conversation") or None, fields.get("session") or None) == (
                        binding.get("conversation"), (binding.get("claude") or {}).get("id")):
                    return  # The landed binding already recovers this chat without an owner search.
                landed = story.show(top, repo.default_branch(top), rel)
                begun = saved.get("head") or saved.get("start")
                if not begun:
                    lines = sync.read(path.with_suffix(".log")).splitlines()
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
                           if (tree / rel).is_file() and (name in owning or sync.read(tree / rel) != landed
                               or sync.read(tree / notes) != landed_notes)]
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
                    branch_notes = (sync.read(owner / notes) if owner else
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
                    repo.refuse(sync.REFUSALS["outside"], path=rel)
                if folder == "read":
                    fields, _ = story._record(sync.read(notes))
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
    lines = sync.read(turns).splitlines()
    last = json.loads(lines[-1]) if lines else {"status": None}
    path = _item_file(checkout, item, ".json", "Fix")
    saved = record(checkout, item)
    pending = saved.get("pending")  # a turn about to start, until its "started" line is logged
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


def require_trust(top: Path) -> None:
    """Refuse unless the user's Codex config trusts the checkout or its main repo: in a project it
    doesn't trust, Codex lists and runs no project hook, Forge's own included."""
    from forge import doctor  # doctor imports codex
    config = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    trusted, fix = doctor._codex_trust(top, config)  # pyright: ignore[reportPrivateUsage]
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
    from forge import nextstep, story, task

    # Tier selection needs current plans and scopes, not board history or GitHub inventory.
    landed = story.landed_ref(top)
    listing = repo.git("ls-tree", "-r", "--name-only", landed, "--", ".factory/stories", cwd=top)
    keys = set(re.findall(r"^\.factory/stories/([^/]+)/story\.json$", listing, re.M))
    refs = repo.git("for-each-ref", "--format=%(refname)", "refs/heads/story/",
                    "refs/remotes/origin/story/", cwd=top).splitlines()
    keys.update(ref.split("/story/", 1)[1] for ref in refs)
    trees = story.worktrees(top)
    key, tid = item.split("/", 1)
    scope = task.cell_list(task.rows(task.sections(story._plan(top, key))).get(tid, {}).get("Scope", ""))
    for key in sorted(keys):
        if story.json_of(story.show(top, landed, repo.state_path(key))).get("status") == "done":
            continue
        ref = story.plan_ref(top, key)
        if story.json_of(story.show(top, ref, repo.state_path(key))).get("status") == "done":
            continue
        for tid, spec in task.rows(task.sections(story._plan(top, key))).items():
            other = f"{key}/{tid}"
            if other == item:
                continue
            after = [dep if "/" in dep else f"{key}/{dep}"
                     for dep in task.cell_list(spec.get("After", ""))]
            overlaps = any(task._overlap(a, b) for a in scope
                           for b in task.cell_list(spec.get("Scope", "")))
            if item in after or overlaps:
                waiting = nextstep._task(top, key, tid, trees, set())
                if waiting.get("status") != "merged" and (item in after or not waiting):
                    return True
    return False


def fast_said(selection: dict[str, Any]) -> str:
    """Say which speed Forge requested, without claiming Codex confirmed it."""
    if not selection.get("fast_wanted"):
        return "Codex speed: normal requested for this turn."
    if selection.get("tier", "default") != "default":
        return "Codex Fast: requested for this turn."
    return (f"Codex Fast: wanted, but {selection['model']} doesn't offer it, so this turn requests "
            "normal speed.")


def run(checkout: Path, item: str, kind: str, name: str, prompt: str, sandbox: str,
        thread: str | None = None, fresh: str = "first turn", approval: str | None = None,
        read: bool = False, note: str | None = None, echo: bool = True,
        archive_thread: bool = False, model: str | None = None,
        effort: str | None = None, fresh_prompt: str | None = None,
        design: bool = False, attach_request: dict[str, Any] | None = None,
        round_number: int | None = None,
        on_thread: Callable[[str], None] | None = None) -> dict[str, Any]:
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
    root = Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir",
                         cwd=checkout)).resolve().parent
    config = routing.routed(checkout, repo.config(checkout))
    chosen = (repo.design_models(config, "codex") if design else None)
    request = {"cwd": str(checkout), "root": str(root), "name": name, "prompt": prompt, "sandbox": sandbox,
               "config": ({} if archive_thread or attach_request else
                          {**settings(config, kind),
                           **{OVERRIDES[key]: value for key, value in chosen.items()}} if chosen else
                          settings(config, kind)),
               "thread": thread, "read": read, "archive": archive_thread, "kind": kind,
               "hooks": FORGE_HOOKS}
    if not (read or archive_thread or attach_request):
        request["fast"] = fast_needed(checkout, item, kind, config)
    if kind in ("Build", "Fix", "Lite") and not (archive_thread or attach_request):
        request["config"]["features.multi_agent"] = True
    if attach_request is not None:
        request.update(attach=True, **attach_request)
    if fresh_prompt is not None:
        request["fresh_prompt"] = fresh_prompt
    if model is not None:
        request["config"]["model"] = model
    if effort is not None:
        request["config"]["model_reasoning_effort"] = effort
    request["config"].update(QUIET)
    log = repo.work_log(checkout, item)
    record, turns = (_item_file(checkout, item, suffix, kind) for suffix in (".json", ".log"))
    command = {"Grill": "read", "Ask": "ask"}.get(kind, "work")
    started: dict[str, Any] = {}
    continued: dict[str, Any] = {}
    result: dict[str, Any] = {"conversation": None, "turn": None, "status": None, "text": None,
                              "usage": None}
    refused, server, untrusted = "", None, {}
    before_selection = []
    selected = read or archive_thread or attach_request is not None
    # Codex writes any Unicode, and whoever reads this (a console, an agent, a test) reads UTF-8.
    # A Windows pipe's legacy code page would print the names' "·" as a byte UTF-8 can't read.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    activity = (contextlib.nullcontext({}) if read or archive_thread or attach_request is not None
                else repo.record_run(checkout, item, command, family="codex",
                                     model=request["config"].get("model"),
                                     effort=request["config"].get("model_reasoning_effort"),
                                     **({"round": round_number} if round_number is not None else {})))
    with activity as ran, \
            log.open("a", encoding="utf-8", buffering=1) as out, subprocess.Popen(
            [str(_python(sdk_env())), str(TURN)], cwd=checkout, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace", env=(machine.worker_env() if command == "work" else
                                   {**os.environ, "FORGE_WORKER": "1"}), **GROUP) as driver:
        machine.agent_started(driver.pid, log)
        out.write(f"--- forge {command} {item} at {repo.now()}\n")
        started_by: dict[str, Any] | None = None

        def recorded() -> None:
            """Tell the driver the id it sent is on record, so it goes on."""
            with contextlib.suppress(OSError):  # a driver that has gone waits for nothing
                driver.stdin.write("recorded\n")
                driver.stdin.flush()
        try:
            for line in driver.stdout:
                try:
                    said = json.loads(line)
                except ValueError:
                    said = None
                if not isinstance(said, dict):  # the driver's own output, such as a traceback
                    text = line.rstrip("\n")
                elif "driver" in said:
                    # The driver on record before it hears the request, so its group can always be
                    # stopped. Read once it says it runs: a macOS framework Python starts itself
                    # again under another command first, and the first one would match nothing.
                    started_by = identity(driver.pid)
                    if "command" not in (started_by or {}):
                        driver.kill()  # it hasn't read the request, so it has started nothing yet
                        refused = "driver"
                        break
                    _record(record, driver=started_by, app_server=None)
                    # One line, and stdin stays open: the driver ends its group once Forge's closes.
                    driver.stdin.write(json.dumps(request) + "\n")
                    driver.stdin.flush()
                    text = ""
                elif "pid" in said:
                    server = said["pid"]
                    found = identity(server)
                    if "command" not in (found or {}):  # nothing to stop it by after a crash
                        _stop(started_by, group=True)  # the group has the app-server too
                        refused = "server"
                        break
                    _record(record, app_server=found)
                    recorded()
                    text = f"Codex app-server: process {server}"
                elif "refused" in said:
                    refused, text, untrusted = said["refused"], "", said
                elif control := next((key for key in ("read", "archived", "attached") if key in said), None):
                    result[control], text = said[control], ""
                    if control == "read":
                        result["start"] = said.get("start")
                elif "attachment_failed" in said:
                    text = f"Could not attach the pull request to the Codex chat: {said['attachment_failed']}"
                elif "project" in said:
                    text = f"project={said['project']}"
                elif "project_skipped" in said:
                    text = f"project_skipped={said['project_skipped']}"
                elif "fresh" in said:  # Codex couldn't resume the conversation
                    fresh, text = said["fresh"], ""
                elif "selection" in said:
                    if ran.get("run_id"):
                        repo.record_progress(checkout, item, ran["run_id"],
                                             model=said["selection"]["model"],
                                             effort=said["selection"]["effort"])
                        ran.update(model=said["selection"]["model"], effort=said["selection"]["effort"])
                    text = "\n".join(filter(None, [fast_said(said["selection"]),
                                                  *before_selection]))
                    before_selection.clear()
                    selected = True
                elif "speed" in said:
                    started.update(said["speed"])
                    repo.record_event(checkout, item, "codex speed", run_id=ran.get("run_id"),
                                      **said["speed"])
                    text = ""
                elif "thread" in said:
                    result["conversation"] = said["thread"]
                    continued = {"continued": said["continued"],
                                 "fresh_start": None if said["continued"] else fresh}
                    # Codex may start the turn before Forge logs it, so a crash between the two
                    # leaves this for recover() to find the turn by. The turn starts from HEAD now,
                    # before Codex can commit anything. A new conversation drops the old one's
                    # ending HEAD, which a rewritten history may no longer hold.
                    begun = repo.git("rev-parse", "HEAD", cwd=checkout)
                    ended = {} if said["continued"] else {"head": None}
                    pending = {"kind": kind, "start": begun, **continued,
                               **({"note": note} if note is not None else {})}
                    _record(record, conversation=said["thread"], checkout=str(checkout),
                            approval=approval, pending=pending, **ended,
                            **({"start": begun} if not said["continued"] else {}))
                    if kind in ("Build", "Fix", "Lite") and os.environ.get("FORGE_BOX_GUEST") != "1":
                        remember(checkout, item, _json(record))
                    if on_thread is not None:
                        on_thread(said["thread"])
                    recorded()
                    text = f'Codex conversation "{name}": {said["thread"]}'
                    if not said["continued"] and fresh != "first turn":
                        text = f"Starting a new Codex conversation, because {fresh}.\n{text}"
                elif "turn" in said:
                    result["turn"] = said["turn"]
                    started = {"conversation": result["conversation"], "turn": said["turn"],
                               "kind": kind, "started": repo.now(),
                               **{key: said[key] for key in ("model", "fast_wanted", "requested_tier", "tier")},
                               **({"note": note} if note is not None else {})}
                    _append(turns, started)
                    _record(record, start=begun, pending=None, **continued)
                    text = ""
                elif "retry" in said:  # Codex was at capacity: the driver sends the turn again
                    _record(record, pending=pending)
                    recorded()
                    if ran.get("run_id"):
                        repo.record_progress(checkout, item, ran["run_id"], retry_at=(
                            datetime.fromisoformat(repo.now()) + timedelta(seconds=said["retry"])).isoformat())
                    text = (f"Codex is at capacity, so Forge tries the turn again in "
                            f"{said['retry']:g} seconds (attempt {said['attempt']} of {said['of']}).")
                elif "declined" in said:
                    text = f"Declined Codex's request {said['declined']}"
                elif "accepted" in said:
                    text = f"Accepted Codex's request {said['accepted']}"
                elif "status" in said:
                    usage = said.get("usage") or {}
                    result.update(status=said["status"], text=said.get("text"), usage={
                        "input_tokens": usage.get("inputTokens"),
                        "cached_input_tokens": usage.get("cachedInputTokens"),
                        "output_tokens": usage.get("outputTokens")})
                    ran.update(chat=result["conversation"])
                    for key, count in {**result["usage"], "reasoning_output_tokens":
                                       usage.get("reasoningOutputTokens")}.items():
                        ran[key] = ((ran.get(key) or 0) + count if isinstance(count, int)
                                    else ran.get(key))
                    _append(turns, {**started, **continued, "status": said["status"],
                                    "ended": repo.now(), **result["usage"]})
                    _record(record, head=repo.git("rev-parse", "HEAD", cwd=checkout))
                    text = f"Codex ended the turn: {said['status']}"
                    text += f" ({said['error']})" if said.get("error") else ""
                else:
                    if said.get("event") in ("item/started", "item/completed") and ran.get("run_id"):
                        tool = (said.get("params") or {}).get("item") or {}
                        if tool.get("type") in ("commandExecution", "fileChange", "webSearch", "mcpToolCall",
                                                "dynamicToolCall", "collabAgentToolCall", "imageView",
                                                "imageGeneration", "sleep", "subAgentActivity",
                                                "enteredReviewMode", "exitedReviewMode", "contextCompaction"):
                            inputs = tool if tool["type"] != "fileChange" else {
                                "path": ", ".join(c.get("path", "") for c in tool.get("changes", []))}
                            tool_name = ".".join(str(v) for v in (tool.get("server") or tool.get("namespace"), tool.get("tool")) if v)
                            repo.record_progress(checkout, item, ran["run_id"],
                                                 step=repo.worker_step(tool_name or tool["type"], inputs))
                    text = _event(said)
                if text:
                    if not selected:
                        before_selection.append(text)
                        continue
                    if echo:
                        print(text, flush=True)
                    out.write(text + "\n")
        finally:  # on an error or Ctrl-C too: the driver ends its group once stdin closes
            for text in before_selection:
                if echo:
                    print(text, flush=True)
                out.write(text + "\n")
            with contextlib.suppress(OSError):  # a driver that has gone already can't be told
                driver.stdin.close()
            driver.stdout.close()
            try:
                driver.wait(timeout=5)
            except subprocess.TimeoutExpired:  # it can't act (stopped, say): end its group here
                _stop_leftover(record)
                driver.kill()  # not on record yet, it has started nothing
                driver.wait()
            if os.name != "nt":
                # The group is Forge's own, and outlives its leader while anything runs in it, so
                # this reaches an app-server the record can't name (a start time or command read
                # wrong under load) after a driver that died without ending it.
                stuck = False
                with contextlib.suppress(OSError):
                    os.killpg(driver.pid, signal.SIGKILL)
                    for _ in range(300):  # SIGKILL only asks: wait until the group has no member
                        os.killpg(driver.pid, 0)  # raises once none is left
                        time.sleep(0.1)
                    stuck = True  # thirty seconds on, a member still runs: don't claim it ended
                if stuck:
                    repo.refuse(REFUSALS["leftover"], pid=driver.pid, item=item, command=command)
            ran["outcome"] = result.get("status") or "failed"
    if refused:
        repo.refuse(REFUSALS[refused], log=log, item=item, command=command,
                    pid=driver.pid if refused == "driver" else server,
                    hook=untrusted.get("hook"), path=untrusted.get("path"))
    return result


def _event(said: dict[str, Any]) -> str:
    """The readable line of a finished item: a message, a command or changed files; else ""."""
    if said.get("event") != "item/completed":
        return ""
    item = (said.get("params") or {}).get("item") or {}
    if item.get("type") == "agentMessage":
        return item.get("text", "")
    if item.get("type") == "commandExecution":
        # The output as a whole once the command ends (its deltas are dropped): the last 40 lines,
        # enough to show why a test failed.
        output = (item.get("aggregatedOutput") or "").rstrip("\n").splitlines()
        cut = [f"(… {len(output) - 40} earlier lines in Codex's own log)"] if len(output) > 40 else []
        return "\n".join([f"$ {item.get('command')} ({item.get('status')})", *cut, *output[-40:]])
    if item.get("type") == "fileChange":
        paths = ", ".join(change.get("path", "") for change in item.get("changes") or [])
        return f"Changed {paths} ({item.get('status')})"
    return ""


def _append(path: Path, line: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(line) + "\n")


def _item_file(checkout: Path, item: str, suffix: str, kind: str) -> Path:
    """The item's record (.json), lock (.lock) or turn log (.log), in git's folder that every
    worktree shares: threads/task/<STORY>/<TASK>, threads/fix/<name>, threads/read/<item>."""
    # A cold read's item is its story key or spec slug, so reads get their own folder: a spec and
    # a fix of one name never share a conversation.
    folder = {"Grill": "read", "Ask": "ask"}.get(kind) or ("task" if "/" in item else "fix")
    path = repo.forge_dir(checkout) / "threads" / folder / f"{item}{suffix}"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _json(path: Path) -> dict[str, Any]:
    """A record or lock, or {} when it is missing or unreadable."""
    try:
        data = json.loads(sync.read(path) or "{}")
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _record(path: Path, **fields: Any) -> None:
    """Add fields to the item's record through a temporary file and a rename, so it stays whole."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**_json(path), **fields}, indent=2) + "\n", encoding="utf-8")
    for wait in (0.05,) * 40 + (0,):  # Windows refuses the rename while a reader has the file open
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if not wait:  # nothing unwritten counts as recorded: refuse, and let the caller clean up
                tmp.unlink(missing_ok=True)
                repo.refuse(REFUSALS["record"], record=path)
            time.sleep(wait)


def identity(pid: int) -> dict[str, Any] | None:
    """A running process by its id, start time and command, so a reused id never passes for it.

    None when no process has the id. Only the id when Forge can't read the rest: that matches no
    record, and its owner counts as running.
    """
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD,
                                                        wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None if ctypes.get_last_error() == 87 else {"pid": pid}  # invalid process id
        try:
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                            ctypes.byref(kernel), ctypes.byref(user)):
                return {"pid": pid}
            if exited.dwLowDateTime or exited.dwHighDateTime:
                return None
            path = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(path))
            if not kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)) or not path.value:
                return {"pid": pid}
            started = str((created.dwHighDateTime << 32) | created.dwLowDateTime)
            return {"pid": pid, "started": started, "command": path.value}
        finally:
            kernel32.CloseHandle(handle)
    done = repo.run("env", "TZ=UTC", "LC_ALL=C", "LANG=C", "ps", "-ww", "-o",
                    "stat=,lstart=,command=", "-p", str(pid))  # -ww: whole command
    gone = done.returncode == 1 and not (done.stdout + done.stderr).strip()
    fields = done.stdout.split(None, 1)
    if not done.returncode and fields and fields[0].startswith("Z"):
        return None
    *start, command = (fields[1] if len(fields) > 1 else "").split(None, 5) or [""]
    started = " ".join(start)
    if gone:
        return None
    if done.returncode or not started.strip() or not command.strip():
        return {"pid": pid}
    return {"pid": pid, "started": "UTC " + started.strip(), "command": command.strip()}


def _legacy_identity(recorded: dict[str, Any]) -> bool:
    # Older POSIX text has no timezone: it cannot prove a PID was reused or is safe to signal.
    started = str(recorded.get("started", ""))
    return os.name != "nt" and len(started.split()) == 5


def _alive(recorded: dict[str, Any]) -> bool | None:
    """Whether the recorded process still runs: False once its id is free or another process has
    it, None when Forge can't tell, which counts as running. It goes by id and start time: a
    program that starts itself again (`env`, a macOS framework Python) keeps both but changes its
    command, so a record made right after it started must still match once it runs."""
    pid = recorded.get("pid")
    now = identity(pid) if isinstance(pid, int) else {}
    if now is not None and ("command" not in now or _legacy_identity(recorded)):
        return None
    return now is not None and now["started"] == recorded.get("started")


def _stop_leftover(record: Path) -> tuple[bool, int | None]:
    """Stop what the item's last call left running: its driver's whole process group when the
    driver still runs as recorded, and its app-server when that does. Returns whether it stopped
    any, and the id of one Forge can't confirm has gone, which counts as running and stays on
    record."""
    saved = _json(record)
    stopped, unknown = False, None
    # By id and start time only: under load ps can read a just-started app-server's program name
    # alone, so the command on record needn't name Codex.
    for key, group in (("driver", True), ("app_server", False)):
        recorded = saved.get(key) or {}
        if not recorded:
            continue
        alive = _alive(recorded)
        if alive:
            _stop(recorded, group)
            stopped, alive = True, _alive(recorded)
        if alive is not False:
            unknown = recorded["pid"]
    return stopped, unknown


def _group_alive(pid: int) -> bool | None:
    """A group is ended only when every non-zombie member has ended, not just its leader."""
    listed = repo.run("ps", "-axo", "pgid=,stat=")
    if listed.returncode:
        return None
    return any(int(fields[0]) == pid and not fields[1].startswith("Z")
               for line in listed.stdout.splitlines() if len(fields := line.split()) == 2)


def _stop_tree(recorded: dict[str, Any]) -> bool:
    """Stop an ungrouped run without signalling the terminal's shared process group."""
    targets = {recorded["pid"]: recorded}
    frozen = []
    try:
        deadline = time.monotonic() + 5
        while True:
            for pid, process in targets.items():
                if pid not in frozen:
                    live = _alive(process)
                    if live is None:
                        return False
                    if live:
                        os.kill(pid, signal.SIGSTOP)
                        frozen.append(pid)
            listed = repo.run("env", "TZ=UTC", "LC_ALL=C", "LANG=C", "ps", "-axo",
                              "pid=,ppid=,lstart=,stat=")
            if listed.returncode:
                return False
            rows = [parts for line in listed.stdout.splitlines()
                    if len(parts := line.split()) == 8 and not parts[7].startswith("Z")]
            parents = {int(parts[0]) for parts in rows if int(parts[0]) in targets
                       and "UTC " + " ".join(parts[2:7]) == targets[int(parts[0])].get("started")}
            children = [parts for parts in rows if int(parts[1]) in parents and int(parts[0]) not in targets]
            if not children:
                break
            if time.monotonic() > deadline:
                return False
            for parts in children:
                targets[int(parts[0])] = {"pid": int(parts[0]), "started": "UTC " + " ".join(parts[2:7])}
        # Keep identities after parents exit and their descendants are reparented.
        # Kill while frozen: a termination handler must not fork an untracked child.
        for pid, process in reversed(list(targets.items())):
            if _alive(process) is True:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
        for _ in range(50):
            listed = repo.run("ps", "-axo", "pid=,stat=")
            if listed.returncode:
                return False
            live = {int(parts[0]) for line in listed.stdout.splitlines()
                    if len(parts := line.split()) == 2 and not parts[1].startswith("Z")}
            if all(pid not in live or _alive(process) is False for pid, process in targets.items()):
                return True
            time.sleep(0.1)
        return False
    except OSError:
        return False
    finally:
        for pid in frozen:
            if _alive(targets[pid]) is True:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGCONT)


def _stop(recorded: dict[str, Any], group: bool) -> bool:
    """Stop a process, with its process group when `group`, and wait until it has gone: SIGTERM,
    then SIGKILL five seconds on. On Windows taskkill ends it and everything it started."""
    pid = recorded["pid"]
    if os.name != "nt":
        try:
            group = group and os.getpgid(pid) == pid
        except ProcessLookupError:
            pass  # A dedicated group can outlive its leader.
        except OSError:
            return False
        if not group:
            return _stop_tree(recorded)
    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        with contextlib.suppress(OSError):  # it may have ended on its own meanwhile
            if os.name == "nt":
                repo.run("taskkill", "/T", "/F", "/PID", str(pid))
            elif group:
                os.killpg(pid, sig)
                os.killpg(pid, signal.SIGCONT)  # a stopped member acts on it too
            else:
                os.kill(pid, sig)
        for _ in range(50):
            if (_group_alive(pid) if group and os.name != "nt" else _alive(recorded)) is False:
                return True
            time.sleep(0.1)
    return False


@contextlib.contextmanager
def hold(checkout: Path, item: str, kind: str) -> Iterator[None]:
    """One forge work, or cold read, per item: take the item's lock, which holds this process's
    identity, stop the Codex processes an earlier call left, and on the way out stop this call's
    if any still run and give the lock back. A lock whose owner is gone is cleared; a live one
    refuses."""
    lock, record = (_item_file(checkout, item, suffix, kind) for suffix in (".lock", ".json"))
    command = "read" if kind == "Grill" else "work"
    # This release's runs commit their own chat to their branch, so sync can leave them be.
    held = _take(lock, {**(identity(os.getpid()) or {"pid": os.getpid()}), "saves_chat": True})
    if held:
        owner, alive = held
        repo.refuse(REFUSALS["busy" if alive else "unknown"], pid=owner.get("pid"), lock=lock,
                    item=item, command=command)
    try:
        _, unknown = _stop_leftover(record)
        if unknown:  # its record stays, so a later call can still stop it
            repo.refuse(REFUSALS["leftover"], pid=unknown, item=item, command=command)
        yield
    finally:
        _stop_leftover(record)
        lock.unlink(missing_ok=True)


def _take(lock: Path, me: dict[str, Any]) -> tuple[dict[str, Any], bool | None] | None:
    """Take the lock for `me` by an exclusive create, clearing a stale one first. None once taken;
    else the owner keeping it, and True, or None when Forge can't tell, which counts as running."""
    from forge import native

    with _one_at_a_time(lock):
        if lock.exists():
            owner = _json(lock)
            alive = native.lock_alive(lock)
            if alive is not False:
                return owner, alive
            lock.unlink(missing_ok=True)
        if "command" not in me:  # a lock no one else could check would pass for a stale one
            return me, None
        with lock.open("x", encoding="utf-8") as out:  # created only if it isn't there
            json.dump(me, out)
        return None


@contextlib.contextmanager
def _one_at_a_time(lock: Path) -> Iterator[None]:
    """Hold the lock's guard file while a call checks, clears or takes the lock, so two calls that
    find one stale lock never both clear it, and one clears another's new lock. The system lets
    go of the guard when its holder ends, however it ends, so it is never stale itself."""
    with lock.with_suffix(".guard").open("ab") as guard:
        if os.name != "nt":
            fcntl.flock(guard, fcntl.LOCK_EX)
            yield
            return
        guard.seek(0)
        while True:  # LK_LOCK gives up after ten seconds
            try:
                msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
                break
            except OSError:
                pass
        try:
            yield
        finally:
            guard.seek(0)
            msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)


@contextlib.contextmanager
def in_line(folder: Path, waiting: Callable[[int], str]) -> Iterator[None]:
    """Wait for this call's turn in `folder`'s line, first come, first served, then hold the turn
    while the body runs. Each place is a numbered ticket file its holder keeps locked; the system
    lets go of a dead holder's lock, and the next call that looks drops its ticket. Prints
    `waiting(places ahead)` when the wait starts and each time that number changes."""
    folder.mkdir(parents=True, exist_ok=True)
    with _one_at_a_time(folder / "line"):
        tickets = sorted(folder.glob("*.ticket"))
        mine = folder / f"{int(tickets[-1].stem) + 1 if tickets else 1:012d}.ticket"
        handle = mine.open("ab")
        _try_lock(handle)  # a new number, so no one else holds it
    try:
        said = 0
        while True:
            with _one_at_a_time(folder / "line"):
                ahead = [ticket for ticket in sorted(folder.glob("*.ticket"))
                         if ticket < mine and not _dropped_if_dead(ticket)]
            if not ahead:
                break
            if len(ahead) != said:
                said = len(ahead)
                print(waiting(said), flush=True)
            # ponytail: polls the line four times a second; fine for a few dozen closes
            time.sleep(0.25)
        yield
    finally:  # under the guard, so no one drops this ticket and reuses its number meanwhile
        with _one_at_a_time(folder / "line"):
            _unlock(handle)
            handle.close()
            mine.unlink(missing_ok=True)


def _dropped_if_dead(ticket: Path) -> bool:
    """Delete a ticket whose holder has ended, which is when its lock is free. True if deleted."""
    with ticket.open("ab") as handle:
        if not _try_lock(handle):
            return False
        _unlock(handle)
    ticket.unlink(missing_ok=True)
    return True


def _try_lock(handle: Any) -> bool:
    try:
        if os.name == "nt":
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(handle: Any) -> None:
    """Windows wants its lock let go before the file closes; elsewhere closing lets go."""
    if os.name == "nt":
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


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
