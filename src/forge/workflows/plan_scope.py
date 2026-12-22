"""Task dependencies and file ownership in story plans."""
import re
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.git.item_records import merged as _merged
from forge.git.transport import landed_ref
from forge.state.item_records import rows as table_rows, sections as record_sections
from forge.workflows import plan_records

CODE_LIMIT = 5  # code files a fix may change before it has to become a story (matches githooks.LIMIT)
from forge.workflows.plan_records import (
    _no_cycle as _no_cycle,
    after_ids as after_ids,
    after_parts as after_parts,
    story_parts as story_parts,
    validate_after as validate_after,
)


def waits_for(part: str, after: list[str], scope: list[str] | None = None,
              busy: dict[str, list[str]] | None = None) -> list[str]:
    """Published prerequisites and started parts whose scopes block the part KEY/TASK; a part
    never waits for itself."""
    blockers = [item for item, owned in (busy or {}).items()
                if any(plan_records._overlap(a, b) for a in (scope or []) for b in owned)]
    return [item for item in dict.fromkeys(after + blockers) if item != part]


def code_files(top: Path, files: list[str]) -> list[str]:
    """Filter repo-relative paths to non-test, non-doc, non-generated code files."""
    from forge.workflows import sync_output as sync

    if not files:
        return []
    unique = sorted({path.replace("\\", "/") for path in files})
    patterns = [pattern.removeprefix(":(glob)") for pattern in repo.TEST_PATHS]
    generated = repo.generated_files(top, unique) | set(sync.files(
        top, repo.config(top), check_syntax=False, ui_paths=unique))
    lockfiles = {"uv.lock", "pnpm-lock.yaml", "package-lock.json", "yarn.lock", "bun.lock", "bun.lockb",
                 "poetry.lock", "Pipfile.lock", "Cargo.lock", "go.sum", "composer.lock", "Gemfile.lock"}
    return sorted(path for path in unique if not (
        path.lower().endswith(".md") or path.startswith((".factory/", "plans/")) or path in generated
        or Path(path).name in lockfiles
        or any(fnmatchcase(path, pattern) or fnmatchcase(path, pattern.removeprefix("**/"))
               for pattern in patterns)))


def check(tasks: list[dict[str, Any]], key: str) -> None:
    local = {task["id"]: [dep.removeprefix(f"{key}/") for dep in task["after"] if dep.startswith(f"{key}/")]
             for task in tasks}

    def waits(task: str, other: str) -> bool:
        return any(after == other or (after in local and waits(after, other)) for after in local[task])

    for index, first in enumerate(tasks):
        for second in tasks[index + 1:]:
            if waits(first["id"], second["id"]) or waits(second["id"], first["id"]):
                continue
            for left in first["scope"]:
                for right in second["scope"]:
                    if plan_records._overlap(left, right):
                        repo.refuse((
                            f"Tasks {first['id']} and {second['id']} can change the same file "
                            f"({left}, {right}).",
                            "name separate files in Scope, add an After link, "
                            "or put the shared file in a first task that both wait for."))


def say(text: str, top: Path) -> None:
    """Print one advice line per file that three or more parts of this plan list by its exact path.
    It reads only this plan's own Scope cells and never fails or refuses: other stories are not
    looked at, and a problem anywhere means no note."""
    try:
        tasks = plan_records.parse(text)["tasks"]  # no checkout given, so After entries of other stories are not resolved
        scopes = {task["id"]: list(dict.fromkeys(re.split(r"[`\s]", entry)[0] for entry in task["scope"]))
                  for task in tasks}  # the cut drops a trailing "(note)"
        every = {path for paths in scopes.values() for path in paths}
        owners: dict[str, list[str]] = {}
        for task, paths in scopes.items():
            for path in paths:
                if path in plan_records.COORDINATOR_GUIDES:
                    continue
                # A file by its exact path. A folder is a "/" ending, an existing directory, or a path
                # that another entry lists files under (the overlap check's prefix rule). Test paths never count.
                if (not re.search(r"[*?[]|/$", path) and not {"tests", "test", "__tests__", "spec"} & set(path.split("/"))
                        and not (top / path).is_dir() and not any(other.startswith(path + "/") for other in every)):
                    owners.setdefault(path, []).append(task)
        lines = [f"Shared file: {len(ids)} parts of this plan list {path} in their Scope ({', '.join(ids)}). "
                 "Forge builds them one after another. If a script can make this file and nobody needs it stored in the repo, "
                 "make it at build time and take it out of every Scope. If the repo keeps it on purpose, "
                 "put its change in one first part that the other parts wait for."
                 for path, ids in owners.items() if len(ids) >= 3]
    except Exception:  # ponytail: this is advice, so whatever goes wrong means no note
        return
    for line in lines:
        print(line)


PART_FILE_LIMIT = 8


