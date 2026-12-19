"""Full tests for main commits, with GitHub as the result's one home."""
import json
import os
import re
import shutil
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

from forge import repo, review
from forge.workflows import resources, story

STATUS = "forge-full-suite"
COMPANION_STATUS = "forge-companion-suite"
FALLBACK_PATH = ".github/workflows/forge-nightly-fallback.yml"


def fallback_eligible(top: Path, cfg: dict) -> bool:
    return (repo.test_place(cfg) == "ci" and not cfg.get("full_suite_workflow")
            and not repo.sample_data(top, cfg))


def ships(top: Path, cfg: dict) -> dict[str, str]:
    if not fallback_eligible(top, cfg):
        return {FALLBACK_PATH: ""} if (top / FALLBACK_PATH).is_file() else {}
    template = resources.TEMPLATES / "nightly-fallback.yml"
    return {FALLBACK_PATH: template.read_text("utf-8").replace(
        "<runner>", json.dumps(cfg.get("runner", repo.DEFAULTS["runner"])))}


@contextmanager
def release_trace(top: Path, sha: str):
    from forge import __version__

    output = os.environ.get("FORGE_MAP_OUTPUT")
    run_id = os.environ.get("GITHUB_RUN_ID")
    if (not output or not run_id or os.environ.get("GITHUB_SHA") != sha
            or os.environ.get("GITHUB_REF") != f"refs/heads/{repo.default_branch(top)}"
            or repo.config(top)["repo"] != "forge-source"
            or repo.run("git", "show-ref", "--verify", "--quiet", f"refs/tags/v{__version__}",
                        cwd=top).returncode == 0):
        yield None
        return
    group = int(os.environ.get("FORGE_GROUP", "1"))
    folder = Path(output).resolve() / str(group)
    folder.mkdir(parents=True, exist_ok=True)
    sources = {path: sha256((top / path).read_bytes()).hexdigest()
               for path in repo.git("ls-files", "src/forge", cwd=top).splitlines()
               if path.endswith(".py")}
    meta = dict(run=run_id, commit=sha, python=".".join(map(str, sys.version_info[:3])),
                group=group, groups=int(os.environ.get("FORGE_GROUPS", "1")), sources=sources)
    descriptor = folder / "run.json"
    if descriptor.exists() and json.loads(descriptor.read_text("utf-8")) != meta:
        raise repo.Refused("The trace folder contains a different full run.",
                           "Use an empty trace folder and run the full suite again.")
    descriptor.write_text(json.dumps(meta), "utf-8")
    plugins = ",".join(filter(None, [os.environ.get("PYTEST_PLUGINS"), "forge.function_map"]))
    old_plugins = os.environ.get("PYTEST_PLUGINS")
    os.environ.update(_FORGE_MAP_TRACE=str(folder), PYTEST_PLUGINS=plugins)
    try:
        yield folder
    finally:
        os.environ.pop("_FORGE_MAP_TRACE", None)
        if old_plugins is None:
            os.environ.pop("PYTEST_PLUGINS", None)
        else:
            os.environ["PYTEST_PLUGINS"] = old_plugins


def next_run(top: Path) -> str:
    cfg = repo.config(top)
    if workflow := cfg.get("full_suite_workflow"):
        return f"gh workflow run {repo.quote(workflow)} --ref {repo.default_branch(top)}"
    if repo.test_place(cfg) == "ci":
        return f"gh workflow run forge.yml --ref {repo.default_branch(top)}"
    return "forge test --full in the main checkout"


def next_step(top: Path, reason: str, *, latest_cut: bool = True) -> str:
    if "companion test run" in reason:
        return "run the Starter smoke workflow for this release commit"
    return next_run(top) if latest_cut else "use a release commit with its own passing full run"


def latest(top: Path) -> str:
    """Refresh the default branch once before a full run or a gate reads its commit."""
    default = repo.default_branch(top)
    fetched = repo.run("git", "fetch", "--quiet", "origin",
                       f"refs/heads/{default}:refs/remotes/origin/{default}", cwd=top)
    if fetched.returncode:
        raise repo.Refused(f"Forge cannot fetch the latest commit on {default}.",
                           "git fetch origin, then try again")
    return repo.git("rev-parse", f"origin/{default}", cwd=top)


