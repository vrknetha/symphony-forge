"""The design folder bound by a story approval, and the prototype's design decision."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path, PurePosixPath

from forge.workflows import repo_runtime as repo
from forge.workflows import plan_records, read_notes, resources, ui_checks

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
SIGNOFF_SECTIONS = ("Signed design", "Proof", "Decisions")


def prototype_plan(top: Path, ref: str | None = None) -> str:
    """Read an accepted plan from a ref, or the checkout and default branch."""
    base = ref or plan_records.landed_ref(top)
    names = repo.git("ls-tree", "-r", "--name-only", base, "--", "docs/decisions", cwd=top).splitlines()
    if ref is None:
        names += [path.relative_to(top).as_posix() for path in (top / "docs/decisions").glob("*.md")]
    for name in set(names):
        if not re.fullmatch(r"docs/decisions/\d{4,}-prototype-plan\.md", name):
            continue
        texts = ((plan_records._text(top / name), plan_records.show(top, base, name) or "") if ref is None
                 else (plan_records.show(top, base, name) or "",))
        for text in texts:
            fields, body = read_notes._record(text)
            if fields.get("status") == "accepted":
                return body
    return ""


def handoff(top: Path) -> dict[str, str]:
    """Seed each production plan from the accepted sign-off on its starting branch."""
    result = {"proven": "", "design": "Design: docs/design/<KEY>/ (<tree id>)"}
    if not (top / "forge.toml").is_file() or repo.config(top)["repo"] != "client":
        return result
    pinned = repo.config(top)["signoff"]
    for path in sorted((top / "docs/decisions").glob("*.md"), reverse=True):
        name = path.relative_to(top).as_posix()
        if (pinned and name != pinned) or (not pinned and not repo.SIGNOFF.fullmatch(name)):
            continue
        text = path.read_text(encoding="utf-8")
        front = read_notes.FRONTMATTER.match(text)
        if not front or not re.search(r"^status:\s*[\"']?accepted[\"']?\s*$", front[1], re.M):
            continue
        sections = plan_records.sections(text)
        evidence = [f"### {heading}\n\n{sections[heading].strip()}"
                    for heading in SIGNOFF_SECTIONS if sections.get(heading, "").strip()]
        if evidence:
            result["proven"] = "## Proven by the prototype\n\n" + "\n\n".join(evidence)
        signed = re.search(r"^docs/design/[^/\s]+/ \((?:[0-9a-f]{40}|[0-9a-f]{64})\)[ \t]*$",
                           sections.get("Signed design", ""), re.M)
        if signed:
            result["design"] = f"Design: {signed[0].strip()}"
        return result  # Older sign-offs may have none of these sections; invent no evidence.
    return result


def has_app_code(top: Path, ref: str, base: str = "") -> bool:
    """App changes exclude the canvas, records and files Forge itself writes.

    Without a base, inspect history: deleting an old app does not undo its working build.
    """
    skeleton = resources.TEMPLATES / "skeleton"
    scaffold = {"forge.toml", "plans/roadmap.json"}
    scaffold.update(path.relative_to(skeleton).as_posix()
                    for path in skeleton.rglob("*") if path.is_file())
    from forge.workflows import sync_output as sync

    managed = repo.command_fact(("prototype managed paths",), top,
        lambda: {*scaffold, *sync.files(top, repo.config(top), check_syntax=False, ui_paths=())})
    folders = ("docs/", "plans/", ".factory/", ".forge/", ".github/", ".claude/", ".codex/")
    # Folder exclusions already cover shipped skills; do not repeat every file on Windows argv.
    excluded = [f":(exclude,literal){name}" for name in managed if not name.startswith(folders)]
    excluded += [f":(exclude,glob){name}**" for name in
                 folders]
    excluded.append(":(exclude,glob,icase)**/*.md")
    args = (("diff", "--name-only", "--no-renames", f"{base}...{ref}") if base else
            ("log", "--first-parent", "--diff-merges=first-parent", "--format=", "--name-only", ref))
    return bool(repo.git(*args, "--", ".", *excluded, cwd=top))


def working_build(top: Path, base: str) -> bool:
    def find() -> bool:
        for ref in ("HEAD", base):
            if prototype_plan(top, ref):
                return True
            names = repo.git("ls-tree", "-r", "--name-only", ref, "--", "docs/decisions", cwd=top)
            for name in names.splitlines():
                if not re.fullmatch(r"docs/decisions/\d{4,}-prototype-build\.md", name):
                    continue
                front = read_notes.FRONTMATTER.match(plan_records.show(top, ref, name) or "")
                if front and re.search(r"^status:\s*[\"']?accepted[\"']?\s*$", front[1], re.M):
                    return True
        return has_app_code(top, base)

    return repo.command_fact(("prototype working build", base), top, find)


def require_working_build(top: Path, base: str) -> None:
    if (repo.is_prototype(top, refs=(base, "HEAD")) and has_app_code(top, "HEAD", base)
            and not working_build(top, base)):
        repo.refuse(("This prototype needs the owner's approved plan before app code can merge.",
                     "forge decision new prototype-plan"))


ID_LINE = re.compile(r"(?m)^(Design: docs/design/[^/\s]+/) \((?:[0-9a-f]{40}|[0-9a-f]{64})\)[ \t]*$")


def kept_plan(top: Path, key: str) -> str:
    """The plan a design part's close checks its folder against. When an approved story's part redrew
    the screens and the plan differs only in the Design line's tree id (in What changes for you, not
    Done when), keep the approval and the passed read for the new text and return that text."""
    old = plan_records.show(top, plan_records.plan_ref(top, key), f"plans/{key}.md") or ""
    new = plan_records.show(top, "HEAD", f"plans/{key}.md") or ""
    state, was, now = repo.read_state(key, top) or {}, plan_records.sections(old), plan_records.sections(new)
    approval = state.get("approval") or {}
    if (old == new or not approval.get("hash")
            or approval["hash"] not in (plan_records.approval_hash(old), plan_records.approval_hash(new))
            or not all(name in now for name in plan_records.APPROVED)
            or now["Done when"] != was["Done when"]
            or not ID_LINE.search(was["What changes for you"]) or not ID_LINE.search(now["What changes for you"])
            or ID_LINE.sub(r"\1", was["What changes for you"]) != ID_LINE.sub(r"\1", now["What changes for you"])):
        return old
    if approval["hash"] == plan_records.approval_hash(new):
        return new  # an earlier close already kept the approval in this checkout
    notes = top / "plans" / f"{key}.read.md"
    record, findings = read_notes._record(plan_records._text(notes))  # pyright: ignore[reportPrivateUsage] -- shared internal helper
    if not record.get("read_hash") or plan_records.changed_since_read(record["read_hash"], plan_records._store(top, old.encode("utf-8")), old, top):  # pyright: ignore[reportPrivateUsage] -- shared internal helper
        return old  # the old plan was not the one read
    digest = plan_records._store(top, new.encode("utf-8"))  # pyright: ignore[reportPrivateUsage] -- shared internal helper
    plan_records._write(notes, read_notes._notes({**record, "read_hash": digest, "doc_seen": digest}, findings))  # pyright: ignore[reportPrivateUsage] -- shared internal helper
    state["approval"] = {**approval, "hash": plan_records.approval_hash(new)}
    rel = repo.write_state(key, state, top)
    repo.commit_state(f"Keep the approval after the redraw of {key}", rel, f"plans/{key}.read.md", top=top)
    return new


def _design_none_ok(line: str) -> bool:
    prefix = "Design: none ("
    if not line.startswith(prefix):
        return False
    depth = 1
    for index in range(len(prefix), len(line)):
        char = line[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                reason = line[len(prefix):index]
                return bool(reason) and reason == reason.strip() and line[index + 1:] in ("", ".")
    return False


def check(top: Path, text: str, ref: str | None = None, *, required: bool = True) -> str | None:
    body = plan_records.sections(text).get("What changes for you", "").strip()
    if not required and not re.search(r"^Design:", body, re.M):
        return None  # Existing approvals adopt the rule at their next read and approval.
    if not any(row["User-facing"].lower() in ("yes", "true") for row in plan_records.parse(text)["tasks"]):
        return None
    line = body.splitlines()[-1] if body else ""
    if line.startswith("Design: none"):
        if _design_none_ok(line) and len(re.findall(r"^Design:", body, re.M)) == 1:
            return None
        repo.refuse(("A story with no canvas needs a reason for its small screen changes.",
                     "end What changes for you with Design: none (<why>), then forge read <KEY>"))
    match = re.fullmatch(r"Design: (docs/design/[^/\s]+/) \(([0-9a-f]{40}|[0-9a-f]{64})\)", line)
    next_step = ('save the screens and images in docs/design/<KEY>/, add '
                 'Design: docs/design/<KEY>/ (<tree id>) at the end of What changes for you, '
                 'then run forge read <KEY>')
    if not match or len(re.findall(r"^Design:", body, re.M)) != 1:
        repo.refuse(("This user-facing story needs its design folder and tree id in the approved text.", next_step))
    folder, expected = match.groups()
    if PurePosixPath(folder).name in {".", ".."}:
        repo.refuse(("The design folder must be inside docs/design/.", next_step))
    actual, files = repo.command_fact(("design snapshot", top.resolve(), folder, ref), top,
                                     lambda: snapshot(top, folder, ref))
    if not any(PurePosixPath(name).suffix.lower() in IMAGES for name in files):
        repo.refuse(("The design folder has no screen images.", next_step))
    if actual != expected:
        repo.refuse(("The design folder changed; its tree id no longer matches the plan.", next_step))
    if required:
        if not (top / "DESIGN.md").is_file():
            repo.refuse(("DESIGN.md is missing from the repo root.",
                         "write the app's look in DESIGN.md, then run forge read <KEY>"))
        problems = ui_checks.problems(top, [folder + name for name in files
                                           if PurePosixPath(name).suffix.lower() == ".html"])
        if problems:
            repo.refuse(("The design folder fails the design checks:\n" + "\n".join(problems),
                         "fix the named files, or add the shown waiver with a reason, then run forge read <KEY>"))
    return folder


def waiting_digest(key: str, top: Path, *, include_dropped: bool = False) -> str | None:
    """The story doc's section hash when the story waits for a first or renewed approval."""
    try:
        state = repo.read_state(key, top)
    except repo.Refused as exc:
        from forge.state import item_records
        if not item_records.is_conflict_refusal(exc):
            raise
        return None
    doc = top / "plans" / f"{key}.md"
    if state is None or not doc.is_file():
        return None
    text = doc.read_text(encoding="utf-8")
    digest = plan_records.approval_hash(text)
    if state.get("status") == "dropped":
        return digest if include_dropped else None
    if (state.get("approval") or {}).get("hash") == digest:
        try:
            check(top, text, required=False)
        except (repo.Refused, ValueError):
            return digest
        return None
    return digest


