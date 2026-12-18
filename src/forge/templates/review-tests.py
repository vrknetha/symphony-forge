"""CI reuses a completed ancestor workflow result across close-record commits."""
import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


# <docs-only-rule>

PYTEST_PICKER = r"(?:uv run(?: --frozen| --python [\d.]+)* )?forge test --pytest \{base\}"


def run(*args: str) -> str:
    # Resolve PATH first, including the .cmd shims used on Windows.
    return subprocess.run([shutil.which(args[0]) or args[0], *args[1:]], check=True,
                          capture_output=True, text=True).stdout.strip()


def api(path: str, body: dict | None = None) -> dict:
    """One GitHub API call without gh: a GET, or a POST with a body. The token is read here,
    so it is never in a command line."""
    request = Request(f"{os.environ.get('GITHUB_API_URL', 'https://api.github.com')}/{path}",
                      data=json.dumps(body).encode() if body else None,
                      headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}",
                               "Accept": "application/vnd.github+json",
                               "Content-Type": "application/json"})
    with urlopen(request, timeout=60) as response:
        return json.load(response)


def api_runs(endpoint: str, branch: str) -> list[dict]:
    """Read one bounded page of this branch's workflow history without gh."""
    query = urlencode({"branch": branch, "per_page": 30})
    return api(f"{endpoint}?{query}")["workflow_runs"]


def set_status(context: str, state: str, job_name: str) -> None:
    """The workflow's status step on a runner without gh: link the commit status to the job."""
    repo, run_id = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"]
    jobs = api(f"repos/{repo}/actions/runs/{run_id}/jobs")["jobs"]
    api(f"repos/{repo}/statuses/{os.environ['HEAD_SHA']}",
        {"context": context, "state": state,
         "target_url": next(job["html_url"] for job in jobs if job["name"] == job_name)})


def javascript_tests(changed: list[str]) -> bool:
    """Recognise test paths without loading pull-request code in the selector."""
    return bool(changed) and all(
        re.search(r"\.(?:test|spec)\.[jt]sx?$", name)
        or "__tests__" in Path(name).parts and Path(name).suffix in {".js", ".jsx", ".ts", ".tsx"}
        for name in changed)


def test_files(top: Path, base: str, excludes: list[str], *, head: str = "HEAD") -> bool:
    """Narrow CI for runnable JavaScript tests or independent Python test files."""
    paths = subprocess.run([shutil.which("git") or "git", "diff", "--name-only", "-z",
                            "--no-renames", f"{base}...{head}", "--", ".", *excludes],
                           cwd=top, check=True, capture_output=True, text=True).stdout
    changed = list(filter(None, paths.split("\0")))
    if javascript_tests(changed):
        return True
    if not changed or any(not (Path(name).name.startswith("test_") or name.endswith("_test.py"))
                          or not name.endswith(".py") or not (top / name).is_file()
                          for name in changed):
        return False
    tests = [top / name for name in run("git", "ls-files", "-z").split("\0")
             if name.endswith(".py") and (Path(name).name.startswith("test_")
                                          or name.endswith("_test.py")
                                          or Path(name).name == "conftest.py")
             and (top / name).is_file()]
    changed_tests = {top / name for name in changed}
    if any(test_readers(tests, {path}) != {path} for path in changed_tests):
        return False
    # Invalid Python must keep the full test run.
    for name in changed:
        ast.parse((top / name).read_text("utf-8-sig"))
    return True


def shared_input(name: str) -> bool:
    path = Path(name)
    return (
        "templates" in path.parts[:-1] and not is_forge_guide_template(name)
        or name in {".github/workflows/forge.yml", ".forge/always-tests.txt"}
        or path.name in {
            "forge.toml", "conftest.py", "package.json", "pyproject.toml", "Pipfile",
            "pnpm-workspace.yaml", "nx.json", "turbo.json",
            "pnpm-lock.yaml", "package-lock.json", "npm-shrinkwrap.json", "yarn.lock",
            "bun.lock", "bun.lockb", "uv.lock", "poetry.lock", "Pipfile.lock",
            "pytest.ini", "setup.cfg", "tox.ini",
            ".gitignore", ".dockerignore", ".ignore", ".npmignore", ".eslintignore", ".prettierignore",
        }
        or bool(re.fullmatch(
            r"requirements.*\.txt|tsconfig.*\.json|"
            r"(?:vite|vitest|playwright|jest|cypress|webpack|rollup|rspack|babel)\.config\.(?:[cm]?[jt]s|json)",
            path.name))
    )