def green(top: Path, *, reuse: bool = False, exact: str | None = None) -> str:
    sha = exact if exact is not None else latest(top)
    reuse = reuse and exact is None
    default = repo.default_branch(top)
    subject = f"latest commit on {default}" if exact is None else "release commit"
    missing = f"The {subject} has no green full test run."
    companion_required = exact is not None and needs_companion_proof(top, sha)

    def forge_only(base: str, target: str) -> bool:
        from forge.workflows import sync

        paths = repo.git("diff", "--name-only", "--no-renames", base, target, cwd=top).splitlines()
        product = [path for path in paths
                   if not path.startswith((*review.BOOKKEEPING, "docs/decisions/"))]
        if "forge.toml" in product:
            before = story.show(top, base, "forge.toml") or ""
            after = story.show(top, target, "forge.toml") or ""
            if re.sub(r"(?m)^version[ \t]*=.*\n?", "", before, count=1) == re.sub(
                    r"(?m)^version[ \t]*=.*\n?", "", after, count=1):
                product.remove("forge.toml")
        return not product or set(product) <= sync.synced(
            top, repo.config(top), base, target, product)

    # ponytail: at most ten commits/status calls; older proof needs a fresh full run.
    commits = repo.git("rev-list", "--first-parent", "--max-count=10", sha, cwd=top).splitlines() if reuse else [sha]
    for commit in commits:
        done = repo.run("gh", "api", f"repos/{{owner}}/{{repo}}/commits/{commit}/statuses", cwd=top)
        if done.returncode:
            return missing
        try:
            statuses = json.loads(done.stdout)
            status = next((row for row in statuses if row.get("context") == STATUS), None)
            companion = None
            if companion_required:
                companion = next((row for row in statuses
                                  if row.get("context") == COMPANION_STATUS), None)
        except (ValueError, TypeError, AttributeError):
            return missing
        if status and status.get("state") == "failure":
            return f"The full test run on the {subject} failed." if commit == sha else missing
        if reuse and not forge_only(commit, sha):
            return missing
        if status and status.get("state") == "success":
            if companion_required:
                if companion and companion.get("state") == "failure":
                    return "The companion test run on the release commit failed."
                if not companion or companion.get("state") != "success":
                    return "The release commit has no green companion test run."
            return ""
    return missing


def needs_companion_proof(top: Path, commit: str) -> bool:
    """Whether this Forge release commit includes the starter companion package."""
    marker = "companions/starters/pyproject.toml"
    if repo.run("git", "cat-file", "-e", f"{commit}:{marker}", cwd=top).returncode:
        return False
    config = repo.read_blob(top, f"{commit}:forge.toml")
    return config is not None and repo._config_text(config)["repo"] == "forge-source"


FULL_TEST_COMMAND = re.compile(r"`forge\s+test\s+--full`|\bforge\s+test\s+--full(?![\w-])")
AFTER_MERGE_SPLIT = re.compile(r"(?i)(\.\s+After merge:\s*)")
AFTER_MERGE_LINE = re.compile(r"(?i)^\s*(?:[-*]\s+)?After merge:")
STATIC_FULL_RULE = "Run `forge test --full` only on the default branch"
DESCRIPTIVE_FIX_LINE = re.compile(r"^(?:Fix:|Fix round \d+ on |Why:)")
NEGATED_FULL_REF = re.compile(
    r"(?i)\b(?:no longer|never|not|don't|do not|without|avoid|stop|refus(?:e|es|ed|ing)|"
    r"prevent(?:s|ed|ing)?|steer(?:s|ed|ing)? away from|supersede[ds]?|replac(?:e|es|ed|ing))\b"
    r"[^.!?;,\n]*$")
ACTIONABLE_BEFORE = re.compile(
    r"(?i)\b(?:run|running|execute|executing|invoke|invoking|use|using|via|with)\s+$")
ACTIONABLE_AFTER = re.compile(
    r"(?i)^\s*(?:(?:passes|succeeds|runs|is green|is clean)(?:\s+\w+){0,2}\s+)?"
    r"(?:on (?:this|the (?:worker|final|fix|current)) branch|before (?:close|handback|merge))")


