"""Shared plan parsing, scope overlap, and planning record reads."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Collection
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from forge.git.git_objects import commit_log
from forge.git.item_records import roadmap
from forge.git.transport import command_fact, default_branch, git, landed_ref, quote, read_blob, run
from forge.state import Refused
from forge.state.item_records import state_path
from forge.state.item_records import rows as table_rows, sections as record_sections


def _sections(body: str) -> dict[str, str]:
    """A Markdown body's `## ` sections, by title."""
    # ponytail: fenced code isn't skipped, so a `## ` line inside a code block starts a section.
    parts = re.split(r"^## +(.+?)(?:[ \t]+#+)?[ \t]*$", body, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))

KEY = re.compile(r"[A-Z][A-Z0-9-]*")
COLUMNS = ("ID", "Name", "What it delivers", "Covers", "Scope", "Tests", "After", "User-facing")
APPROVED = ("What changes for you", "Done when")  # the sections an approval binds
NUMBERED = re.compile(r"^(\d+)\.\s+", re.M)
BUILDERS = re.compile(r"^## For the builders[ \t]*$", re.M)
DETAILS = re.compile(r"^### Done-when details[ \t]*\n(.*?)(?=^#{1,3} |\Z)", re.M | re.S)
COORDINATOR_GUIDES = frozenset({
    "src/forge/templates/skill.md", "docs/commands.md",
    ".claude/skills/forge/SKILL.md", ".codex/skills/forge/SKILL.md",
})
READ_LOOP_REFUSAL = (
    "Round {round} of the cold read of {target} stopped with open notes, so Forge asks the owner. {question}",
    'forge read {target} --resolve <accept|more|split> --reason "<human\'s choice>"',
)
IDEAS = "plans/ideas.md"
STORY_REFUSALS = {
    "bad_key": ("{key!r} is not a story key; a key is capital letters, digits and hyphens.",
                'forge story new <KEY> "<title>"'),
    "no_title": ("A new story needs a plain-English title.", 'forge story new {key} "<title>"'),
    "no_fix": ("There is no fix named {fix} in a worktree here.", "forge next"),
    "fix_roadmap": ("The fix {fix} has no roadmap entry for {key}. A story needs a roadmap entry before it "
                    "can start. The entry goes on the fix's branch, because that branch becomes the story's "
                    "first task.",
                    "add {key} to plans/roadmap.json in {path}, commit it, then "
                    "forge story new {key} --from-fix {fix}"),
    "uncommitted_roadmap": ("The roadmap in fix {fix} has uncommitted changes.",
                            "commit plans/roadmap.json in {path}, then "
                            "forge story new {key} --from-fix {fix}"),
    "no_story": ("There is no story {key} here.", 'forge story new {key} "<title>"'),
    "no_spec": ("docs/specs/{slug}.md does not exist.", "forge spec save {slug}"),
    "bad_doc": ("{doc} is malformed: {problem}.", "edit {doc}, then run forge next"),
    "too_many_results": ("This story has more than six Done when items; split it into smaller stories.", ""),
    "discarded": ("A file changed during the cold read of {doc}, so the read was discarded.",
                  "git status, then forge read {target}"),
    "reader_failed": ("The cold read of {doc} failed: {problem}", "forge read {target}"),
    "reader_access": ("The cold read of {doc} is incomplete. {problem}",
                      "select another reader family with reviews in forge.local.toml, then run forge read {target}"),
    "coordinator": ("Forge can't tell which app is coordinating, so it can't pick the other one "
                    "to read.", "run forge read {target} from Claude Code or Codex"),
    "no_read": ("{doc} has no cold read.", "forge read {target}"),
    "builders_only": ("{doc} passed its cold read and changed since only below `## For the builders`, "
                      "so it needs no new round.", "forge next"),
    "changed": ("{doc} changed after its last round of cold read.", "forge read {target}"),
    "not_passed": ("Round {round} of the cold read of {doc} hasn't passed, so it needs another round.",
                   "forge read {target}"),
    "read_loop": READ_LOOP_REFUSAL,
    "bad_choice": ("Record the human's choice only on a stopped cold-read loop, with a non-empty --reason.",
                   'forge read {target} --resolve <accept|more|split> --reason "<human\'s choice>"'),
    "bad_must_prove": ("Finding {number} in {notes} has an invalid must-prove disposition: {reason}.",
                       "edit {notes}, then try again"),
    "no_disposition": ("Finding {number} in {notes} has no disposition: cut, defer, or keep with a "
                       "reason.", "edit {notes}, then forge next"),
    "not_finished": ("{key} isn't finished: {problem}.", "git fetch origin, then forge next"),
    "prototype": ("Stories wait for the customer's sign-off. Build and demo the prototype first.",
                  "forge next"),
    "constitution": ("New stories wait for this app's approved constitution in docs/product/CONSTITUTION.md.",
                     'forge fix start "Write the prototype plan" --done "The owner approved the prototype plan"'),
}