def small_change(base: str, excludes: list[str], tests_only: bool) -> bool:
    """Count selected tests, keeping shared build and selection inputs on all groups."""
    diff = ("git", "diff", "--name-only", "-z", "--no-renames", f"{base}...HEAD")
    changed = run(*diff).split("\0")
    own_tests = list(filter(None, run(*diff, "--", ".", *excludes).split("\0")))
    js_only = tests_only and javascript_tests(own_tests)
    for name in filter(None, changed):
        if js_only and name.startswith((".factory/", "plans/")):
            continue
        if name.startswith((".github/workflows/", ".forge/")) or shared_input(name):
            return False
    if js_only:
        cfg = tomllib.loads(Path("forge.toml").read_text("utf-8"))
        words = shlex.split(cfg.get("fast_test", ""))
        # A name filter does not promise to run the changed files' tests.
        if any(word.startswith(("--testNamePattern", "--grep", "-t", "-g")) for word in words):
            return False
        return any(runner in words and action in words and (
            f"{flag}={{base}}" in words
            or any(words[i:i + 2] == [flag, "{base}"] for i in range(len(words))))
            for runner, action, flag in (("vitest", "run", "--changed"),
                                         ("playwright", "test", "--only-changed")))
    try:
        from forge import repo
        from forge.fasttest import always_tests, pytest_options, related
        from forge.quicktest import test_parts

        cfg = tomllib.loads(Path("forge.toml").read_text("utf-8"))
        # Direct fast commands and mixed runners do more work than related() counts.
        if cfg.get("fast_test") and not re.fullmatch(PYTEST_PICKER, cfg["fast_test"].strip()):
            return False
        parts = test_parts(Path.cwd(), cfg["test"])
        if len(parts) != 1 or parts[0][0] != "python" or not repo.pytest_split(Path.cwd(), cfg["test"]):
            return False
        words = shlex.split(cfg["test"])
        runner = next(i for i, word in enumerate(words) if Path(word).name in {"pytest", "pytest.exe"})
        if pytest_options(words).strip():
            return False
        # Only explicit suite roots with understood options supply a safe count.
        # Unknown options, including the command's own sharding, keep all groups.
        roots, arguments = [], iter(words[runner + 1:])
        for word in arguments:
            if word == "-n":
                next(arguments)
            elif word == "-o":
                if not next(arguments).startswith("faulthandler_timeout="):
                    return False
            elif re.fullmatch(r"--timeout=\d+|--timeout-method=(?:thread|signal)", word):
                continue
            elif word in {"-q", "-v", "-x", "--disable-warnings", "--strict-markers", "--strict-config"}:
                continue
            elif not word.startswith("-") and Path(word.split("::", 1)[0]).exists():
                roots.append(Path(word.split("::", 1)[0]))
            else:
                return False
        if not roots:
            return False
        if tests_only:
            return True
        picked, tests, shared, _ = related(base)
        suite = {name for name in tests if any(Path(name) == root or Path(name).is_relative_to(root)
                                             for root in roots)}
        always = {name.split("::", 1)[0] for name in always_tests(Path.cwd(), cfg)}
        selected = set(picked) & suite | always
        return not shared and bool(suite) and len(selected) * 4 < len(suite | always)
    except (ImportError, subprocess.CalledProcessError, ValueError, KeyError, OSError, StopIteration):
        # The lightweight select job may not have Forge's dependencies installed.
        return False


def effective_proof(base: str | None, head: str) -> str:
    """The newest Proof list after base, using close's record-only commit rule."""
    revision = f"{base}..{head}" if base else head
    commits = run("git", "rev-list", "--no-merges", revision).splitlines()
    if not commits:
        return ""
    records = subprocess.run(
        [shutil.which("git") or "git", "log", "--no-walk",
         "--format=%x00%x00%H%x00m%B", "--name-only", "-z", *commits],
        check=True, capture_output=True, text=True).stdout
    history = {}
    for record in records.split("\0\0"):
        if not record:
            continue
        sha, message, *paths = record.lstrip("\0").split("\0", 2)
        files = [path for path in (paths[0].removeprefix("\n").split("\0") if paths else [])
                 if path]
        history[sha] = (message.removeprefix("m"), files)
    for commit in commits:
        message, files = history[commit]
        if files and all(path.startswith((".factory/", "plans/")) for path in files):
            continue
        found = re.search(r"^Proof list\b[^\n]*?:.*", message, re.M | re.S)
        if found:
            return found[0].strip()
    return ""


