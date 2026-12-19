"""Select and run related client database test groups in CI and direct merges.

Synced verbatim to .forge/pr-database.py and run directly with Python 3.11 and
the standard library only, so generated workflows work before a release is published.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

CONFIG_PATH = ".forge/database-tests.toml"
SCRIPT_PATH = ".forge/pr-database.py"
SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
ALLOWED_GROUP_KEYS = frozenset({"name", "tests", "source", "shared", "command"})

DATABASE_JOB = """\
  database-tests:
    needs: docs-check
    if: cancelled() == false && (github.event_name == 'pull_request' || github.event_name == 'merge_group') && needs.docs-check.result == 'success' && needs.docs-check.outputs.database-selected == 'true'
    name: database tests
    permissions:
      contents: read
    runs-on: <database-runner>
    timeout-minutes: 60
    env:
      UV_FROZEN: '1'
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
          ref: ${{ github.event.merge_group.head_sha || github.sha }}
      - uses: actions/setup-python@v6
        with:
          python-version: '3.11'
      - uses: astral-sh/setup-uv@v6
<full-npm-cache><full-node><database-setup>      - name: Run related database tests
        env:
          DATABASE_GROUPS: ${{ needs.docs-check.outputs.database-groups }}
        run: python -I -S .forge/pr-database.py run

