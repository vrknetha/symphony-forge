"""Planning records: specs, decisions and the roadmap. They ship through the fix lane.

Every command here runs only on a fix or story branch that Forge started (its state file is
in the checkout), and commits what it wrote there, so the change reaches main by `forge close`.

A spec's cold read, written by `forge read <slug>`, lives in the notes file beside the spec,
`docs/specs/<slug>.read.md`:

    ---
    reader: <who read it>
    read_at: <when>
    read_hash: <git hash-object of the spec as read by the latest round>
    round, passed: <n>, and yes only when that round's whole text, trimmed, is "No findings."
    ---
    ## Round <n>
    1. <finding>
       Disposition: cut | defer | keep <one-line reason>

Each finding is a numbered item at the start of a line; its disposition follows it.
`spec confirm` stores the SHA-256 of the confirmed body (the text after the frontmatter) as
`confirmed_hash`, and `roadmap add` reads a spec only while its body still matches it.

A spec's `## Success measure` holds `- Metric:`, `- Baseline:`, `- Target:` and
`- Check date: YYYY-MM-DD` lines, each of which may wrap onto indented lines. `spec measure`
appends a `- Result: <text> (YYYY-MM-DD)` line and refreshes `confirmed_hash`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import string
from datetime import date
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from forge import repo
from forge.workflows import plan_records, read_notes
from forge.workflows.plan_records import (
    SIGNOFF_CHOICE as SIGNOFF_CHOICE,
    _text,
    _write,
)


def signoff_question(top: Path, result: dict, *, sample_data: bool) -> str:
    from forge import review

    acceptance = (("this accepts a P0 if one remains. A person declared only sample data and no back end, "
                   "so owner acceptance is allowed here. " if sample_data else "")
                  + "the findings stay in the item's Known issues with your reason, and sign-off continues.")
    return review.stop_question(top, "client-signoff", {
        "why": "Client sign-off", "done_when": "The prototype matches the client's answers", "review": result},
        accept=acceptance)
from forge.workflows.read_notes import FRONTMATTER, _record as _front  # pyright: ignore[reportPrivateUsage] -- shared frontmatter parser

REFUSALS = {
    "bad_slug": ("{slug!r} is not a slug; a slug is lowercase words joined by hyphens.", "{next}"),
    "not_lane": ("{branch} is not a fix or story branch that Forge started, and planning records "
                 "ship through the fix lane.", 'forge fix start "<why>" --done "<done when>"'),
    "bad_name": ("--by needs the name of the human who confirmed, on one line.",
                 'forge {words} {slug} --by "<name>"'),
    "no_spec": ("docs/specs/{slug}.md does not exist; write the spec there first.",
                "forge spec save {slug}"),
    "incomplete": ("docs/specs/{slug}.md is missing {missing}.", "forge spec save {slug}"),
    "spec_confirmed": ("docs/specs/{slug}.md is confirmed and unchanged since; saving it again "
                       "would undo the human's confirmation.", "forge roadmap add {slug}"),
    "not_draft": ("docs/specs/{slug}.md is not a saved draft (status: {status}).",
                  "forge spec save {slug}"),
    "no_read": ("docs/specs/{slug}.md has no cold read.", "forge read {slug}"),
    "no_disposition": ("Finding {number} in docs/specs/{slug}.read.md has no disposition: cut, "
                       "defer, or keep with a reason.", 'forge spec confirm {slug} --by "{by}"'),
    "unconfirmed": ("docs/specs/{slug}.md is not confirmed (status: {status}); only a confirmed "
                    "spec adds roadmap items.", 'forge spec confirm {slug} --by "<name>"'),
    "not_confirmed_text": ("docs/specs/{slug}.md is not the text that was confirmed; it needs a new "
                           "cold read and confirmation.", "forge spec save {slug}"),
    "no_measure": ("docs/specs/{slug}.md needs a ## Success measure section with {missing} "
                   "filled in.", "forge spec save {slug}"),
    "measure_unconfirmed": ("docs/specs/{slug}.md is not confirmed (status: {status}); only a "
                            "confirmed spec records a result.",
                            'forge spec confirm {slug} --by "<name>"'),
    "bad_result": ("--result needs the measured result, on one line.",
                   'forge spec measure {slug} --result "<measured result>"'),
    "roadmap_section": ("The Roadmap section of docs/specs/{slug}.md needs one `- KEY: title` line "
                        "per story: {problem}.", "forge spec save {slug}"),
    "decision_exists": ("{rel} already exists.", 'forge decision accept {slug} --by "<name>"'),
    "no_decision": ("There is no decision docs/decisions/NNNN-{slug}.md.", "forge decision new {slug}"),
    "ambiguous": ("{name} matches more than one decision ({found}); name one as NNNN-slug.",
                  "{next}"),
    "not_proposed": ("{rel} is {status}, so it cannot be accepted.", "forge decision new <new-slug>"),
    "unfilled": ("{rel} has only the template's comments in {sections}; fill them in first.",
                 'forge decision accept {slug} --by "{by}"'),
    "no_superseded": ("{rel} supersedes {old}, but there is no such decision.",
                      'forge decision accept {slug} --by "{by}"'),
    "not_on_roadmap": ("{key} is not on the roadmap (plans/roadmap.json).",
                       "forge roadmap retire <KEY> --by {spec}"),
    "not_pending": ("{key} is {status}, and only a pending roadmap item can be retired.", "forge next"),
}

SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
LANE = re.compile(r"fix/(?P<fix>[a-z0-9][a-z0-9-]*)|story/(?P<key>[A-Z][A-Z0-9-]*)")
SPEC_SECTIONS = ("Why", "Behaviour", "Acceptance criteria")
RULE_ID = re.compile(r"\bR-\d+\b")
DECISION_SECTIONS = ("Context", "Decision", "Consequences")
SIGNOFF_SECTIONS = ("Signed design", "Proof", "Decisions")
MEASURE_LINE = re.compile(r"^-[ \t]*(Metric|Baseline|Target|Check date|Result):(.*(?:\n[ \t]+\S.*)*)",
                          re.M)  # a field wraps onto indented lines
MEASURE_FIELDS = {"Metric": "- Metric:", "Baseline": "- Baseline:", "Target": "- Target:",
                  "Check date": "- Check date: YYYY-MM-DD"}
ROADMAP_LINE = re.compile(r"- ([A-Z][A-Z0-9-]*): (\S.*)")
ROADMAP = "plans/roadmap.json"
DECISION = """---
status: proposed
confirmed_by: ""
date: {date}
stories: []
supersedes: ""
---