def sections(text: str) -> dict[str, str]:
    """The doc's `## ` sections, heading to body, in order."""
    found: dict[str, str] = {}
    for block in re.split(r"^## ", text.replace("\r\n", "\n"), flags=re.M)[1:]:
        heading, _, body = block.partition("\n")
        found.setdefault(heading.strip(), body)
    return found


def _numbered(body: str, name: str) -> dict[int, str]:
    parts = NUMBERED.split(body)
    found: dict[int, str] = {}
    for number, entry in zip(parts[1::2], parts[2::2]):
        if int(number) in found:
            raise ValueError(f"its {name} use the number {number} twice")
        found[int(number)] = entry.strip()
    return found


def details(text: str) -> dict[int, str]:
    """The numbered entries of `### Done-when details`, each with its wrapped lines; {} when the doc
    has no such section. Raises ValueError naming a number used twice."""
    found = DETAILS.search(text.replace("\r\n", "\n"))
    return _numbered(found[1] if found else "", "Done-when details")


def above_builders(text: str) -> str:
    """What an approval shows: the doc from its title down to `## For the builders`, or all of it."""
    return BUILDERS.split(text.replace("\r\n", "\n"), 1)[0]


def approval_hash(text: str) -> str | None:
    """What an approval binds: sha256 of the stripped "What changes for you" body, a newline, and the
    stripped "Done when" body. None when the text lacks either section.
    """
    found = sections(text)
    if not all(name in found for name in APPROVED):
        return None
    return hashlib.sha256("\n".join(found[name].strip() for name in APPROVED).encode("utf-8")).hexdigest()


def cell_list(cell: str) -> list[str]:
    """A comma-separated cell (Scope, Tests, After) as a list; "none" and "—" are empty."""
    items = (part.strip().strip("`").strip() for part in cell.split(","))
    return [item for item in items if item.lower() not in ("", "none", "—", "-")]


def _cell_paths(cell: str) -> list[str]:
    return [part for part in (piece.strip(" `") for piece in cell.split(","))
            if part not in ("", "-", "\u2014", "none")]


def _overlap(a: str, b: str) -> bool:
    """Two Scope entries (files, folders or globs) that may touch the same file: their literal
    prefixes, up to the first wildcard, are disjoint only when neither contains the other."""
    # ponytail: prefix rule, may refuse some disjoint globs; widen only with a real need
    if a == b and a in COORDINATOR_GUIDES:
        return False
    if any(segment in {"tests", "test", "__tests__", "spec"}
           for entry in (a, b) for segment in entry.split("/")):
        return False
    a, b = (re.split(r"[*?[]", entry, maxsplit=1)[0] for entry in (a, b))
    return a.startswith(b) or b.startswith(a)


def developer(row: dict[str, Any]) -> str | None:
    return (row.get("Developer") or "").strip("` ") or None


def owner(text: str) -> str | None:
    found = re.search(r"^Owner:[ \t]*`?([^`\s]+)", text, re.M)
    return found[1] if found else None