def reuse() -> str:
    if int(os.environ.get("GITHUB_RUN_ATTEMPT", "1")) > 1:
        return ""
    if (os.environ.get("GITHUB_EVENT_NAME") == "pull_request"
            and os.environ.get("PR_REUSE") in {"true", "false"}):
        return (os.environ.get("PR_PARENT_CONCLUSION", "")
                if os.environ["PR_REUSE"] == "true" else "")
    branch = (os.environ.get("GITHUB_HEAD_REF") or os.environ.get("GITHUB_REF_NAME")
              or run("git", "branch", "--show-current"))
    if not branch:
        return ""
    head = os.environ["HEAD_SHA"]
    base = os.environ.get("BASE_SHA")
    workflow = os.environ["GITHUB_WORKFLOW_REF"].split("@", 1)[0].rsplit("/", 1)[1]
    endpoint = f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/{quote(workflow)}/runs"
    if not shutil.which("gh"):
        runs = api_runs(endpoint, branch)
    else:
        runs = [json.loads(line) for line in run("gh", "api", "--jq", ".workflow_runs[]",
                                                 endpoint, "--method", "GET", "--raw-field",
                                                 f"branch={branch}", "--raw-field",
                                                 "per_page=30").splitlines()]
    # Target-event runs check the PR but skip tests, so their success proves nothing.
    matching = [r for r in runs if r.get("head_sha") != head
                and (r.get("event") == "push" or r.get("event") == "pull_request"
                     and base and any(pr.get("base", {}).get("sha") == base
                                      and pr.get("head", {}).get("sha") == r.get("head_sha")
                                      for pr in r.get("pull_requests", [])))]
    current_proof = effective_proof(base, head)
    same_code_heads, inspected = set(), set()
    for result in matching:
        candidate = result.get("head_sha")
        if not candidate or candidate in inspected:
            continue
        inspected.add(candidate)
        try:
            run("git", "merge-base", "--is-ancestor", candidate, head)
            if base:
                run("git", "merge-base", "--is-ancestor", base, candidate)
        except subprocess.CalledProcessError:
            continue
        paths = run("git", "diff", "--name-only", "--no-renames", candidate, head).splitlines()
        if (all(path.startswith((".factory/", "plans/spotted/")) for path in paths)
                and effective_proof(base, candidate) == current_proof):
            same_code_heads.add(candidate)
    same_code = [result for result in matching if result.get("head_sha") in same_code_heads]
    # GitHub returns a run ID's latest attempt and conclusion. An active retry means the
    # previous completed result is not safe to reuse yet.
    if any(result.get("status") != "completed" for result in same_code):
        return ""
    finished = [result for result in same_code if result.get("conclusion")]
    latest = max(finished,
                 key=lambda result: (result.get("updated_at") or result.get("run_started_at") or "",
                                     int(result.get("run_attempt") or 1),
                                     int(result.get("id") or 0)),
                 default={})
    if not latest:
        return ""
    conclusion = latest["conclusion"]
    return conclusion if conclusion in {"success", "failure"} else ""


if sys.argv[1:2] == ["status"]:
    set_status(*sys.argv[2:5])
    sys.exit()

