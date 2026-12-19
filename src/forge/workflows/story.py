"""Story docs: `story new` (and promotion from a fix), the cold read's rounds, `story done`, the
doc's shape checks and the story-doc part of forge-pr-check.

A story is `plans/<KEY>.md` on its own branch. Its cold-read notes beside it keep each
round's reader, inputs, hashes, findings and dispositions. The approved text binds the
named design folder's Git tree as well as the client-visible outcomes.

A task is merged once its state file is on origin/<default>: its pull request carried it there.
"""
from __future__ import annotations

import difflib
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from string import Template
from typing import Any

from forge import agent_tools, claude_sdk, codex, machine, repo
from forge.git.transport import landed_ref as landed_ref
from forge.state import score
from forge.workflows import design, plan_records, plan_scope, read_notes
from forge.workflows.plan_records import (
    APPROVED as APPROVED,
    BUILDERS as BUILDERS,
    COLUMNS as COLUMNS,
    DETAILS as DETAILS,
    KEY as KEY,
    NUMBERED as NUMBERED,
    READ_LOOP_REFUSAL,
    STORY_REFUSALS as REFUSALS,
    _cell_paths as _cell_paths,
    _numbered as _numbered,
    _plan as _plan,
    _plan_ref as _plan_ref,
    _store as _store,
    _text as _text,
    _with_developers as _with_developers,
    _write as _write,
    above_builders as above_builders,
    add_to_roadmap as add_to_roadmap,
    add_worktree as add_worktree,
    agents_section as agents_section,
    approval_hash as approval_hash,
    changed_since_read as changed_since_read,
    completed as completed,
    details as details,
    json_of as json_of,
    merged_at as merged_at,
    missing_worktree as missing_worktree,
    parse as parse,
    plan_behind as plan_behind,
    plan_ref as plan_ref,
    sections as sections,
    show as show,
    state_of as state_of,
    stories_here as stories_here,
)
from forge.workflows.read_notes import (
    DISPOSITION as DISPOSITION, FINDING, FRONTMATTER as FRONTMATTER, _findings as _findings, _latest as _latest,
    _notes, _record as _record, gate as gate, open_notes as open_notes, passed as passed,
    rounds as rounds, stopped as stopped, undisposed as undisposed,
)


def worktree_entries(top: Path) -> list[dict[str, str]]:
    from forge import codex

    repo.command_fact("incomplete chat cleanup", top, lambda: codex.clear_incomplete_chat_checkouts(top))
    return plan_records.worktree_entries(top)


def live_worktree_entries(top: Path) -> list[dict[str, str]]:
    return [entry for entry in worktree_entries(top)
            if "prunable" not in entry and Path(entry["worktree"]).is_dir()]


def worktrees(top: Path) -> dict[str, Path]:
    """Every available checked-out branch and its worktree folder."""
    def read() -> dict[str, Path]:
        return {entry["branch"].removeprefix("refs/heads/"): Path(entry["worktree"])
                for entry in live_worktree_entries(top)
                if entry.get("branch", "").startswith("refs/heads/")}
    return repo.command_fact("worktrees", top, read)


def publish_start(top: Path, branch: str) -> None:
    """Create the remote claim only if nobody else has made it."""
    from forge.workflows import slack_post

    # Keep the original commit reachable after squash merges and branch cleanup.
    tag = f"refs/tags/forge-start/{branch}"
    repo.git("update-ref", tag, "HEAD", "", cwd=top)
    pushed = repo.run("git", "push", "--no-progress", "--porcelain", "--atomic", "--set-upstream",
                      f"--force-with-lease=refs/heads/{branch}:", f"--force-with-lease={tag}:",
                      "origin", branch, tag, cwd=top)
    if pushed.returncode:
        detail = "\n".join(part for part in (pushed.stdout.strip(), pushed.stderr.strip()) if part)
        print(f"Could not push {branch} to GitHub; the work stays local.\n{detail}", file=sys.stderr)
    else:
        slack_post.announce_if_created(top, branch, pushed.stdout)


def read_question(doc: str, notes: str, *, target: str = "") -> str:
    """A stopped cold-read loop's question: the doc's title and promise, and the latest round's
    blocking notes."""
    from forge import review

    flagged = []
    record, findings = _record(notes)
    latest = _latest(record, findings)
    for number, block in open_notes(findings).items():
        title, _, body = FINDING.sub("", block, count=1).partition("\n")
        if number in latest:
            flagged.append((number, review.plain(title, "\n".join(line for line in body.splitlines()
                                                   if not DISPOSITION.match(line))), score.parse(body)))
    title = re.search(r"^# (.+)$", doc, re.M)
    found = sections(doc)
    gives = review.plain(found.get("What changes for you") or found.get("Behaviour", ""))
    return review.question(review.plain(title[1]) if title else "", gives, score.table(flagged),
                           "Ask the human to choose one more round, split or accept before another read, "
                           "in these words:",
                           "keep these problems as known and mark the read accepted; approving or "
                           "confirming the doc is still a separate step.",
                           "Done when" if "What changes for you" in found else
                           "Behaviour and Acceptance criteria", target=target)


def read_loop(target: str, doc: str, notes: str, where: Path | None = None) -> list[str]:
    """The owner question and command for a read stopped before the upgrade."""
    cd = f"cd {repo.quote(str(where))} && " if where else ""
    record, _ = _record(notes)
    stop, command = plan_records.READ_LOOP_REFUSAL
    return [line.format(target=target, round=record["round"], question=read_question(doc, notes, target=target))
            for line in (stop, "Next: " + cd + command)]