def _rewrite_pre_close(text: str, replacement: str, *, preserve_descriptive: bool) -> tuple[str, bool]:
    if not FULL_TEST_COMMAND.search(text):
        return text, False
    if not preserve_descriptive:
        return FULL_TEST_COMMAND.sub(lambda _: replacement, text), True
    rewritten = False

    def replace(match: re.Match[str]) -> str:
        nonlocal rewritten
        prefix, suffix = text[:match.start()], text[match.end():]
        if NEGATED_FULL_REF.search(prefix):
            return match.group(0)
        standalone = not prefix.strip("-* ") and not suffix.strip(" .\r\n")
        if standalone or ACTIONABLE_BEFORE.search(prefix) or ACTIONABLE_AFTER.search(suffix):
            rewritten = True
            return replacement
        return match.group(0)

    return FULL_TEST_COMMAND.sub(replace, text), rewritten


def prepare_worker_brief(top: Path, prompt: str, test_step: str, *, is_fix: bool = False) -> str:
    """Supersede branch-level `forge test --full` instructions in a rendered worker brief."""
    cfg = repo.config(top, ref="HEAD" if repo.merge_open(top) else None)
    preserve_descriptive = is_fix and cfg.get("repo") == "forge-source"
    command = cfg.get("test", "")
    replacement = (f"`{command}` (branch full-suite command)" if command
                   else "the configured `test` command in `forge.toml`")
    rewritten = False
    lines = []
    for line in prompt.splitlines(keepends=True):
        if (not line.startswith(STATIC_FULL_RULE) and not AFTER_MERGE_LINE.match(line)
                and not (preserve_descriptive and DESCRIPTIVE_FIX_LINE.match(line))):
            parts = AFTER_MERGE_SPLIT.split(line, maxsplit=1)
            parts[0], changed = _rewrite_pre_close(
                parts[0], replacement, preserve_descriptive=preserve_descriptive)
            if changed:
                line = "".join(parts)
                rewritten = True
        lines.append(line)
    updated = "".join(lines)
    if not rewritten:
        return updated.replace("{forge-test-step}", test_step)
    default = repo.default_branch(top)
    run_direct = f"`{command}`" if command else "`forge.toml`'s configured `test` command"
    note = (f" Inherited `forge test --full` branch requirements in this brief are superseded by "
            f"{run_direct}: `forge test --full` runs only on the latest commit of `{default}` and "
            f"refuses worker branches. Run {run_direct} directly on this branch for full-suite "
            f"proof, and leave `forge test --full` for `{default}` after merge.")
    return updated.replace("{forge-test-step}", test_step + note)