# {title}

## Context
<!-- Why this decision was needed; the forces at play. -->

## Decision
<!-- What was decided, in one or two sentences. -->

## Consequences
<!-- What follows: tradeoffs accepted, doors closed, work implied. -->
"""


# --- specs -----------------------------------------------------------------------------


def spec_save(args: argparse.Namespace) -> None:
    top = _start(args, args.slug)
    rel, text, fields, body = _spec(top, args.slug)
    if not text:
        repo.refuse(REFUSALS["no_spec"], slug=args.slug)
    # A confirmed spec whose body changed goes back to a draft for a new read and confirm.
    if fields.get("status") == "confirmed" and fields.get("confirmed_hash") == _digest(body):
        repo.refuse(REFUSALS["spec_confirmed"], slug=args.slug)
    title = re.search(r"^# +(.+?)(?:[ \t]+#+)?[ \t]*$", body, re.M)
    sections = _sections(body)
    missing = [f"## {name}" for name in SPEC_SECTIONS if not sections.get(name, "").strip()]
    if not title or missing:
        repo.refuse(REFUSALS["incomplete"], slug=args.slug,
                    missing=", ".join(([] if title else ["a # title"]) + missing))
    _check_measure(args.slug, body)
    _roadmap_items(args.slug, body)  # a malformed Roadmap section fails here, before the read
    _write(top / rel, _set(text, slug=args.slug, title=title[1], status="draft", saved=repo.now(),
                           confirmed_by=None, confirmed_hash=None))
    repo.commit_state(f"Save the {args.slug} spec as a draft", rel, top=top)
    print(f"Saved {rel} as a draft. Next: forge read {args.slug}")


def spec_confirm(args: argparse.Namespace) -> None:
    top = _start(args, args.slug)
    by = _name(args, args.slug)
    rel, text, fields, body = _spec(top, args.slug)
    status = fields.get("status") or "none"
    if status == "confirmed":
        if fields.get("confirmed_hash") != _digest(body):
            repo.refuse(REFUSALS["not_confirmed_text"], slug=args.slug)
        print(f"{rel} is already confirmed.")
        return
    if status != "draft":
        repo.refuse(REFUSALS["not_draft"], slug=args.slug, status=status)
    _check_measure(args.slug, body)
    notes = f"docs/specs/{args.slug}.read.md"
    read = _text(top / notes)
    record, findings = _front(read)
    if not record.get("read_hash"):
        repo.refuse(REFUSALS["no_read"], slug=args.slug)
    number = read_notes.undisposed(findings)
    if number:
        repo.refuse(REFUSALS["no_disposition"], number=number, slug=args.slug, by=by)
    # The rest of the cold read's gate: its latest round passed and the spec is unchanged since.
    read_notes.gate(args.slug, rel, read, repo.git("hash-object", "--", rel, cwd=top))
    _roadmap_items(args.slug, body)
    _write(top / rel, _set(text, status="confirmed", confirmed_by=f'"{by}"',
                           confirmed_hash=_digest(body)))
    repo.commit_state(f"Confirm the {args.slug} spec", rel, notes, top=top)
    print(f"{rel} is confirmed by {by}. Next: forge roadmap add {args.slug}")


def spec_measure(args: argparse.Namespace) -> None:
    top = _start(args, args.slug)
    result = args.result.strip()
    if not result or not result.isprintable():
        repo.refuse(REFUSALS["bad_result"], slug=args.slug)
    rel, text, fields, body = _spec(top, args.slug)
    if not text:
        repo.refuse(REFUSALS["no_spec"], slug=args.slug)
    if fields.get("status") != "confirmed":
        repo.refuse(REFUSALS["measure_unconfirmed"], slug=args.slug,
                    status=fields.get("status") or "none")
    if fields.get("confirmed_hash") != _digest(body):
        repo.refuse(REFUSALS["not_confirmed_text"], slug=args.slug)
    _check_measure(args.slug, body)
    front = text[:len(text) - len(body)]
    heading = list(re.finditer(r"^## +(.+?)(?:[ \t]+#+)?[ \t]*$", body, re.M))
    at = max(n for n, found in enumerate(heading) if found[1] == "Success measure")  # as _sections
    end = heading[at + 1].start() if at + 1 < len(heading) else len(body)
    cut = heading[at].end() + len(body[heading[at].end():end].rstrip())
    body = body[:cut] + f"\n- Result: {result} ({repo.now()[:10]})" + body[cut:]
    _write(top / rel, _set(front + body, confirmed_hash=_digest(body)))
    repo.commit_state(f"Record the result of the {args.slug} spec's success measure", rel, top=top)
    print(f"Added the result to the Success measure of {rel}; it stays confirmed.")


def due_check(text: str, today: str) -> tuple[str, str] | None:
    """A confirmed spec's title and metric when its check date has come and it has no result yet.

    Whether its stories are done is the caller's to check.
    """
    fields, body = _front(text)
    measure = success_measure(body)
    if (fields.get("status") != "confirmed" or _measure_gaps(measure) or "Result" in measure
            or measure["Check date"] > today):
        return None
    return fields.get("title") or "", measure["Metric"].rstrip(".")


def success_measure(body: str) -> dict[str, str]:
    """The fields of a spec's Success measure, each on one line; {} when it has none."""
    return {match[1]: " ".join(match[2].split())
            for match in MEASURE_LINE.finditer(_sections(body).get("Success measure", ""))}


# --- decisions -------------------------------------------------------------------------