"""


def _normalize(path: str) -> str:
    value = path.replace("\\", "/").strip()
    while value.startswith("./"):
        value = value[2:]
    return value


def _string_list(entry: dict[str, Any], field: str, group_name: str, *, required: bool = False) -> list[str]:
    if field not in entry:
        if required:
            raise ValueError(f"Database test group {group_name!r} is missing {field!r} in {CONFIG_PATH}.")
        return []
    raw = entry[field]
    if not isinstance(raw, list) or not all(isinstance(item, str) and _normalize(item) for item in raw):
        raise ValueError(f"Database test group {group_name!r} field {field!r} must be a list of non-empty paths.")
    normalized = [_normalize(item) for item in raw]
    if required and not normalized:
        raise ValueError(f"Database test group {group_name!r} field {field!r} must not be empty.")
    return normalized


def load_groups(top: Path) -> list[dict[str, Any]]:
    """Read and validate .forge/database-tests.toml."""
    path = top / CONFIG_PATH
    if not path.is_file():
        raise ValueError(f"Database test list is missing: {CONFIG_PATH}.")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f"Cannot read {CONFIG_PATH}: {error}") from error
    if not isinstance(data, dict):
        raise ValueError(f"{CONFIG_PATH} must contain a TOML table.")
    extra_top = set(data) - {"groups"}
    if extra_top:
        raise ValueError(f"Unknown keys in {CONFIG_PATH}: {', '.join(sorted(extra_top))}.")
    raw_groups = data.get("groups")
    if not isinstance(raw_groups, list) or not raw_groups:
        raise ValueError(f"{CONFIG_PATH} must declare at least one [[groups]] entry.")
    groups: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw_groups, 1):
        if not isinstance(entry, dict):
            raise ValueError(f"Entry {index} in {CONFIG_PATH} must be a table.")
        extra = set(entry) - ALLOWED_GROUP_KEYS
        if extra:
            raise ValueError(f"Entry {index} in {CONFIG_PATH} has unknown keys: {', '.join(sorted(extra))}.")
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Entry {index} in {CONFIG_PATH} must have a non-empty name.")
        name = name.strip()
        if name in seen:
            raise ValueError(f"Duplicate database test group name in {CONFIG_PATH}: {name!r}.")
        seen.add(name)
        command = entry.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError(f"Database test group {name!r} must have a non-empty command.")
        groups.append({
            "name": name,
            "tests": _string_list(entry, "tests", name, required=True),
            "source": _string_list(entry, "source", name, required=True),
            "shared": _string_list(entry, "shared", name),
            "command": command.strip(),
        })
    return groups


def _glob_regex(pattern: str) -> re.Pattern[str]:
    parts: list[str] = []
    index, length = 0, len(pattern)
    while index < length:
        if pattern.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("/**", index) and index + 3 == length:
            parts.append("/.*")
            index += 3
        elif pattern.startswith("**", index):
            parts.append(".*")
            index += 2
        elif pattern[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    return re.compile(r"\A" + "".join(parts) + r"\Z")


def matches(path: str, pattern: str) -> bool:
    """Return True when a repo-relative path matches a path or glob pattern."""
    clean_path = _normalize(path)
    clean_pattern = _normalize(pattern)
    if not clean_path or not clean_pattern:
        return False
    if clean_pattern.endswith("/"):
        return clean_path.startswith(clean_pattern)
    return bool(_glob_regex(clean_pattern).match(clean_path))


def select_groups(groups: list[dict[str, Any]], changed: list[str] | set[str]) -> list[str]:
    """Return matching group names in declared order, each at most once."""
    paths = [_normalize(item) for item in changed if _normalize(item)]
    selected: list[str] = []
    for group in groups:
        patterns = [*group["tests"], *group["source"], *group["shared"]]
        if any(matches(path, pattern) for path in paths for pattern in patterns):
            selected.append(group["name"])
    return selected


def _git(top: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [shutil.which("git") or "git", *args],
        cwd=top, capture_output=True, text=True, encoding="utf-8",
    )


def changed_paths(top: Path, event: str, base: str, head: str) -> list[str]:
    """Compute changed paths (including both old and new paths for moves) for CI events."""
    if event not in {"pull_request", "merge_group"}:
        raise ValueError(f"Unsupported event for database test selection: {event or '(missing)'}.")
    if not SHA.fullmatch(base or "") or not SHA.fullmatch(head or ""):
        raise ValueError("Database test selection requires valid BASE_SHA and HEAD_SHA commits.")
    for label, commit in (("BASE_SHA", base), ("HEAD_SHA", head)):
        checked = _git(top, "cat-file", "-t", commit)
        if checked.returncode != 0 or checked.stdout.strip() != "commit":
            raise ValueError(f"{label} is not a commit in this checkout: {commit}.")
    if event == "merge_group":
        ancestor = _git(top, "merge-base", "--is-ancestor", base, head)
        if ancestor.returncode != 0:
            raise ValueError("merge_group base commit is not an ancestor of the candidate head.")
        diff_base = base
    else:
        found = _git(top, "merge-base", base, head)
        if found.returncode != 0 or not found.stdout.strip():
            raise ValueError("Could not find the merge base for the pull request diff.")
        diff_base = found.stdout.strip()
    diff = _git(top, "diff", "--name-only", "-z", "--no-renames", diff_base, head)
    if diff.returncode != 0:
        raise ValueError(f"Could not compute changed paths: {diff.stderr.strip() or 'git diff failed'}.")
    return [path for path in diff.stdout.split("\0") if path]


def apply_workflow(template: str) -> str:
    """Add database test selection, job and fail-closed gate to prcheck.WORKFLOW."""
    template = template.replace(
        "  docs-check:\n    if: github.event_name == 'pull_request'\n",
        "  docs-check:\n    if: github.event_name == 'pull_request' || github.event_name == 'merge_group'\n",
        1,
    )
    template = template.replace(
        "      parent-conclusion: ${{ steps.docs.outputs.parent-conclusion }}\n",
        "      parent-conclusion: ${{ steps.docs.outputs.parent-conclusion }}\n"
        "      database-selected: ${{ steps.database.outputs.selected }}\n"
        "      database-groups: ${{ steps.database.outputs.groups }}\n",
        1,
    )
    template = template.replace(
        "      - uses: actions/checkout@v7\n        with:\n          fetch-depth: 0\n",
        "      - uses: actions/checkout@v7\n        with:\n          fetch-depth: 0\n"
        "          ref: ${{ github.event.merge_group.head_sha || github.sha }}\n",
        1,
    )
    template = template.replace(
        "      - id: docs\n        env:\n",
        "      - id: docs\n        if: github.event_name == 'pull_request'\n        env:\n",
        1,
    )
    template = template.replace(
        "        run: <select-command>\n",
        "        run: <select-command>\n"
        "      - id: database\n"
        "        env:\n"
        "          BASE_SHA: ${{ github.event.merge_group.base_sha || github.event.pull_request.base.sha }}\n"
        "          HEAD_SHA: ${{ github.event.merge_group.head_sha || github.event.pull_request.head.sha || github.sha }}\n"
        "        run: python -I -S .forge/pr-database.py select\n",
        1,
    )
    template = template.replace(
        "if: cancelled() == false && (<batch> || github.event_name == 'merge_group' || ",
        "if: cancelled() == false && (<batch> || (github.event_name == 'merge_group' && needs.docs-check.result == 'success') || ",
        1,
    )
    template = template.replace("  tests-passed:\n", DATABASE_JOB + "  tests-passed:\n", 1)
    template = template.replace(
        "    needs: [docs-check, tests]\n",
        "    needs: [docs-check, tests, database-tests]\n",
        1,
    )
    template = template.replace(
        "          DOCS_CHECK: ${{ github.event_name != 'pull_request' && 'success' || needs.docs-check.result }}\n"
        "          DOCS_ONLY: ${{ needs.docs-check.outputs.docs-only }}\n"
        "          REUSE: ${{ needs.docs-check.outputs.reuse }}\n"
        "          PARENT_CONCLUSION: ${{ needs.docs-check.outputs.parent-conclusion }}\n"
        "        shell: bash\n"
        "        run: test \"$DOCS_CHECK\" = success && { test \"$TEST_GROUP_RESULT\" = success || { test \"$DOCS_ONLY\" = true && test \"$TEST_GROUP_RESULT\" = skipped; } || { test \"$DOCS_ONLY\" != true && test \"$REUSE\" = true && test \"$TEST_GROUP_RESULT\" = skipped && { test \"$PARENT_CONCLUSION\" = success || { echo \"Earlier test result was inherited (${PARENT_CONCLUSION:-unknown}). Re-run all jobs with 'gh run rerun ${GITHUB_RUN_ID:-<run>}'.\" >&2; exit 1; }; }; }; }\n",
        "          EVENT_NAME: ${{ github.event_name }}\n"
        "          DOCS_CHECK: ${{ needs.docs-check.result }}\n"
        "          DOCS_ONLY: ${{ needs.docs-check.outputs.docs-only }}\n"
        "          REUSE: ${{ needs.docs-check.outputs.reuse }}\n"
        "          PARENT_CONCLUSION: ${{ needs.docs-check.outputs.parent-conclusion }}\n"
        "          DATABASE_SELECTED: ${{ needs.docs-check.outputs.database-selected }}\n"
        "          DATABASE_RESULT: ${{ needs.database-tests.result }}\n"
        "        shell: bash\n"
        "        run: if [ \"$EVENT_NAME\" = pull_request ] || [ \"$EVENT_NAME\" = merge_group ]; then test \"$DOCS_CHECK\" = success && { test \"$TEST_GROUP_RESULT\" = success || { test \"$DOCS_ONLY\" = true && test \"$TEST_GROUP_RESULT\" = skipped; } || { test \"$DOCS_ONLY\" != true && test \"$REUSE\" = true && test \"$TEST_GROUP_RESULT\" = skipped && { test \"$PARENT_CONCLUSION\" = success || { echo \"Earlier test result was inherited (${PARENT_CONCLUSION:-unknown}). Re-run all jobs with 'gh run rerun ${GITHUB_RUN_ID:-<run>}'.\" >&2; exit 1; }; }; }; } && { { test \"$DATABASE_SELECTED\" = false && test \"$DATABASE_RESULT\" = skipped; } || { test \"$DATABASE_SELECTED\" = true && test \"$DATABASE_RESULT\" = success; }; }; else test \"$TEST_GROUP_RESULT\" = success; fi\n",
        1,
    )
    return template


def run_groups(top: Path, raw_groups: str) -> int:
    """Run each selected database test group once, in sequence."""
    groups = {group["name"]: group for group in load_groups(top)}
    try:
        names = json.loads(raw_groups)
    except ValueError as error:
        raise ValueError(f"Invalid DATABASE_GROUPS JSON: {error}") from error
    if not isinstance(names, list) or not names or not all(isinstance(item, str) for item in names):
        raise ValueError("DATABASE_GROUPS must be a non-empty JSON list of group names.")
    ordered = list(dict.fromkeys(names))
    unknown = [name for name in ordered if name not in groups]
    if unknown:
        raise ValueError(f"Unknown database test group(s): {', '.join(unknown)}.")
    for name in ordered:
        command = groups[name]["command"]
        print(f"Running database test group {name}: {command}", flush=True)
        if os.name == "nt":
            result = subprocess.run(command, shell=True, cwd=top)
        else:
            bash = shutil.which("bash")
            args = [bash, "-e", "-o", "pipefail", "-c", command] if bash else ["sh", "-e", "-c", command]
            result = subprocess.run(args, cwd=top)
        if result.returncode != 0:
            print(f"Database test group {name} failed with exit code {result.returncode}.",
                  file=sys.stderr, flush=True)
            return result.returncode
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    top = Path.cwd()
    try:
        if args == ["select"]:
            groups = load_groups(top)
            changed = changed_paths(
                top,
                os.environ.get("GITHUB_EVENT_NAME", ""),
                os.environ.get("BASE_SHA", ""),
                os.environ.get("HEAD_SHA", ""),
            )
            selected = select_groups(groups, changed)
            output_path = os.environ.get("GITHUB_OUTPUT")
            if output_path:
                with Path(output_path).open("a", encoding="utf-8") as output:
                    output.write(f"selected={'true' if selected else 'false'}\n")
                    output.write(f"groups={json.dumps(selected)}\n")
            if selected:
                print(f"Selected database test groups: {', '.join(selected)}", flush=True)
            else:
                print("No database test groups selected.", flush=True)
            return 0
        if args[:1] == ["run"] and len(args) <= 2:
            raw = args[1] if len(args) == 2 else os.environ.get("DATABASE_GROUPS", "")
            return run_groups(top, raw)
        print("Usage: python -I -S .forge/pr-database.py <select|run>", file=sys.stderr)
        return 2
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
