"""Read the worker's Done-when proof list and check its named tests."""
from __future__ import annotations

import collections
import fnmatch
import glob
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from forge import docskip, repo
from forge.git.item_records import branch_item
from forge.state.item_records import sections
from forge.workflows import lane_state as machine, plan_records
from forge.workflows.event_log import BOOKKEEPING, DOC_EXCLUDES
from forge.workflows.plan_records import OWNER_RECORD

_BAD_DOC_REFUSAL = ("plans/{key}.md has no usable Tasks row for {task}.",
                    "fix that row in plans/{key}.md, then forge close {item}")


def rows(tasks: str) -> list[dict[str, str]]:
    """The Tasks table's rows, keyed by lower-case header."""
    table = [[cell.strip() for cell in line.strip().strip("|").split("|")]
             for line in tasks.splitlines() if line.lstrip().startswith("|")]
    header = [cell.lower() for cell in table[0]] if table else []
    return [dict(zip(header, cells)) for cells in table[2:]]  # [1] is the |---| line


def task(top: Path, item: str, commit: str | None = None) -> tuple[str, dict[str, str], dict[str, str]]:
    """A task's story doc, sections and row, from the given commit or its live plan."""
    key, _, name = item.partition("/")
    path = top / "plans" / f"{key}.md"
    # Like forge task start: the story branch's copy while it exists, so a plan edit made there
    # after approval reaches the review; else this checkout's, which close merged from the default.
    text = plan_records.show(top, commit or f"story/{key}", f"plans/{key}.md")
    if text is None:
        text = path.read_text(encoding="utf-8") if commit is None and path.is_file() else ""
    doc = sections(text)
    row = next((r for r in rows(doc.get("Tasks", "")) if r.get("id", "").strip("`") == name), None)
    if row is None:
        repo.refuse(_BAD_DOC_REFUSAL, key=key, task=name, item=item)
    try:
        plan_records.parse(text, repo.root(), key=key)
    except ValueError as exc:
        repo.refuse(plan_records.STORY_REFUSALS["bad_doc"], doc=f"plans/{key}.md", problem=exc)
    return text, doc, row


def commit_paragraph(top: Path, base: str, label: str, head: str = "HEAD") -> str:
    """Copy the newest worker proof list; other labels require the latest worker commit."""
    for _, message, files in repo.commit_log(top, base, head):
        # Any words between the label and its colon on that line still name the paragraph.
        found = re.search(r"^" + re.escape(label.removesuffix(":")) + r"\b[^\n]*?:.*",
                          message, re.M | re.S)
        owner_proof = label == "Proof list:" and found and any(re.fullmatch(OWNER_RECORD, f) for f in files)
        if owner_proof or (not (files and all(f.startswith(BOOKKEEPING) for f in files))
                           and (found or label != "Proof list:")):
            return found[0].strip() if found else ""
    return ""


def close_test(top: Path, base: str, *, closing: bool = True, head: str = "HEAD") -> str:
    """The command close runs: forge.toml's fast_test, with {base} as the merge base with `base`,
    else supported runner selection for close and change runs, or pytest selection for workers."""
    from forge.workflows import quicktest

    cfg = repo.config(top)
    # A changed-test command can select nothing when only documentation changed.
    if (closing and cfg["fast_test"] and cfg["test"]
            and docskip.only_docs(top, base, DOC_EXCLUDES, head=head, allow_required=True,
                                  allow_settings=not cfg["always_test"])
            and docskip.names_plan_test(commit_paragraph(top, base, "Proof list:", head))):
        return cfg["test"].replace("{base}", repo.git("merge-base", base, head, cwd=top))
    command = cfg["fast_test"] or cfg["test"]
    select = (closing or
              any(kind == "python" for kind, _, _ in quicktest.test_parts(top, command)))
    if command and not cfg["fast_test"] and select:
        merge_base = repo.git("merge-base", base, head, cwd=top)
        code = (f"import sys; sys.path.insert(0, {str(Path(__file__).parents[2])!r}); "
                f"from forge.workflows.fasttest import close_tests; sys.exit(close_tests({merge_base!r}))")
        words = [sys.executable, "-c", code]
        return subprocess.list2cmdline(words) if os.name == "nt" else shlex.join(words)
    return command.replace("{base}", repo.git("merge-base", base, head, cwd=top)) if command else ""


def pull_request_branch(top: Path) -> str:
    """The checked-out branch; a detached CI checkout has the pull request's own branch. A name only
    the environment holds, as in a test that runs inside CI, names no item of this repo and is not used."""
    ref = os.environ.get("GITHUB_HEAD_REF", "")
    return repo.current_branch(top) or (ref if branch_item(ref, top) else "")