def split_target(top: Path, key: str, name: str, existing: dict[str, dict[str, str]],
                 text: str = "") -> str:
    """First unstarted downstream task that depends on `name` and overlaps its effective Scope."""
    from forge.workflows import task_records as machine

    source_scope = _effective_scope(text, name, plan_records.cell_list(existing[name].get("Scope", "")))
    if not source_scope:
        return ""
    local = {
        tid: [dep.removeprefix(f"{key}/") for dep in after_ids(tid, entry.get("After", ""))
              if dep.removeprefix(f"{key}/") in existing]
        for tid, entry in existing.items()
    }

    def depends_on(tid: str, seen: set[str] | None = None) -> bool:
        visited = set() if seen is None else seen
        if tid in visited:
            return False
        visited.add(tid)
        return any(dep == name or depends_on(dep, visited) for dep in local.get(tid, ()))

    main = landed_ref(top)
    started = machine.started_parts(top, main, None)
    candidates: list[tuple[int, int, str]] = []
    for index, (tid, entry) in enumerate(existing.items()):
        if tid == name or tid == f"{name}-FOLLOWUP" or tid.startswith(f"{name}-FOLLOWUP-"):
            continue
        if not depends_on(tid):
            continue
        item = f"{key}/{tid}"
        if item in started or _merged(main, item, top):
            continue
        scope = _effective_scope(text, tid, plan_records.cell_list(entry.get("Scope", "")))
        if not any(plan_records._overlap(a, b) for a in source_scope for b in scope):
            continue
        candidates.append((0 if name in local.get(tid, ()) else 1, index, tid))
    return min(candidates)[2] if candidates else ""


def _scope_match(a: str, b: str) -> bool:
    """Exact file match, directory boundary match, or full glob match (preserving literal '['/']')."""
    from fnmatch import fnmatchcase

    if a == b and a in plan_records.COORDINATOR_GUIDES:
        return False
    a, b = a.replace("\\", "/"), b.replace("\\", "/")

    def _match(pattern: str, other: str) -> bool:
        if "*" in pattern or "?" in pattern:
            escaped = pattern.replace("[", "\x00").replace("]", "[]]").replace("\x00", "[[]")
            return fnmatchcase(other, escaped)
        if pattern.endswith("/"):
            return other.startswith(pattern)
        return pattern == other or other.startswith(pattern + "/")

    return _match(a, b) or _match(b, a)


def _effective_scope(text: str, tid: str, scope: list[str]) -> list[str]:
    """A task's Scope cell plus files from any small fixes already clubbed into it."""
    found = list(scope)
    marker = re.compile(rf"^(?:\d+\.\s+)?Clubbed small fix for {re.escape(tid)}:")
    for line in text.splitlines():
        stripped = line.strip()
        if marker.match(stripped) and stripped.endswith(")"):
            at = stripped.rfind("(files:")
            if at != -1:
                listing = stripped[at + len("(files:"): -1]
                found.extend(path.strip().replace("\\", "/") for path in listing.split(",") if path.strip())
    return sorted(dict.fromkeys(found))


def _expand_scope(entries: list[str], tracked: list[str]) -> list[str] | None:
    """Resolve literal, directory, and wildcard scope entries to distinct tracked paths.
    Returns None when a directory or wildcard scope matches no tracked file."""
    resolved: list[str] = []
    for entry in entries:
        norm = entry.replace("\\", "/")
        is_glob = "*" in norm or "?" in norm
        is_dir = norm.endswith("/") or any(path.startswith(norm + "/") for path in tracked)
        if is_glob or is_dir:
            matched = [path for path in tracked if _scope_match(norm, path)]
            if not matched:
                return None
            resolved.extend(matched)
        else:
            resolved.append(norm)
    return sorted(dict.fromkeys(resolved))


