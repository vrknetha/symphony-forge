"""The git hooks. pre-commit keeps commits on Forge's own branches and fixes small;
pre-push keeps the default branch pull-request-only and checks release tags."""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from bisect import bisect_left
from collections.abc import Iterator
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from forge import __version__
from forge.git import transport as repo
from forge.git.item_records import branch_item, fix_base
from forge.git.settings import _pin, config
from forge.git.transport import git, run
from forge.state import Refused, refuse
from forge.state.item_records import ITEM
from forge.state.settings import REFUSALS as SETTINGS_REFUSALS, VERSION

LIMIT = 5  # code files a fix may change before it has to become a story
_RESOURCE_CONSTANTS = frozenset({
    "LAUNCHER", "COMPATIBLE_FORGE", "UVX_PIN", "ANTIGRAVITY_SKILLS",
    "ANTIGRAVITY_HOOKS", "HOSTS", "SHIM_MARK", "SHIM", "PINNED_SHIM",
})
SYNC_REFUSALS = {
    "outside": ("{path} leads outside this repo, so Forge won't write through it; remove that link.",
                "forge sync"),
    "cant_merge": ("{path} can't be merged ({problem}); fix it by hand.", "forge sync"),
}


def __getattr__(name: str) -> Any:
    if name in _RESOURCE_CONSTANTS:
        from forge.workflows import resources

        return getattr(resources, name)
    if name == "ships":
        from forge.workflows import githooks_ships

        return githooks_ships.ships
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def install_line(version: str) -> str:
    """The command that installs the pinned Forge (the pin refusal's own Next line)."""
    from forge.workflows import resources

    return resources.install_line(version)


def read(path: Path) -> str:
    from forge.workflows import resources

    return resources.read(path)


def command(hook: str, *, antigravity: bool = False) -> str:
    """A host hook command that fails closed (decision 0038, ported), with forge from the launcher."""
    from forge.workflows import resources

    return resources.hook_command(hook, antigravity=antigravity)
PYTHON_SOURCE = {".py", ".pyi", ".pyw"}
WEB_SOURCE = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts",
              ".css", ".scss", ".sass", ".less", ".html", ".vue", ".svelte", ".astro"}
SUPPRESSION_SOURCE = PYTHON_SOURCE | WEB_SOURCE
QUOTED_TEXT = r"""'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|\x60(?:\\.|[^\x60\\])*\x60"""
PYTHON_COMMENT = re.compile(r"""(?P<triple>'''|\"\"\")(?:\\.|(?!\1)[\s\S])*\1|"""
                            + QUOTED_TEXT + r"|#(?P<body>[^\n]*)")
WEB_COMMENT = re.compile(
    QUOTED_TEXT + r"|//(?P<line>[^\n]*)|/\*(?P<block>[\s\S]*?)\*/"
    r"|<!--(?P<html>[\s\S]*?)-->")
SUPPRESSION = (
    r"(?P<marker>(?P<python>(?:type|pyright):\s*ignore|(?:ruff:\s*|flake8:\s*)?noqa|"
    r"mypy:\s*ignore-errors)|@ts-(?:ignore|expect-error|nocheck)|"
    r"(?:eslint|oxlint|impeccable)-disable(?:-next-line|-line)?)(?![\w-])"
)
PYTHON_SUPPRESSION = re.compile(r"(?:^|#)\s*" + SUPPRESSION, re.IGNORECASE)
WEB_SUPPRESSION = re.compile("^" + SUPPRESSION, re.IGNORECASE)
BOUNDARY_RULE = re.compile(
    r"(?:^|[\s,\"'])(?:@nx/enforce-module-boundaries|"
    r"(?:[@\w-]+/)*no-restricted-(?:imports|modules)|"
    r"import/no-(?:restricted-paths|internal-modules)|boundaries/[\w-]+)"
    r"(?=$|[\s,\"'])")
REASON_SEPARATOR = re.compile(r"(?:^|\s)--(?=\s|$)")
PYTHON_REASON_SEPARATOR = re.compile(REASON_SEPARATOR.pattern + r"|#")
# Claude ignores a repo-level bypass mode, so the repo pre-allows the tools Forge's full access
# means; the deny hook above still runs first and blocks destructive commands.
ALLOW = {".claude/settings.json": ["Bash", "Edit", "Write", "WebFetch", "WebSearch"]}


def husky_folder(top: Path) -> Path | None:
    from forge.workflows import resources

    return resources.husky_folder(top)


def shims(top: Path, cfg: dict[str, Any]) -> dict[Path, str]:
    """The two git hook shims, in the hooks folder every worktree shares."""
    from forge.workflows import resources

    return resources.shims(top, cfg)