docs_only = False
docs_tests = False
plan_tests = False
one_group = False
shared_inputs = False
records_only = "--records-only" in sys.argv[1:]
parent_conclusion = ""
failed_parent = False
try:
    if (not records_only and os.environ.get("GITHUB_EVENT_NAME") == "pull_request"
            and os.environ.get("BASE_SHA")):
        revision = f"{os.environ['BASE_SHA']}...{os.environ['HEAD_SHA']}"
        changed = run("git", "diff", "--name-only", "-z", "--no-renames", revision)
        shared_inputs = any(shared_input(name) for name in filter(None, changed.split("\0")))
    # Sync copies close's classifier and supplies its Git path exclusions.
    if (not records_only and not shared_inputs and os.environ.get("BASE_SHA")
            and os.environ.get("DOCS_ONLY_EXCLUDES")):
        # Local test selection includes incoming merges. CI covers main separately.
        # Ask about the pull request's own branch, not Actions' merge result.
        merged = run("git", "rev-list", "--merges",
                     f"{os.environ['BASE_SHA']}..{os.environ['HEAD_SHA']}")
        tests_only = test_files(Path.cwd(), os.environ["BASE_SHA"],
                                json.loads(os.environ["DOCS_ONLY_EXCLUDES"]))
        one_group = small_change(os.environ["BASE_SHA"],
                                 json.loads(os.environ["DOCS_ONLY_EXCLUDES"]), tests_only)
        documentation = only_docs(Path.cwd(), os.environ["BASE_SHA"],
                                   json.loads(os.environ["DOCS_ONLY_EXCLUDES"]), allow_required=True)
        plan_tests = documentation and names_plan_test(effective_proof(
            os.environ["BASE_SHA"], os.environ["HEAD_SHA"]))
        docs_only = documentation and not plan_tests
        if plan_tests:
            one_group = True
        elif docs_only and required_tests(Path.cwd()):
            docs_tests = True
            docs_only = False
            one_group = True
        cfg = tomllib.loads(Path("forge.toml").read_text("utf-8"))
        place = cfg.get("test_place", "ci" if any(
            check != "forge-pr-check" for check in cfg.get("checks", [])) else "local")
        if merged and place == "local":
            one_group = plan_tests
        if cfg.get("test_select") == "small":
            fast = cfg.get("fast_test", "").strip()
            if not fast or re.fullmatch(PYTEST_PICKER, fast):
                try:
                    from forge.fasttest import short_pytest_selection
                    from forge.quicktest import test_parts

                    parts = test_parts(Path.cwd(), cfg["test"])
                    if any(kind == "python" for kind, _, _ in parts):
                        one_group = False
                        if (len(parts) == 1 and not re.search(r"[;|]", cfg["test"])
                                and not (merged and place == "local")
                                and not (plan_tests and fast)):
                            one_group = short_pytest_selection(os.environ["BASE_SHA"], cfg)
                except (ImportError, subprocess.CalledProcessError, ValueError, OSError):
                    one_group = False  # Unavailable estimates keep the normal groups.
        if one_group and cfg.get("repo") == "forge-source":
            # Forge's grouped run selects by the release test map, which one group never reads.
            one_group = not any(re.fullmatch(r"src/forge/.*\.py", name) for name in run(
                "git", "diff", "--name-only", "--no-renames", f"{os.environ['BASE_SHA']}...HEAD").splitlines())
    # An earlier docs-only run could have skipped the named test.
    parent_conclusion = "" if docs_only or plan_tests else reuse()
    if records_only:
        allowed_event = os.environ.get("GITHUB_EVENT_NAME") in {"push", "pull_request"}
        passed = allowed_event and parent_conclusion == "success"
        failed_parent = allowed_event and parent_conclusion == "failure"
    else:
        failed_parent = parent_conclusion == "failure"
        passed = docs_only or parent_conclusion in {"success", "failure"}
except (subprocess.CalledProcessError, ValueError, KeyError, TypeError, OSError, SyntaxError):
    # Missing history, unreadable records or unavailable GitHub proof runs the full suite.
    parent_conclusion = ""
    passed = False
    failed_parent = False
with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
    output.write(f"{'records_only' if records_only else 'reuse'}={str(passed).lower()}\n")
    output.write(f"parent-conclusion={parent_conclusion}\n")
    if docs_only:
        output.write("docs-only=true\n")
    output.write(f"docs-tests={str(docs_tests).lower()}\n")
    output.write(f"one-group={str(one_group).lower()}\n")
    output.write(f"shared-inputs={str(shared_inputs).lower()}\n")
print("Earlier tests did not pass; only close records changed." if failed_parent else
      "docs only: tests skipped" if docs_only else
      "Earlier tests passed; only close records changed." if passed else "Run the test suite.")
if records_only and failed_parent:
    sys.exit(1)