def _with_developers(text: str, assignments: dict[str, str | None], include: bool) -> str:
    """Normalize the optional column so independent row assignments merge independently."""
    lines, column, table = [], None, False
    for line in text.splitlines(keepends=True):
        if line.startswith("## "):
            table = line.strip() == "## Tasks"
        if table and line.lstrip().startswith("|"):
            cells = line.strip().strip("|").split("|")
            if cells[0].strip() == "ID":
                column = next((i for i, cell in enumerate(cells) if cell.strip() == "Developer"), None)
            if column is not None and column < len(cells):
                cells.pop(column)
            if include:
                value = ("Developer" if cells[0].strip() == "ID" else "---"
                         if set(cells[0].strip()) <= set("-: ") else assignments.get(cells[0].strip("` ")) or "")
                cells.append(f" {value} ")
            line = "|" + "|".join(cells) + "|\n"
        lines.append(line)
    return "".join(lines)


def json_of(text: str | None) -> dict[str, Any]:
    """A JSON object read from git, or {} when it's missing or unreadable."""
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))  # bytes, so Windows writes the same LF file


def _store(top: Path, data: bytes, path: str = "") -> str:
    return subprocess.run(["git", "hash-object", "-w", "--stdin", *([f"--path={path}"] if path else [])],
                          cwd=top, input=data, capture_output=True, check=True).stdout.decode().strip()


def show(top: Path, ref: str, path: str) -> str | None:
    """A file's text at a commit, or None when it isn't there."""
    return read_blob(top, f"{ref}:{path}")


def state_of(top: Path, key: str, ref: str, history: dict[str, Any] | None = None) -> dict[str, Any]:
    """The story's state record at a ref, from the snapshot when there is one."""
    if history is None:
        return json_of(show(top, ref, state_path(key)))
    full = f"refs/heads/{ref}" if ref.startswith("story/") else f"refs/remotes/{ref}" if ref.startswith("origin/story/") else ref
    return history["ref_states"].get(full, {}).get(state_path(key), {})


def plan_ref(top: Path, key: str, history: dict[str, Any] | None = None) -> str:
    """The published story unless the local story already includes it; once per story for a snapshot."""
    if history is None:
        return _plan_ref(top, key)
    found = history.setdefault("plan refs", {})
    if key not in found:
        found[key] = _plan_ref(top, key, history)
    return found[key]


def _plan_ref(top: Path, key: str, history: dict[str, Any] | None = None) -> str:
    local, remote = f"story/{key}", f"origin/story/{key}"
    landed = landed_ref(top)
    rel = f"plans/{key}.md"
    local_doc = history["docs"].get(f"{local}:{rel}") if history is not None else show(top, local, rel)
    remote_doc = history["docs"].get(f"{remote}:{rel}") if history is not None else show(top, remote, rel)
    source = local if local_doc is not None else landed
    if remote_doc is not None:
        tips = history["tips"] if history is not None else {}
        same = tips.get(f"refs/heads/{local}") is not None and tips.get(f"refs/heads/{local}") == tips.get(f"refs/remotes/{remote}")
        if local_doc is None or (not same and run("git", "merge-base", "--is-ancestor", remote, local, cwd=top).returncode):
            source = remote
    state = state_of(top, key, source, history)
    # A failed approval push leaves the initial claim behind the first merged part.
    if (not state.get("approval") and all(step.get("step") == "start" for step in state.get("steps", []))
            and state_of(top, key, landed, history).get("approval")):
        return landed
    return source


def worktree_entries(top: Path) -> list[dict[str, str]]:
    listing = git("worktree", "list", "--porcelain", "-z", cwd=top)
    return [dict(field.partition(" ")[::2] for field in entry.split("\0"))
            for entry in listing.split("\0\0") if entry]


def live_worktree_entries(top: Path) -> list[dict[str, str]]:
    return [entry for entry in worktree_entries(top)
            if "prunable" not in entry and Path(entry["worktree"]).is_dir()]