TEMPLATES = Path(__file__).parents[1] / "templates"
NAMES = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    from forge import sync

    return {
        ".forge/design/support.js": (TEMPLATES / "design/support.js").read_text(encoding="utf-8"),
        **{f"{host}/skills/forge/standards.md":
           (TEMPLATES.parent / "standards.md").read_text(encoding="utf-8")
           for host in (".claude", ".codex")},
        **{rel: "" for host in (".claude", ".codex")
           if (path := top / (rel := f"{host}/skills/forge/migrate-skill.md")).is_file() or path.is_symlink()},
        **{f"{host}/skills/forge/{name}-reference.md":
           (TEMPLATES / f"{name}-reference.md").read_text(encoding="utf-8")
           for host in (".claude", ".codex")
           for name in ("run", "slow-ci", "prototype", "adopt", "settings", "close", "plan")},
        **{f"{host}/skills/forge/fde.md":
           sync._synced_text(".codex/skills/forge/fde.md", "fde.md")
           for host in (".claude", ".codex")},
    }


# --- commands ------------------------------------------------------------------------------


def new(args: Any, render: Callable[[str], str] = str) -> int:
    top, key, fix = repo.root(), args.key, args.from_fix
    if not KEY.fullmatch(key):
        repo.refuse(REFUSALS["bad_key"], key=key)
    if (top / "forge.toml").is_file() and repo.is_prototype(top):
        repo.refuse(REFUSALS["prototype"])
    from forge.workflows import records
    if (top / "forge.toml").is_file() and repo.config(top)["repo"] == "client" and not records.constitution(top):
        repo.refuse(REFUSALS["constitution"])
    why, row, fix_top, fix_state = "<Why this matters now, in plain English.>", "", None, None
    done = "Something anyone can observe once this is done."
    if fix:
        fix_top = worktrees(top).get(f"fix/{fix}")
        fix_state = repo.read_state(fix, fix_top) if fix_top else None
        if not fix_state:
            repo.refuse(REFUSALS["no_fix"], fix=fix)
        if key not in {item["key"] for item in repo.roadmap(fix_top)}:
            repo.refuse(REFUSALS["fix_roadmap"], fix=fix, key=key, path=fix_top)
        if show(fix_top, "HEAD", "plans/roadmap.json") != _text(fix_top / "plans/roadmap.json"):
            repo.refuse(REFUSALS["uncommitted_roadmap"], fix=fix, key=key, path=fix_top)
        why = fix_state.get("why") or why
        done = fix_state.get("done_when") or done  # the promoted task covers Done-when item 1
        # The task's Scope is what the fix changed since it left the default branch.
        base = repo.git("merge-base", repo.default_branch(top), "HEAD", cwd=fix_top)
        scope = [f"`{path}`" for path in repo.git("diff", "--name-only", base, cwd=fix_top).splitlines()
                 if not path.startswith(".factory/")]
        row = f"| SPEC | {why} | {why} | 1 | {', '.join(scope)} | | none | no |\n"
    title = args.title or (why if fix else "")
    if not title:
        repo.refuse(REFUSALS["no_title"], key=key)
    repo.roadmap(top)  # Validate local input before starting from the default branch.
    base = (repo.start_base(top) if repo.run("git", "remote", "get-url", "origin", cwd=top).returncode == 0
            else repo.default_branch(top))
    from forge import owner_touches
    doc = f"plans/{key}.md"
    text = Template((TEMPLATES / "story.md").read_text(encoding="utf-8"))
    with _new_story_worktree(top, key, base) as path:
        _save_first_plan(top, key, path, render(text.safe_substitute(
            title=title, why=why if fix else title, done=done, tasks=row, **design.handoff(path))))
        changed = [doc]
        if not fix and key not in {item["key"] for item in repo.roadmap(path)}:
            changed += add_to_roadmap(path, [{"key": key, "title": title}])
        state = owner_touches.begin(
            repo.add_step({"title": title, "doc": doc, "status": "planning", "touches": 0}, "start"))
        changed.append(repo.write_state(key, state, path))
        repo.commit_state(f"Start the story: {title}", *changed, top=path)
        publish_start(path, f"story/{key}")
    print(f"Started the story {key} in {path}.")
    if fix_top:
        print(_promote(fix_top, fix, key, fix_state))
    print(f"Next: write {doc} there, then forge read {key}")
    return 0


def _cleanup_new_story(
    top: Path, key: str, path: Path, *,
    remove_worktree: bool = True, remove_branch: bool = True, remove_tag: bool = False,
) -> None:
    """Remove only the story worktree, branch and start tag created by a failed attempt."""
    root = machine.main_checkout(top)
    branch = f"story/{key}"
    if remove_worktree and path.resolve() != root:
        if path.exists():
            repo.run("git", "worktree", "remove", "--force", str(path), cwd=root)
        if missing_worktree(root, branch) is not None or path.exists():
            repo.run("git", "worktree", "prune", cwd=root)
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
    if remove_branch and repo.git("branch", "--list", branch, cwd=root):
        repo.run("git", "branch", "-D", branch, cwd=root)
    tag = f"refs/tags/forge-start/{branch}"
    if remove_tag and repo.git("for-each-ref", tag, cwd=root):
        repo.run("git", "update-ref", "-d", tag, cwd=root)


@contextmanager
def _new_story_worktree(top: Path, key: str, base: str):
    """Create a story worktree and clean it up if acquisition or story creation fails mid-way."""
    branch = f"story/{key}"
    tag = f"refs/tags/forge-start/{branch}"
    root = machine.main_checkout(top)
    expected = root.parent / f"{root.name}-{branch.replace('/', '-')}"
    had_branch = bool(repo.git("branch", "--list", branch, cwd=root))
    had_worktree = expected.exists() or branch in worktrees(root)
    had_tag = bool(repo.git("for-each-ref", tag, cwd=root))
    path = expected
    try:
        path = add_worktree(top, branch, base)
        yield path
    except BaseException:
        _cleanup_new_story(
            top, key, path,
            remove_worktree=not had_worktree,
            remove_branch=not had_branch,
            remove_tag=not had_tag,
        )
        raise