def decision_new(args: argparse.Namespace) -> None:
    top = _start(args, args.slug)
    existing = _decision(top, args.slug, "forge decision new <new-slug>")
    if existing:
        repo.refuse(REFUSALS["decision_exists"], rel=existing, slug=args.slug)
    number = max(_decision_numbers(top), default=0) + 1
    rel = f"docs/decisions/{number:04d}-{args.slug}.md"
    text = DECISION.format(date=repo.now()[:10],
                           title=args.slug.replace("-", " ").capitalize())
    if args.slug == "prototype-plan":
        text += "\n## Demo steps\n<!-- Number one to six demo steps, with the business task first. -->\n"
    if args.slug.endswith("client-signoff"):
        text = text.replace("supersedes: \"\"\n", "supersedes: \"\"\ncustomer: \"\"\n"
                            "approved_via: \"\"\napproved_on: \"\"\ndemo: \"\"\n")
        text += ("\n<!-- Record how the customer replied in approved_via. -->\n"
                 "\n## Signed design\n<!-- The design source used for the demo, if available. -->\n"
                 "\n## Proof\n<!-- Each demo step and its evidence. Unmarked prototypes name a passing test. Use - [ ] 1. Step; tick - [x] only when the client says yes. Screenshots are optional. -->\n"
                 "\n## Decisions\n<!-- What the canvas or prototype proves for production stories. -->\n"
                 "\n## Answers\n<!-- Forge copies docs/product/BRIEF.md's ## Answers section here. -->\n")
    _write(top / rel, text)
    repo.commit_state(f"Propose the {args.slug} decision", rel, top=top)
    print(f"Wrote {rel}; no branch has a higher decision number. Fill it in, then once the human "
          f'confirms in chat: forge decision accept {args.slug} --by "<name>"')


def _spec_lines(top: Path) -> list[tuple[str, int, str]]:
    return [(path.relative_to(top).as_posix(), number, line)
            for path in sorted((top / "docs/specs").rglob("*.md"))
            if path.name != "README.md" and not path.name.endswith(".read.md")
            for number, line in enumerate(_text(path).splitlines(), 1)]


def old_spec_lines(top: Path) -> list[str]:
    # ponytail: misses unnumbered checks and repeated BR rules; widen when a client needs it.
    return [f"{rel}:{number}: {line}" for rel, number, line in _spec_lines(top)
            if re.match(r"[\s>*|-]*(?:\d+\.\s*)?\**(?:VAL|UAT|AC)-\d+\b", line)
            and not RULE_ID.search(line)]