def docs_only(top: Path, base: str, *, proof_base: str | None = None) -> bool:
    """Skip tests for docs unless a plan check names one."""
    return (docskip.only_docs(top, base, DOC_EXCLUDES,
                             allow_settings=not repo.config(top)["always_test"])
            and not docskip.names_plan_test(commit_paragraph(top, proof_base or base, "Proof list:")))


def passed_record(top: Path, command: str, *, base: str | None = None) -> Path | None:
    """Where this machine records that `command` passed on HEAD's committed files, Forge's own
    records aside (a review commit changes nothing the tests read). None when an uncommitted edit or
    untracked file could change the result, so such a run is never recorded or skipped."""
    if uncommitted(top):
        return None
    listing = repo.git("ls-tree", "-r", "-z", "--full-tree", "HEAD", cwd=top).split("\0")
    files = [entry for entry in listing if not entry.partition("\t")[2].startswith(".factory/")]
    if base is None:
        base = repo.git("merge-base", "HEAD", f"origin/{repo.default_branch(top)}", cwd=top)
    key = hashlib.sha256("\0".join([command, os.environ.get("FORGE_GROUP", "1"),
                                   os.environ.get("FORGE_GROUPS", "1"),
                                   commit_paragraph(top, base, "Proof list:"),
                                   *files]).encode("utf-8")).hexdigest()
    return machine._repos_file().parent / "passed-tests" / key


def tested_product(top: Path, *, clean: bool = False) -> str:
    """Identify the committed product that sign-off reviews, excluding its decision records."""
    excluded = (*BOOKKEEPING, "docs/decisions/")
    # Generated test output is untracked; only the start must also be free of test inputs
    # that the review clone cannot see.
    if repo.git("status", "--porcelain", *([] if clean else ["--untracked-files=no"]), "--", ".",
                *(f":(exclude){name}" for name in excluded), cwd=top):
        return ""
    entries = repo.git("ls-tree", "-r", "-z", "--full-tree", "HEAD", cwd=top).split("\0")
    files = [entry for entry in entries if not entry.partition("\t")[2].startswith(excluded)]
    return hashlib.sha256("\0".join(files).encode("utf-8")).hexdigest()


def constitution(top: Path) -> str:
    """The approved constitution on the default branch as last fetched, or no text."""
    from forge.workflows import read_notes

    ref = plan_records.landed_ref(top)
    text = plan_records.show(top, ref, "docs/product/CONSTITUTION.md")
    if text is None:
        return ""
    # Next already lists the default branch while checking dependency refreshes.
    names = repo.command_fact(("default file names", ref), top,
                             lambda: repo.git("ls-tree", "-r", "-z", "--name-only", ref, cwd=top))
    for name in names.split("\0"):
        if re.fullmatch(r"docs/decisions/\d{4}-(?:app-constitution|prototype-plan)\.md", name):
            fields, _ = read_notes._record(plan_records.show(top, ref, name) or "")
            if fields.get("status") == "accepted":
                return text
    return ""


def results_path(top: Path) -> Path:
    """Where Forge's pytest hook writes this branch's last test run's per-test results."""
    branch = pull_request_branch(top)
    item = (branch_item(branch, top) or (branch, {}))[0]
    return repo.forge_dir(top) / f"test-results-{item.replace('/', '-')}.txt"

LINE = re.compile(r"^\s*(?:-\s*)?(?P<key>\d+(?:\s*,\s*\d+)*|Done when|note\s+\d+)\s*:\s*(?P<rest>.*)$",
                  re.I)
TEST_NAME = re.compile(r"`?(?P<name>(?:[\w.-]+/)*(?:test_[\w-]*|[\w-]+_test)\.py"
                       r"(?:::(?:[^\s,;`\[]+|\[[^\]]*\])+)?)`?")
JS_NAME = re.compile(r"`(?P<name>(?:[\w.-]+/)*[\w.-]+\.[cm]?[jt]sx?"
                     r"(?:::[^`]+| > [^`]+)*)`|(?P<plain>(?:[\w.-]+/)*[\w.-]+\.[cm]?[jt]sx?)")
JS_PATH = re.compile(r"^(?:[\w.-]+/)*[\w.-]+\.[cm]?[jt]sx?$")
RESULT_WORDS = ("passed", "failed", "error", "skipped", "xfail", "xpass")
CI_DOCS_ONLY = ("CI treats this change as docs only and skips tests; "
                "only test names on the branch are checked.")
DOCS_FIX_PROOF = ('Done-when proof: Add "- Done when: check: <what you checked and found>" '
                  'to the Proof list in a commit message.')