def _save_first_plan(top: Path, key: str, path: Path, text: str) -> None:
    doc = path / f"plans/{key}.md"
    try:
        doc.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=doc.parent, delete=False) as temporary:
            staged = Path(temporary.name)
        try:
            staged.write_bytes(text.encode("utf-8"))
            staged.replace(doc)
        finally:
            staged.unlink(missing_ok=True)
    except OSError as exc:
        repo.refuse(("Could not write the first story plan in {path}: {exc}.",
                     f"check disk space and permissions, then retry forge story new {key}"),
                    path=doc, exc=exc)


def _read(args: Any, top: Path, doc: Path, notes: Path, is_story: bool, config: dict[str, Any],
          stack: ExitStack) -> int:
    from forge import antigravity, box_rounds, review, review_process, roles, worker
    from forge.workflows import ask_tool, records
    def protect_read() -> None:
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(antigravity.clean_git(Path(tmp), checkout=top))
        antigravity.require_unfiltered(top, [_rel(top, doc), _rel(top, notes)])
    isolated = (config.get("reviews") or config["tools"]) == "antigravity"
    if isolated:
        protect_read()
    target, here = args.target, repo.coordinator()
    if here is None:
        repo.route(config, config["tools"], command="read", item=target)
    rel, old = _rel(top, doc), _text(notes)
    record, findings = _record(old)
    if problem := read_notes.invalid(findings, _text(doc)):
        repo.refuse(REFUSALS["bad_must_prove"], number=problem[0], notes=_rel(top, notes), reason=problem[1])
    choice, reason = getattr(args, "resolve", None), getattr(args, "reason", None)
    limit = config["cold_read_rounds"]
    if choice or reason is not None:
        if not choice or not reason or not reason.strip() or not read_notes.legacy_stop(record, findings, limit):
            repo.refuse(REFUSALS["bad_choice"], target=target)
        resolve_token = ask_tool.verify_resolve(top, target, choice, kind="read", stop_at=record.get("read_at"), title=review.plain(m[1]) if (m := re.search(r"^# (.+)$", _text(doc), re.M)) else target, rel=rel, identity=ask_tool.read_identity(rel, record))
        if is_story:
            plan_scope.say(_text(doc), top)
        folder = design.check(top, _text(doc)) if choice == "accept" and is_story else None
        reason = " ".join(reason.split())
        record.update(loop_choice=choice, loop_reason=reason)
        if choice == "accept":
            # Keep the notes and the owner's evidence; acceptance covers the current document.
            for block in read_notes.open_notes(findings).values():
                settled = DISPOSITION.sub("", block, count=1).rstrip()
                findings = findings.replace(block, settled + f"\n   Disposition: keep - {reason}", 1)
            if problem := read_notes.invalid(findings, _text(doc)):
                repo.refuse(REFUSALS["bad_must_prove"], number=problem[0], notes=_rel(top, notes), reason=problem[1])
            record["read_hash"] = _store(top, doc.read_bytes(), rel)
        changed = [rel, _rel(top, notes), *([folder] if folder else [])]
        if isolated:
            antigravity.require_unfiltered(top, changed)
        _write(notes, _notes(record, findings))
        if is_story and (state := repo.read_state(target, top)) is not None:
            from forge import owner_touches

            decision_hash = record.get("read_hash") or repo.git("hash-object", "--", str(doc), cwd=top)
            action = f"cold-read:{target}:{record.get('round') or 1}:{decision_hash}"
            owner_touches.capture(top, target, state, action)
            changed.append(repo.write_state(target, state, top))
        repo.commit_state(f"Record the human's cold-read choice: {choice}", *changed, top=top)
        ask_tool.consume_resolve(top, resolve_token)
        if is_story:
            from forge import stops

            stops.lift(top, target, keep_stop=True)
        print(f"Recorded the human's choice: {choice}. " + (
            "Next: forge next" if choice == "accept" else
            f"Next: forge read {target}" if choice == "more" else
            f"{choice.capitalize()} the part as agreed, then forge read {target}."))
        return 0
    if stopped(record, findings, limit):
        repo.refuse(REFUSALS["read_loop"], target=target, round=record["round"],
                    question=read_question(_text(doc), old, target=target))
    doc_hash = repo.git("hash-object", "--", str(doc), cwd=top)
    if doc_hash == record.get("read_hash") and read_notes.at_limit(record, findings, limit):
        return _accept_read_limit(top, doc, notes, record, findings, is_story, isolated)
    if (not record.get("read_bar") and record.get("passed") == "no" and passed(record, findings)
            and not undisposed(findings) and doc_hash == record.get("read_hash")):
        print("The cold read has no blocking notes.\nNext: forge next")
        return 0
    later = bool(record.get("read_hash"))
    if is_story:
        text = _text(doc)
        parsed = _parsed(text, rel, warn=lambda problem: print(f"Warning: {rel}: {problem}.", file=sys.stderr))
        approval = (repo.read_state(target, top) or {}).get("approval") or {}
        if approval.get("hash") != approval_hash(text):
            plan_scope.check(parsed["tasks"], target)
        if (later and doc_hash != record["read_hash"] and passed(record, findings)
                and not changed_since_read(record["read_hash"], doc_hash, text, top)):
            repo.refuse(REFUSALS["builders_only"], doc=rel)  # an edit that needs no new approval
        if len(parsed["done"]) > 6 and approval.get("hash") != approval_hash(text):
            repo.refuse(REFUSALS["too_many_results"])
        design.check(top, text)
    number = undisposed(findings) if later else ""
    if number:
        repo.refuse(REFUSALS["no_disposition"], number=number, notes=_rel(top, notes))
    if here is None and config["tools"] != "antigravity":
        repo.refuse(REFUSALS["coordinator"], target=target)
    saved = codex.record(top, target, "Grill")
    recorded = ("codex" if record.get("conversation") else "claude" if record.get("session") else
                record.get("reader", "").split(" ")[0])
    recorded = recorded or ("codex" if saved.get("conversation") else "claude" if saved.get("claude") else "")
    paths = rel, _rel(top, notes)
    retry = f"Run forge read {target} again."
    conflict = is_story and here is not None and config.get("reviews") == here
    from forge.workflows import review_retry
    reader, gone, remote = review_retry.plan_reader(top, target, config, here or "", recorded, paths, retry, conflict)
    if reader == "antigravity" and not isolated:
        protect_read()
    source = repo.LOCAL if "reviews" in config.get("local", {}) else "forge.toml"
    selector = f"{source}'s {'reviews' if config.get('reviews') else 'tools'}"
    if conflict:
        selector = "the independent reader"
    why = (f"{selector} is now {reader}"
           if recorded in NAMES and reader != recorded and (config.get("reviews") or config["tools"] != "both") else
           f"its reader, {NAMES[recorded]}, is no longer installed" if gone else "")
    left = (saved.get("conversation") if recorded == "codex" else (saved.get("claude") or {}).get("id")) if gone else None
    is_native = not remote and repo.route(config, reader, command="read", item=target) == "native"
    chosen = (repo.worker_models if reader == "antigravity" else repo.models)(config, "grill", reader)
    models = None if remote else worker._ready(top, config, "Grill", reader, False, is_native)
    if gone:
        codex._record(codex._item_file(top, target, ".json", "Grill"),
                      **{"conversation" if recorded == "codex" else "claude": None})
    first, again, head = re.split(r"<!-- forge:(?:round|notes) -->\n",
                                 (TEMPLATES / "cold-read.md").read_text(encoding="utf-8"))
    before = review_process.snapshot(top, isolated=reader == "antigravity")

    def remember_reader(chat: str) -> None:
        nonlocal before
        if review_process.snapshot(top) != before:
            repo.refuse(REFUSALS["discarded"], doc=rel, target=target)
        if keep_reader_chat(top, target, reader, chat):
            before = review_process.snapshot(top)

    text = doc.read_bytes()  # one read: the reader gets exactly the bytes that are hashed
    read_hash = _store(top, text, rel)
    spec = _find_spec(top, target) if is_story else None
    spec_text, blocks = spec[2] if spec else "", _findings(findings)
    answers = sections(_text(top / "docs/product/BRIEF.md")).get("Answers", "") if is_story else ""
    fill: dict[str, Any] = {
        "path": rel, "doc": text.decode("utf-8"), "target": target, "traps": agents_section(top, "Known traps"),
        "spec": (f"\nConfirmed spec at `{spec[0]}` on `{spec[1]}`:\n\n{spec[2]}\n" if spec else
                 "\nNo linked confirmed spec was found in the local branches.\n") if is_story else ""}
    prompt = fresh_prompt = Template(first).safe_substitute(fill)
    round_number = int(record.get("round") or 1) + 1 if later else 1
    if is_native:
        round_number = max(round_number, saved.get("native_round", 0) + 1)
    if later:
        # What the last round's reader saw, to send only what changed since. Old notes have none.
        seen = {name: repo.run("git", "cat-file", "blob", record.get(name) or "-", cwd=top)
                for name in ("doc_seen", "spec_seen", "notes_seen")}
        diff = _diff(seen["doc_seen"].stdout, text.decode("utf-8"), rel)
        spec_diff = _diff(seen["spec_seen"].stdout, spec_text, spec[0] if spec else "spec")
        # Answers changed since the last round count as changed text; older notes never saved them.
        saw_answers = repo.run("git", "cat-file", "blob", record.get("answers_seen") or "-", cwd=top)
        fill["answers_diff"] = ("(not available: treat the whole `## Answers` section as changed)"
                                if saw_answers.returncode else
                                _diff(saw_answers.stdout, answers, "docs/product/BRIEF.md"))
        missing = any(done.returncode for done in seen.values())
        if missing:
            diff = spec_diff = "(not available)"
        fill.update(round=round_number, diff=diff, spec_diff=spec_diff, next=max(blocks, default=0) + 1)
        dispositions = "\n".join(block for block in blocks.values() if DISPOSITION.search(block))
        open_notes = "\n".join(block for block in blocks.values() if not DISPOSITION.search(block))
        fresh_prompt += "\n" + Template(again).safe_substitute(fill, dispositions=dispositions or "None.")
        fresh_prompt += ("\n\nEarlier undispositioned notes:\n" + open_notes) if open_notes else ""
        prompt = fresh_prompt if missing else Template(again).safe_substitute(fill, dispositions=dispositions or "None.")
    session = saved.get("claude")
    if record.get("reader") and record["reader"].split(" ")[0] != reader:
        prompt = fresh_prompt
    if gone and (session if reader == "claude" else saved.get("conversation")):
        prompt, why = fresh_prompt, ""
    context = ""
    if constitution := records.constitution(top):
        context = ("\n\nThis app's approved constitution, from the default branch, follows. In any round, "
                   "report a plan that goes against it as a note titled "
                   "`Constitution: <the line it breaks>` and apply this round's bar.\n\n" + constitution)
    prompt += context
    fresh_prompt += context
    result = {"before": before, "read_hash": read_hash, "round": round_number,
              "doc": rel, "notes": _rel(top, notes), "is_story": is_story,
              "spec_seen": _store(top, spec_text.encode("utf-8")),
              "answers_seen": _store(top, answers.encode("utf-8")),
              "notes_seen": _store(top, old.encode("utf-8")), "head": head,
              "reader": reader, "left": left,
              "native": is_native, "remote": bool(remote),
              "model": chosen.get("model", "its own default model"),
              "reason": f"{selector} is {reader}" if config.get("reviews") or config["tools"] != "both" else
                        "the reader is this session's tool"}
    if is_story and later and changed_since_read(record["read_hash"], read_hash, fill["doc"], top):
        print(f"{rel} changed. It needs another cold read.", file=sys.stderr if is_native else None, flush=True)
    if is_native:
        return agent_tools.tool(reader, native=True).read_only(
            top, target, prompt, result=result, fresh_prompt=fresh_prompt,
            why=why, models=repo.models(config, "grill", reader))
    if remote:
        with codex.hold(top, target, "Grill"):
            clock = time.monotonic()
            with read_notes.record_run(top, target, "read", result, family=reader, **chosen) as activity:
                said = box_rounds.prepared_round(top, target, remote, chosen, fresh_prompt, paths, retry,
                                                 read_inputs=(round_number, text, old))
                activity["outcome"] = "completed"
            if (is_story and _find_spec(top, target) != spec
                    or records.constitution(top) != (constitution or "")
                    or repo.git("rev-parse", landed_ref(top), cwd=top) != remote["base"]):
                repo.refuse(REFUSALS["discarded"], doc=rel, target=target)
            result["seconds"] = round(time.monotonic() - clock, 3)
            return read_result(top, target, result, said.strip())
    ran = {}
    driver = agent_tools.tool(reader)
    if driver.family in ("claude", "antigravity"):
        if later and not why and not session:
            why = "Forge has no record of its Claude session on this machine"
        with codex.hold(top, target, "Grill"), machine.agent_slot(
                top, "read", target, read_round=round_number, **repo.models(config, "grill", reader)):
            clock = time.monotonic()
            if driver.route == "cli":
                done = driver.read_only(top, target, prompt, models=chosen, fresh=fresh_prompt,
                                        read_result=result)
            else:
                done = driver.read_only(top, target, prompt, models=models, fresh_prompt=fresh_prompt,
                                        resume=session and session["id"], why=why,
                                        round_number=round_number, on_thread=remember_reader,
                                        read_result=result)
            read_seconds = time.monotonic() - clock
        said, failed = done.stdout.strip(), done.returncode
        problem = (done.stderr.strip().splitlines() or [f"it wrote nothing (exit code {done.returncode})"])[-1]
    else:
        thread, why = codex.conversation(top, target, None, "Grill") if not why else (None, why)
        if not thread and not later and not gone:
            why = ""
        # One read per item, nothing left running, and one of the machine's agent slots.
        with codex.hold(top, target, "Grill"), machine.agent_slot(top, "read", target,
                read_round=round_number, **repo.models(config, "grill", reader)):
            clock = time.monotonic()
            ran = driver.read_only(top, target, prompt, kind="Grill", name=codex.read_name(target),
                                   thread=thread, fresh=why or "first turn", fresh_prompt=fresh_prompt,
                                   read_result=result, on_thread=remember_reader, usage_activity="read")
            read_seconds = time.monotonic() - clock
        said, failed = (ran["text"] or "").strip(), ran["status"] != "completed"
        problem = (f"Codex reported the turn {ran['status']}." if failed and ran["status"] else
                   "Codex never reported the turn's end." if failed else "it wrote nothing.")
    result["before"] = before  # remembering the kit reader changes only its chat binding
    result["seconds"] = round(read_seconds, 3)
    return read_result(top, target, result, said, failed, problem, ran)