def decision_accept(args: argparse.Namespace) -> None:
    top = _start(args, args.slug)
    by = _name(args, args.slug)
    rel = _decision(top, args.slug, f'forge decision accept NNNN-{args.slug} --by "{by}"')
    if not rel:
        repo.refuse(REFUSALS["no_decision"], slug=args.slug)
    text = _text(top / rel)
    fields, body = _front(text)
    status = fields.get("status") or "proposed"
    prototype_tree = None
    if Path(rel).stem.endswith("-prototype-design"):
        from forge import design

        prototype_tree = design.prototype_tree(top)
    signed = Path(rel).stem.endswith("client-signoff")
    if status == "accepted" and (not prototype_tree or fields.get("design_tree") == prototype_tree):
        print(f"{rel} is already accepted.")
        return
    if status != "proposed" and not (prototype_tree and status == "accepted"):
        repo.refuse(REFUSALS["not_proposed"], rel=rel, status=status)
    plan = Path(rel).stem.endswith("-prototype-plan")
    if plan:
        missing = _plan_gaps(top, body)
        if missing:
            repo.refuse(("The prototype plan needs these changes:\n{gaps}", ""), gaps="\n".join(
                f'- {gap}. Next: fill in the named section, then forge decision accept prototype-plan --by "{by}"'
                for gap in missing))
    sections = _sections(body)
    unfilled = [name for name in DECISION_SECTIONS
                if not re.sub(r"<!--.*?-->", "", sections.get(name, ""), flags=re.S).strip()]
    if unfilled and not signed and not plan:
        repo.refuse(REFUSALS["unfilled"], rel=rel, sections=", ".join(unfilled), slug=args.slug,
                    by=by)
    if signed:
        from forge import fullrun, review, sync

        gaps = []
        sample_data = repo.sample_data(top)
        reason = "" if sample_data else fullrun.green(top, reuse=True)
        if reason:
            gaps.append((reason, fullrun.next_run(top)))

        next_step = f'forge decision accept {args.slug} --by "{by}"'
        working = _working_build(top)
        replied = fields.get("approved_via") or fields.get("approved_on")  # none: review only
        if not fields.get("customer", "").strip():
            gaps.append((f"{rel} needs a customer name for sign-off.",
                         f"write the signer's name in {rel}, then {next_step}"))
        if replied and (plan_text := prototype_plan(top)):
            demo = re.sub(r"<!--.*?-->", "", _sections(plan_text).get("Demo steps", ""), flags=re.S)
            steps = re.findall(r"^\s*\d+[.)]\s+(.+)$", demo, re.M)
            proof = re.sub(r"<!--.*?-->", "", sections.get("Proof", ""), flags=re.S)
            for number, _ in enumerate(steps, 1):
                if not re.search(rf"^\s*- \[[xX]\]\s+{number}[.)]\s+", proof, re.M):
                    gaps.append((f"Demo step {number} is not ticked",
                                 f"record the client's yes in {rel}'s Proof, then {next_step}"))
        brief = _text(top / "docs/product/BRIEF.md")
        quote = _answer_section(brief)
        text = (re.sub(r"(?ms)^## Answers[ \t]*\r?\n.*?(?=^## |\Z)",
                       lambda _: quote + "\n\n", text)
                if _answer_section(text) else text.rstrip() + "\n\n" + quote + "\n")
        if status == "proposed":
            screens = _sections(_text(top / "docs/design/prototype/SCREENS.md"))
            for screen, content in screens.items():
                if not re.search(r"^Build: (?:now|later)[ \t]*$", content, re.M):
                    gaps.append((f"SCREENS.md: {screen} needs Build: now or Build: later",
                                 f"mark the screen's scope, then {next_step}"))
        proof = re.sub(r"<!--.*?-->", "", sections.get("Proof", ""), flags=re.S).strip()
        if working and not proof:
            gaps.append(("This working prototype needs a Proof section with each demo step"
                         + ("." if sample_data else " and its test."),
                         f"fill in {rel}'s Proof section, then {next_step}"))
        if not working:
            base = plan_records.landed_ref(top)
            changed = repo.git("diff", "--name-only", base, cwd=top).splitlines()
            changed += repo.git("ls-files", "--others", "--exclude-standard", cwd=top).splitlines()
            if _app_files(top, changed):
                gaps.append(("Canvas sign-off cannot include app code on its branch.",
                             "forge decision new prototype-plan"))
        product = [line for line in repo.git("ls-tree", "-r", "-z", "HEAD", cwd=top).split("\0")
                   if line and not line.partition("\t")[2].startswith((*review.BOOKKEEPING, "docs/decisions/"))]
        if repo.git("status", "--porcelain", "--", ".", *[f":(exclude){name}" for name in
                    (*review.BOOKKEEPING, "docs/decisions/")], cwd=top):
            gaps.append(("The prototype differs from the reviewed commit.",
                         f"commit the changes, then {next_step}"))
        if gaps:
            repo.refuse(("Client sign-off needs these changes:\n{gaps}", ""), gaps="\n".join(
                f"- {problem} Next: {action}" for problem, action in gaps))
        signoff = json.loads(_text(top / ".factory/client-signoff.json") or "{}")
        previous = signoff.get("review") or {}
        generated_only = False
        if previous.get("commit"):
            changed = repo.git("diff", "--name-only", "-z", previous["commit"], "HEAD", cwd=top).strip("\0").split("\0")
            changed = [name for name in changed if name and not name.startswith(
                (*review.BOOKKEEPING, "docs/decisions/"))]
            generated_only = not (set(changed) - sync.synced(
                top, repo.config(top), previous["commit"], "HEAD", changed))
        checked = _digest(json.dumps([product, quote, [sections.get(name, "") for name in SIGNOFF_SECTIONS],
                                     plan_records.agents_section(top, "Review rules"), constitution(top)]))
        if working and (fields.get("review_checked") != checked or not fields.get("reviewed_commit")):
            evidence = "\n\n".join(f"## {name}\n{sections.get(name, '')}" for name in SIGNOFF_SECTIONS)
            text = _set(text, reviewed_commit=_signoff_review(
                top, args, quote, evidence, unchanged=generated_only,
                sample_data=sample_data), review_checked=checked)
        if not replied:  # so the customer is only asked to approve a reviewed version
            _write(top / rel, text)
            repo.commit_state("Save the sign-off checks", rel, top=top)
            result = "The sign-off review passed" if working else "The sign-off checks passed"
            return print(result + "; you can now ask the customer's named person "
                         "for sign-off. Record their reply in approved_via and approved_on, then "
                         f"{next_step}")
    changed = [rel]
    if prototype_tree:
        text = _set(text, design_tree=prototype_tree)
    old = fields.get("supersedes")
    if old:
        old_rel = _decision(top, old, f'forge decision accept {args.slug} --by "{by}"',
                            f"supersedes: {old} in {rel}")
        if not old_rel or old_rel == rel:
            repo.refuse(REFUSALS["no_superseded"], rel=rel, old=old, slug=args.slug, by=by)
        _write(top / old_rel, _set(_text(top / old_rel), status="superseded",
                                   superseded_by=Path(rel).stem))
        changed.append(old_rel)
    _write(top / rel, _set(text, status="accepted", confirmed_by=f'"{by}"'))
    repo.commit_state(f"Accept the {args.slug} decision", *changed, top=top)
    also = f"; {changed[1]} is now superseded" if old else ""
    print(f"Accepted {rel}, confirmed by {by}{also}.")
    if signed:
        print("The app constitution comes next.")
    rules = sorted(set(RULE_ID.findall(re.sub(r"<!--.*?-->", "", body, flags=re.S))),
                   key=lambda rule: int(rule[2:]))
    if rules:
        # ponytail: IDs repeat across specs; read only named specs if this gets noisy.
        lines = [f"{path}:{number}: {line}" for path, number, line in _spec_lines(top)
                 if any(re.search(rf"\b{re.escape(rule)}\b", line) for rule in rules)]
        if lines:
            print(f"These spec lines name {', '.join(rules)}; in this change, update each one "
                  "that no longer fits the decision:")
            print("\n".join(lines))


def tested_product(top: Path, *, clean: bool = False) -> str:
    """Identify the committed product that sign-off reviews, excluding its decision records."""
    from forge import review

    excluded = (*review.BOOKKEEPING, "docs/decisions/")
    # Generated test output is untracked; only the start must also be free of test inputs
    # that the review clone cannot see.
    if repo.git("status", "--porcelain", *([] if clean else ["--untracked-files=no"]), "--", ".",
                *(f":(exclude){name}" for name in excluded), cwd=top):
        return ""
    entries = repo.git("ls-tree", "-r", "-z", "--full-tree", "HEAD", cwd=top).split("\0")
    files = [entry for entry in entries if not entry.partition("\t")[2].startswith(excluded)]
    return hashlib.sha256("\0".join(files).encode("utf-8")).hexdigest()


def _app_files(top: Path, names: list[str], ref: str | None = None) -> list[str]:
    from forge import init, sync

    scaffold = init._scaffold(top, "yes")
    candidates = [name for name in names if name and name not in scaffold and not name.lower().endswith(".md")
                  and not name.startswith(("docs/", "plans/", ".factory/", ".forge/", ".github/", ".claude/", ".codex/"))]
    if candidates:
        shipped = sync.files(top, repo.config(top), check_syntax=False, ui_paths=())
        candidates = [name for name in candidates if name not in shipped]
    if not candidates:
        return []
    python_entry = "apps/api/app/main.py"
    python = plan_records.show(top, ref, python_entry) is not None if ref else (top / python_entry).is_file()
    sources = init._starter_files("python" if python else "react")
    # Init's untouched starter is a canvas shell; edits to its source are app code.
    return [name for name in candidates if (template := sources.get(name)) is None
            or (plan_records.show(top, ref, name) if ref else _text(top / name)) != _text(template)]


