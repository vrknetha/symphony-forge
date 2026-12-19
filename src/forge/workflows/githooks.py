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
from forge.git.item_records import branch_item, merged as item_merged
from forge.git.settings import _pin, config
from forge.git.transport import git, run
from forge.state import Refused, refuse
from forge.state.item_records import ITEM
from forge.state.settings import REFUSALS as SETTINGS_REFUSALS, VERSION

LIMIT = 5  # code files a fix may change before it has to become a story
LAUNCHER = ".forge/hooks.sh"
COMPATIBLE_FORGE = """\
forge_compatible() {
  command -v forge >/dev/null 2>&1 || return 1
  [ -z "$forge_pin" ] && return 0
  installed=$(forge --version </dev/null 2>/dev/null) || return 1
  installed=${installed%"$(printf '\\r')"}
  [ "$installed" = "forge v$forge_pin" ] && return 0
  case "$installed" in
    'forge v'*) ;;
    *) return 1 ;;
  esac
  awk -v installed="${installed#forge v}" -v pin="$forge_pin" 'BEGIN {
    split(installed, a, "."); split(pin, b, ".")
    for (i = 1; i <= 3; i++)
      if (a[i] + 0 != b[i] + 0) exit !(a[i] + 0 > b[i] + 0)
    exit 1
  }'
}
""".rstrip("\n")
UVX_PIN = 'uvx -q --from "symphony-forge==$forge_pin" forge'
SYNC_REFUSALS = {
    "outside": ("{path} leads outside this repo, so Forge won't write through it; remove that link.",
                "forge sync"),
    "cant_merge": ("{path} can't be merged ({problem}); fix it by hand.", "forge sync"),
}


def install_line(version: str) -> str:
    """The command that installs the pinned Forge (the pin refusal's own Next line)."""
    return SETTINGS_REFUSALS["pin"][1].format(package_version=version.removeprefix("v"))


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def command(hook: str, *, antigravity: bool = False) -> str:
    """A host hook command that fails closed (decision 0038, ported), with forge from the launcher.

    If forge can't launch, the inner guard turns that into exit 2; if sh itself can't, the outer
    one does. Exit 2 is the code both hosts treat as blocking.
    """
    if antigravity:
        # Git runs shell aliases at the worktree root. Both cmd.exe and sh keep the
        # double-quoted argument intact, even when the worktree path has spaces.
        return (f'git -c "alias.forge-hook=!. ./{LAUNCHER} && forge hook {hook} || exit 2" '
                'forge-hook || exit 2')
    return (f"sh -c '. \"$(git -C \"${{CLAUDE_PROJECT_DIR:-.}}\" rev-parse --show-toplevel)/{LAUNCHER}\" && forge hook {hook} || exit 2'"
            " || exit 2")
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
ANTIGRAVITY_SKILLS = ".agents/skills.json"
ANTIGRAVITY_HOOKS = ".agents/hooks.json"

# Each host's hook file: event -> (the tools it matches, or None for all; the forge hook it runs).
HOSTS = {
    ".claude/settings.json": {"SessionStart": (None, "context"), "PreCompact": (None, "handoff"),
                              "SessionEnd": (None, "context"),
                              "PreToolUse": ("Bash", "deny"),
                              "PostToolUse": ("ExitPlanMode|AskUserQuestion", "approval")},
    ".codex/hooks.json": {"SessionStart": (None, "context"), "PreCompact": (None, "handoff"),
                          "SessionEnd": (None, "context"),
                          "UserPromptSubmit": (None, "approval"),
                          "PreToolUse": ("Bash", "deny"),
                          "PostToolUse": ("request_user_input", "approval")},
}
# Claude ignores a repo-level bypass mode, so the repo pre-allows the tools Forge's full access
# means; the deny hook above still runs first and blocks destructive commands.
ALLOW = {".claude/settings.json": ["Bash", "Edit", "Write", "WebFetch", "WebSearch"]}

SHIM_MARK = "# Generated by forge sync"
# The hook that was there before Forge runs first, with the same arguments and input.
SHIM = """\
#!/bin/sh
# Generated by forge sync for Forge <version>; forge sync rewrites it. It is never committed.
if [ -x "$0.pre-forge" ]; then
  input=$(mktemp) || exit 1
  cat > "$input"
  <run-prior> < "$input" || { status=$?; rm -f "$input"; exit "$status"; }
  exec < "$input"
  rm -f "$input"
fi
command -v forge >/dev/null 2>&1 && exec forge hook <hook> "$@"
echo "Forge isn't installed, so git can't check this <what>." >&2
echo "Next: <install>" >&2
exit 1
"""