def _read_worktrees(top: Path) -> dict[str, Path]:
    return {entry["branch"].removeprefix("refs/heads/"): Path(entry["worktree"])
            for entry in live_worktree_entries(top)
            if entry.get("branch", "").startswith("refs/heads/")}


def worktrees(top: Path, *, before_read: Callable[[], None] | None = None) -> dict[str, Path]:
    """Every available checked-out branch and its worktree folder.

    Only callers that supply `before_read` (such as `story.worktrees` running
    abandoned-chat cleanup) populate the shared `"worktrees"` command fact cache,
    so uncleaned planning reads cannot bypass cleanup later in the same command.
    """
    if before_read is None:
        return _read_worktrees(top)
    before_read()
    return dict(command_fact("worktrees", top, lambda: _read_worktrees(top)))


def stories_here(top: Path, *, before_read: Callable[[], None] | None = None) -> dict[str, Path]:
    """Each story's own worktree, by key."""
    return {branch[6:]: path for branch, path in worktrees(top, before_read=before_read).items()
            if branch.startswith("story/") and KEY.fullmatch(branch[6:])}


def add_worktree(top: Path, branch: str, start: str) -> Path:
    """A branch in its own worktree; start at itself to check out an existing branch."""
    main = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=top)).parent
    path = main.parent / f"{main.name}-{branch.replace('/', '-')}"
    git("worktree", "add", "-q", *([] if start == branch else ["-b", branch]), str(path), start, cwd=top)
    return path


def _plan(top: Path, key: str, ref: str | None = None, history: dict[str, Any] | None = None,
          *, before_read: Callable[[], None] | None = None) -> str:
    """Read the published plan with local edits, without changing either checkout."""
    rel = f"plans/{key}.md"

    def read(one: str) -> str | None:
        return history["docs"].get(f"{one}:{rel}") if history is not None else show(top, one, rel)

    if ref and (text := read(ref)) is not None:
        return text
    if plan_ref(top, key, history) == landed_ref(top):
        return read(landed_ref(top)) or ""
    tree = ((history["worktrees"].get(f"story/{key}") if KEY.fullmatch(key) else None)
            if history is not None else stories_here(top, before_read=before_read).get(key))
    local_ref, remote = f"story/{key}", f"origin/story/{key}"
    local = _text(tree / rel) if tree and (tree / rel).is_file() else read(local_ref)
    published = read(remote)
    if local is None or published is None or local == published:
        return local if local is not None else published or read(landed_ref(top)) or ""
    base_ref = git("merge-base", local_ref, remote, cwd=top)
    base = show(top, base_ref, rel) or ""

    def merge():
        tables = [table_rows(record_sections(text)) for text in (base, local, published)]
        before, ours, theirs = [{tid: developer(row) for tid, row in table.items()} for table in tables]
        assignments = {tid: ours.get(tid) if ours.get(tid) != before.get(tid) else theirs.get(tid)
                       for tid in ours.keys() | theirs.keys()}
        merged_owner = owner(local) if owner(local) != owner(base) else owner(published)
        columns = [any("Developer" in row for row in table.values()) for table in tables]
        with tempfile.TemporaryDirectory(prefix="forge-plan-") as folder:
            files = [Path(folder) / name for name in ("local", "base", "published")]
            for file, text in zip(files, (local, base, published)):
                text = re.sub(r"(?m)^Owner:[^\n]*\n?", f"Owner: {merged_owner}\n" if merged_owner else "", text)
                file.write_text(_with_developers(text, assignments, columns[1] if columns[1] != columns[0] else columns[2]), encoding="utf-8")
            merged = run("git", "merge-file", "-p", *(str(file) for file in files), cwd=top)
        if merged.returncode:
            raise Refused(f"Local and published edits to plans/{key}.md conflict; reconcile them before continuing.",
                               f"git diff story/{key} origin/story/{key} -- plans/{key}.md")
        return merged.stdout

    return command_fact(("merged plan", key, base, local, published), top, merge)