def _antigravity_skills(path: Path) -> str:
    from forge.workflows import githooks_ships

    return githooks_ships._antigravity_skills(path)


def _antigravity_hooks(top: Path) -> str:
    from forge.workflows import githooks_ships

    return githooks_ships._antigravity_hooks(top)

REFUSALS = {
    "skills_json": (".agents/skills.json is not valid JSON, so Forge can't add its entry safely.",
                    "fix the file, then forge sync"),
    "not_forge": ("{branch} was not started by Forge, so it has no story, task or fix.",
                  'forge fix start "<why>" --done "<done when>"'),
    "promote": ("Fix {fix} {problem}, so it has to become a story, unless the human allows it "
                "with forge fix allow-large.", "forge story new <KEY> --from-fix {fix}"),
    "push_default": ("{branch} changes only through a merged pull request, so this push is refused.",
                     "forge close <item>"),
    "release_tag": ("Release tag {tag} must point to a commit in the first-parent history of {default}.",
                    "use the merge commit on {default} with a passing full run and release notes"),
    "release_notes": ("{reason}", "fix the notes in a fix, merge it, then tag its merge commit"),
    "worker_settings": ("Workers leave forge.toml to the coordinator; settings change in their own "
                        "fix whose Done-when names forge.toml.",
                        "report the needed settings change in your last message."),
}


def settings_allowed(item: str, top: Path, state: dict[str, Any]) -> bool:
    """Only this item's own Done-when can permit forge.toml edits."""
    done = state.get("done_when", "")
    if (match := ITEM.fullmatch(item))["task"]:
        from forge.state.item_records import rows, sections
        from forge.workflows import plan_records

        text = (top / "plans" / f"{match['key']}.md").read_text(encoding="utf-8")
        row = rows(sections(text)).get(match["task"], {})
        covers = {int(n) for n in re.findall(r"\d+", row.get("Covers", ""))}
        try:
            parsed = plan_records.parse(text)
        except ValueError as exc:
            refuse(plan_records.STORY_REFUSALS["bad_doc"], doc=f"plans/{match['key']}.md", problem=exc)
        done = "\n".join(
            f"{n}. {parsed['done'][n]}" + (f"\n   {more}" if (more := parsed["details"].get(n)) else "")
            for n in parsed["done"] if n in covers)
    return "forge.toml" in done