def _accept_read_limit(top: Path, doc: Path, notes: Path, record: dict[str, str], findings: str,
                      is_story: bool, isolated: bool) -> int:
    findings, record = read_notes.accept_limit(record, findings, is_story)
    text = _text(doc)
    if problem := read_notes.invalid(findings, text):
        repo.refuse(REFUSALS["bad_must_prove"], number=problem[0], notes=_rel(top, notes), reason=problem[1])
    folder = design.check(top, text) if is_story else None
    changed = [_rel(top, doc), _rel(top, notes), *([folder] if folder else [])]
    if isolated:
        from forge.antigravity import require_unfiltered
        require_unfiltered(top, changed)
    _write(notes, _notes(record, findings))
    repo.commit_state("Keep open notes at the cold-read limit", *changed, top=top)
    print("The cold read reached its round limit.\nNext: forge next")
    return 0


def read_result(top: Path, target: str, result: dict[str, Any], said: str,
                failed: bool = False, problem: str = "it wrote nothing.",
                ran: dict[str, Any] | None = None) -> int:
    """The same checks and records finish both kit and session reads."""
    rel, notes, is_story = result["doc"], top / result["notes"], result["is_story"]
    blobs = [repo.run("git", "cat-file", "blob", result[name], cwd=top)
             for name in ("read_hash", "spec_seen", "notes_seen")]
    for blob in blobs:
        blob.check_returncode()
    text, spec_text, old = blobs[0].stdout.encode("utf-8"), blobs[1].stdout, blobs[2].stdout
    record, findings = _record(old)
    blocks, later = _findings(findings), bool(record.get("read_hash"))
    before, read_hash, round_number = result["before"], result["read_hash"], result["round"]
    reader, left, head = result["reader"], result["left"], result["head"]
    recorded = record.get("reader", "").split(" ")[0]
    ran = ran or {}
    said = _repo_root_paths(said, {str(top), str(top.resolve())})
    from forge import review_process
    if review_process.snapshot(top, isolated=reader == "antigravity") != before:
        repo.refuse(REFUSALS["discarded"], doc=rel, target=target)
    access_failure = re.compile(
        r"\b(?:Read incomplete\s*:|"
        r"I (?:(?:opened|read) no files|(?:did not|didn['’]t) (?:open|read) any files|"
        r"(?:could not|couldn['’]t|cannot|can['’]t|was unable to|was(?: not|n['’]t) able to) "
        r"(?:open|read|access) (?:(?:the|any) )?(?:plan|repository|repo|files?)\b)|"
        r"No (?:repository |repo )?files (?:were )?(?:opened|read)|"
        r"sandbox failed to start\b)",
        re.I,
    )
    for line in said.splitlines():
        if access_failure.search(re.sub(r"[*_`]", "", line)):
            repo.refuse(REFUSALS["reader_access"], doc=rel, target=target, problem=line.strip())
    if failed or not said:
        repo.refuse(REFUSALS["reader_failed"], doc=rel, target=target, problem=problem)
    if is_story:  # advice from this plan's own Scope cells, before any write; it cannot refuse the read
        plan_scope.say(text.decode("utf-8"), top)
    settled = {" ".join(FINDING.sub("", block.splitlines()[0]).split()).casefold()
               for block in blocks.values() if DISPOSITION.search(block)}
    if settled and FINDING.search(said):
        new = [block for block in re.split(r"(?=^\d+\.[ \t])", said, flags=re.M) if block.strip()
               and (not FINDING.match(block) or
                    " ".join(FINDING.sub("", block.splitlines()[0]).split()).casefold() not in settled)]
        said = "".join(new) or "No findings."
    item = r"^[ \t]*(?:\d+[.)]|[-*])[ \t]+"
    parts = re.split(r"\n|" + item, said, flags=re.M)
    lines = [" ".join(part.split()).strip(" *`_.!?,:;").lower() for part in parts]
    empty = re.compile(r"(?!.*\b(?:but|however|except)\b)"
                       r"(?:(?:there (?:are|were)|i (?:have|found)|found) )?no (?:\w+ )?"
                       r"(?:finding|issue|problem|bug|defect)s?"
                       r"(?: (?:found|reported|identified|detected|to report))?")
    clean = any(empty.fullmatch(line) for line in lines) and all(
        empty.fullmatch(" ".join(part.split()).strip(" *`_.!?,:;").lower())
        for part in re.findall(item + r"(.*)", said, flags=re.M))
    if clean:
        # Keep one canonical passing reply so every downstream gate sees the same result.
        said = "No findings."
    if not clean:
        # Treat unstructured output as one finding and continue the earlier rounds' numbering.
        numbers = itertools.count(max(blocks, default=0) + 1)
        said = score.notes(FINDING.sub(lambda match: f"{next(numbers)}.{match[0][-1]}",
                                       said if FINDING.search(said) else f"1. {said}"))
        clean = passed({"round": str(round_number)}, f"## Round {round_number}\n\n{said}")
    model = result["model"]
    record = {"reader": f"{reader} ({model})" + (
                  f", a subagent of this {NAMES[reader]} session because {result['reason']}"
                  if result["native"] else ""),
              "run_started_at": result.get("run_started_at", ""), "run_ended_at": result.get("run_ended_at", ""),
              "read_at": repo.now(), "seconds": str(result.get("seconds", "")), "read_hash": read_hash,
              "round": str(round_number), "passed": "yes" if clean else "no", "read_bar": "narrow",
              "doc_seen": read_hash, "spec_seen": _store(top, spec_text.encode("utf-8")),
              "answers_seen": result.get("answers_seen", ""),
              "notes_seen": _store(top, old.encode("utf-8")),
              "conversation": ran["conversation"]
                              if reader == "codex" and not (result["native"] or result.get("remote")) else "",
              "session": codex.record(top, target, "Grill")["claude"]["id"]
                         if reader == "claude" and not (result["native"] or result.get("remote")) else ""}
    kept = findings.rstrip("\n") if later else head.strip()
    combined = f"{kept}\n\n## Round {round_number}\n\n{said}\n"
    limited = read_notes.at_limit(record, combined, repo.config(top)["cold_read_rounds"])
    if limited:
        combined, record = read_notes.accept_limit(record, combined, is_story)
        clean = True
    _write(notes, _notes(record, combined))
    if problem := read_notes.invalid(combined, text.decode("utf-8")):
        repo.refuse(REFUSALS["bad_must_prove"], number=problem[0], notes=_rel(top, notes), reason=problem[1])
    if clean and left:
        print(f"The cold read's earlier {NAMES[recorded]} conversation for {target}, {left}, is left "
              f"as it is, because {NAMES[recorded]} is no longer installed.")
    changed = [rel, _rel(top, notes)]
    if is_story:
        folder = design.check(top, text.decode("utf-8"))
        if folder:
            changed.append(folder)
        state = repo.read_state(target, top) or {}
        if (state.get("approval") or {}).get("hash") != approval_hash(text.decode("utf-8")):
            state["status"] = "read"
        changed.append(repo.write_state(target, repo.add_step(state, "read"), top))
    if clean:  # a passing round is committed, so tasks and pull requests carry what passed
        outcome = ("reached its round limit" if limited else
                   "found nothing" if said == "No findings." else "had no blocking notes")
        if reader == "antigravity":
            from forge.antigravity import require_unfiltered
            require_unfiltered(top, changed)
        repo.commit_state(f"Round {round_number} of the cold read of {rel} {outcome}", *changed,
                          top=top)
    print(f"Round {round_number} of the cold read of {rel} {outcome}.\nNext: forge next" if clean else
          f"Wrote round {round_number} of the cold read to {_rel(top, notes)}.\n"
          f"Next: give every blocking finding a disposition, amend the doc, then forge read {target}")
    return 0