def changed_since_read(read_hash: str | None, doc_hash: str, text: str | None = None,
                       top: Path | None = None) -> bool:
    """Whether a doc changed since the round that read `read_hash`: any change without its `text`,
    else only one above `## For the builders`, which needs no new approval and so no new round."""
    if doc_hash == read_hash or text is None:
        return doc_hash != read_hash
    old = read_blob(top, read_hash or "-")
    return (old is None
            or _with_developers(re.sub(r"(?m)^Owner:[^\n]*\n", "", above_builders(old)), {}, False)
            != _with_developers(re.sub(r"(?m)^Owner:[^\n]*\n", "", above_builders(text)), {}, False))


def merged_at(top: Path, ref: str, path: str) -> str:
    """When a file first reached the default branch (a task's merge date) in UTC, or ""."""
    date = git("log", "--first-parent", "--diff-filter=A", "-1", "--format=%cI", ref, "--", path,
                    cwd=top)
    return datetime.fromisoformat(date).astimezone(timezone.utc).isoformat(timespec="seconds") if date else ""


def after_ids(part: str, cell: str) -> list[str]:
    deps = cell_list(cell)
    if any(not re.fullmatch(r"[A-Z0-9][A-Z0-9-]*(?:/[A-Z0-9][A-Z0-9-]*)?", dep) for dep in deps):
        raise ValueError(f"Tasks row {part}: the After cell {cell!r} must list part IDs or use 'none'")
    return deps


def story_parts(key: str, text: str) -> list[str]:
    return [row["id"] for row in parse(text, key=key)["tasks"]] if text else []


def after_parts(top: Path, key: str, row: dict[str, str], local: Collection[str] | None = None,
                history: dict[str, Any] | None = None) -> list[str]:
    """Qualify parts and expand whole stories for readers that work from raw plan rows."""
    after = cell_list(row.get("After", ""))
    if local is None and any("/" not in dep for dep in after):
        local = table_rows(record_sections(_plan(top, key, history=history)))
    parts = []
    for dep in after:
        if dep in (local or ()):
            parts.append(f"{key}/{dep}")
            continue
        if "/" in dep:
            parts.append(dep)
            continue
        try:
            names = story_parts(dep, _plan(top, dep, history=history))
        except (ValueError, OSError, Refused):
            names = []
        # Keep the unresolved dependency in the queue until the plan can be read.
        parts.extend([f"{dep}/{name}" for name in names] or [dep])
    return parts


def _no_cycle(tasks: dict[str, dict[str, Any]], key: str | None) -> None:
    checked: set[str] = set()

    def visit(task: str, path: list[str]) -> None:
        if task in path:
            loop = " -> ".join(path[path.index(task):] + [task])
            raise ValueError(f"Tasks row {task}: its After list makes a cycle ({loop})")
        if task not in checked:
            for after in tasks[task]["after"]:
                if key:
                    after = after.removeprefix(f"{key}/")
                # ponytail: a cycle across stories isn't caught; its tasks just wait in forge next
                if after in tasks:
                    visit(after, path + [task])
            checked.add(task)

    for task in tasks:
        visit(task, [])