def pre_commit(args: argparse.Namespace) -> None:
    top = repo.root()
    branch = repo.current_branch(top)
    if branch == repo.default_branch(top):
        refuse(SETTINGS_REFUSALS["default_branch"], branch=branch)
    found = branch_item(branch, top) if branch else None
    if found is None:
        refuse(REFUSALS["not_forge"], branch=branch or "A detached HEAD")
    item, state = found
    merging = run("git", "rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=top).returncode == 0
    if os.environ.get("FORGE_WORKER") and git(
            "diff", "--cached", "--name-only", "--no-renames", "--", "forge.toml", cwd=top):
        if not settings_allowed(item, top, state):
            if not merging or git("diff", "--cached", "MERGE_HEAD", "--", "forge.toml", cwd=top):
                refuse(REFUSALS["worker_settings"])
    synced = set()
    if branch.startswith(("fix/", "forge/")):
        # Finishing a merge: the default branch's changes coming in don't count against the fix.
        # A merge may change the pin before this process can read its new settings.
        if merging:
            release = "v" + _pin((top / "forge.toml").read_text(encoding="utf-8"))
            if (release != f"v{__version__}" and VERSION.fullmatch(release)
                    and os.environ.get("FORGE_PINNED_RUN") != release):
                from forge.workflows.pins import run_release

                sys.exit(run_release(release, sys.argv[1:], top))
        heads = ("HEAD", "MERGE_HEAD") if merging else ("HEAD",)
        synced = _promote(item, state, config(top), _base(state, *heads), "")
    _check_suppressions(top, synced, merging)
    if not merging:
        paths = run("git", "diff", "--cached", "--no-renames", "--name-only", "--diff-filter=AM",
                    "-z", "--", *repo.TEST_PATHS, cwd=top)
        paths.check_returncode()
        if paths.stdout:
            from forge import testlint

            testlint.check(top, paths.stdout.split("\0"))


def _suppression_problem(match: re.Match[str], tail: str) -> str | None:
    marker, tail = match["marker"].lower(), tail.strip()
    separators = PYTHON_REASON_SEPARATOR if match["python"] else REASON_SEPARATOR
    separator = separators.search(tail)
    detail = tail[:separator.start()] if separator else tail
    reason = tail[separator.end():] if separator else ""
    if marker.startswith(("eslint-", "oxlint-")) and (
        not any(char.isalnum() for char in detail) or BOUNDARY_RULE.search(detail)
    ):
        return "Keep module boundary checks on."
    if not separator and marker.startswith("@ts-"):
        reason = detail
    elif not separator and marker.startswith("impeccable-"):
        _, _, reason = detail.partition(":")
    return None if any(char.isalnum() for char in reason) else f"Add a reason for {marker}."


def _added_suppression_problems(source: str, added: list[int], suffix: str) -> Iterator[tuple[int, str]]:
    python = suffix in PYTHON_SOURCE
    comments = PYTHON_COMMENT if python else WEB_COMMENT
    suppressions = PYTHON_SUPPRESSION if python else WEB_SUPPRESSION
    # Read the entire comment when an added line changes a multi-line rule list.
    offset, first = 0, 1
    for comment in comments.finditer(source):
        body = next((part for name, part in comment.groupdict().items()
                     if name != "triple" and part is not None), "")
        if not body:
            continue
        first += source.count("\n", offset, comment.start())
        offset = comment.start()
        index = bisect_left(added, first)
        if index == len(added) or added[index] > first + body.count("\n"):
            continue
        directive = " ".join(line.strip().removeprefix("*").strip() for line in body.split("\n")).strip()
        markers = list(suppressions.finditer(directive))
        for pos, marker in enumerate(markers):
            # A second Python directive starts a new waiver and needs its own reason.
            end = markers[pos + 1].start() if pos + 1 < len(markers) else len(directive)
            if problem := _suppression_problem(marker, directive[marker.end():end]):
                yield added[index], problem


def _staged_additions(top: Path, *base: str) -> dict[str, list[int]]:
    diff = run("git", "-c", "core.quotePath=false", "diff", "--cached", "--find-renames",
               "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/",
               "--unified=0", "--inter-hunk-context=0", "--diff-filter=AMR", *base, cwd=top)
    diff.check_returncode()
    added: dict[str, list[int]] = {}
    path, suffix, number = "", "", None
    for line in diff.stdout.split("\n"):
        if line.startswith("diff --git "):
            path, suffix, number = "", "", None
        elif number is None and line.startswith("+++ "):
            header = line[4:].removesuffix("\t")
            path = (ast.literal_eval(header) if header.startswith('"') else header).removeprefix("b/")
            suffix = Path(path).suffix.lower()
        elif hunk := re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", line):
            number = int(hunk[1])
        elif number is not None and line.startswith(("+", " ")):
            if line.startswith("+") and suffix in SUPPRESSION_SOURCE:
                added.setdefault(path, []).append(number)
            number += 1
    return added


def _check_suppressions(top: Path, synced: set[str], merging: bool) -> None:
    added = _staged_additions(top)
    if merging and added:
        # Both diffs use staged line numbers. Only additions to both parents are new.
        incoming = _staged_additions(top, "MERGE_HEAD")
        added = {path: sorted(set(lines).intersection(incoming[path]))
                 for path, lines in added.items() if path in incoming}
    staged = repo.blob_bytes(top, [f":{path}" for path in added])
    found = []
    for path, lines in added.items():
        if path in synced and path.startswith((".claude/skills/", ".codex/skills/")):
            continue
        spec = f":{path}"
        source = (staged[spec].decode("utf-8", errors="replace") if spec in staged
                  else git("cat-file", "blob", spec, cwd=top))
        found.extend((path, number, message) for number, message in
                     _added_suppression_problems(source, lines, Path(path).suffix.lower()))
    managed = sorted({path for path, _, _ in found
                      if path.startswith((".claude/skills/", ".codex/skills/"))})
    shipped = set()
    if managed:
        from forge.workflows import sync_output as sync

        shipped = sync.synced(top, config(top), "HEAD", "", managed)
    messages = [f"{path}:{number}: {message}"
                for path, number, message in found if path not in shipped]
    if messages:
        refuse(("\n".join(messages), "edit the comments and stage the corrected files"))


def latest_default(top: Path) -> str:
    """Refresh the default branch once before a full run or a gate reads its commit."""
    from forge.workflows import resources

    return resources.latest_default(top)


def pre_push(args: argparse.Namespace) -> None:
    top = repo.root()
    default = repo.default_branch(top)
    updates = {ref: (sha, old) for _, sha, ref, old in
               (line.split() for line in sys.stdin.read().splitlines() if line.strip())}
    if f"refs/heads/{default}" in updates:
        refuse(REFUSALS["push_default"], branch=default)

    pinned = "FORGE_RELEASE_REFS" in os.environ
    work_refs = (*repo.WORK_BRANCH_REFS, "refs/tags/forge-")
    if pinned or any(not ref.startswith(work_refs) for ref in updates):
        from forge.workflows import release

        if (production := release.setting(top)) is not None:
            release.check_push(top, production, updates, args.args)
            return
        if pinned:
            raise Refused("The release branch setting changed before the push.", release.TRY_AGAIN)
    release_main: str | None = None
    release_history: set[str] = set()
    shown_ideas = False
    for remote_ref, (sha, _) in updates.items():
        tag = remote_ref.removeprefix("refs/tags/")
        if remote_ref.startswith("refs/tags/") and set(sha) != {"0"}:
            from forge.workflows import fullrun, ideas, releases

            if releases.VERSION.fullmatch(tag):
                if release_main is None:
                    release_main = latest_default(top)
                    release_history = set(git("rev-list", "--first-parent", release_main, cwd=top).splitlines())
                tagged = git("rev-parse", "--verify", f"{sha}^{{commit}}", cwd=top)
                if tagged not in release_history:
                    refuse(REFUSALS["release_tag"], tag=tag, default=default)
                if reason := fullrun.green(top, exact=tagged):
                    refuse((reason, fullrun.next_step(top, reason, latest_cut=tagged == release_main)))
                if config(top)["repo"] == "forge-source":  # never a client's files
                    from forge.workflows import release_notes

                    if reason := release_notes.check(top, tag, tagged):
                        refuse(REFUSALS["release_notes"], reason=reason)
                if not shown_ideas:
                    shown_ideas = True
                    try:
                        print("\n".join(ideas.release_lines(top, tag, tagged)), file=sys.stderr)
                    except Exception as exc:
                        print(f"Warning: the open idea list could not be read ({exc}). "
                              "The release goes ahead.", file=sys.stderr)
                continue


def _base(state: dict[str, Any], *tips: str) -> str:
    """Where a fix's own changes start, including an in-progress default-branch merge."""
    default = repo.default_branch()
    remote = f"origin/{default}"
    main = remote if run("git", "rev-parse", "-q", "--verify", remote).returncode == 0 else default
    return fix_base(repo.root(), state, main, *tips)


def _promote(fix: str, state: dict[str, Any], cfg: dict[str, Any], base: str, head: str) -> set[str]:
    """Refuse a fix over the limit or touching an interface, unless the human allowed it.
    Return files verified as sync output. head "" means the staged changes."""
    if state.get("allow_large"):
        return set()
    diff = (base, head) if head else ("--cached", base)
    rows = git("diff", "--raw", "--no-abbrev", "--no-renames", "-z", *diff).split("\0")
    changed, hashes = [], {}
    for index in range(0, len(rows) - 1, 2):
        path, digest = rows[index + 1], rows[index].split()[3]
        changed.append(path)
        if set(digest) != {"0"}:
            hashes[path] = digest
    interfaces = cfg["interfaces"]
    # Markdown, state and planning documents never count.
    code = [path for path in changed if path and not (
        path.lower().endswith(".md") or path.startswith((".factory/", "plans/")))]
    # ponytail: "**/" also matches zero folders by trying the pattern without it.
    touched = [path for path in code if any(
        fnmatchcase(path, glob) or fnmatchcase(path, glob.replace("**/", "")) for glob in interfaces)]
    if touched:
        refuse(REFUSALS["promote"], fix=fix, problem=f"changes the interface {touched[0]}")
    # Test files and forge sync's own output don't count toward the size.
    tests = git("diff", "--name-only", "--no-renames", "-z", *diff, "--", *repo.TEST_PATHS)
    generated = repo.generated_files(repo.root(), code, head)
    code = [path for path in code if path not in tests.split("\0") and path not in generated]
    output = set()
    if len(code) > LIMIT:
        from forge.workflows import sync_output as sync

        output = sync.synced(repo.root(), cfg, base, head, code, hashes=hashes)
        code = [path for path in code if path not in output]
    if len(code) > LIMIT:
        refuse(REFUSALS["promote"], fix=fix,
               problem=f"changes {len(code)} code files, over the limit of {LIMIT}")
    return output


COMMANDS = [
    {"words": "hook pre-commit", "run": "pre_commit", "changes_state": False,
     "help": "The git pre-commit rules", "args": [], "position": 270,
     "listing": "| `forge hook pre-commit` | The git pre-commit rules |"},
    {"words": "hook pre-push", "run": "pre_push", "changes_state": False,
     "help": "The git pre-push rules", "args": [], "position": 280,
     "listing": "| `forge hook pre-push` | The git pre-push rules |"},
]