def snapshot(top: Path, folder: str, ref: str | None = None) -> tuple[str, list[str]]:
    """Hash checkout files with Git's own filters, without changing the caller's index."""
    if ref is None:
        path = top / folder
        if not path.is_dir() or any(part.is_symlink() for part in (path, *path.parents)):
            return "", []
        entries = list(path.rglob("*"))
        if not any(p.is_file() for p in entries) or any(p.is_symlink() for p in entries):
            return "", []
        with tempfile.TemporaryDirectory(dir=repo.forge_dir(top), prefix="design-") as temp:
            env = {**os.environ, "GIT_INDEX_FILE": str(Path(temp) / "index")}
            repo.run("git", "add", "-f", "--all", "--", folder, cwd=top, env=env).check_returncode()
            tree = repo.run("git", "write-tree", f"--prefix={folder}", cwd=top, env=env)
    else:
        tree = repo.run("git", "rev-parse", "--verify", f"{ref}:{folder.rstrip('/')}", cwd=top)
    if tree.returncode:
        return "", []
    digest = tree.stdout.strip()
    files = repo.git("ls-tree", "-r", "--name-only", "-z", digest, cwd=top).strip("\0").split("\0")
    return digest, files


def source(top: Path, ref: str = "HEAD") -> str:
    """The brief's design link, or the saved design pages for an older client."""
    brief = plan_records.show(top, ref, "docs/product/BRIEF.md") or ""
    section = plan_records.sections(re.sub(r"<!--.*?-->", "", brief, flags=re.S)).get("Design", "")
    link = re.search(r"https?://[^\s<>\)]+", section)
    if link:
        return link[0]
    return repo.git("ls-tree", "-r", "--name-only", ref, "--", "docs/design/prototype/", cwd=top)