def validate_after(tasks: dict[str, dict[str, Any]], top: Path | None, key: str | None, ref: str | None,
                   history: dict[str, Any] | None, warn: Callable[[str], None] | None) -> None:
    _no_cycle(tasks, key)
    if top is None:
        return

    def pending(other: str) -> bool:
        if not KEY.fullmatch(other):
            return False
        landed = landed_ref(top)
        rel = f"plans/{other}.md"
        if (history["docs"].get(f"{landed}:{rel}") if history is not None else show(top, landed, rel)) is not None:
            return False
        source = plan_ref(top, other, history)
        state = state_of(top, other, source, history)
        if state.get("approval"):
            return False
        if state.get("status") in ("planning", "read") or any(row["key"] == other for row in roadmap(top)):
            return True
        items = json_of(show(top, landed, "plans/roadmap.json")).get("items")
        return isinstance(items, list) and any(isinstance(row, dict) and row.get("key") == other for row in items)

    plans: dict[str, list[str]] = {}
    for part, task in tasks.items():
        resolved = []
        for dep in task["after"]:
            other, slash, name = dep.partition("/")
            if dep in tasks:
                resolved.append(f"{key}/{dep}" if key else dep)
                continue
            if other == key:
                if not slash:
                    raise ValueError(f"Tasks row {part}: its After list makes a cycle ({part} -> {part})")
                if name not in tasks:
                    raise ValueError(f"Tasks row {part}: After {name} is not a task in this table")
                resolved.append(dep)
                continue
            try:
                if other not in plans:
                    plans[other] = story_parts(other, _plan(top, other, ref, history))
                names = plans[other]
            except (ValueError, OSError, Refused) as exc:
                problem = f"Tasks row {part}: Forge could not read After dependency {dep} in plans/{other}.md ({exc})"
                if warn is None:
                    raise ValueError(problem) from exc
                warn(problem)
                resolved.append(dep)
                continue
            if (not names or slash and name not in names) and pending(other):
                resolved.append(dep)
                continue
            if slash and name not in names:
                raise ValueError(f"Tasks row {part}: After {dep} is not a task in the plan of {other}")
            if not names:
                raise ValueError(f"Tasks row {part}: After {dep} is not a task in this table")
            resolved.extend([dep] if slash else [f"{other}/{name}" for name in names])
        task["after"] = resolved


def parse(text: str, top: Path | None = None, ref: str | None = None,
          history: dict[str, Any] | None = None, key: str | None = None,
          *, warn: Callable[[str], None] | None = None) -> dict[str, Any]:
    """A story doc's Done-when items, their details and its task rows, once its shape is sound.
    With the checkout `top`, resolve After entries against other stories, reading first at `ref`
    when given. A dependency can point to a roadmap story whose plan is still pending.

    Raises ValueError naming what is malformed, and the task row when a row is wrong.
    """
    found = sections(text)
    if next(iter(found), None) != "What changes for you":
        raise ValueError('it must start with "What changes for you"')
    for name in ("Done when", "Tasks", "Risks"):
        if name not in found:
            raise ValueError(f'it has no "{name}" section')
    moving = re.search(r"^New moving parts:.*$", found["Tasks"], re.M)
    if not moving:
        raise ValueError('its Tasks section has no "New moving parts:" line')
    done = {n: " ".join(item.split())
            for n, item in _numbered(found["Done when"], "Done when items").items()}
    notes = details(text)
    extra = [n for n in notes if n not in done]
    if extra:
        raise ValueError(f"its Done-when details have an entry {extra[0]}, which is no Done-when item")
    table = [[cell.strip() for cell in line.strip().strip("|").split("|")]
             for line in found["Tasks"].splitlines() if line.strip().startswith("|")]
    header = table[0] if table else []
    missing = [name for name in COLUMNS if name not in header]
    if missing:
        raise ValueError(f'its Tasks table has no "{missing[0]}" column')
    tasks: dict[str, dict[str, Any]] = {}
    for cells in table[1:]:
        if all(set(cell) <= set(":- ") for cell in cells):
            continue  # the |---| line
        row = dict(zip(header, cells + [""] * len(header)))
        task = row["ID"].strip("` ")
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]*", task):
            raise ValueError(f"Tasks row {task or '?'}: an ID is capital letters, digits and hyphens")
        if task in tasks:
            raise ValueError(f"Tasks row {task}: the ID is used twice")
        covers = [int(n) for n in re.findall(r"\d+", row["Covers"])]
        wrong = [n for n in covers if n not in done]
        if wrong:
            raise ValueError(f"Tasks row {task}: Covers {wrong[0]} is not a Done-when item")
        scope = _cell_paths(row["Scope"])
        if not scope:
            raise ValueError(f"Tasks row {task}: Scope is empty")
        tasks[task] = {**row, "id": task, "covers": covers, "scope": scope,
                       "after": after_ids(task, row["After"])}
    validate_after(tasks, top, key, ref, history, warn)
    return {"done": done, "details": notes, "tasks": list(tasks.values())}