def _signoff_known(top: Path, result: dict[str, Any], round_number: int) -> None:
    """Settle lesser product findings before any stop, question or repair uses them."""
    from forge import review, score

    result["blocking_level"] = "P0"
    opened = score.open_findings(result)
    lesser = [n for n, finding in enumerate(result.get("findings", []), 1)
              if finding in opened and finding["priority"] != "P0" and not score.holds(finding, "P0")]
    if not lesser:
        return
    result.setdefault("dismissals", []).extend(
        {"finding": number, "because": "known: below the prototype sign-off bar"} for number in lesser)
    item, state = review.branch_item(repo.current_branch(top), top)
    known = score.remember([], result, round_number, {})
    identities = {score.identity(entry["file"], entry["title"]) for entry in known}
    state["known"] = [entry for entry in state.get("known", [])
                      if score.identity(entry["file"], entry["title"]) not in identities] + known
    repo.write_state(item, state, top)
    repo.commit_state("Keep lesser sign-off findings as known issues", repo.state_path(item), top=top)


def _signoff_review(top: Path, args: argparse.Namespace, answers: str, evidence: str,
                    *, unchanged: bool = False, sample_data: bool = False) -> str:
    """Keep sign-off rounds in the record across squash merges and reuse owner choices."""
    from forge import ask_tool, close, review, score

    rel = ".factory/client-signoff.json"
    document = json.loads(_text(top / rel) or "{}")
    saved = document
    previous = saved.get("review") or {}
    inputs = _digest(json.dumps([answers, evidence, plan_records.agents_section(top, "Review rules"), constitution(top)]))
    history = saved.get("rounds") or review._history(
        top, "client-signoff", "", previous, path=rel)
    if previous:
        _signoff_known(top, previous, len(history))
        history[-1] = previous
        saved["rounds"] = history
        opened = score.open_findings(previous)
        saved["stop"] = bool(opened and (saved.get("stop") or sample_data)
                             and (sample_data or not any(f["priority"] == "P0" for f in opened)))
        _write(top / rel, json.dumps(document, indent=2) + "\n")
        repo.commit_state("Apply the prototype bar to saved sign-off findings", rel, top=top)
    choice, reason = getattr(args, "resolve", None), getattr(args, "reason", None)
    next_step = SIGNOFF_CHOICE
    if choice or reason is not None:
        if not saved.get("stop") or not choice or not reason or not reason.strip():
            repo.refuse(("Record the owner's choice only after sign-off stops, with a reason.", next_step))
        resolve_token = ask_tool.verify_resolve(
            top, "client-signoff", choice, kind="signoff",
            stop_at=(saved.get("owner_wait") or {}).get("at"), title="Client sign-off",
            identity=ask_tool.signoff_identity(saved))
        if choice != "more":
            item, state = review.branch_item(repo.current_branch(top), top)
            opened = score.open_findings(previous)
            if choice == "split":
                details = "; ".join(f"{f['title']} ({f['file']}:{f['line']})" for f in opened)
                follow_up = close._start_follow_up(top, state, f"Sign-off findings: {details}",
                                                   f"A review no longer finds: {details}")
                for finding in opened:
                    finding["follow_up"] = f"Split into follow-up fix {follow_up}"
            previous.setdefault("dismissals", []).extend(
                {"finding": number, "because": f"Human chose {choice}: {reason.strip()}", "accepted": True,
                 "accepted_commit": repo.git("rev-parse", "HEAD", cwd=top)}
                for number, finding in enumerate(previous["findings"], 1)
                if finding in opened and (finding["priority"] != "P0" or sample_data))
            known = score.remember([], previous, len(history), {})
            identities = {score.identity(entry["file"], entry["title"]) for entry in known}
            state["known"] = [entry for entry in state.get("known", [])
                              if score.identity(entry["file"], entry["title"]) not in identities] + known
            repo.write_state(item, state, top)
            repo.commit_state("Record the owner's sign-off findings", repo.state_path(item), top=top)
        saved["stop"] = False
        if wait := saved.pop("owner_wait", None):
            repo.record_event(top, "client-signoff", "owner wait end", wait_id=wait["wait_id"])
        saved["choice"] = {"resolve": choice, "reason": reason.strip()}
        history[-1] = previous
        saved["rounds"] = history
        _write(top / rel, json.dumps(document, indent=2) + "\n")
        repo.commit_state("Record the owner's sign-off choice", rel, top=top)
        ask_tool.consume_resolve(top, resolve_token)
    if saved.get("stop") and unchanged:
        repo.refuse((signoff_question(top, previous, sample_data=sample_data), next_step))
    if (unchanged and not score.open_findings(previous) and choice != "more"
            and (choice in ("accept", "split") or saved.get("inputs") == inputs)):
        return previous["commit"]
    skill = (Path(__file__).parents[1] / "templates" / "skill.md").read_text(encoding="utf-8")
    table = re.search(r"^\| Topic \|.*?(?=\n\n)", skill, re.M | re.S)
    block = (Path(__file__).parents[1] / "templates" / "review.md").read_text(encoding="utf-8")
    marker = "<!-- sample-signoff -->\n" if sample_data else "<!-- signoff -->\n"
    prompt = string.Template(block.split(marker, 1)[1].split("\n<!-- ", 1)[0]).substitute(
        answers=answers, topics=table[0] if table else "")
    prompt += ("\n\n## Earlier gap checks (context only, no repair round)\n" if sample_data
               else "\n\n## Earlier review rounds\n")
    prompt += "\n\n".join(review._previous(old) for old in history) or "- none"
    prompt += "\n\nSettled findings:\n" + review._accepted(top, "client-signoff", history)
    if evidence and not sample_data:
        prompt += ("\n\n" + evidence + "\n\nCheck every demo workflow step against the brief. "
                   "Each step must name a passing test. Refuse a missing step, a missing test, "
                   "or a test without evidence that it passes. Proof covers the prototype demo, "
                   "not the production build."
                   "\n\n## Test evidence\n"
                   f"The full test run on {repo.default_branch(top)} passed "
                   "(forge-full-suite). Client sign-off checked this result before this review. "
                   "Use this green full run as passing evidence for the tests named in Proof. "
                   "No separate forge test run is required.")
    only = None
    design_unread = False
    if sample_data:
        from forge import design

        names = [name for name in repo.git("ls-tree", "-r", "--name-only", "-z", "HEAD", cwd=top).split("\0") if name]
        patterns = repo.config(top)["interfaces"]
        router = re.compile(r"\b(?:createBrowserRouter|createHashRouter|createMemoryRouter|useRoutes|RouterProvider)\b|<Route\b|@\w+\.(?:route|get|post|put|patch|delete)\(")
        only = {name for name in names if name == "docs/product/BRIEF.md"
                or name.startswith("docs/design/prototype/")}
        for name in names:
            path = top / name
            if (not path.is_file() or name.startswith(("docs/", "plans/", "."))
                    or any(part in ("tests", "test", "__tests__") for part in Path(name).parts)
                    or re.search(r"(?:^|/)(?:test_|[^/]+\.(?:test|spec)\.)", name)):
                continue
            if (any(fnmatchcase(name, pattern) or fnmatchcase(name, pattern.replace("**/", ""))
                    for pattern in patterns)
                    or re.search(r"(?:^|/)(?:router|routes)\.[^/]+$", name)
                    or router.search(path.read_text(encoding="utf-8", errors="replace"))):
                only.add(name)
        source = design.source(top)
        design_unread = not source
        screens = re.search(r"(?m)^- Screens:.*$", _text(top / "docs/product/BRIEF.md"))
        prompt += "\n\n## Design source\n" + (source or (screens[0] if screens else "No design link, saved pages or screen list."))
        prompt += ("\nRead the design link when your host can. Otherwise read the saved design pages, "
                   "or use the brief's Screens list. If you cannot read the design, report a low-score "
                   "note titled Design not read and ask for the screen list. This never blocks sign-off.")
    result = review.run(top, "client-signoff", {"signoff_history": history}, repo.config(top),
                        "", {}, previous, signoff_prompt=prompt, images=set(), only=only)
    if design_unread or sample_data and any("design not read" in finding["title"].lower() for finding in result["findings"]):
        print("The design was not read. Next: ask the person for the screen list in docs/product/BRIEF.md.")
    _signoff_known(top, result, len(history) + 1)
    opened = score.open_findings(result)
    critical = any(f["priority"] == "P0" for f in opened)
    held = [(n, f) for n, f in enumerate(result["findings"], 1) if f in opened]
    saved.update(review=result, rounds=history + [result], inputs=inputs,
                 stop=bool(held and (sample_data or len(history) + 1 >= 2 and not critical)))
    if saved["stop"]:
        at = repo.now()
        saved["owner_wait"] = {"at": at, "wait_id": repo.record_event(
            top, "client-signoff", "owner wait start", reason="sign-off", at=at)}
    _write(top / rel, json.dumps(document, indent=2) + "\n")
    repo.commit_state("Record the client sign-off review", rel, top=top)
    if saved["stop"]:
        repo.refuse((signoff_question(top, result, sample_data=sample_data), next_step))
    if critical or held:
        from shlex import quote

        details = "; ".join(f"{f['title']} ({f['file']}:{f['line']})"
                            for _, f in held)
        repair = (f"forge fix start {quote(f'Sign-off findings: {details}')} "
                  f"--done {quote(f'A review no longer finds: {details}')} --kind mechanical "
                  f"--parent {quote(repo.current_branch(top))}")
        problem = "Customer sign-off review found a blocking issue: " + "; ".join(f["title"] for f in opened)
        repo.refuse((problem + ".", repair +
            '\nThen fix and merge it, then from the repair checkout run '
            'forge decision accept client-signoff --by "<name>"'))
    return result["commit"]