def done(args: Any) -> int:
    top, key = repo.root(), args.key
    doc, ref = f"plans/{key}.md", landed_ref(top)
    text = show(top, ref, doc)
    if text is None:
        repo.refuse(REFUSALS["not_finished"], key=key, problem="its story doc isn't on the default branch yet")
    tasks = _parsed(text, doc)["tasks"]
    dates = {task["id"]: merged_at(top, ref, repo.state_path(f"{key}/{task['id']}")) for task in tasks}
    waiting = [task for task, date in dates.items() if not date]
    if not tasks or waiting:
        repo.refuse(REFUSALS["not_finished"], key=key,
                    problem=f"{', '.join(waiting)} not merged yet" if waiting else "it has no tasks")
    state = json_of(show(top, ref, repo.state_path(key)))
    title = state.get("title") or key
    state.update(status="done", outcome=args.outcome, merged=dates, finished=max(dates.values()))
    changed = repo.write_state(key, repo.add_step(state, "done"), top)
    repo.commit_state(f"Record the outcome of {title}", changed, top=top)
    print(f"Recorded the outcome of {title} on this work branch.\nNext: forge next")
    return 0


# --- the story doc -------------------------------------------------------------------------


def item(doc: dict[str, Any], number: int, covered: bool) -> str:
    """Done-when item `number` of a parsed doc: its sentence, then its details when covered."""
    more = doc["details"].get(number) if covered else None
    return f"{number}. {doc['done'][number]}" + (f"\n   {more}" if more else "")