def completed(top: Path, key: str, ref: str, history: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read completion from the last task's squash message; older saved outcomes win."""
    state = (history["stories"].get(key, {}) if history is not None else
             json_of(show(top, ref, state_path(key))))
    if state.get("status") == "done":
        return state
    text = (history["docs"].get(f"{ref}:plans/{key}.md", "") if history is not None else
            show(top, ref, f"plans/{key}.md") or "")
    try:
        tasks = parse(text)["tasks"]
    except ValueError:
        return state
    dates = {row["id"]: (history["dates"].get(state_path(f"{key}/{row['id']}"), "")
                         if history is not None else merged_at(top, ref, state_path(f"{key}/{row['id']}")))
             for row in tasks}
    if not dates or not all(dates.values()):
        return state
    # The file's first appearance identifies its merge, even after later edits to task state.
    fallback = state
    for tid in dates:
        message = (history["messages"][state_path(f"{key}/{tid}")] if history is not None else
                   git("log", "--first-parent", "--diff-filter=A", "-1", "--format=%B",
                            ref, "--", state_path(f"{key}/{tid}"), cwd=top))
        for line in reversed(message.splitlines()):
            if line.startswith("Forge-story-done: "):
                record = json_of(line.removeprefix("Forge-story-done: "))
                if record.get("key") == key and isinstance(record.get("outcome"), str):
                    outcome = {**state, "status": "done", "outcome": record["outcome"],
                               "merged": dates, "finished": max(dates.values())}
                    if not record.get("queued_default"):
                        return outcome
                    fallback = outcome
    return fallback


def missing_worktree(top: Path, branch: str) -> Path | None:
    for entry in worktree_entries(top):
        if entry.get("branch") == f"refs/heads/{branch}":
            path = Path(entry["worktree"])
            if not path.is_dir():
                return path
    return None


def agents_section(top: Path, heading: str) -> str:
    """A `## <heading>` section of AGENTS.md on the default branch, outside Forge's block."""
    text = show(top, landed_ref(top), "AGENTS.md") or ""
    text = re.sub(r"<!-- forge:begin -->.*?<!-- forge:end -->", "", text, flags=re.S)
    return sections(text).get(heading, "").strip()


def add_to_roadmap(top: Path, entries: list[dict[str, str]]) -> list[str]:
    """Append roadmap items after the last one; the file's other top-level keys stay."""
    items = roadmap(top)  # refuses a roadmap it can't read
    data = json_of(_text(top / "plans" / "roadmap.json"))
    last = max((item["order"] for item in items if isinstance(item.get("order"), int)), default=0)
    data["items"] = items + [{**{key: value for key, value in entry.items() if key != "status"},
                               "order": last + n}
                             for n, entry in enumerate(entries, 1)]
    _write(top / "plans" / "roadmap.json", json.dumps(data, indent=2) + "\n")
    return ["plans/roadmap.json"]


def plan_behind(top: Path, key: str, ref: str, history: dict[str, Any] | None = None,
                *, before_read: Callable[[], None] | None = None) -> str:
    """One line with the command that merges ref into story/<KEY> when ref's plans/<KEY>.md differs
    from the story branch's content history, as when a fix edits the plan; else ""."""
    branch, doc = f"refs/heads/story/{key}", f"plans/{key}.md"
    def read(one: str) -> str | None:
        return history["docs"].get(f"{one}:{doc}") if history is not None else show(top, one, doc)
    theirs = read(ref)
    if theirs is None or read(branch) in (None, theirs):
        return ""
    blob = git("rev-parse", f"{ref}:{doc}", cwd=top)
    seen = git("rev-list", "--objects", branch, "--", doc, cwd=top)
    if blob in {line.split()[0] for line in seen.splitlines()}:
        return ""
    folder = stories_here(top, before_read=before_read).get(key)
    add = ""
    if not folder:
        main = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=top)).parent
        folder = main.parent / f"{main.name}-story-{key}"
        add = f"git worktree add {quote(str(folder))} story/{key} && "
    return (f"The default branch has changes to plans/{key}.md that story/{key} lacks; merge them in with "
            f"{add}git -C {quote(str(folder))} merge {ref}")