def prototype_plan(top: Path, ref: str | None = None) -> str:
    """Read an accepted plan from a ref, or the checkout and default branch."""
    base = ref or plan_records.landed_ref(top)
    names = repo.git("ls-tree", "-r", "--name-only", base, "--", "docs/decisions", cwd=top).splitlines()
    if ref is None:
        names += [path.relative_to(top).as_posix() for path in (top / "docs/decisions").glob("*.md")]
    for name in set(names):
        if not re.fullmatch(r"docs/decisions/\d{4,}-prototype-plan\.md", name):
            continue
        texts = ((_text(top / name), plan_records.show(top, base, name) or "") if ref is None
                 else (plan_records.show(top, base, name) or "",))
        for text in texts:
            fields, body = _front(text)
            if fields.get("status") == "accepted":
                return body
    return ""


def _working_build(top: Path) -> bool:
    if prototype_plan(top):
        return True
    base = plan_records.landed_ref(top)
    names = repo.git("ls-tree", "-r", "--name-only", base, "--", "docs/decisions", cwd=top).splitlines()
    names += [path.relative_to(top).as_posix() for path in (top / "docs/decisions").glob("*.md")]
    for name in set(names):
        if name.endswith("-prototype-build.md") and any(
                _front(text)[0].get("status") == "accepted" for text in
                (_text(top / name), plan_records.show(top, base, name) or "")):
            return True
    history = repo.git("log", "--format=", "--name-only", "--first-parent", base, cwd=top).splitlines()
    return bool(_app_files(top, history, base))


def constitution(top: Path) -> str:
    """The approved constitution on the default branch as last fetched, or no text."""
    ref = plan_records.landed_ref(top)
    text = plan_records.show(top, ref, "docs/product/CONSTITUTION.md")
    if text is None:
        return ""
    # Next already lists the default branch while checking dependency refreshes.
    names = repo.command_fact(("default file names", ref), top,
                             lambda: repo.git("ls-tree", "-r", "-z", "--name-only", ref, cwd=top))
    for name in names.split("\0"):
        if re.fullmatch(r"docs/decisions/\d{4}-(?:app-constitution|prototype-plan)\.md", name):
            fields, _ = _front(plan_records.show(top, ref, name) or "")
            if fields.get("status") == "accepted":
                return text
    return ""