# --- the cold read gate and forge-pr-check -------------------------------------------------


def check_read(target: str, top: Path | None = None) -> None:
    """Refuse unless a story doc or spec has a cold read whose latest round passed, is unchanged
    since that round, and every finding has a disposition. Approval and `forge next` call this.
    Notes written before rounds count as round 1, which never passed."""
    top, doc, notes, is_story = _paths(target, top)
    rel = _rel(top, doc)
    if is_story:
        parsed = _parsed(_text(doc), rel)
        approval = (repo.read_state(target, top) or {}).get("approval") or {}
        if approval.get("hash") != approval_hash(_text(doc)):
            plan_scope.check(parsed["tasks"], target)
        design.check(top, _text(doc), required=False)
    gate(target, rel, _text(notes), repo.git("hash-object", "--", str(doc), cwd=top), _text(doc), top)


def check_pr_docs(top: Path, head: str, changed: list[str]) -> str | None:
    """The story-doc part of forge-pr-check: the problem with the first bad story doc among the
    pull request's changed paths, or None. Everything is read from head, as data."""
    # A change to a story's notes alone checks its doc too.
    docs = [re.sub(r"\.read\.md$", ".md", path) for path in changed]
    for path in dict.fromkeys(docs):
        match = re.fullmatch(r"plans/([A-Z][A-Z0-9-]*)\.md", path)
        text = show(top, head, path) if match else None
        if text is None:
            continue
        try:
            parse(text, top, head, key=match[1])
        except ValueError as exc:
            return f"The story doc {path} is malformed: {exc}."
        notes = show(top, head, f"plans/{match[1]}.read.md")
        findings = _record(notes or "")[1]
        if problem := read_notes.invalid(findings, text):
            return REFUSALS["bad_must_prove"][0].format(number=problem[0],
                notes=f"plans/{match[1]}.read.md", reason=problem[1])
        number = undisposed(findings)
        if number:
            return f"Finding {number} in plans/{match[1]}.read.md has no disposition."
        approval = json_of(show(top, head, repo.state_path(match[1]))).get("approval") or {}
        if approval.get("hash") != approval_hash(text):
            return f'The approval of {path} doesn\'t match its "What changes for you" and "Done when".'
        if rounds(notes, show(top, head, repo.state_path(match[1]))):
            try:
                gate(match[1], path, notes or "", repo.git("rev-parse", f"{head}:{path}", cwd=top),
                     text, top)
            except repo.Refused as refusal:
                return str(refusal).partition("\nNext: ")[0]
    return None