OWNER_RECORD = r"(?:plans/ideas\.md|\.factory/stories/[A-Z][A-Z0-9-]*/story\.json)"
QUESTION = "### Question for the owner"
APPROVAL = "The plan is ready for your approval."
DESIGN_QUESTION = "Can you add the screen design and link it in the plan?"
OWNER_RECORD_MENTION = re.compile(rf"(?<![\w./-]){OWNER_RECORD}(?![\w/-]|\.\w)")


def owner_records(state: dict[str, Any]) -> set[str]:
    """A fix names the exact owner record so older and current checkers hash the same file."""
    if state.get("kind") != "fix":
        return set()
    return set(OWNER_RECORD_MENTION.findall(str(state.get("done_when", ""))))


def unbuilt_fix(item: str, state: dict, top: Path) -> bool:
    """State updates are not work; a work commit can change other Forge records."""
    if state.get("kind") != "fix":
        return False
    path = state_path(item)
    start = git("log", "-1", "--diff-filter=A", "--format=%H", "--", path, cwd=top)
    if not start:
        return False
    own = set(git("rev-list", "--no-merges", "HEAD", "--not", start,
                       f"origin/{default_branch(top)}", cwd=top).splitlines())
    ignored = {path, IDEAS} - owner_records(state)
    return not any(sha in own and any(file not in ignored for file in files)
                   for sha, _, files in commit_log(top, start))


SIGNOFF_CHOICE = ('forge decision accept client-signoff --by "<name>" '
                  '--resolve <accept|more|split> --reason "<human\'s choice>"')


def github_login(top: Path, *, warn: bool = True) -> str | None:
    import sys

    def read() -> str | None:
        result = run("gh", "api", "user", "--jq", ".login", cwd=top)
        if not result.returncode and result.stdout.strip():
            return result.stdout.strip()
        if warn:
            print("Could not read your GitHub login; assignment matching is unavailable.", file=sys.stderr)
        return None
    return command_fact("GitHub login", top, read)


def check_pr_docs(top: Path, head: str, changed: list[str]) -> str | None:
    """The story-doc part of forge-pr-check: the problem with the first bad story doc among the
    pull request's changed paths, or None. Everything is read from head, as data."""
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
        findings = read_notes._record(notes or "")[1]
        if problem := read_notes.invalid(findings, text):
            return STORY_REFUSALS["bad_must_prove"][0].format(number=problem[0],
                notes=f"plans/{match[1]}.read.md", reason=problem[1])
        number = read_notes.undisposed(findings)
        if number:
            return f"Finding {number} in plans/{match[1]}.read.md has no disposition."
        approval = json_of(show(top, head, repo.state_path(match[1]))).get("approval") or {}
        if approval.get("hash") != approval_hash(text):
            return f'The approval of {path} doesn\'t match its "What changes for you" and "Done when".'
        if read_notes.rounds(notes, show(top, head, repo.state_path(match[1]))):
            try:
                read_notes.gate(match[1], path, notes or "", repo.git("rev-parse", f"{head}:{path}", cwd=top),
                                text, top)
            except repo.Refused as refusal:
                return str(refusal).partition("\nNext: ")[0]
    return None


def _dropped(key: str, top: Path | None, history: dict[str, Any] | None) -> bool:
    """A dropped story's unmerged parts hold no files."""
    from forge.git.transport import root

    top = top or root()
    return state_of(top, key, plan_ref(top, key, history), history).get("status") == "dropped"