# Git shims are shared by worktrees. Earlier launchers have no pin for the shim to enforce.
PINNED_SHIM = r"""forge_pin=$(sed -n 's/^forge_pin=\([0-9][0-9A-Za-z.-]*\)$/\1/p' .forge/hooks.sh 2>/dev/null)
<compatible-forge>
forge_compatible && exec forge hook <hook> "$@"
[ -n "$forge_pin" ] && command -v uvx >/dev/null 2>&1 && exec <uvx-pin> hook <hook> "$@"
""".rstrip("\n")


def husky_folder(top: Path) -> Path | None:
    folder = Path(repo.git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=top))
    if folder.name == "_" and folder.parent.name == ".husky":
        return folder.parent
    return None


def shims(top: Path, cfg: dict[str, Any]) -> dict[Path, str]:
    """The two git hook shims, in the hooks folder every worktree shares."""
    if husky_folder(top):
        return {}
    folder = Path(repo.git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=top))
    pinned = (PINNED_SHIM.replace("<compatible-forge>", COMPATIBLE_FORGE)
              .replace("<uvx-pin>", UVX_PIN))
    shim = SHIM.replace('command -v forge >/dev/null 2>&1 && exec forge hook <hook> "$@"', pinned)
    wanted = {}
    for hook, what in (("pre-commit", "commit"), ("pre-push", "push")):
        path = folder / hook
        prior = read(path.with_name(f"{hook}.pre-forge")) or read(path)
        husky = ('. "$(dirname "$0")/h"' in prior or
                 ('n=$(basename "$0")' in prior and
                  's=$(dirname "$(dirname "$0")")/$n' in prior))
        run_prior = ('sh -c \'. "$0.pre-forge"\' "$0" "$@"' if husky
                     else '"$0.pre-forge" "$@"')
        wanted[path] = (shim.replace("<version>", cfg["version"]).replace("<hook>", hook)
                        .replace("<what>", what).replace("<install>", install_line(cfg["version"]))
                        .replace("<run-prior>", run_prior))
        if cfg.get("repo") == "forge-source":
            source = ('if [ -f src/forge/cli.py ] && [ -f uv.lock ]; then\n'
                      f'  exec uv run --frozen --project . forge hook {hook} "$@"\nfi\n')
            wanted[path] = wanted[path].replace("forge_pin=$(", source + "forge_pin=$(", 1)
    return wanted