def junit_results(top: Path, report: Path) -> str:
    if not report.is_file():
        return ""
    try:
        root = ET.parse(report).getroot()
    except (ET.ParseError, OSError):
        return ""
    lines = []
    root_path = top.resolve().as_posix().rstrip("/") + "/"
    for case in root.iter("testcase"):
        classname, name = case.get("classname", ""), case.get("name", "")
        classname = classname.replace("\\", "/").replace(root_path, "")
        name = name.replace("\\", "/").replace(root_path, "")
        combined = f"{classname} {name}"
        path_match = re.search(r"[^\s›>]+\.[cm]?[jt]sx?", combined)
        if not path_match:
            continue
        path = Path(path_match.group()).as_posix().lstrip("/")
        while path.startswith("../"):
            path = path[3:]
        in_class = path_match.end() <= len(classname)
        if in_class:
            start, end = path_match.start(), path_match.end()
            class_before, class_after = classname[:start], classname[end:]
            name_after = name
        else:
            start = path_match.start() - len(classname) - 1
            end = path_match.end() - len(classname) - 1
            class_before, class_after = classname, ""
            name_after = name[end:]

        def split_selectors(value: str) -> list[str]:
            return [part.strip() for part in re.split(r"\s*(?:›|>|::)\s*", value.strip(" ›>")) if part.strip()]

        names = split_selectors(class_before)
        names += split_selectors(class_after)
        names += split_selectors(name_after)
        selected = list(dict.fromkeys(names))
        if not selected:
            continue
        if case.find("error") is not None:
            status = "error"
        elif case.find("failure") is not None:
            status = "failed"
        elif case.find("skipped") is not None:
            status = "skipped"
        else:
            status = "passed"
        lines.append(f"{status} {path}::{'::'.join(selected)}\n")
    return "".join(lines)


def _test(rest: str) -> tuple[str, int, int] | None:
    """The test at the start of a proof line, its span, and its kind."""
    if rest.lower().startswith("check:"):
        return "check:", 0, len("check:")
    if match := TEST_NAME.match(rest):
        return match["name"], *match.span("name")
    if match := JS_NAME.match(rest):
        group = "name" if match["name"] else "plain"
        return match[group], *match.span(group)
    return None


def _line(line: str) -> tuple[list[str], str, tuple[str, int, int] | None] | None:
    match = LINE.match(line)
    if not match:
        return None
    raw = match["key"].strip()
    if raw.lower() == "done when":
        keys = ["Done when"]
    elif re.match(r"note\s", raw, re.I):
        number = re.fullmatch(r"note\s+(\d+)", raw, re.I)
        keys = [f"note {number[1]}"]
    else:
        keys = [str(int(value.strip())) for value in raw.split(",")]
    rest = match["rest"]
    found = _test(rest.lstrip())
    if found:
        name, start, end = found
        leading = len(rest) - len(rest.lstrip())
        found = name, start + leading, end + leading
    return keys, rest, found


def _proof(top: Path, item: str, commit: str, base: str | None = None) -> tuple[str, str]:
    """The newest proof paragraph and the base that bounds its branch history."""
    from forge.workflows import resources

    state = _state(top, item, commit)
    if not state:
        return "", ""
    if base is None:
        base = resources.fix_base(top, state, plan_records.landed_ref(top), commit)
    return commit_paragraph(top, base, "Proof list:", commit), base


def _state(top: Path, item: str, commit: str) -> dict[str, Any]:

    if "/" in item:
        key, _, task = item.partition("/")
        path = f".factory/stories/{key}/tasks/{task}.json"
    else:
        path = f".factory/fixes/{item}.json"
    text = plan_records.show(top, commit, path)
    return plan_records.json_of(text) if text else {}