def require_prototype(top: Path, base: str) -> None:
    if source(top, base).startswith(("https://", "http://")) or prototype_plan(top, base):
        return
    next_step = ('forge decision new prototype-plan, then '
                 'forge decision accept prototype-plan --by "<name>"')
    names = repo.git("ls-tree", "-r", "--name-only", base, "--", "docs/decisions", cwd=top).splitlines()
    for name in names:
        if not re.fullmatch(r"docs/decisions/\d{4}-prototype-design\.md", name):
            continue
        front = read_notes.FRONTMATTER.match(plan_records.show(top, base, name) or "")
        if front and re.search(r"^status:\s*[\"']?accepted[\"']?\s*$", front[1], re.M):
            expected = re.search(r"^design_tree: ([0-9a-f]+)\s*$", front[1], re.M)
            actual, files = snapshot(top, "docs/design/prototype/", base)
            if expected and actual == expected[1] and any(PurePosixPath(file).suffix.lower() in IMAGES for file in files):
                if not (plan_records.show(top, base, "PRODUCT.md") or "").strip():
                    repo.refuse(("This prototype needs PRODUCT.md from the design skill's init before a UI fix can start.",
                                 "run impeccable init, commit PRODUCT.md in a mechanical fix, then retry this UI fix"))
                return
    repo.refuse(("This prototype needs an approved plan before a UI fix can start.", next_step))