def club_into_unstarted_task(top: Path, why: str, done: str, files: list[str],
                             story_key: str = "", idea: str = "") -> str:
    """Club a small fix into an overlapping unstarted story task below For the builders when combined size fits."""
    from forge.workflows import task_records as machine

    unique_files = sorted({path.replace("\\", "/") for path in files if path.strip()})
    if not unique_files:
        return ""
    fix_code = code_files(top, unique_files)
    if len(fix_code) > CODE_LIMIT:
        return ""
    main = landed_ref(top)
    refs = repo.git("for-each-ref", "--format=%(refname)", "refs/heads/story/",
                    "refs/remotes/origin/story/", cwd=top).splitlines()
    keys = {ref.split("/story/", 1)[1] for ref in refs}
    for entry in repo.git("ls-tree", "--name-only", main, "--", "plans/", cwd=top).splitlines():
        if entry.startswith("plans/") and entry.endswith(".md"):
            keys.add(entry.removeprefix("plans/").removesuffix(".md"))
    all_keys = sorted(k for k in keys if plan_records.KEY.fullmatch(k))
    open_stories: dict[str, tuple[str, str, str, dict[str, dict[str, str]]]] = {}
    for key in all_keys:
        rel = f"plans/{key}.md"
        source = plan_records.plan_ref(top, key)
        if plan_records.state_of(top, key, source).get("status") in ("done", "dropped"):
            continue
        raw = plan_records.show(top, source, rel) or ""
        existing = table_rows(record_sections(raw)) if raw else {}
        open_stories[key] = (source, rel, raw, existing)
    if not open_stories:
        return ""
    if story_key:
        if story_key not in open_stories:
            return ""
        target_key = story_key
    else:
        haystack = f"{idea} {why} {done}"
        named = [k for k in all_keys
                 if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(k)}(?![A-Za-z0-9_-])", haystack)]
        if len(named) == 1:
            if named[0] not in open_stories:
                return ""
            target_key = named[0]
        elif not named and len(open_stories) == 1:
            target_key = next(iter(open_stories))
        else:
            return ""

    source, rel, raw, existing = open_stories[target_key]
    if not existing:
        return ""
    started = machine.started_parts(top, main, None)
    tracked = sorted({path for path in repo.git("ls-tree", "-r", "-z", "--name-only", source, cwd=top).split("\0") if path})
    expanded_fix = _expand_scope(unique_files, tracked)
    if expanded_fix is None:
        return ""
    fix_code = code_files(top, expanded_fix)
    if len(fix_code) > CODE_LIMIT:
        return ""
    for tid, entry in existing.items():
        item = f"{target_key}/{tid}"
        if item in started or _merged(main, item, top):
            continue
        scope = plan_records.cell_list(entry.get("Scope", ""))
        effective = _effective_scope(raw, tid, scope)
        tests = plan_records.cell_list(entry.get("Tests", ""))
        match_scope = sorted(dict.fromkeys([*effective, *tests]))
        if not match_scope or not any(_scope_match(a, b) for a in match_scope for b in unique_files):
            continue
        expanded_effective = _expand_scope(effective, tracked)
        if expanded_effective is None:
            continue
        combined = sorted(set(code_files(top, expanded_effective)) | set(fix_code))
        if len(combined) > PART_FILE_LIMIT:
            continue
        folder = plan_records.stories_here(top).get(target_key)
        if folder is not None and repo.git("status", "--porcelain", cwd=folder):
            return ""
        branch = f"story/{target_key}"
        if folder is None:
            if repo.git("branch", "--list", branch, cwd=top):
                main_dir = Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=top)).parent
                folder = main_dir.parent / f"{main_dir.name}-story-{target_key}"
                repo.git("worktree", "add", "-q", str(folder), branch, cwd=top)
            else:
                folder = plan_records.add_worktree(top, branch, source)
        if repo.git("status", "--porcelain", cwd=folder):
            return ""
        if repo.run("git", "merge", "-q", "--ff-only", source, cwd=folder).returncode:
            return ""
        path = folder / rel
        text = path.read_text(encoding="utf-8")
        line = (f"Clubbed small fix for {tid}: {' '.join(why.split())} — "
                f"Done when: {' '.join(done.split())} (files: {', '.join(unique_files)})")
        updated, changed = add_details(text, [(entry.get("Covers", "") or "1", line)])
        if changed:
            plan_records.parse(updated, folder, key=target_key)
            path.write_text(updated, encoding="utf-8", newline="\n")
            repo.commit_state(f"Club small fix into {item}", rel, top=folder)
            if repo.run("git", "remote", "get-url", "origin", cwd=folder).returncode == 0:
                repo.git("push", "-q", "-u", "origin", branch, cwd=folder)
        return (f"Clubbed this small fix into unstarted task {item} below For the builders "
                f"({len(combined)}/{PART_FILE_LIMIT} code files combined).\n"
                f"Next: forge task start {item}")
    return ""


def add_details(text: str, entries: list[tuple[str, str]]) -> tuple[str, bool]:
    """Append builder-only lines to Done-when details below For the builders."""
    more = plan_records.details(text)
    changed = False
    for covers, line in entries:
        if line in text:
            continue
        for covered in (int(n) for n in re.findall(r"\d+", covers)):
            more[covered] = (more.get(covered, "") + "\n   " + line).strip()
            changed = True
    if not changed:
        return text, False
    body = "\n".join(f"{n}. {entry}" for n, entry in sorted(more.items())) + "\n\n"
    found = plan_records.DETAILS.search(text)
    if found:
        return text[:found.start(1)] + body + text[found.end(1):], True
    if not plan_records.BUILDERS.search(text):
        text = text.rstrip() + "\n\n## For the builders\n"
    return text.rstrip() + "\n\n### Done-when details\n\n" + body, True