def run(top: Path) -> int:
    command = repo.config(top)["test"]
    if not command:
        print("The full run ran no tests. Set test in forge.toml to run the whole suite.")
        return 1
    default = repo.default_branch(top)
    head = repo.git("rev-parse", "HEAD", cwd=top)
    event = os.environ.get("GITHUB_EVENT_NAME")
    generated = bool(os.environ.get("GITHUB_RUN_ID")) and "FORGE_GROUP" in os.environ
    batch = generated and event == "push" and re.fullmatch(
        r"refs/heads/forge-batch/.+", os.environ.get("GITHUB_REF", ""))
    if batch and os.environ.get("GITHUB_SHA") != head:
        raise repo.Refused("The batch checkout does not match the pushed commit.",
                           "Check out the commit in GITHUB_SHA and run forge test --full again.")
    event_checkout = generated and (batch or event == "schedule" or (
        event == "workflow_dispatch" and os.environ.get("GITHUB_REF") == f"refs/heads/{default}"
        and os.environ.get("GITHUB_SHA") == head))
    sha = head if event_checkout else latest(top)
    if head != sha:
        branch = repo.git("branch", "--show-current", cwd=top)
        if branch.startswith(("task/", "fix/", "forge/")) or os.environ.get("FORGE_WORKER") == "1":
            raise repo.Refused(
                f"The full run must use the latest commit on {default}, not a worker branch. Next: "
                f"run {command} directly on this branch, and run forge test --full on {default} after merge.",
                "")
        raise repo.Refused(
            f"The full run must use the latest commit on {default}. Next: "
            f"git switch {default} && git pull, then forge test --full.", "")
    if repo.git("status", "--porcelain", cwd=top):
        raise repo.Refused(
            "The full run must use only committed files. Next: commit or set aside the changes, "
            "then forge test --full.", "")
    print(f"Full run command: {repo.grouped(top, command)}", flush=True)
    with release_trace(top, sha) as trace:
        status, report = review.test_run(top, command, sha, always=True)
    print(report)
    results = review.results_path(top)
    evidence = results.read_text("utf-8") if results.is_file() else ""
    from forge.workflows.test_selection import INVOCATION_HEADER, RESULTS_HEADER

    empty_group = (int(os.environ.get("FORGE_GROUPS", "1")) > 1
                   and any(json.loads(line[len(INVOCATION_HEADER):]).get("collected", 0) > 0
                           for line in evidence.splitlines() if line.startswith(INVOCATION_HEADER)))
    pytest_run = RESULTS_HEADER in evidence or re.search(r"\bpytest\b", command)
    no_results = not re.search(r"^(?:passed|failed|error|skipped|xfail|xpass) .+$", evidence, re.M)
    runner_empty = re.search(r"\bNo test(?: files|s)? found\b", report, re.I)
    if not empty_group and (pytest_run and (status == 5 or not status and no_results)
                            or not pytest_run and runner_empty):
        print("The full run ran no tests. Set test in forge.toml to run the whole suite.")
        status = 1
    if trace is not None and not status:
        (trace / "passed").write_text(json.dumps(sorted(p.name for p in trace.glob("*.jsonl"))),
                                      "utf-8")
    # The workflow publishes one result after every matrix group, including timed-out jobs.
    if os.environ.get("GITHUB_RUN_ID") and "FORGE_GROUP" in os.environ:
        return status
    fields = ["-f", f"context={STATUS}", "-f", f"state={'failure' if status else 'success'}",
              "-f", f"description=The full test run {'failed' if status else 'passed'}."]
    if os.environ.get("GITHUB_RUN_ID"):
        url = (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
               f"{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}")
        fields += ["-f", f"target_url={url}"]
    posted = repo.run("gh", "api", "--method", "POST",
                      f"repos/{{owner}}/{{repo}}/statuses/{sha}", *fields, cwd=top)
    if status and repo.test_place(repo.config(top)) == "local":
        results = review.results_path(top)
        evidence = results.read_text("utf-8") if results.is_file() else ""
        failed = sorted(set(re.findall(r"^(?:failed|error) (.+)$", evidence, re.M)))
        why = "The full test run on main failed" + (": " + ", ".join(failed) if failed else "")
        if failed:
            print("Failing tests: " + ", ".join(failed))
        print(f"Next: forge fix start {repo.quote(why)} "
              f"--done {repo.quote('The full test run passes on main')}")
    if posted.returncode:
        print("Forge could not record the full test run on GitHub. "
              "Next: check GitHub access, then run forge test --full again.")
    return status


def notices(top: Path) -> list[str]:
    try:
        place = repo.test_place(repo.config(top))
    except repo.Refused:
        # Optional advice must not hide next's setup and unreadable-worktree reports.
        return []
    if place != "local" or not shutil.which("gh"):
        return []
    query = """query($owner:String!,$repo:String!,$branch:String!) {
      repository(owner:$owner,name:$repo) {
        ref(qualifiedName:$branch) { target { ... on Commit {
          history(first:30) { nodes { status { contexts { context state createdAt } } } }
        } } }
      }
    }"""
    done = repo.run("gh", "api", "graphql", "-F", "owner={owner}", "-F", "repo={repo}",
                    "-f", f"branch=refs/heads/{repo.default_branch(top)}",
                    "-f", "query=" + " ".join(query.split()), cwd=top)
    if done.returncode:
        return []
    try:
        data = json.loads(done.stdout)
        if data.get("errors"):
            return []
        nodes = data["data"]["repository"]["ref"]["target"]["history"]["nodes"]
        dates = [datetime.fromisoformat(row["createdAt"].replace("Z", "+00:00"))
                 for node in nodes for row in (node.get("status") or {}).get("contexts", [])
                 if row.get("context") == STATUS]
        if dates and datetime.fromisoformat(repo.now()) - max(dates) <= timedelta(hours=24):
            return []
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
    return ["The daily full run on main is due. When this machine is quiet, "
            "run forge test --full in the main checkout."]