def prototype_tree(top: Path) -> str:
    """Only committed screens can be the subject of the design decision."""
    actual, files = snapshot(top, "docs/design/prototype/", "HEAD")
    current, _ = snapshot(top, "docs/design/prototype/")
    if actual != current or not any(PurePosixPath(file).suffix.lower() in IMAGES for file in files):
        repo.refuse(("The prototype design needs committed screen images before approval.",
                     "save and commit docs/design/prototype/, then forge decision accept prototype-design --by \"<name>\""))
    return actual


def design_context(top: Path, text: str, user_facing: bool, *, review_base: str = "",
                   inline_design: bool = True, changed: set[str] | None = None) -> tuple[str, str]:
    """The same design and short skill guidance on both hosts; only an owned canvas sets a gate."""
    from forge import autoreview
    from forge.state.item_records import sections
    from forge.workflows import resources, roles

    body = sections(text).get("What changes for you", "")
    named = re.search(r"^Design: (docs/design/[^/\s]+/) \(", body, re.M)
    folder = owned = named[1] if named else ""
    if not text and repo.config(top)["stage"] == "prototype":
        folder = "docs/design/prototype/"
        owned = folder if repo.is_prototype(top) else ""
    elif re.search(r"^Design: none \(", body, re.M):
        folder = "docs/design/prototype/" if (top / "docs/design/prototype").is_dir() else ""
    parts = ["## Design context"]
    if folder:
        parts.append(("Approved design: " if owned else "Design context only: ") + folder)
        if not owned:
            parts.append("Use this signed canvas as context only; its listed components and fields add no requirement.")
        files = sorted(path.relative_to(top).as_posix() for path in (top / folder).rglob("*") if path.is_file())
        parts.append("Screens, images and design files (open the images when checking screens):\n"
                     + "\n".join(f"- `{path}`" for path in files))
    names = ["PRODUCT.md", "DESIGN.md"] if inline_design else []
    if not inline_design:
        parts.append("Open `PRODUCT.md` for product goals and `DESIGN.md` for design rules if your work needs them.")
        if folder:
            parts.append(f"Open `{folder}SCREENS.md` if your work needs the screen requirements.")
    elif folder:
        names.append(folder + "SCREENS.md")
    generated = autoreview.generated_paths(top, review_base, "HEAD", [
        name for name in names if (top / name).is_file()]) if review_base else set()
    for name in names:
        if changed is not None and name not in changed:
            parts.append(f"`{name}` (unchanged)")
            continue
        path = top / name
        if path.is_file() and name in generated:
            size = repo.git("cat-file", "-s", f"HEAD:{name}", cwd=top)
            content = f"generated: {name} ({size} bytes)"
        else:
            content = path.read_text(encoding="utf-8").strip() if path.is_file() else "Missing."
        parts.append(f"### {name}\n\n" + content)
    if user_facing:
        parts += ["### impeccable and emil-design-eng\n\n"
                  "Follow the design-skill rules in the Frontend section of the standards page.",
                  "### frontend\n\n" + roles.ROLES["frontend"][2].removeprefix(roles.BUILD).strip()]
    audit = resources._synced_text(".codex/skills/test-audit/SKILL.md", "skills/test-audit/SKILL.md")
    parts.append("### test-audit\n\n" + audit.split("## Authoring gate\n", 1)[1].split("## Junk patterns", 1)[0].strip())
    return "\n\n".join(parts), owned