# --- worktrees and the default branch ------------------------------------------------------


def story_checkout(key: str, top: Path | None = None) -> Path:
    """The checkout holding a story's planning state: its own worktree, else this checkout."""
    top = top or repo.root()
    for path in (stories_here(top).get(key), top):
        if path is not None and repo.read_state(key, path) is not None:
            return path
    repo.refuse(REFUSALS["no_story"], key=key)


def pick_up_plan(top: Path, key: str, source: Any = None) -> Path:
    """Reuse a usable story checkout or create one from its verified source."""
    from forge import recovery
    return recovery.pick_up_plan(top, key, source)


# --- helpers -------------------------------------------------------------------------------


def _paths(target: str, top: Path | None = None) -> tuple[Path, Path, Path, bool]:
    """The checkout, doc and notes of a story, spec or decision, and whether it's a story."""
    from forge.workflows import records

    if KEY.fullmatch(target):
        top = story_checkout(target, top)
        return top, top / "plans" / f"{target}.md", top / "plans" / f"{target}.read.md", True
    top = top or repo.root()
    doc = records.read_path(top, target)
    return top, doc, doc.with_suffix(".read.md"), False


def _find_spec(top: Path, key: str) -> tuple[str, str, str] | None:
    """The confirmed spec for a story, including one still on its promoted task branch: its path,
    the branch it was found on and its text."""
    entry = next((item for item in repo.roadmap(top) if item["key"] == key), {})
    linked = entry.get("spec", "")
    refs = repo.git("for-each-ref", "--format=%(refname:short)", "refs/heads",
                    "refs/remotes/origin", cwd=top).splitlines()
    refs.sort(key=lambda ref: (not ref.startswith(f"task/{key}-"), ref))
    for ref in refs:
        # A merge can delete a listed branch before we look inside it: skip it.
        listing = repo.run("git", "ls-tree", "-r", "--name-only", ref, "--", "docs/specs", cwd=top)
        for path in listing.stdout.splitlines() if listing.returncode == 0 else []:
            if not re.fullmatch(r"docs/specs/[a-z0-9]+(?:-[a-z0-9]+)*\.md", path):
                continue
            spec = show(top, ref, path) or ""
            fields, body = _record(spec)
            if (fields.get("status") == "confirmed"
                    and fields.get("confirmed_hash") == hashlib.sha256(body.encode("utf-8")).hexdigest()
                    and (path == linked or re.search(rf"^- {re.escape(key)}: ", body, re.M))):
                return path, ref, spec
    return None