def sample_data_off(top: Path, item: str) -> dict[str, Any]:
    """Real data needs its personal-data answer before the settings change can close."""
    from forge import nextstep

    cfg = repo.config(top)
    base = repo.git("merge-base", "HEAD", plan_records.landed_ref(top), cwd=top)
    if repo.sample_data(top, ref=base) and not repo.sample_data(top, cfg):
        answers = nextstep.parse_answers(top).get("Personal data", [])
        if ("Personal data" in nextstep.open_must_answer_topics(top)
                or len(answers) == 1 and answers[0]
                and answers[0][0].strip().lower() in ("ask the client", "later", "not known yet")):
            repo.refuse(("Personal data needs a settled answer before sample_data turns off.",
                         "write and commit the Personal data answer in docs/product/BRIEF.md, then forge close {item}"), item=item)
    return cfg


def _plan_gaps(top: Path, body: str) -> list[str]:
    from forge import nextstep

    page = top / "docs/product/CONSTITUTION.md"
    missing = [] if page.is_file() else ["docs/product/CONSTITUTION.md is missing"]
    sections = _sections(re.sub(r"<!--.*?-->", "", _text(page), flags=re.S))
    for name in ("Defaults", "Roles", "Architecture choices"):
        if not sections.get(name, "").strip():
            missing.append(f"## {name} has no text")
    if repo.is_prototype(top):
        steps = _sections(re.sub(r"<!--.*?-->", "", body, flags=re.S)).get("Demo steps", "")
        if not 1 <= len(re.findall(r"^\s*\d+[.)]\s+\S", steps, re.M)) <= 6:
            missing.append("## Demo steps needs one to six numbered steps")
    brief = _sections(re.sub(r"<!--.*?-->", "", _text(top / "docs/product/BRIEF.md"), flags=re.S))
    for name in ("Summary", "Users", "Things it keeps track of"):
        if not brief.get(name, "").strip():
            missing.append(f"docs/product/BRIEF.md needs ## {name}")
    if not repo.is_prototype(top) and not repo.sample_data(top) and "Personal data" in nextstep.open_must_answer_topics(top):
        missing.append("Personal data needs a settled answer in docs/product/BRIEF.md")
    return missing


# --- the roadmap -----------------------------------------------------------------------


def roadmap_add(args: argparse.Namespace) -> None:
    slug = args.spec
    top = _start(args, slug)
    if (top / "forge.toml").is_file() and repo.is_prototype(top):
        repo.refuse(plan_records.STORY_REFUSALS["prototype"])
    rel, _, fields, body = _spec(top, slug)
    if fields.get("status") != "confirmed":
        repo.refuse(REFUSALS["unconfirmed"], slug=slug, status=fields.get("status") or "none")
    if fields.get("confirmed_hash") != _digest(body):
        repo.refuse(REFUSALS["not_confirmed_text"], slug=slug)
    wanted = _roadmap_items(slug, body)
    items = repo.roadmap(top)  # refuses a roadmap it can't read
    taken = {item["key"]: item.get("spec") for item in items}
    for key in wanted:
        if key in taken and taken[key] != rel:
            repo.refuse(REFUSALS["roadmap_section"], slug=slug,
                        problem=f"{key} is already on the roadmap for {taken[key] or 'no spec'}")
    new = [key for key in wanted if key not in taken]
    if not new:
        print(f"{ROADMAP} already has every item in {rel}.")
        return
    plan_records.add_to_roadmap(top, [{"key": key, "title": wanted[key], "spec": rel} for key in new])
    repo.commit_state(f"Add {', '.join(new)} to the roadmap from the {slug} spec", ROADMAP, top=top)
    print(f"Added {', '.join(new)} to {ROADMAP} from {rel}.")


def roadmap_retire(args: argparse.Namespace) -> None:
    key, slug = args.key, args.by
    top = _start(args, slug)
    rel = _spec(top, slug)[0]
    items = repo.roadmap(top)  # refuses a roadmap it can't read
    item = next((item for item in items if item["key"] == key), None)
    if item is None:
        repo.refuse(REFUSALS["not_on_roadmap"], key=key, spec=slug)
    started = repo.read_state(key, top) is not None or repo.git(
        "for-each-ref", f"refs/heads/story/{key}", f"refs/remotes/origin/story/{key}", cwd=top)
    current = item.get("status") or "pending"
    status = "started" if started and current == "pending" else current
    if status != "pending":
        repo.refuse(REFUSALS["not_pending"], key=key, status=status or "without a status")
    if not (top / rel).is_file():
        repo.refuse(REFUSALS["no_spec"], slug=slug)
    item.update(status="superseded", superseded_by=rel)
    data = plan_records.json_of(_text(top / ROADMAP))
    data["items"] = items
    _write(top / ROADMAP, json.dumps(data, indent=2) + "\n")
    repo.commit_state(f"Retire {key} from the roadmap; the {slug} spec replaces it", ROADMAP, top=top)
    print(f"{key} is retired on {ROADMAP}, superseded by {rel}.")


# --- helpers ---------------------------------------------------------------------------


def _start(args: argparse.Namespace, slug: str) -> Path:
    """The checkout's top, once the slug is sound and the branch is a Forge fix or story."""
    if not SLUG.fullmatch(slug):  # also keeps every path under docs/
        fixed = "-".join(re.findall(r"[a-z0-9]+", slug.lower())) or "my-slug"
        by = f' --by "{args.by}"' if getattr(args, "by", None) else ""
        repo.refuse(REFUSALS["bad_slug"], slug=slug, next=f"forge {args.words} {fixed}{by}")
    top = repo.root()
    # ponytail: reuse CORE's branch rule, checked before any write so main never changes.
    branch = repo._work_branch(top)  # pyright: ignore[reportPrivateUsage] -- shared branch guard
    lane = LANE.fullmatch(branch)
    if not lane or repo.read_state(lane["fix"] or lane["key"], top) is None:
        repo.refuse(REFUSALS["not_lane"], branch=branch)
    return top


def _name(args: argparse.Namespace, slug: str) -> str:
    by = args.by.strip()
    if not by or not by.isprintable():
        repo.refuse(REFUSALS["bad_name"], words=args.words, slug=slug)
    return by


def _spec(top: Path, slug: str) -> tuple[str, str, dict[str, str], str]:
    """A spec's path, text, frontmatter and body; the text is empty when there is no spec."""
    rel = f"docs/specs/{slug}.md"
    text = _text(top / rel)
    return (rel, text, *_front(text))