def _parsed(proof: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for line in proof.splitlines():
        parsed = _line(line)
        if not parsed:
            continue
        keys, _, test = parsed
        names = [test[0]] if test and test[0] else []
        for key in keys:
            found.setdefault(key, []).extend(names)
    return found


def _note_entries(proof: str) -> dict[str, list[tuple[str, str]]]:
    found: dict[str, list[tuple[str, str]]] = {}
    for line in proof.splitlines():
        parsed = _line(line)
        if not parsed:
            continue
        keys, rest, test = parsed
        for key in keys:
            if key.startswith("note "):
                found.setdefault(key, []).append((rest.strip(), test[0] if test else ""))
    return found


def entries(top: Path, item: str, commit: str, base: str | None = None) -> dict[str, list[str]]:
    """Each covered Done-when key to its named tests, or ["check:"]."""
    proof, _ = _proof(top, item, commit, base)
    return _parsed(proof)


def _covered(top: Path, item: str, commit: str, note_head: str | None = None) -> list[str]:
    if "/" not in item:
        return ["Done when"]
    from forge.workflows import read_notes

    text, _, row = task(top, item, commit)
    parsed = plan_records.parse(text)
    covers = {int(number) for number in re.findall(r"\d+", row.get("covers", ""))}
    done = [str(number) for number in parsed["done"] if number in covers]
    owed = [f"note {note.number}" for note in read_notes.owed(top, item, note_head) if not note.owner]
    return list(dict.fromkeys([*done, *owed]))


def js_note_tests(top: Path, item: str, head: str | None = None) -> list[str]:
    """The assigned plan-check tests that need a Vitest or Playwright result."""
    if "/" not in item:
        return []
    from forge.workflows import read_notes

    commit = head or "HEAD"
    proof, _ = _proof(top, item, commit)
    mapped = _parsed(proof)
    keys = {f"note {note.number}" for note in read_notes.owed(top, item, head) if not note.owner}
    return list(dict.fromkeys(name for key in keys for name in mapped.get(key, [])
                              if name != "check:" and JS_PATH.fullmatch(
                                  re.split(r"::| > ", name, maxsplit=1)[0])))


def _tree(top: Path, commit: str) -> set[str]:
    return set(filter(None, repo.git("ls-tree", "-r", "--name-only", commit, cwd=top).splitlines()))


def _blob(top: Path, commit: str, path: str) -> str:
    if Path(path).is_absolute() or ".." in Path(path).parts:
        return ""
    result = repo.run("git", "show", f"{commit}:{path}", cwd=top)
    return result.stdout if result.returncode == 0 else ""


_JS_STRING = r"""(?P<quote>['"\x60])(?P<value>(?:\\[\s\S]|(?![\\]|(?P=quote))[\s\S])*)(?P=quote)"""
_JS_COMMENT = r"//[^\n]*|/\*[\s\S]*?\*/"
_JS_ARGUMENT_TOKEN = re.compile(_JS_COMMENT + "|" + _JS_STRING + r"|[()]")
_EACH_CALL = re.compile(_JS_COMMENT + "|" + _JS_STRING + r"|\b(?:it|test)\.each\s*(?:(?P<args>\()|(?=\x60))")
_EACH_TITLE = re.compile(r"\s*\(\s*" + _JS_STRING + r"\s*,")
_EACH_FIELD = re.compile(r"(%%|%[sdifjo#$]|\$\w+(?:\.\w+)*)")


def _matches_each_title(source: str, cases: list[str]) -> bool:
    # This is a source check. Case tables can come from runtime code, so only
    # the fixed parts of each literal title can be verified here.
    for each in _EACH_CALL.finditer(source):
        if each["quote"] or each[0].startswith("/"):
            continue
        end = each.end()
        if not each["args"]:
            table = _JS_ARGUMENT_TOKEN.match(source, end)
            if not table:
                continue
            end = table.end()
        else:
            depth = 1
            for token in _JS_ARGUMENT_TOKEN.finditer(source, end):
                if token[0] == "(":
                    depth += 1
                elif token[0] == ")":
                    depth -= 1
                    if not depth:
                        break
            else:
                continue
            end = token.end()
        if title := _EACH_TITLE.match(source, end):
            parts = _EACH_FIELD.split(title["value"])
            pattern = "".join(glob.escape(part) if index % 2 == 0 else "%" if part == "%%" else "*"
                              for index, part in enumerate(parts))
            if len(parts) > 1 and any(fnmatch.fnmatchcase(case, pattern) for case in cases):
                return True
    return False


def _on_branch(top: Path, commit: str, name: str) -> bool:
    path = re.split(r"::| > ", name, maxsplit=1)[0]
    if path not in _tree(top, commit):
        return False
    source = _blob(top, commit, path)
    if path.endswith(".py"):
        case = name.rsplit("::", 1)[-1] if "::" in name else ""
        case = re.sub(r"\[.*", "", case)
        return not case or bool(re.search(rf"\b{re.escape(case)}\b", source))
    case = (name.rsplit(" > ", 1)[-1] if " > " in name else
            name.rsplit("::", 1)[-1] if "::" in name else "")
    if not case or case in source:
        return True
    # A printed title can itself contain a suite separator.
    cases = [name[separator.end():] for separator in re.finditer(r"::| > ", name)]
    return bool(JS_PATH.fullmatch(path) and _matches_each_title(source, cases))


def _matches(name: str, node: str, files: set[str]) -> bool:
    def split(value: str) -> tuple[str, list[str]]:
        path, *selectors = re.split(r"::| > ", value)
        return path, selectors

    path, selector = split(name)
    node_path, node_selector = split(node)
    if path != node_path:
        # pytest can report paths relative to a nested project root. Permit that only when
        # the shorter path cannot name another test file in this checkout.
        if node_path in files:
            return False
        candidates = [candidate for candidate in files if candidate.endswith("/" + node_path)]
        if len(candidates) != 1 or candidates[0] != path:
            return False
    if not selector:
        return True
    expected, actual = selector, node_selector
    if len(expected) > len(actual):
        return False
    # JS reporters can include suite names when the proof names only the case.
    actual = actual[-len(expected):] if not path.endswith(".py") else actual[:len(expected)]
    return all(wanted == (got if "[" in wanted else re.sub(r"\[.*", "", got))
               for wanted, got in zip(expected, actual))


def _results(report: str) -> dict[str, str]:
    from forge.workflows import selection

    outcomes: dict[str, str] = {}
    rank = {"passed": 0, "skipped": 1, "xfail": 1, "xpass": 1, "failed": 2, "error": 3}
    for attempt in report.split(selection.RETRY_HEADER):
        current: dict[str, str] = {}
        for outcome, node in re.findall(r"^(passed|failed|error|skipped|xfail|xpass) (.+)$", attempt, re.M):
            current[node] = max(current.get(node, outcome), outcome, key=rank.__getitem__)
        retried = {node.split("::", 1)[0] for node in current}
        outcomes = {node: result for node, result in outcomes.items()
                    if node.split("::", 1)[0] not in retried}
        outcomes.update(current)
    return outcomes


def _result_for(name: str, outcomes: dict[str, str], files: set[str]) -> list[tuple[str, str]]:
    return [(outcome, node) for node, outcome in outcomes.items() if _matches(name, node, files)]


def _generated_only(top: Path, base: str, head: str) -> bool:
    from forge.workflows import sync

    changed = {path for path in repo.git("diff", "--name-only", "--no-renames",
                                         f"{base}...{head}", cwd=top).splitlines()
               if path and not path.startswith(BOOKKEEPING)}
    changed.discard("forge.toml")
    if not changed:
        return True
    # A client's own generated files, such as an API client, change what the app does: not exempt.
    cfg = repo._config_text(_blob(top, head, "forge.toml"))
    listing = repo.git("ls-tree", "-r", "-z", "--full-tree", head, cwd=top).split("\0")
    hashes = {path: entry.partition("\t")[0].split()[-1] for entry in listing
              if (path := entry.partition("\t")[2])}
    return not changed - sync.synced(top, cfg, base, head, sorted(changed), hashes=hashes)


def _missing_docs_fix_proof(top: Path, base: str, head: str, proof: str) -> bool:
    from forge import docskip

    has_proof = any(
        parsed and "Done when" in parsed[0] and parsed[2]
        and (parsed[2][0] != "check:" or parsed[1][parsed[2][2]:].strip())
        for parsed in map(_line, proof.splitlines())
    )
    return not has_proof and docskip.only_docs(top, base, DOC_EXCLUDES,
                                               head=head, allow_required=True)


def check(top: Path, item: str, base: str, results: str, *, ran: bool = True,
          head: str | None = None, include_notes: bool = True) -> tuple[bool, list[str]]:
    """Check each covered proof name, then named test outcomes from this run."""
    commit = head or "HEAD"
    state = _state(top, item, commit)
    if not state:
        return True, []
    from forge.workflows import read_notes

    notes = [note for note in read_notes.owed(top, item, head) if not note.owner] if include_notes else []
    note_keys = {f"note {note.number}" for note in notes}
    proof, _ = _proof(top, item, commit, base)
    mapped = _parsed(proof)
    note_entries = _note_entries(proof)
    covered = _covered(top, item, commit, head)
    if not include_notes:
        covered = [key for key in covered if not key.startswith("note ")]

    messages: list[str] = []
    note_python_names: list[str] = []
    note_js_names: list[str] = []
    for note in notes:
        key = f"note {note.number}"
        entries = note_entries.get(key, [])
        for rest, name in entries:
            if name == "check:":
                detail = rest[len("check:"):].strip()
                if not detail:
                    messages.append(f"Done-when proof: Plan read note {note.number} has an empty check result.")
                elif detail.lower().startswith("not reachable in this part"):
                    unreachable = re.fullmatch(r"not reachable in this part\s*-\s*(.+)", detail, re.I)
                    if not unreachable:
                        messages.append(f"Done-when proof: Plan read note {note.number} needs a reason after "
                                        '"not reachable in this part -".')
                    elif not note.later:
                        messages.append(f"Done-when proof: Plan read note {note.number} may say it is not reachable "
                                        "only when a later part is named.")
            elif name:
                if not _on_branch(top, commit, name):
                    messages.append(f"Done-when proof: {name} is not on this branch.")
                if name.lower().endswith(".py") or ".py::" in name:
                    note_python_names.append(name)
                else:
                    note_js_names.append(name)
            else:
                messages.append(f"Done-when proof: Plan read note {note.number} has no test or check result.")
        if not entries:
            messages.append(f"Done-when proof: Plan read note {note.number} has no proof line in the Proof list.")

    generated_only = _generated_only(top, base, commit)
    sample_data = repo.sample_data(top, ref=commit)
    if generated_only or sample_data:
        covered = [key for key in covered if key.startswith("note ")]
    if sample_data and not notes:
        return True, []
    if generated_only and not notes:
        return True, ["Done-when proof: Forge's own settings or generated files only; no Done-when test needed."]

    if not ran and "/" not in item and _missing_docs_fix_proof(top, base, commit, proof):
        return False, [DOCS_FIX_PROOF]

    names: list[str] = []
    for key in covered:
        tests = mapped.get(key, [])
        if key in note_keys:
            tests = [name for name in tests if name != "check:"]
        if not ran and not tests:
            if key.startswith("note "):
                continue  # Note lines, including check results, were checked above.
            if key == "Done when":
                messages.append("Done-when proof: The fix's Done-when line names no test in the Proof list.")
            else:
                messages.append(f"Done-when proof: Done-when {key} names no test in the Proof list.")
            continue
        for name in tests:
            if name == "check:":
                continue
            if key in note_keys:
                continue
            if not ran and not _on_branch(top, commit, name):
                messages.append(f"Done-when proof: {name} is not on this branch.")
            if name.lower().endswith(".py") or ".py::" in name:
                names.append(name)
    if not ran and any("names no test" in message for message in messages):
        missing = [key for key in covered if not mapped.get(key)]
        if missing:
            wanted = "Done when" if missing == ["Done when"] else ", ".join(missing)
            messages.append(f'Done-when proof: Add a line "- {wanted}: `<test>`" to the Proof list '
                            'in a commit message.')
    if ran:
        files = _tree(top, commit)
        outcomes = _results(results)
        pytest_names = set([*names, *note_python_names])
        js_names = set(note_js_names)
        require = int(os.environ.get("FORGE_GROUPS", "1")) == 1
        for name in pytest_names | js_names:
            matches = _result_for(name, outcomes, files)
            failures = {outcome for outcome, _ in matches}
            if failures & {"failed", "error"}:
                messages.append(f"Done-when proof: {name} failed in this test run.")
            elif failures & {"skipped", "xfail", "xpass"}:
                messages.append(f"Done-when proof: {name} was skipped in this test run. Name the case that proves the line.")
            elif not matches and require:
                messages.append(f"Done-when proof: {name} did not run in this test run.")
    if messages:
        messages.append("Done-when proof: Put each test name in backticks. "
                        "Forge skips Proof lists on merge commits.")
    return not messages, messages


# The longest an old-code run may take; a test that hangs there gives the "timed out" warning.
OLD_CODE_SECONDS = float(os.environ.get("FORGE_OLD_CODE_SECONDS", 300))


def _old_code_run(top: Path, item: str, base: str, head: str, tests: list[str], gone: list[str]) -> str:
    """Run close's test command on the code before the fix, in a temporary copy. Returns the run's
    per-test results, then a `# error` line with the first error line of its output."""
    from forge.workflows import codex, machine, selection

    temp = Path(tempfile.mkdtemp(prefix="forge-before-")).resolve()
    results = repo.forge_dir(top) / f"replay-results-{item}.txt"
    results.unlink(missing_ok=True)
    entry, hung = None, False
    try:
        repo.git("worktree", "add", "-q", "--detach", str(temp), base, cwd=top)
        if tests:
            repo.git("checkout", head, "--", *tests, cwd=temp)
        if gone:
            repo.git("rm", "-q", "--", *gone, cwd=temp)
        # The copy's own command, with every CI group's files in this one run.
        command = close_test(temp, base).replace("{group}", "1").replace("{groups}", "1")
        hook = repo.forge_dir(top) / "pytest"
        hook.mkdir(exist_ok=True)
        (hook / "_forge_test_results.py").write_text(selection.RESULTS, "utf-8")
        # A picker that Forge's own command starts in the copy finds this entry and reuses it.
        entry = machine.join("test", temp, item, None, None)
        workers = machine.test_cpus(entry)
        # The copy's code first, so an editable install of the checkout cannot supply the new code.
        path = [str(temp), *([str(temp / "src")] if (temp / "src").is_dir() else []), str(hook),
                os.environ.get("PYTHONPATH", "")]
        env = {**os.environ, "FORGE_WORKER": "1", "FORGE_GROUPS": "1", "FORGE_GROUP": "1",
               "FORGE_TEST_RESULTS": str(results), "FORGE_TEST_REPO": str(temp),
               "FORGE_TEST_LANE": entry["id"], "FORGE_TEST_CPUS": workers,
               "PYTEST_XDIST_AUTO_NUM_WORKERS": workers, "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONPATH": os.pathsep.join(filter(None, path)),
               "PYTEST_PLUGINS": ",".join(filter(None, [os.environ.get("PYTEST_PLUGINS"),
                                                        "_forge_test_results"]))}
        for name in ("FORGE_WORKER_TESTS", "FORGE_RETRY_FILES"):
            env.pop(name, None)
        with subprocess.Popen(command, shell=True, cwd=temp, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              encoding="utf-8", errors="replace", **codex.GROUP) as process:
            try:
                machine.started(entry, process.pid)
                try:
                    output = process.communicate(timeout=OLD_CODE_SECONDS)[0]
                except subprocess.TimeoutExpired:  # a hang is not a result: warn, never hold the place
                    codex._stop(codex.identity(process.pid) or {"pid": process.pid}, True)
                    output = process.communicate()[0]
                    hung = True
            except BaseException:
                codex._stop(codex.identity(process.pid) or {"pid": process.pid}, True)
                process.wait()
                raise
        error = next((line[1:].strip() for line in output.splitlines() if re.match(r"E\s", line)), "")
        return (results.read_text("utf-8") if results.is_file() else "") + ("# hung\n" if hung else "") + f"# error {error}\n"
    finally:
        if entry:
            machine.leave(entry)
        repo.run("git", "worktree", "remove", "--force", str(temp), cwd=top)
        shutil.rmtree(temp, ignore_errors=True)
        repo.run("git", "worktree", "prune", cwd=top)


def replay(top: Path, item: str, base: str) -> tuple[bool, list[str]]:
    """A fix's new or changed pytest Done-when test must fail on the code before the fix.
    Refuse a test that passes there; warn when it cannot run there. Never touches `top`."""
    if "/" in item:
        return True, []

    head = repo.git("rev-parse", "HEAD", cwd=top)
    proof, _ = _proof(top, item, head, base)

    def files(*flags: str, spec: tuple[str, ...]) -> list[str]:
        return repo.git("diff", "--name-only", "--no-renames", *flags, base, head, "--", *spec,
                        cwd=top).splitlines()

    fixtures = (":(glob)**/conftest.py",)  # shared test setup travels with the tests
    tests = files("--diff-filter=ACMRT", spec=tuple(repo.TEST_PATHS))
    code = files(spec=(".", *(path.replace(":(glob)", ":(exclude,glob)") for path in (*repo.TEST_PATHS, *fixtures)),
                       *DOC_EXCLUDES, ":(exclude)forge.toml"))
    # Ignore rules and generated files change no runtime code, as in a fix's size count.
    code = [path for path in code if Path(path).name not in (".gitignore", ".gitattributes")]
    generated = repo.generated_files(top, code, head)
    code = [path for path in code if path not in generated]
    names = list(dict.fromkeys(name for found in _parsed(proof).values() for name in found
                               if (name.lower().endswith(".py") or ".py::" in name)
                               and name.partition("::")[0] in tests))
    if not (names and code):
        return True, []
    command = close_test(top, base)
    # The old code is part of the key: a fix that merges main keeps its files but not its base.
    record = passed_record(top, f"replay {repo.git('rev-parse', base, cwd=top)} {command}", base=base)
    saved = record.with_name(record.name + ".old-code") if record else None
    if saved and saved.is_file():
        report = saved.read_text("utf-8")
    else:
        gone = files("--diff-filter=D", spec=(*repo.TEST_PATHS, *fixtures))
        report = _old_code_run(top, item, base, head,
                               [*tests, *files("--diff-filter=ACMRT", spec=fixtures)], gone)
        if saved:
            saved.parent.mkdir(exist_ok=True)
            saved.write_text(report, "utf-8")
    outcomes, slow = _results(report), set(re.findall(r"^# timeout (.+)$", report, re.M))
    error = (re.findall(r"^# error (.*)$", report, re.M) or [""])[-1]
    tree = _tree(top, head)
    hung = "# hung\n" in report
    messages: list[str] = []
    refused = False
    for name in names:
        matches = _result_for(name, outcomes, tree)
        seen = {outcome for outcome, _ in matches}
        timed_out = any(node in slow for _, node in matches)
        if hung and seen != {"failed"} or not matches or seen - {"passed", "failed"} or timed_out:
            broken = any(result == "error" and node.partition("::")[0] == name.partition("::")[0]
                         for node, result in outcomes.items())
            why = "it timed out" if timed_out or hung else error if broken and error else "it did not run"
            messages.append(f"Done-when proof: {name} could not run on the code before the fix ({why}). "
                            "The review judges it.")
        elif seen == {"failed"}:
            continue
        else:
            refused = True
            messages.append(
                f"Done-when proof: {name} passed on the code before the fix, so it does not prove the fix. "
                "Make it fail there for the reported problem." if seen == {"passed"} else
                f"Done-when proof: {name} has passing and failing cases on the code before the fix. "
                "Name the case that proves the fix.")
    return not refused, messages


def for_close(top: Path, item: str, base: str, *, local_tests: bool) -> str:
    """Check docs-only proof before CI close, then render the proof for review."""
    if not local_tests and "/" not in item:
        proof = commit_paragraph(top, base, "Proof list:")
        if (_missing_docs_fix_proof(top, base, "HEAD", proof)
                and not repo.sample_data(top, ref="HEAD") and not _generated_only(top, base, "HEAD")):
            raise repo.Refused(DOCS_FIX_PROOF, f"forge work {item}")
    return proof_list(top, base)


def proof_list(top: Path, base: str, report: str | None = None) -> str:
    """Write each proof entry with the results of the latest close-test attempt."""
    from forge.workflows import selection

    branch = repo.current_branch(top)
    current = branch_item(branch, top) if branch else None
    item = current[0] if current else ""
    proof = commit_paragraph(top, base, "Proof list:")
    has_tests = any(name != "check:" for names in _parsed(proof).values() for name in names)
    command = close_test(top, base) if has_tests else ""
    passed = passed_record(top, command, base=base) if command else None
    results = results_path(top) if has_tests else None
    if passed and passed.is_file():
        report = passed.read_text("utf-8")
    elif report is not None and results:
        report = results.read_text("utf-8") if results.is_file() else ""
    files = _tree(top, "HEAD") if item and has_tests else set()
    outcomes = _results(report or "")
    skipped_docs = bool(_parsed(proof)) and docs_only(top, base)
    ran_none = bool(_parsed(proof)) and (not command or skipped_docs)
    cfg = repo.config(top)
    ci_skipped = skipped_docs and repo.test_place(cfg) == "ci" and "tests" in cfg["checks"]

    def render(line: str) -> str:
        parsed = _line(line)
        if not parsed:
            return line if not line.strip() or line.startswith("Proof list") else line + " (not checked)"
        _, rest, found = parsed
        if not found or found[0] == "check:":
            return line if not line.strip() or line.lstrip().startswith("Proof list:") else line + " (not checked)"
        name, start, end = found
        path = re.split(r"::| > ", name, maxsplit=1)[0]
        source = _blob(top, "HEAD", path)
        selector = name.partition("::")[2]
        case = (re.sub(r"\[.*", "", selector.rsplit("::", 1)[-1])
                if path.endswith(".py") and selector else "" if path.endswith(".py") else
                name.rsplit(" > ", 1)[-1] if " > " in name else
                name.rsplit("::", 1)[-1] if "::" in name else "")
        matches = _result_for(name, outcomes, files) if outcomes else []
        if path not in files or case and (not re.search(rf"\b{re.escape(case)}\b", source)
                                   if path.endswith(".py") else case not in source):
            said = "not run"
        elif not path.endswith(".py"):
            said = f"{name} (not checked)"
        elif ci_skipped:
            said = f"{name} (not run in CI; only the name on the branch was checked)"
        elif ran_none and selection.RESULTS_HEADER not in (report or ""):
            said = "not run (close ran no tests for this change)"
        elif report is None:
            said = f"{name} (in the branch; close's test run gives its result)"
        elif selection.RESULTS_HEADER not in report:
            said = f"{name} (not checked)"
        elif len(matches) == 1 and matches[0][1].rsplit("::", 1)[-1] == name.rsplit("::", 1)[-1]:
            said = f"{name} ({matches[0][0]} in close's run)"
        elif matches:
            counts = collections.Counter(outcome for outcome, _ in matches)
            said = f"{name} ({', '.join(f'{counts[word]} {word}' for word in RESULT_WORDS if counts[word])} in close's run)"
        else:
            said = "not run"
        rendered = rest[:start] + said + rest[end:]
        return line[:line.find(rest)] + rendered

    rendered = "\n".join(render(line) for line in proof.splitlines())
    return f"{CI_DOCS_ONLY}\n{rendered}" if ci_skipped else rendered


def uncommitted(top: Path) -> list[str]:
    """Each modified or staged tracked file and each untracked file that .gitignore does not cover."""
    entries = iter(repo.run("git", "status", "--porcelain", "-z", "--untracked-files=all",
                            cwd=top).stdout.split("\0"))
    found = []
    for entry in entries:
        if entry:
            found.append(entry[3:])
            if entry[0] in "RC":
                next(entries, None)  # a rename or copy lists its old path next
    return found