def _sdk_read(top: Path, target: str, models: list[str], prompt: str, fresh_prompt: str,
              resume: str | None, why: str, round_number: int,
              on_thread: Callable[[str], None], *,
              read_result: dict[str, Any] | None = None,
              on_answer: Callable[[str], None] | None = None, kind: str = "read") -> subprocess.CompletedProcess[str]:
    """Continue session `resume`; else, or when Claude no longer has it, start one with a known id."""
    command = [str(claude_sdk.python()), str(claude_sdk.TURN)]
    log = codex._item_file(top, target, ".sdk.log", "Grill")

    def run(text: str, **session: str) -> subprocess.CompletedProcess[str]:
        selection = {"model": None, "effort": None} | {flag[2:]: value for flag, value in zip(models[::2], models[1::2])}
        request = {"prompt": text, "cwd": str(top), **selection,
                   "permission_mode": "plan", "add_dirs": [], "agents": {}, **session}
        from forge import run_usage

        with read_notes.record_run(top, target, kind, read_result, family="claude",
                                   round=round_number, **selection) as ran, \
                run_usage.track(top, target, "read" if kind == "read" else None,
                                family="claude", ran=ran) as tracker:
            with log.open("a", encoding="utf-8", buffering=1) as output, \
                    tempfile.TemporaryFile(mode="w+", encoding="utf-8") as errors, subprocess.Popen(
                                  command,
                                  cwd=top, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=errors, text=True, encoding="utf-8",
                                  errors="replace",
                                  env=machine.worker_env(), **codex.GROUP) as reader, \
                    machine.agent_process(reader, log):
                # communicate's writer handles a provider closing stdin, including Windows EINVAL.
                reader._stdin_write(json.dumps(request))
                lines, final = [], None
                for line in reader.stdout:
                    output.write(line)
                    try:
                        event = json.loads(line)
                    except ValueError:
                        event = None
                    if isinstance(event, dict):
                        line = repo.claude_output(top, target, ran, event, tracker=tracker)
                        if event.get("type") == "result" and not event.get("parent_tool_use_id"):
                            final = line + "\n".join(event.get("errors") or [])
                    lines.append(line)
                    if line and isinstance(event, dict) and event.get("type") == "assistant":
                        print(line, end="", flush=True)
                reader.wait()
                errors.seek(0)
                out, err = final if final is not None else "".join(lines), errors.read()
            ran["outcome"] = "completed" if reader.returncode == 0 else "failed"
        if reader.returncode == 0 and on_answer and ran.get("chat"):
            on_answer(ran["chat"])
        return subprocess.CompletedProcess(reader.args, reader.returncode, out, err)

    if resume:
        on_thread(resume)
        done = run(prompt, resume=resume)
        if not done.returncode or "No conversation found" not in done.stdout + done.stderr:
            return done
        why = f"Claude couldn't continue session {resume}"
    if why:
        print(f"Starting a new Claude session, because {why}.", flush=True)
    session = str(uuid.uuid4())
    codex._record(codex._item_file(top, target, ".json", "Grill"),  # pyright: ignore[reportPrivateUsage] -- shared codex record helper
                  claude={"id": session, "checkout": str(top)})
    codex._append(codex._item_file(top, target, ".log", "Grill"),
                  {"claude": {"id": session}, "status": None})
    on_thread(session)
    return run(fresh_prompt, session_id=session)


def _diff(old: str, new: str, path: str) -> str:
    """A unified diff, line endings aside, so a Windows checkout's CRLF isn't a change."""
    return "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), f"a/{path}", f"b/{path}",
                                          lineterm=""))


def _parsed(text: str, rel: str, *, warn: Callable[[str], None] | None = None) -> dict[str, Any]:
    try:
        return parse(text, repo.root(), key=Path(rel).stem, warn=warn)
    except ValueError as exc:
        repo.refuse(REFUSALS["bad_doc"], doc=rel, problem=exc)


def keep_reader_chat(top: Path, target: str, reader: str, chat: str) -> bool:
    """Commit a reader identity without accepting its read or changing its findings."""
    top, _, notes, _ = _paths(target, top)
    fields, body = _record(_text(notes))
    identity = {"conversation": chat if reader == "codex" else "",
                "session": chat if reader == "claude" else ""}
    if all(fields.get(key, "") == value for key, value in identity.items()):
        return False
    _write(notes, _notes({**fields, **identity}, body))
    return repo.commit_state("Keep the reader conversation", _rel(top, notes), top=top)


def _repo_root_paths(said: str, roots: Any) -> str:
    """Rewrite paths under a checkout, with either separator, to repo-root paths GitHub resolves."""
    for root in roots:
        head = r"[\\/]".join(map(re.escape, re.split(r"[\\/]", root)))
        said = re.sub(head + r"[\\/]([^\s`'\")\]>]*)", lambda m: "/" + m[1].replace("\\", "/"), said)
    return said


def _promote(fix_top: Path, fix: str, key: str, fix_state: dict[str, Any]) -> str:
    """Turn a fix's branch into the story's first task branch, keeping its commits."""
    item, branch, old = f"{key}/SPEC", f"task/{key}-SPEC", repo.state_path(fix)
    repo.git("branch", "-m", branch, cwd=fix_top)
    tracked = repo.run("git", "ls-files", "--error-unmatch", "--", old, cwd=fix_top).returncode == 0
    (fix_top / old).unlink()
    state = {name: value for name, value in fix_state.items() if name != "kind"}
    new = repo.write_state(item, {**state, "branch": branch, "from_fix": fix}, fix_top)
    repo.commit_state("Turn the fix into the first part of its story", *([old] if tracked else []), new,
                      top=fix_top)
    publish_start(fix_top, branch)
    return f"The fix {fix} is now the story's first task, {item}, in {fix_top}."


def _rel(top: Path, path: Path) -> str:
    return path.relative_to(top).as_posix()


COMMANDS = [
    {"words": "story new", "run": "new", "changes_state": True,
     "help": "Start a story branch, worktree and story doc, or promote a fix",
     "args": [(('key',), {}), (('title',), {"nargs": "?"}),
              (('--from-fix',), {"metavar": "FIX"})], "position": 70,
     "listing": '| `forge story new <KEY> "<title>"` | Starts a story\'s branch, worktree and doc (`--from-fix <fix>` promotes a fix) |'},
    {"words": "story done", "run": "done", "changes_state": True,
     "help": "Record a finished story's outcome sentence and dates",
     "args": [(('key',), {}), (('outcome',), {})], "position": 80,
     "listing": '| `forge story done <KEY> "<outcome>"` | Corrects a finished story\'s outcome on an existing work branch; opens no separate pull request |'},
]

GROUP_HELP = {"story": "Start a story, or record its outcome"}