def _digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _measure_gaps(measure: dict[str, str]) -> list[str]:
    """The Success measure lines that are missing, empty or (the check date) not a real date."""
    gaps = [line for name, line in MEASURE_FIELDS.items() if not measure.get(name)]
    when = measure.get("Check date")
    if when:
        try:
            date.fromisoformat(when if re.fullmatch(r"\d{4}-\d{2}-\d{2}", when) else "")
        except ValueError:
            gaps.append(MEASURE_FIELDS["Check date"])
    return gaps


def _check_measure(slug: str, body: str) -> None:
    gaps = _measure_gaps(success_measure(body))
    if gaps:
        repo.refuse(REFUSALS["no_measure"], slug=slug, missing=", ".join(gaps))


def _roadmap_items(slug: str, body: str) -> dict[str, str]:
    """The `- KEY: title` lines of a spec's Roadmap section, by key; refuses any other line."""
    items: dict[str, str] = {}
    for line in _sections(body).get("Roadmap", "").strip().splitlines():
        match = ROADMAP_LINE.fullmatch(line.strip())
        if not match or match[1] in items:
            problem = f"{match[1]} is listed twice" if match else f"{line.strip()!r} is not one"
            repo.refuse(REFUSALS["roadmap_section"], slug=slug, problem=problem)
        items[match[1]] = match[2]
    if not items:
        repo.refuse(REFUSALS["roadmap_section"], slug=slug, problem="it has none")
    return items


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
        repo.refuse(REFUSALS["ambiguous"], name=called or name, found=", ".join(found),
                    next=next_step)
    return found[0] if found else ""


def _decision_numbers(top: Path) -> set[int]:
    """Decision numbers in this checkout or ever on any branch, local or fetched."""
    # ponytail: one walk of all history; per-ref `git ls-tree` if that gets slow.
    names = repo.git("log", "--all", "--format=", "--name-only", "--", "docs/decisions/",
                     cwd=top).splitlines()
    names += [path.name for path in (top / "docs" / "decisions").glob("*.md")]
    return {int(match[1]) for name in names if (match := re.match(r"(\d{4})-", Path(name).name))}


def _set(text: str, **changes: str | None) -> str:
    """The doc with these frontmatter fields set (None removes one); other lines stay as they are."""
    match = FRONTMATTER.match(text)
    lines = match[1].splitlines() if match else []
    for key, value in changes.items():
        keys = [line.partition(":")[0].strip() for line in lines]
        line = [] if value is None else [f"{key}: {value}"]
        if key in keys:
            lines[keys.index(key):keys.index(key) + 1] = line
        else:
            lines += line
    body = text[match.end():] if match else "\n" + text
    return "---\n" + "\n".join(lines) + "\n---\n" + body


def _sections(body: str) -> dict[str, str]:
    """A Markdown body's `## ` sections, by title."""
    # ponytail: fenced code isn't skipped, so a `## ` line inside a code block starts a section.
    parts = re.split(r"^## +(.+?)(?:[ \t]+#+)?[ \t]*$", body, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


def _answer_section(body: str) -> str:
    match = re.search(r"(?ms)^## Answers[ \t]*\r?\n.*?(?=^## |\Z)", body)
    return "\n".join(line.rstrip() for line in match[0].splitlines()).rstrip() if match else ""


COMMANDS = [
    {"words": "spec save", "run": "spec_save", "changes_state": True,
     "help": "Save a spec as a draft", "args": [(('slug',), {})], "position": 170,
     "listing": "| `forge spec save <slug>` | Saves a spec as a draft |"},
    {"words": "spec confirm", "run": "spec_confirm", "changes_state": True,
     "help": "Mark a spec confirmed after the human confirms in chat",
     "args": [(('slug',), {}), (('--by',), {"required": True, "metavar": "NAME"})],
     "position": 180,
     "listing": "| `forge spec confirm <slug> --by \"<name>\"` | Marks a spec confirmed after the human confirms it in chat |"},
    {"words": "spec measure", "run": "spec_measure", "changes_state": True,
     "help": "Record the measured result in a confirmed spec's Success measure; it stays confirmed",
     "args": [(('slug',), {}), (('--result',), {"required": True, "metavar": "TEXT"})],
     "position": 190,
     "listing": '| `forge spec measure <slug> --result "<text>"` | Records the measured result in a confirmed spec\'s Success measure, dated today; the spec stays confirmed. `forge next` lists the check once every story from the spec is done and its check date has passed |'},
    {"words": "decision new", "run": "decision_new", "changes_state": True,
     "help": "Write a decision record", "args": [(('slug',), {})], "position": 210,
     "listing": "| `forge decision new <slug>` | Writes a decision record |"},
    {"words": "decision accept", "run": "decision_accept", "changes_state": True,
     "help": "Accept a decision after the human confirms in chat",
     "args": [(('slug',), {}), (('--by',), {"required": True, "metavar": "NAME"}),
              (('--resolve',), {"choices": ["accept", "more", "split"]}),
              (('--reason',), {"help": "The owner's choice after a sign-off review stop"})],
     "position": 220,
     "listing": "| `forge decision accept <slug> --by \"<name>\"` | Accepts a decision after the human confirms it in chat, and lists the spec lines that name a rule ID it names |"},
    {"words": "roadmap add", "run": "roadmap_add", "changes_state": True,
     "help": "Add roadmap items from a confirmed spec", "args": [(('spec',), {})],
     "position": 230,
     "listing": "| `forge roadmap add <spec>` | Adds roadmap items from a confirmed spec |"},
    {"words": "roadmap retire", "run": "roadmap_retire", "changes_state": True,
     "help": "Mark a pending roadmap item superseded by the spec that replaces it",
     "args": [(('key',), {}), (('--by',), {"required": True, "metavar": "SPEC"})],
     "position": 235,
     "listing": "| `forge roadmap retire <KEY> --by <spec>` | Marks a pending roadmap item superseded by the spec that replaces it; `forge next` and the board stop showing it |"},
]

GROUP_HELP = {
    "spec": "Save and confirm specs, weigh whether a build pays back, and record its result",
    "decision": "Write, accept, list and answer decisions",
    "roadmap": "Add and retire roadmap items",
}