def _antigravity_skills(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = None
    except (OSError, UnicodeError):
        refuse(REFUSALS["skills_json"])
    try:
        data = {} if text is None else json.loads(text)
    except (ValueError, RecursionError):
        refuse(REFUSALS["skills_json"])
    if not isinstance(data, dict) or not isinstance(data.get("entries", []), list):
        refuse(REFUSALS["skills_json"])
    entries = data.setdefault("entries", [])
    skill_path = ".codex/skills"
    if text is not None and any(isinstance(entry, dict) and entry.get("path") == skill_path
                                for entry in entries):
        return text
    entries.append({"path": skill_path})
    return json.dumps(data, indent=2) + "\n"


def _antigravity_hooks(top: Path) -> str:
    path = top / ANTIGRAVITY_HOOKS
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        group = data.setdefault("forge-chat", {})

        def kept(handlers: Any, action: str) -> list[dict]:
            if not isinstance(handlers, list) or any(not isinstance(h, dict) for h in handlers):
                raise ValueError("expected a list of hook handlers")
            owned = (command(action), command(action, antigravity=True))
            return [h for h in handlers if h.get("command") not in owned]

        def handler(action: str) -> dict[str, str]:
            return {"type": "command", "command": command(action, antigravity=True)}

        group["SessionStart"] = kept(group.get("SessionStart", []), "context") + [handler("context")]
        group["PreInvocation"] = kept(group.get("PreInvocation", []), "approval") + [handler("approval")]
        tools = group.get("PreToolUse", [])
        if not isinstance(tools, list):
            raise ValueError("expected a list of tool matchers")
        preserved = []
        for entry in tools:
            match = entry.get("matcher")
            handlers = kept(entry["hooks"], "deny") if match in ("run_command", "manage_task") else entry["hooks"]
            if handlers or set(entry) != {"matcher", "hooks"} or match not in ("run_command", "manage_task"):
                preserved.append({**entry, "hooks": handlers})
        group["PreToolUse"] = preserved + [
            {"matcher": tool, "hooks": [handler("deny")]} for tool in ("run_command", "manage_task")
        ]
    except (OSError, ValueError, AttributeError, TypeError, KeyError, RecursionError) as exc:
        refuse(SYNC_REFUSALS["cant_merge"], path=ANTIGRAVITY_HOOKS, problem=exc)
    return json.dumps(data, indent=2) + "\n"


def ships(top: Path, cfg: dict[str, Any], *, husky: str | None = None) -> dict[str, str]:
    from forge.workflows import sync

    hooks = {ANTIGRAVITY_SKILLS: _antigravity_skills(top / ANTIGRAVITY_SKILLS),
             ANTIGRAVITY_HOOKS: _antigravity_hooks(top)}
    # None discovers the folder; an empty string means the caller already found none.
    folder = husky_folder(top) if husky is None else top / husky if husky else None
    if folder:
        if not folder.resolve().is_relative_to(top.resolve()):
            refuse(SYNC_REFUSALS["outside"], path=folder)
        for hook in ("pre-commit", "pre-push"):
            path = folder / hook
            current = read(path)
            hook_cmd = (f'. "$(git rev-parse --show-toplevel)/{LAUNCHER}" && '
                        f'forge_husky "$0" {hook} <start> "$@"; exit $?')
            owned = {command(hook), *(hook_cmd.replace("<start>", str(start)) for start in (2, 3))}
            lines = [line for line in current.splitlines(keepends=True) if line.rstrip("\r\n") not in owned]
            header = lines.pop(0).rstrip("\n") + "\n" if lines and lines[0].startswith("#!") else ""
            check = hook_cmd.replace("<start>", "3" if header else "2") + "\n"
            hooks[(folder.resolve().relative_to(top.resolve()) / hook).as_posix()] = header + check + "".join(lines)
    return {
        **hooks,
        "AGENTS.md": sync._agents(top, cfg),
        **({"CLAUDE.md": ""} if (top / "CLAUDE.md").exists() or (top / "CLAUDE.md").is_symlink()
           else {}),  # a dangling link counts too
        **{rel: sync._hooks(top, rel, events, ALLOW.get(rel, [])) for rel, events in HOSTS.items()},
        ".codex/config.toml": sync._codex_config(top, cfg),
    }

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
        from forge.workflows import sync

        shipped = sync.synced(top, config(top), "HEAD", "", managed)
    messages = [f"{path}:{number}: {message}"
                for path, number, message in found if path not in shipped]
    if messages:
        refuse(("\n".join(messages), "edit the comments and stage the corrected files"))


def latest_default(top: Path) -> str:
    """Refresh the default branch once before a full run or a gate reads its commit."""
    default = repo.default_branch(top)
    fetched = repo.run("git", "fetch", "--quiet", "origin",
                       f"refs/heads/{default}:refs/remotes/origin/{default}", cwd=top)
    if fetched.returncode:
        raise repo.Refused(f"Forge cannot fetch the latest commit on {default}.",
                           "git fetch origin, then try again")
    return repo.git("rev-parse", f"origin/{default}", cwd=top)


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


def fix_base(top: Path, state: dict[str, Any], base: str, *tips: str) -> str:
    """Exclude the unmerged parent and incoming default changes from a stacked fix's size."""
    # With several tips, git takes the merge base with a merge of all of them.
    fork = git("merge-base", base, *tips, cwd=top)
    start, parent = str(state.get("base", "")), str(state.get("stacked_on", ""))
    if not (ITEM.fullmatch(parent) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", start)
            and run("git", "merge-base", "--is-ancestor", start, tips[0], cwd=top).returncode == 0
            and not item_merged(fork, parent, top)):
        return fork
    if run("git", "merge-base", "--is-ancestor", fork, start, cwd=top).returncode == 0:
        return start
    # Default-only merges need both inherited trees; conflict resolutions count as own changes.
    # shortcut: this merge order needs Git 2.38+, add a fallback if older Git clients need it.
    merged = run("git", "merge-tree", "--write-tree", start, fork, cwd=top)
    if merged.returncode not in (0, 1):
        merged.check_returncode()
    tree = merged.stdout.splitlines()[0]
    # Reuse the inherited tree once close has connected it to the child's history.
    for entry in git("log", "--format=%H %T", tips[0], "--not", start, fork, cwd=top).splitlines():
        commit, inherited = entry.split()
        if inherited == tree:
            return commit
    return git("-c", "user.name=Forge", "-c", "user.email=forge@localhost",
               "commit-tree", tree, "-p", start, "-p", fork, "-m", "Fix size baseline", cwd=top)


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
        from forge.workflows import sync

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
