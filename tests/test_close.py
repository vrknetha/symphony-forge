"""forge close: the close rule for tasks and fixes, the review loop and the check wait.

Each test is named test_<criterion>_<rule> after the spec's acceptance criterion it proves.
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

import pytest

import conftest
from test_story import DESIGN_IMAGE, DESIGN_TREE, READER, approved_constitution

ROOT = Path(__file__).resolve().parents[1]


def review_pin(source: Path) -> str:
    root = source / "forge" / "review.py"
    canonical = source / "forge" / "workflows" / "review.py"
    text = root.read_text("utf-8") if root.is_file() else ""
    if "AUTOREVIEW_PIN =" not in text and canonical.is_file():
        text = canonical.read_text("utf-8")
    return re.search(r'AUTOREVIEW_PIN = "(\w+)"', text)[1]


PIN = review_pin(ROOT / "src")


def with_legacy_autoreview(launcher: str, source: Path) -> str:
    """Give the older command its own installed stub, with the pin it requires."""
    current = Path(os.environ["AUTOREVIEW"])
    skill = source.parent / (source.name + "-autoreview")
    helper = skill / "scripts" / "autoreview"
    helper.parent.mkdir(parents=True)
    shutil.copy(current, helper)
    (skill / ".upstream-sha").write_text(review_pin(source) + "\n", "utf-8")
    return launcher.replace("from forge.cli import main",
                            f"os.environ['AUTOREVIEW'] = {str(helper)!r}\nfrom forge.cli import main", 1)

# The real codex behind the review launcher: records the folder it was started in, and its commit.
CODEX_STUB = '''#!{python}
import json, pathlib, subprocess, sys
args = sys.argv[1:]
folder = args[args.index("-C") + 1]
head = subprocess.run(["git", "-C", folder, "rev-parse", "HEAD"], capture_output=True,
                      text=True, stdin=subprocess.DEVNULL, timeout=60).stdout.strip()
log = pathlib.Path(__file__).resolve().parent / "codex-calls.jsonl"
with open(log, "a", encoding="utf-8") as calls:
    calls.write(json.dumps({{"folder": folder, "head": head}}) + "\\n")
'''

STORY_DOC = """# Shoppers can save a basket

## What changes for you
Shoppers can save a basket and come back to it.

Design: docs/design/baskets/ (<design tree>)

## Why
Shoppers lose their basket when they leave.

## Done when
1. A shopper can save a basket.
2. A saved basket comes back after sign-in.

## Tasks
| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| T1 | Save a basket | Shoppers can save their basket with one click | 1 | `app.py` | `tests/test_app.py` | — | no |
| T2 | Show a saved basket | A saved basket shows again after sign-in | 2 | `show.py` | `tests/test_show.py` | T1 | yes |

New moving parts: none

## Risks
Risks: none
"""


STORY_DOC = STORY_DOC.replace("<design tree>", DESIGN_TREE)

# A default score line per priority that keeps each finding's outcome under today's rule.
SCORES = {"P0": "Gain 5, Work 2, Harm 4", "P1": "Gain 4, Work 2, Harm 1"}


def finding(priority: str, title: str, file: str = "app.py", line: int = 1) -> dict:
    # confidence and column are unused; unknown categories such as bug are tolerated.
    return {"title": title, "body": f"{SCORES.get(priority, 'Gain 2, Work 1, Harm 1')}\n"
                                    f"Evidence for: {title}", "priority": priority,
            "confidence": 0.8, "category": "bug",
            "code_location": {"file_path": file, "line": line, "column": 1}}


def report(*findings: dict, status: str = "") -> dict:
    return {"findings": list(findings),
            "overall_correctness": "patch is incorrect" if findings else "patch is correct",
            "overall_explanation": "Read the diff and its callers.", "overall_confidence": 0.9,
            "review_status": status or ("findings" if findings else "scoped-clean"),
            "usage": {"input_tokens": 1}}


def blocked(*findings: dict) -> dict:
    return {"exit": 1, "report": report(*findings)}


def run(name: str, conclusion: str | None = "success", status: str = "completed") -> dict:
    return {"name": name, "status": status, "conclusion": conclusion,
            "app": {"slug": "github-actions"}}


CLEAN = {"exit": 0, "report": report()}
FAILED = {"exit": 3, "report": None, "say": "codex: the model is unavailable"}
INCOMPLETE = {"exit": 2, "report": report(status="incomplete"),
              "say": "autoreview incomplete: selected scope could not be certified"}
# "lint" and "release" aren't named in forge.toml; a check GitHub skipped (a job that runs only on
# tags) doesn't block unless forge.toml names it.
GREEN = [run("tests"), run("forge-pr-check"), run("lint"), run("release", "skipped")]


def approve_story(repo: conftest.Repo, key_doc: str, key: str = "SHOP", cwd: Path | None = None) -> None:
    """Approve story `key` the way a real one is approved: write and cold-read its doc on its story
    branch (with a stub reader and the client's accepted sign-off), then send the hook a completed
    ExitPlanMode showing that doc."""
    top = cwd or repo.path
    # New reads require the app look as well as screens. Older approved fixtures
    # stay unchanged; this helper creates a new approval through the real read.
    design = top / "DESIGN.md"
    if not design.exists():
        design.write_text("# App look\n\nUse a clear, quiet design for the basket shop.\n", encoding="utf-8")
    if f"Design: docs/design/baskets/ ({DESIGN_TREE})" in key_doc:
        image = top / "docs/design/baskets/screen.svg"
        image.parent.mkdir(parents=True, exist_ok=True)
        image.write_text(DESIGN_IMAGE, encoding="utf-8")
    toml = top / "forge.toml"
    settings = tomllib.loads(toml.read_text("utf-8"))
    if "models.grill" not in toml.read_text("utf-8"):
        toml.write_text(toml.read_text("utf-8") + 'models.grill.claude = { model = "opus", effort = "high" }\n',
                        encoding="utf-8")
    roadmap = top / "plans" / "roadmap.json"
    items = json.loads(roadmap.read_text("utf-8"))["items"] if roadmap.exists() else []
    roadmap.parent.mkdir(exist_ok=True)
    roadmap.write_text(json.dumps({"items": items + [{"key": key}]}), encoding="utf-8")
    signoff = top / "docs" / "decisions" / "0001-client-signoff.md"
    signoff.parent.mkdir(parents=True, exist_ok=True)
    signoff.write_text('---\nstatus: accepted\nconfirmed_by: "A Client"\n---\n\n# The client signed off\n',
                       encoding="utf-8")
    repo.git("add", "-A", cwd=top)
    repo.git("commit", "--allow-empty", "-q", "-m", "Sign-off and roadmap", cwd=top)
    repo.git("push", "-q", "origin", "main", cwd=top)
    if (settings.get("repo", "client") == "client"
            and not (top / "docs/product/CONSTITUTION.md").exists()):
        approved_constitution(repo, where=top)
    conftest._install(repo.bin, "claude", READER.format(python=sys.executable))
    made = repo.forge("story", "new", key, "Shoppers can save a basket", cwd=top)
    assert made.returncode == 0, made.stderr
    where = Path(re.search(rf"^worktree (.+)\n[^\n]*\nbranch refs/heads/story/{key}$",
                           repo.git("worktree", "list", "--porcelain", cwd=top), re.M)[1])
    (where / "plans" / f"{key}.md").write_text(key_doc, encoding="utf-8")
    repo.enable_claude_sdk()
    read = repo.forge("read", key, cwd=top)
    assert read.returncode == 0, read.stderr
    plan = {"plan": key_doc, "isAgent": False, "filePath": "/plans/plan.md"}
    payload = conftest._payload("PostToolUse", top, "ExitPlanMode", {"plan": key_doc}, plan)
    approved = repo.forge("hook", "approval", input=json.dumps(payload), cwd=top)
    assert approved.returncode == 0, approved.stderr


class Forge:
    """A repo on Forge with a stub Autoreview and green checks, where tasks and fixes start."""

    def __init__(self, repo: conftest.Repo, gh: conftest.StubGh, tmp: Path):
        self.repo, self.gh, self.tmp = repo, gh, tmp
        self.queue = tmp / "reviews.json"

    def reviews(self, *answers: dict) -> None:
        """The stub Autoreview's answers, in order; the last one repeats."""
        self.queue.write_text(json.dumps(list(answers)), "utf-8")

    def use_local_tests(self) -> None:
        """Only local-test repos publish draft pull requests for blocked reviews."""
        config = (self.repo.path / "forge.toml").read_text("utf-8")
        config = re.sub(r"(?m)^(?:test_place|fast_test|test)\s*=.*\n?", "", config)
        self.commit(self.repo.path, "forge.toml", 'test_place = "local"\ntest = "git --version"\n' + config)
        self.repo.git("push", "-q", "origin", "main")

    def review_calls(self) -> list[dict]:
        log = self.queue.with_suffix(".calls.jsonl")
        return [json.loads(line) for line in log.read_text("utf-8").splitlines()] if log.exists() else []

    def prompt(self) -> str:
        call = self.review_calls()[-1]
        args = call["args"]
        return "\n\n".join([value for flag, value in zip(args, args[1:]) if flag == "--prompt"]
                           + list(call["prompt_files"].values()))

    def codex_calls(self) -> list[dict]:
        return [json.loads(line) for line in
                (self.repo.bin / "codex-calls.jsonl").read_text("utf-8").splitlines()]

    def checks(self, runs: list[dict], statuses: list[dict] | None = None) -> None:
        # gh api --paginate --jq '<field>[]' prints one object per line across every page.
        lines = lambda rows: "".join(json.dumps(row) + "\n" for row in rows)  # noqa: E731
        self.gh.respond("api", "--paginate", "--jq", ".check_runs[]", stdout=lines(runs))
        # Historical all-attempt reads have independent snapshots, not live polling queues.
        self.gh.respond("api", "--paginate", "--method", "GET", "--raw-field", "filter=all", stdout=lines(runs))
        self.gh.respond("api", "--paginate", "--jq", ".statuses[]", stdout=lines(statuses or []))
        # Full-run status reads are independent of the pull request's checks.
        self.gh.respond("api", "--paginate", "--jq", ".[]", stdout="")
        # Ordinary PR fixtures have no nightly history; gate tests supply it.
        self.gh.respond("api", "repos/{owner}/{repo}/actions/workflows/forge.yml/runs",
                        stdout=json.dumps({"workflow_runs": []}))
        # No old queued workflow unless the case supplies one explicitly.
        self.gh.respond("api", "--paginate", "--jq", ".workflow_runs[]", stdout="")
        self.gh.respond("api", "--jq", ".workflow_runs[]", stdout="")

    def open_pr(self, body: str, state: str = "OPEN", draft: bool = False) -> None:
        self.gh.respond("pr", "list", "--head", stdout=json.dumps(
            [{"number": 7, "state": state, "body": body, "isDraft": draft}]))

    def gh_calls(self, *prefix: str, path: str | None = None,
                 query: str | None = None) -> list[list[str]]:
        return self.gh.calls(*prefix, path=path, query=query)

    def commit(self, where: Path, rel: str, text: str, message: str = "More work") -> str:
        (where / rel).parent.mkdir(parents=True, exist_ok=True)
        (where / rel).write_bytes(text.encode("utf-8"))  # Same bytes on Windows as on Linux.
        self.repo.git("add", "-A", cwd=where)
        self.repo.git("commit", "--allow-empty", "-q", "-m", message, cwd=where)
        return self.repo.git("rev-parse", "HEAD", cwd=where)

    def approve_working_build(self) -> None:
        """The owner's accepted build request for general close and land fixtures."""
        # General close cases start after the owner requested a working build. The gate's
        # tests use the real fix-start command instead and keep their unsigned canvas strict.
        settings = tomllib.loads((self.repo.path / "forge.toml").read_text("utf-8"))
        approval = "docs/decisions/0000-prototype-build.md"
        if settings.get("stage") == "prototype" and not (self.repo.path / approval).exists():
            # Seed the owner's accepted request through another clone, as a merged decision.
            writer = self.tmp / "working-build-writer"
            self.repo.git("clone", "-q", self.repo.git("remote", "get-url", "origin"), str(writer))
            self.commit(writer, approval,
                        '---\nstatus: accepted\nconfirmed_by: "A Client"\n---\n'
                        '# Build the demo to check its data boundary\n', "Request the working build")
            self.repo.git("push", "-q", "origin", "main", cwd=writer)
            self.repo.git("fetch", "-q", "origin")
            self.repo.git("merge", "-q", "--no-edit", "origin/main")

    def start(self, item: str, branch: str, rel: str, state: dict,
              changes: dict[str, str]) -> tuple[str, Path]:
        """What `forge task start` and `forge fix start` (WORK) do, until they land: a branch in its
        own worktree with the item's state, then the worker's commit."""
        self.approve_working_build()
        where = self.tmp / branch.replace("/", "-")
        self.repo.git("worktree", "add", "-q", "-b", branch, str(where))
        self.commit(where, rel, json.dumps({"branch": branch, "status": "working", **state}), "Start")
        if "/" in item:
            key, task = item.split("/", 1)
            plan = (where / "plans" / f"{key}.md").read_text("utf-8")
            done = plan.partition("## Done when")[2].partition("\n## ")[0]
            descriptions = {number: text.strip() for number, text in
                            re.findall(r"(?m)^\s*(\d+)\.\s*(.+)$", done)}
            row = next((line for line in plan.splitlines()
                        if line.startswith("|") and line.split("|")[1].strip() == task), "")
            covers = row.split("|")[4].strip() if row else "1"
            numbers = re.findall(r"\d+", covers) or ["1"]
            proof = "\n".join(f"- {number}: check: {descriptions.get(number, number)}"
                               for number in numbers)
        else:
            proof = f"- Done when: check: {state.get('done_when', 'the fix is done')}"
        for path, text in changes.items():
            self.commit(where, path, text, f"Work\n\nProof list:\n{proof}")
        return item, where

    def start_fix(self, changes: dict[str, str] | None = None, **state: str) -> tuple[str, Path]:
        lines = {"kind": "fix", "why": "Readme greets new readers",
                 "done_when": "The readme opens with a greeting", **state}
        return self.start("tidy-readme", "fix/tidy-readme", ".factory/fixes/tidy-readme.json",
                          lines, changes or {"app.py": "print('hello')\n"})

    def start_task(self, task: str = "T1", changes: dict[str, str] | None = None,
                   ) -> tuple[str, Path]:
        return self.start(f"SHOP/{task}", f"task/SHOP-{task}",
                          f".factory/stories/SHOP/tasks/{task}.json", {},
                          changes or {"app.py": "print('saved')\n", "other.py": "x = 1\n"})

    def start_approved_task(self, doc: str, task: str = "T1", changes: dict[str, str] | None = None,
                            ) -> tuple[str, Path]:
        """Approve story SHOP's doc through the approval hook, then forge task start the task and
        commit the worker's changes in its worktree."""
        approve_story(self.repo, doc)
        # The human's merge lands the approved doc on the default branch, where this env keeps it.
        self.repo.git("merge", "-q", "--ff-only", "story/SHOP")
        self.repo.git("push", "-q", "origin", "main")
        started = self.repo.forge("task", "start", f"SHOP/{task}")
        assert started.returncode == 0, started.stderr
        where = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
        row = next(line for line in doc.splitlines()
                   if line.startswith("|") and line.split("|")[1].strip() == task)
        proof = "\n".join(f"- {number}: check: Covered Done-when {number}"
                          for number in re.findall(r"\d+", row.split("|")[4]))
        for path, text in (changes or {"app.py": "print('saved')\n", "other.py": "x = 1\n"}).items():
            self.commit(where, path, text, f"Work\n\nProof list:\n{proof}")
        return f"SHOP/{task}", where

    def close(self, item: str, *extra: str, verify: bool = True):
        claude_session = _answer_close_resolve(self.repo, item, extra) if verify else None
        if claude_session and not os.environ.get("CLAUDE_CODE_SESSION_ID"):
            old = os.environ.get("CLAUDE_CODE_SESSION_ID")
            os.environ["CLAUDE_CODE_SESSION_ID"] = claude_session
            try:
                return self.repo.forge("close", item, *extra)
            finally:
                if old is None:
                    os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
                else:
                    os.environ["CLAUDE_CODE_SESSION_ID"] = old
        return self.repo.forge("close", item, *extra)


_ANSWER_COUNTER = 0
_SWITCH_DEFAULT = {"claude": "codex", "codex": "claude", "antigravity": "claude"}


def _item_state(repo, item: str) -> tuple[dict, Path]:
    if "/" in item:
        story_key, task_id = item.split("/", 1)
        rel = Path(".factory/stories") / story_key / "tasks" / f"{task_id}.json"
    else:
        rel = Path(".factory/fixes") / f"{item}.json"
    roots = [repo.path]
    listed = repo.git("worktree", "list", "--porcelain")
    for line in listed.splitlines():
        if line.startswith("worktree "):
            roots.append(Path(line[9:].strip()))
    for root in roots:
        path = root / rel
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8")), root
            except (OSError, ValueError):
                continue
    return {}, repo.path


def answer_stop(
    repo,
    target: str,
    choice: str,
    *,
    kind: str = "review",
    can_split: bool = True,
    stop_tool: str = "claude",
    tool: str = "",
    cwd: Path | None = None,
    event_id: str | None = None,
    session_id: str | None = None,
    question: str = "",
    qid: str = "",
) -> str | None:
    """Record a host question-tool exchange through the real forge hook approval CLI."""
    global _ANSWER_COUNTER
    _ANSWER_COUNTER += 1
    ev = event_id or f"test-resolve-{_ANSWER_COUNTER}"
    slug = re.sub(r"[^a-z0-9]+", "_", target.lower()).strip("_") or "stop"
    q_id = qid or f"resolve_{slug}"
    q_text = question or f"How should Forge handle {target}?"
    if kind == "stuck":
        current = (stop_tool or "claude").lower()
        other = (tool or _SWITCH_DEFAULT.get(current, "claude")).lower()
        if other == current:
            other = _SWITCH_DEFAULT.get(current, "claude")
        options = [f"Switch to {other.title()}", f"Keep {current.title()} for one more round", "Narrow",
                   *(["Split"] if can_split else [])]
        answer = {"switch": f"Switch to {other.title()}",
                  "same": f"Keep {current.title()} for one more round",
                  "narrow": "Narrow", "split": "Split"}.get(choice, "")
    else:
        options = ["One more round", "Split", "Accept"] if can_split else ["One more round", "Accept"]
        answer = {"more": "One more round", "split": "Split", "accept": "Accept"}.get(choice, "")
    if not answer:
        return None
    work_dir = cwd or repo.path
    recorded_claude_session: str | None = None
    if os.environ.get("CODEX_THREAD_ID"):
        sess = session_id or os.environ["CODEX_THREAD_ID"]
        payload = {
            "hook_event_name": "PostToolUse",
            "cwd": work_dir.as_posix(),
            "session_id": sess,
            "turn_id": f"turn-{ev}",
            "tool_use_id": ev,
            "tool_name": "request_user_input",
            "tool_input": {"questions": [{"id": q_id, "question": q_text,
                                          "options": [{"label": opt} for opt in options]}]},
            "tool_response": {"status": "completed", "answers": {q_id: {"answers": [answer]}}},
        }
    elif os.environ.get("CLAUDECODE"):
        sess = session_id or os.environ.get("CLAUDE_CODE_SESSION_ID") or "claude-test-session"
        recorded_claude_session = sess
        payload = {
            "hook_event_name": "PostToolUse",
            "cwd": work_dir.as_posix(),
            "session_id": sess,
            "tool_use_id": ev,
            "tool_name": "AskUserQuestion",
            "tool_input": {"questions": [{"question": q_text,
                                          "options": [{"label": opt} for opt in options],
                                          "multiSelect": False}]},
            "tool_response": {"status": "success", "answers": {q_text: answer}},
        }
    else:
        return None
    old_agy = os.environ.pop("ANTIGRAVITY_CONVERSATION_ID", None)
    try:
        res = repo.forge("hook", "approval", input=json.dumps(payload), cwd=work_dir)
    finally:
        if old_agy is not None:
            os.environ["ANTIGRAVITY_CONVERSATION_ID"] = old_agy
    assert res.returncode == 0, res.stdout + res.stderr
    return recorded_claude_session


def _answer_close_resolve(repo, item: str, extra: tuple[str, ...]) -> str | None:
    if "--resolve" not in extra or "--reason" not in extra:
        return None
    idx = extra.index("--resolve")
    ridx = extra.index("--reason")
    if idx + 1 >= len(extra) or ridx + 1 >= len(extra) or not extra[ridx + 1].strip():
        return None
    choice = extra[idx + 1]
    tool = extra[extra.index("--tool") + 1] if "--tool" in extra and extra.index("--tool") + 1 < len(extra) else ""
    state, tree = _item_state(repo, item)
    stop = state.get("stop")
    if not isinstance(stop, dict) or (stop.get("choice") and stop.get("by") != "default"):
        return None
    stuck = "question" in stop and not stop.get("predicted_files")
    can_split = not (state.get("split_fix") or state.get("kind") == "fix" and state.get("from_split"))
    if state.get("split_fix"):
        can_split = False
    return answer_stop(repo, item, choice, kind="stuck" if stuck else "review",
                       can_split=can_split, stop_tool=stop.get("tool", "claude"),
                       tool=tool, cwd=tree)


def body(call: list[str]) -> str:
    """The body a gh call was given (read before the next close rewrites the file)."""
    return Path(call[call.index("--body-file") + 1]).read_text("utf-8")


def submitted_bodies(env) -> list[dict[str, str]]:
    """Read UTF-8 body snapshots captured at the GitHub edge."""
    path = env.repo.bin / "submitted-bodies.jsonl"
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def pr_section(published: str, title: str) -> str:
    """Read a section from the body sent to GitHub."""
    content = published.split(f"## {title}\n\n", 1)[1]
    for marker in ("\n## ", "\nWhy:", "\n<details>"):
        content = content.split(marker, 1)[0]
    return content


def folded_findings(published: str) -> str:
    """The fold now includes past rounds too. Only the findings section gives current decisions."""
    details = published.split("<details>", 1)[1].split("</details>", 1)[0]
    return pr_section(details, "Dismissed and advisory findings")


@pytest.fixture
def env(repo, gh, tmp_path, monkeypatch) -> Forge:
    skill = tmp_path / "autoreview"
    (skill / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "tests" / "stubs" / "autoreview", skill / "scripts" / "autoreview")
    (skill / ".upstream-sha").write_text(PIN + "\n", "utf-8")
    monkeypatch.setenv("AUTOREVIEW", str(skill / "scripts" / "autoreview"))
    monkeypatch.setenv("AUTOREVIEW_STUB", str(tmp_path / "reviews.json"))
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "0")
    monkeypatch.delenv("CODEX_BIN", raising=False)
    conftest._install(repo.bin, "codex", CODEX_STUB.format(python=sys.executable))
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nworkers = "claude"\n'
                             'checks = ["tests", "forge-pr-check"]\n'
                             'interfaces = ["**/routes/**"]\n'
                             'models.build = { model = "opus", effort = "high" }\n')
    repo.write("plans/SHOP.md", STORY_DOC)
    repo.write("docs/design/baskets/screen.svg", DESIGN_IMAGE)
    repo.git("add", "-A")
    repo.git("commit", "--allow-empty", "-q", "-m", "Run on Forge")
    repo.git("push", "-q", "origin", "main")
    gh.respond("pr", "list", stdout="[]")
    gh.respond("pr", "create", stdout="https://github.com/acme/shop/pull/7\n")
    gh.respond("pr", "edit")
    gh.respond("pr", "ready")
    forge = Forge(repo, gh, tmp_path)
    forge.reviews(CLEAN)
    forge.checks(GREEN)
    return forge


# --- criterion 2: gates check outcomes, and every refusal names the next command ------------

def _review_fails_twice(env):
    env.reviews(FAILED)
    return {"item": env.start_fix()[0], "reviews": 2,
            "problem": "Autoreview did not finish a review twice in a row: "
                       "codex: the model is unavailable.",
            "next": "check Autoreview's output above, then forge close tidy-readme"}


def _review_incomplete_twice(env):
    env.reviews(INCOMPLETE)
    return {"item": env.start_fix()[0], "reviews": 2,
            "problem": "Autoreview did not finish a review twice in a row: "
                       "it reported the review as incomplete.",
            "next": "check Autoreview's output above, then forge close tidy-readme"}


def _open_serious_finding(env):
    env.reviews(blocked(finding("P0", "Saving drops the basket", line=2)))
    return {"item": env.start_task()[0],
            "problem": "The review left serious findings open: finding 1 (Saving drops the basket).",
            "next": 'forge work SHOP/T1, or forge close SHOP/T1 --dismiss <n> '
                    '--because "<file:line> <reason>"'}


def _red_check(env):
    # One matrix variant failed while another still runs: red at once, no waiting.
    env.checks([run("tests (ubuntu-latest)", "failure"),
                run("tests (windows-latest)", None, "in_progress"),
                run("forge-pr-check"), run("lint")])
    return {"draft": True, "ci": "failed", "item": env.start_fix()[0],
            "problem": "Checks failed on the pull request: tests.",
            "next": "forge work tidy-readme"}


def _timed_out_check(env):
    env.checks([run("tests", "timed_out"), run("forge-pr-check")])
    return {"draft": True, "ci": "failed", "item": env.start_fix()[0],
            "problem": "On the pull request, the tests ran out of time.",
            "next": "rerun the tests job, or split the suite, then forge close tidy-readme"}


def _failed_local_tests(env):
    env.use_local_tests()
    config = (env.repo.path / "forge.toml").read_text("utf-8")
    command = "git rev-parse --verify refs/heads/forge-body-test-missing"
    env.commit(env.repo.path, "forge.toml", f'fast_test = "{command}"\n' + config)
    env.repo.git("push", "-q", "origin", "main")
    return {"draft": True, "local_tests": True, "item": env.start_fix()[0],
            "problem": f"`{command}` failed on this machine; the next worker round gets its output.",
            "next": "forge work tidy-readme"}


def _red_check_not_named(env):
    # Every check on the head must be green, not only the ones forge.toml names.
    env.checks([run("tests"), run("forge-pr-check"), run("lint", "failure")],
               [{"context": "ci/deploy-preview", "state": "error"}])
    return {"draft": True, "ci": "failed", "item": env.start_fix()[0],
            "problem": "Checks failed on the pull request: lint, ci/deploy-preview.",
            "next": "forge work tidy-readme"}


def _skipped_named_check(env):
    # A named check GitHub skipped tested nothing, so it is red.
    env.checks([run("tests", "skipped"), run("forge-pr-check")])
    return {"draft": True, "ci": "failed", "item": env.start_fix()[0],
            "problem": "Checks failed on the pull request: tests.",
            "next": "forge work tidy-readme"}


def _pending_check_not_named(env):
    # A queued check has not started running; close now preserves that distinction.
    env.checks([run("tests"), run("forge-pr-check"), run("lint", None, "queued")])
    return {"draft": True, "ci": "waiting", "item": env.start_fix()[0],
            "problem": "The checks are not green yet: lint is still queued.",
            "next": "forge close tidy-readme"}


def _pending_check(env):
    # An explicit zero wait reports its limit as well as the running check.
    env.checks([run("tests (ubuntu-latest)", None, "in_progress"), run("forge-pr-check")])
    return {"draft": True, "ci": "waiting", "item": env.start_fix()[0],
            "problem": "The checks are not green yet: GitHub has shown no check progress for 0 minutes: tests (ubuntu-latest) is still running.",
            "next": "forge close tidy-readme"}


def _missing_required_check(env):
    env.checks([run("tests")])
    return {"draft": True, "ci": "waiting", "item": env.start_fix()[0],
            "problem": "The checks are not green yet: forge-pr-check has not reported.",
            "next": "forge close tidy-readme"}


def _github_api_error(env):
    env.gh.respond("api", stdout="HTTP 502: Bad Gateway", exit=1)
    return {"draft": True, "ci": "waiting", "item": env.start_fix()[0],
            # A lasting server outage now has a bounded retry and a plain rerun instruction.
            "problem": "The checks are not green yet: GitHub did not answer. Rerun the command.",
            "next": "forge close tidy-readme"}


def _unnamed_check_run(env):
    # Valid named failures have their own cases. A malformed API row must not
    # become a failed check called None or invite an unnecessary worker round.
    env.checks([{}])
    return {"draft": True, "ci": "waiting", "item": env.start_fix()[0],
            "problem": "The checks are not green yet: GitHub reported no check name.",
            "next": "forge close tidy-readme"}


def _unnamed_commit_status(env):
    env.checks(GREEN, [{}])
    return {"draft": True, "ci": "waiting", "item": env.start_fix()[0],
            "problem": "The checks are not green yet: GitHub reported no check name.",
            "next": "forge close tidy-readme"}


def _no_checks_named(env):
    env.commit(env.repo.path, "forge.toml",
               env.repo.path.joinpath("forge.toml").read_text("utf-8").replace(
                   'checks = ["tests", "forge-pr-check"]',
                   'test_place = "ci"\nchecks = []'))
    return {"item": env.start_fix()[0],
            "problem": "forge.toml runs change tests in CI but names no checks.",
            "next": 'name the checks in forge.toml or set test_place = "local"'}


def _not_started(env):
    # An earlier fix merged, so its state is on main and in every branch started since; only a
    # worktree on the branch that state names counts as that fix's.
    env.commit(env.repo.path, ".factory/fixes/old-fix.json",
               json.dumps({"branch": "fix/old-fix", "why": "Old", "done_when": "Done"}))
    env.start_fix()
    return {"item": "old-fix",
            "problem": "Forge has not started old-fix in any worktree of this repo.",
            "next": "forge next"}


def _merge_conflict(env):
    item, where = env.start_fix({"README.md": "# Hello, shoppers\n"})
    env.commit(env.repo.path, "README.md", "# Welcome\n")
    env.repo.git("push", "-q", "origin", "main")
    return {"item": item, "clean": where,
            "problem": "Merging main into fix/tidy-readme conflicts in README.md.",
            # The normal worker finishes the merge before it continues the item's work.
            "next": "forge work tidy-readme to merge the default branch and continue this work, then forge close tidy-readme"}


def _antigravity_skills_conflict(env):
    repo = env.repo
    manifest = ".agents/skills.json"
    settings = (repo.path / "forge.toml").read_text("utf-8")
    env.commit(repo.path, "forge.toml",
               settings.replace('workers = "claude"', 'workers = "antigravity"'))
    entries = [{"path": ".codex/skills"}]
    env.commit(repo.path, manifest, json.dumps({"entries": entries}))
    task_skills = {"entries": [*entries, {"path": "tools/task-skills"}]}
    main_skills = {"entries": [*entries, {"path": "tools/main-skills"}]}
    item, where = env.start_fix({manifest: json.dumps(task_skills)})
    env.commit(repo.path, manifest, json.dumps(main_skills))
    repo.git("push", "-q", "origin", "main")
    return {"item": item, "clean": where,
            "kept": {(where, manifest): task_skills, (repo.path, manifest): main_skills},
            "problem": f"Merging main into fix/tidy-readme conflicts in {manifest}.",
            "next": "forge work tidy-readme to merge the default branch and continue this work, then forge close tidy-readme"}


def _antigravity_hooks_conflict(env):
    manifest = ".agents/hooks.json"
    def client_hooks(command):
        return {"client": {"SessionStart": [{"type": "command", "command": command}]}}

    env.commit(env.repo.path, manifest, json.dumps(client_hooks("echo original")))
    task_hooks, main_hooks = client_hooks("echo task"), client_hooks("echo main")
    item, where = env.start_fix({manifest: json.dumps(task_hooks)})
    env.commit(env.repo.path, manifest, json.dumps(main_hooks))
    env.repo.git("push", "-q", "origin", "main")
    return {"item": item, "clean": where,
            "kept": {(where, manifest): task_hooks, (env.repo.path, manifest): main_hooks},
            "problem": f"Merging main into fix/tidy-readme conflicts in {manifest}.",
            "next": "forge work tidy-readme to merge the default branch and continue this work, then forge close tidy-readme"}


def _bad_dismissal(env):
    env.reviews(blocked(finding("P0", "Not done: The readme opens with a greeting")))
    item = env.start_fix()[0]
    env.close(item)
    return {"item": item, "args": ["--dismiss", "1", "--because", "it is fine"],
            "problem": "Each --dismiss needs an open finding number from the item's review and its own "
                       "--because that starts with the file:line proving that finding wrong.",
            "next": 'forge close tidy-readme --dismiss <n> --because "<file:line> <reason>"'}


def _dismissal_of_replaced_finding(env):
    # A dismissal request for the earlier finding leaves the distinct new defect open.
    env.reviews(blocked(finding("P1", "The greeting is missing")),
                blocked(finding("P0", "A different defect")))
    item, where = env.start_fix()
    env.close(item)
    env.commit(where, "app.py", "print('hello again')\n")
    return {"item": item, "args": ["--dismiss", "1", "--because", "app.py:1 it greets here"],
            "problem": "The review left serious findings open: finding 2 (A different defect).",
            "next": 'forge work tidy-readme, or forge close tidy-readme --dismiss <n> '
                    '--because "<file:line> <reason>"'}


def _dismissal_cites_no_such_line(env):
    env.reviews(blocked(finding("P1", "The greeting is missing")))
    item = env.start_fix()[0]  # app.py has one line
    env.close(item)
    return {"item": item, "args": ["--dismiss", "1", "--because", "app.py:3 it greets here"],
            "problem": "app.py:3 is not a line of the reviewed commit, so it can't prove a "
                       "finding wrong.",
            "next": 'forge close tidy-readme --dismiss <n> --because "<file:line> <reason>"'}


def _dismissal_cites_no_such_file(env):
    env.reviews(blocked(finding("P1", "The greeting is missing")))
    item = env.start_fix()[0]
    env.close(item)
    return {"item": item, "args": ["--dismiss", "1", "--because", "greet.py:1 it greets here"],
            "problem": "greet.py:1 is not a line of the reviewed commit, so it can't prove a "
                       "finding wrong.",
            "next": 'forge close tidy-readme --dismiss <n> --because "<file:line> <reason>"'}


def _helper_not_pinned(env):
    helper = os.environ["AUTOREVIEW"]
    (Path(helper).parents[1] / ".upstream-sha").write_text("0" * 40, "utf-8")
    return {"item": env.start_fix()[0],
            "problem": f"The Autoreview helper at {helper} is not the pinned version {PIN} "
                       f"(found: {'0' * 40}).",
            "next": "forge doctor"}


def _task_row_missing(env):
    return {"item": env.start_task("T9")[0],
            "problem": "The story doc of SHOP has no task T9.",
            "next": "forge next"}


GATES = [_review_fails_twice, _review_incomplete_twice, _open_serious_finding, _red_check,
         _timed_out_check, _failed_local_tests,
         _red_check_not_named, _skipped_named_check, _pending_check_not_named, _pending_check,
         _missing_required_check, _github_api_error,
         pytest.param(_unnamed_check_run, marks=pytest.mark.platform),
         pytest.param(_unnamed_commit_status, marks=pytest.mark.platform), _no_checks_named,
         _not_started, _merge_conflict, _antigravity_skills_conflict, _antigravity_hooks_conflict,
         _bad_dismissal, _dismissal_of_replaced_finding,
         _dismissal_cites_no_such_line, _dismissal_cites_no_such_file, _helper_not_pinned,
         _task_row_missing]


@pytest.mark.parametrize("case", GATES, ids=lambda case: case.__name__.strip("_"))
def test_2_gates_check_outcomes(env, case, request):
    if case is _github_api_error:
        request.getfixturevalue("fake_clock")
    want = case(env)
    if want.get("draft"):  # a draft left by an earlier blocked review
        from test_pull_request_body_limit import reject_oversized_bodies
        reject_oversized_bodies(env)
        env.open_pr("", draft=True)
    done = env.close(want["item"], *want.get("args", []))
    for (where, path), manifest in want.get("kept", {}).items():
        assert json.loads(env.repo.git("show", f"HEAD:{path}", cwd=where)) == manifest
    assert done.returncode == 1, done.stdout + done.stderr
    problem, next_line = done.stderr.splitlines()[-2:]
    assert problem == want["problem"]
    if isinstance(want["next"], re.Pattern):
        assert want["next"].fullmatch(next_line), next_line
    else:
        assert next_line == f"Next: {want['next']}"
    if "reviews" in want:  # a failed or incomplete run is retried once, then close stops
        assert len(env.review_calls()) == want["reviews"]
    if "clean" in want:  # the conflicting merge was undone
        assert env.repo.git("status", "--porcelain", cwd=want["clean"]) == ""
    if want.get("draft"):  # not green: still a draft; green on a retry: ready for review
        bodies = submitted_bodies(env)
        verification = pr_section(bodies[-1]["body"], "Verification")
        assert verification.startswith("Review: clean")
        reviews_before_retry = len(env.review_calls())
        assert not env.gh_calls("pr", "ready")
        if want.get("local_tests"):
            assert "Review: running.\n\nLocal tests: running." in pr_section(bodies[0]["body"], "Verification")
            assert "Local tests: failed." in verification
            assert "CI: not run." in verification
            return
        assert f"CI: {want['ci']}." in verification
        env.checks(GREEN)
        retried = env.close(want["item"])
        assert retried.returncode == 0, retried.stdout + retried.stderr
        refreshed = submitted_bodies(env)[-1]["body"]
        refreshed_verification = pr_section(refreshed, "Verification")
        assert "CI: passed." in refreshed_verification
        assert len(env.review_calls()) == reviews_before_retry
        assert env.gh_calls("pr", "ready") == [["pr", "ready", "7"]]
        # gh prints only the JSON fields asked for, so the draft state must be requested.
        listing = env.gh_calls("pr", "list")[-1]
        assert "isDraft" in listing[listing.index("--json") + 1].split(",")


# --- criterion 18: close, for a task and for a fix ----------------------------------------

@pytest.mark.parametrize("kind", ["task", "fix"])
def test_18_close(env, kind):
    env.use_local_tests()
    if kind == "fix":
        config = (env.repo.path / "forge.toml").read_text("utf-8")
        env.commit(env.repo.path, "forge.toml", "task_review_rounds = 1\n" + config)
    # This existing close flow exercises the configured human merge after client sign-off.
    env.commit(env.repo.path, "docs/decisions/0001-client-signoff.md",
               '---\nstatus: accepted\nconfirmed_by: "A Client"\n---\n')
    env.repo.git("push", "-q", "origin", "main")
    toml = env.repo.path / "forge.toml"  # configured review pins override Autoreview defaults
    env.commit(env.repo.path, "forge.toml", toml.read_text("utf-8")
               + '\n[models.review]\nmodel = "gpt-6-astra"\neffort = "high"\n')
    item, where = env.start_task() if kind == "task" else env.start_fix()
    title = "Saving loses the basket" if kind == "task" else "Not done: The readme opens with a greeting"
    branch = "task/SHOP-T1" if kind == "task" else "fix/tidy-readme"
    moved = env.commit(env.repo.path, "NEWS.md", "The shop opens.\n")  # main moves on meanwhile
    env.repo.git("push", "-q", "origin", "main")
    env.reviews(blocked(finding("P1", title),
                        finding("P2", "Simpler: drop the cache → a dict")))

    first = env.close(item)

    # An unrelated main move stays out of the branch; Autoreview still reads its actual head.
    assert first.returncode == 1, first.stdout + first.stderr
    [call] = env.review_calls()
    assert env.repo.git("merge-base", moved, call["head"]) != moved
    options = dict(zip(call["args"][::2], call["args"][1::2]))
    # The old contract passed origin/main, which a clone could resolve to stale local main.
    # The reviewer now gets the exact fetched remote commit.
    assert {name: options[name] for name in ("--mode", "--base", "--engine", "--max-priority")} == {
        "--mode": "branch", "--base": env.repo.git("rev-parse", "origin/main"),
        "--engine": "codex", "--max-priority": "P3"}
    assert options["--model"] == "codex=gpt-6-astra"
    assert options["--thinking"] == "codex=high"
    assert "--json-output" in options
    assert [codex["head"] for codex in env.codex_calls()] == [call["head"]]  # it read that tree
    # The instructions: scope and what's outside it, the Done-when items (only covered ones
    # block), the tests with the test-audit rule, and the Simpler rule with New moving parts.
    prompt = env.prompt()
    if kind == "task":
        scope, rest = prompt.split("outside that scope")
        outside, rest = rest.split("## Done when")
        # The later design guidance can also describe a folder as context only.
        covered, context = rest.split("context only", 1)
        assert "- app.py" in scope and "- other.py" in outside and "app.py" not in outside
        assert "- 1. A shopper can save a basket." in covered and "Not done: <the item>" in covered
        assert "- 2. A saved basket comes back after sign-in." in context
        assert "- tests/test_app.py" in context and "New moving parts: none" in prompt
    else:
        for line in ("Why: Readme greets new readers", "Done when: The readme opens with a greeting",
                     "`Not done: The readme opens with a greeting`"):
            assert line in prompt
    assert "## Test audit" in prompt and "`Simpler: <what to cut> → <what replaces it>`" in prompt
    # A required fix finding gets a repair even when the ordinary limit is one review.
    if kind == "fix":
        assert title in first.stderr and "Ask the human" not in first.stderr
        env.open_pr(body(env.gh_calls("pr", "create")[-1]), draft=True)
        env.commit(where, "app.py", "print('hello again')\n")
        stopped = env.close(item)
        assert stopped.returncode == 1 and "reached the round limit with open findings" in stopped.stderr
        accepted = env.close(item, "--resolve", "accept", "--reason", "Keep this greeting for now")
        assert accepted.returncode == 0, accepted.stdout + accepted.stderr
        accepted = env.close(item)
        assert accepted.returncode == 0, accepted.stdout + accepted.stderr
        [create] = env.gh_calls("pr", "create")
        published = body(env.gh_calls("pr", "edit")[-1])
        # Local tests allow a blocked draft; the clean fix then becomes ready.
        assert "--draft" in create
        assert env.gh_calls("pr", "ready")
        assert "dismissed because Human accepted the remaining finding: Keep this greeting for now" in published
        assert f"Finding 1 (P1): {title} (app.py:1)" in published
        assert "Simpler: drop the cache → a dict" in published
        assert "blocks the merge" not in published
        assert accepted.stdout.splitlines()[-1] == (
            f"Ready: {item} has a clean review and its tests passed on this machine. A human merges its pull request.")
        assert env.repo.git("status", "--porcelain", cwd=where) == ""
        assert env.repo.git("ls-remote", "origin", branch).split()[0] == env.repo.git(
            "rev-parse", "HEAD", cwd=where)
        return
    # A serious finding blocks, so the pull request opens as a draft; the advisory one is listed;
    # the result is committed and pushed.
    [create] = env.gh_calls("pr", "create")
    assert create[2] == "--draft" and not env.gh_calls("pr", "ready")
    assert f"- Finding 1 (P1): {title} (app.py:1): blocks the merge" in body(create)
    assert "- Finding 2 (P2): Simpler: drop the cache → a dict (app.py:1): Gain 2, Work 1, Harm 1" in body(create)
    assert env.repo.git("status", "--porcelain", cwd=where) == ""
    assert env.repo.git("ls-remote", "origin", branch).split()[0] == env.repo.git(
        "rev-parse", "HEAD", cwd=where)
    env.open_pr(body(create), draft=True)

    # Green checks alone don't promote it: the serious finding still blocks, so it stays a draft.
    env.checks(GREEN)
    blocked_again = env.close(item)
    assert blocked_again.returncode == 1 and not env.gh_calls("pr", "ready")

    # A dismissal cites the line that proves the finding wrong; the committed review still covers
    # the head (only state moved it), so no new round runs.
    # Inspect this invocation's checks, without earlier closes satisfying the assertion.
    env.gh.log.write_text("", encoding="utf-8")
    second = env.close(item, "--dismiss", "1", "--because", "app.py:1 the basket is saved here")
    assert second.returncode == 0, second.stderr
    assert len(env.review_calls()) == 1
    assert (f"- Finding 1 (P1): {title} (app.py:1): dismissed because app.py:1 "
            "the basket is saved here") in body(env.gh_calls("pr", "edit")[-1])
    assert second.stdout.splitlines()[-1] == (
        f"Ready: {item} has a clean review and its tests passed on this machine. A human merges its pull request.")
    # Dismissal publishes the reviewed head.
    pushed = env.repo.git("ls-remote", "origin", branch).split()[0]
    assert pushed == env.repo.git("rev-parse", "HEAD", cwd=where)
    published = body(env.gh_calls("pr", "edit")[-1])
    assert published.startswith("<!-- forge:begin -->\n## Summary\n\n")
    assert published.count("<details>") == 1
    assert "<summary>Forge run details</summary>" in published
    assert "## How it went" in published
    assert "waiting for the owner (ongoing)" in published
    assert "Proof list:" in published
    assert "## Dismissed and advisory findings" in published

    # A new commit needs a new round. The old contract dropped every dismissal; now a matching
    # file and title keeps it. A new P0 in normal use stops in round two and returns the PR to a draft.
    env.open_pr(body(env.gh_calls("pr", "edit")[-1]))
    env.reviews(blocked({**finding("P0", "Saving deletes the basket"),
                         "body": "Gain 5, Work 1, Harm 5\nCase: normal use - Saving deletes the basket."},
                        finding("P2", "Simpler: drop the cache → a dict")))
    env.commit(where, "app.py", "print('saved twice')\n")
    third = env.close(item)
    assert third.returncode == 1
    rounds = env.review_calls()
    assert len(rounds) == 2 and rounds[1]["head"] != rounds[0]["head"]
    # Only the repeated advice is settled: it was known below the bar from the earlier round.
    # Exclude the hidden forge:time-record HTML comment, which now carries event dispositions.
    assert [line for line in body(env.gh_calls("pr", "edit")[-1]).splitlines()
            if "dismissed" in line and not line.startswith("<!-- ")] == [
        "- Finding 2 (P2): Simpler: drop the cache → a dict (app.py:1): dismissed because known: "
        "below the bar (live with); Gain 2, Work 1, Harm 1"]
    assert env.gh_calls("pr", "ready") == [["pr", "ready", "7"], ["pr", "ready", "7", "--undo"]]

    # Round two holds the P0 for the owner before another close can publish it.
    assert f"Review round 2 of {item} reached the round limit with open findings, so Forge stopped." in third.stderr
    chosen = env.close(item, "--resolve", "more", "--reason", "Repair the basket loss")
    assert chosen.returncode == 0, chosen.stdout + chosen.stderr

    # A repo that allows no drafts (a private one on GitHub's free plan): the pull request opens,
    # and stays, ready for review, and forge-pr-check still blocks its merge.
    no_drafts = "GraphQL: Draft pull requests are not supported in this repository.\n"
    env.gh.respond("pr", "create", "--draft", stderr=no_drafts, exit=1)
    env.gh.respond("pr", "ready", "7", "--undo", stderr=no_drafts, exit=1)
    env.gh.respond("pr", "list", "--head", stdout="[]")  # no pull request yet
    fourth = env.close(item)
    refused, create = env.gh_calls("pr", "create")[-2:]
    assert refused == [*create[:2], "--draft", *create[2:]]
    env.open_pr(body(create))
    fifth = env.close(item)
    assert env.gh_calls("pr", "ready")[-1] == ["pr", "ready", "7", "--undo"]
    for done in (fourth, fifth):
        assert done.returncode == 1 and (
            "This repo doesn't allow draft pull requests, so the pull request is ready for review; "
            "forge-pr-check still blocks its merge.") in done.stdout.splitlines()
    if kind == "fix":
        _check_compatibility_entry_points()
    # Once the story's last part merges, close names `forge story done`: criterion 42's test.


def _check_compatibility_entry_points():
    """Verify compatibility imports keep their original behavior without optional callbacks."""
    script = f"""
import inspect, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, {json.dumps(str(ROOT / 'src'))})
from forge import backfill, checks, close_remote, merge_review, review, review_screens
from forge.workflows import merge_checks, owner_choices

assert list(inspect.signature(backfill.run).parameters) == ["top"]
assert list(inspect.signature(merge_review.base).parameters) == ["top", "item", "state", "target", "previous"]
assert list(inspect.signature(merge_review.covers).parameters) == ["top", "item", "state", "target", "previous"]
assert list(inspect.signature(review_screens.enabled).parameters) == ["top", "cfg", "head", "files"]
assert list(inspect.signature(close_remote.reconcile).parameters) == ["top", "branch"]
assert list(inspect.signature(close_remote.push_ready).parameters) == ["top", "branch", "reviewed", "wait", "for_screens"]
assert review.blocking_level is merge_review.blocking_level
assert review.before_coding is merge_review.before_coding
assert checks.required is merge_checks.required

with tempfile.TemporaryDirectory() as d:
    top = Path(d)
    fdir = top / ".git" / "forge"
    fdir.mkdir(parents=True)
    (fdir / "backfill-pending").write_text("1", "utf-8")
    (fdir / "start-repair-done").write_text("[1]", "utf-8")
    pr = {{"number": 1, "headRefName": "fix/demo", "body": "", "mergedAt": "2026-12-19T00:00:00Z"}}
    called = []
    with patch.object(backfill.shutil, "which", return_value="/usr/bin/gh"), \\
         patch.object(backfill.repo, "forge_dir", return_value=fdir), \\
         patch.object(backfill.repo, "now", return_value="2026-12-20T00:00:00Z"), \\
         patch.object(backfill.board_facts, "prs", return_value={{"open": [pr], "open_complete": True, "weeks": []}}), \\
         patch.object(backfill.board_facts, "merged_prs", return_value=[]), \\
         patch.object(backfill, "rebuild", return_value=("demo", {{"kind": "fix"}}, {{"steps": []}})), \\
         patch.object(backfill, "seed", return_value="seeded"), \\
         patch.object(backfill, "_past"), \\
         patch.object(backfill.repo, "fetch_tags", return_value=subprocess.CompletedProcess([], 0)), \\
         patch.object(owner_choices, "_refresh_record", side_effect=lambda *a: called.append(a)):
        backfill.run(top)
    assert len(called) == 1 and called[0][1] == "demo" and called[0][3]["body"] == "seeded", called

with patch.object(merge_review, "blocking_level", return_value="P1") as bl:
    assert merge_review.base(Path("."), "demo", {{}}, "origin/main", {{"commit": "a" * 40, "blocking_level": "P0"}}) == ""
    assert bl.called

def fake_mr_run(*args, **kw):
    if args[:3] == ("git", "merge-base", "--is-ancestor"):
        return subprocess.CompletedProcess(args, 0 if args[3] == "a" * 40 else 1, "", "")
    if args[:2] == ("git", "show"):
        return subprocess.CompletedProcess(args, 0, '{{"why":"","done_when":""}}', "")
    raise AssertionError(args)

with patch.object(merge_review.repo, "run", side_effect=fake_mr_run), \\
     patch.object(merge_review.repo, "git", return_value="b" * 40), \\
     patch.object(merge_review.repo, "state_path", return_value=".factory/demo.json"), \\
     patch.object(merge_review, "before_coding", side_effect=["old approach", "new approach"]) as bc:
    assert merge_review.base(Path("."), "demo", {{"why": "", "done_when": ""}}, "origin/main", {{"commit": "a" * 40}}) == ""
    assert bc.call_count == 2

cfg = {{"repo": "client", "test_place": "ci", "checks": ["tests"]}}
with patch.object(review_screens.ui_checks, "screen_change", return_value=True), \\
     patch.object(review_screens.repo, "default_branch", return_value="main"), \\
     patch.object(merge_checks, "required", return_value=[]) as req:
    assert review_screens.enabled(Path("."), cfg, "HEAD", ["src/App.tsx"]) is False
    assert req.called

def fake_git(*args, **kw):
    if args[0] == "for-each-ref":
        return ""
    if args[0] == "push":
        raise subprocess.CalledProcessError(1, args, "", "[rejected] main -> main (non-fast-forward)")
    raise AssertionError(args)

with patch("forge.git.item_records.branch_item", return_value=("demo", {{}})), \\
     patch("forge.runner_claim.active_for", return_value=None), \\
     patch.object(merge_checks, "blocked_in_ci", return_value=False), \\
     patch.object(merge_checks, "push_replay", return_value=False), \\
     patch.object(merge_checks, "reconcile") as rec, \\
     patch.object(checks, "push_after_checks", return_value=True) as pac, \\
     patch.object(checks.repo, "git", side_effect=fake_git):
    assert close_remote.push_ready(Path("."), "fix/demo", wait=False) is True
    assert rec.called and pac.call_args.kwargs == {{"wait": False}}

def fake_conflict_run(*args, **kw):
    if args[:3] == ("git", "ls-remote", "--exit-code"):
        return subprocess.CompletedProcess(args, 0, "abc\\trefs/heads/fix/demo\\n", "")
    if args[:3] == ("git", "merge-base", "--is-ancestor"):
        return subprocess.CompletedProcess(args, 1, "", "")
    if args[:2] == ("git", "merge"):
        return subprocess.CompletedProcess(args, 1, "", "CONFLICT")
    raise AssertionError(args)

with patch("forge.runner_claim.active_for", return_value=None), \\
     patch.object(merge_checks, "replay_file", return_value=Path("/nonexistent-forge-replay")), \\
     patch.object(merge_checks.repo, "run", side_effect=fake_conflict_run), \\
     patch.object(merge_checks.repo, "git", side_effect=lambda *a, **kw: "a.py\\n" if a[0] == "diff" else "tree1"), \\
     patch.object(merge_checks, "branch_item", return_value=("demo", {{}})):
    try:
        close_remote.reconcile(Path("."), "fix/demo")
        raise AssertionError("expected Refused")
    except merge_checks.repo.Refused as exc:
        assert "a.py" in str(exc) and "demo" in str(exc)
"""
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


# --- criterion 19: the functional check -----------------------------------------------------

MISSING_CHECK = finding("P1", "Gate: functional check", "show.py")
HOLLOW_CHECK = {**MISSING_CHECK, "body": "Gain 4, Work 2, Harm 1\nThe check says only 'it works'; nothing was exercised."}
STALE_CHECK = {**MISSING_CHECK, "body": "Gain 4, Work 2, Harm 1\nThe only check is in an older commit's message."}


@pytest.mark.parametrize("task, answer, refused", [
    ("T2", blocked(MISSING_CHECK), True), ("T2", blocked(HOLLOW_CHECK), True),
    ("T2", blocked(STALE_CHECK), True), ("T2", CLEAN, False), ("T1", CLEAN, False),
    ("empty", None, False)],
    ids=["missing", "hollow", "stale", "user-facing-clean", "not-user-facing", "empty-commit"])
def test_19_functional_check(env, task, answer, refused):
    # A user-facing task's review is told to report a missing or hollow functional check as a P1
    # `Gate`; close refuses on that finding and passes once the check is there.
    if task == "empty":
        return _empty_commit_check(env)
    item, where = env.start_task(task, {"show.py": "print('basket')\n"})
    check = "Functional check: signed in as a shopper and saw the saved basket."
    stale = answer == blocked(STALE_CHECK)
    if task == "T2" and (stale or not refused):  # the worker ends its last commit with its check
        env.commit(where, "show.py", "print('saved basket')\n", f"Show the basket\n\n{check}")
    if stale:  # a later commit has none, so the older check no longer counts
        env.commit(where, "show.py", "print('saved basket twice')\n", "Tidy the basket")
    env.reviews(answer)
    done = env.close(item)
    assert ("`Gate: functional check`" in env.prompt()) is (task == "T2")
    if refused:
        assert done.returncode == 1
        assert done.stderr.splitlines()[-2] == (
            "The review left serious findings open: finding 1 (Gate: functional check).")
        assert "None: the worker's last commit message has no `Functional check:`" in env.prompt()
        assert check not in env.prompt() and not env.gh_calls("pr", "create")
    else:
        assert done.returncode == 0, done.stderr
    if task == "T2" and not refused:
        # Forge reads the check from the commit, hands it to the reviewer and copies it into the
        # pull request's Forge block.
        assert check in env.prompt()
        [create] = env.gh_calls("pr", "create")
        assert f"\n{check}\n\n</details>\n<!-- forge:end -->" in body(create)


def _empty_commit_check(env):
    # A hand walkthrough recorded in an empty commit is the branch's functional check, and a
    # changed check is a new review, not the earlier one reused.
    item, where = env.start_task("T2", {"show.py": "print('basket')\n"})
    assert env.close(item).returncode == 0
    assert "None: the worker's last commit message has no `Functional check:`" in env.prompt()
    check = "Functional check: signed in as a shopper and saw the saved basket."
    env.repo.git("commit", "-q", "--allow-empty", "-m", f"Walked it\n\n{check}", cwd=where)
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    assert len(env.review_calls()) == 2 and check in env.prompt()
    assert f"\n{check}\n\n</details>\n<!-- forge:end -->" in body(env.gh_calls("pr", "create")[-1])


# --- criterion 27: the pull request's title and summary ----------------------------------------

@pytest.mark.platform
@pytest.mark.parametrize("kind, title, summary", [
    ("task", "Shoppers can save a basket: Save a basket", "Shoppers can save their basket with one click"),
    ("fix", "Readme greets new readers", "The readme opens with a greeting")])
def test_27_title_and_summary(env, kind, title, summary):
    from test_pull_request_body_limit import reject_oversized_bodies

    changes = {"app.py": "print('saved')\n", "café.py": "message = '雪'\n"}
    item, where = env.start_task(changes=changes) if kind == "task" else env.start_fix(changes)
    reject_oversized_bodies(env)
    env.reviews(CLEAN, blocked(finding("P3", "Simpler (existing): the old loop")))
    assert env.close(item).returncode == 0
    [create] = env.gh_calls("pr", "create")
    assert create[create.index("--title") + 1] == title
    # Close now opens a draft before review, then makes it ready after both gates pass.
    assert "--draft" in create
    assert env.gh_calls("pr", "ready") == [["pr", "ready", "7"]]
    writes = submitted_bodies(env)
    published = next(write["body"] for write in writes if write["operation"] == "create")
    assert published.startswith("<!-- forge:begin -->\n## Summary\n\n")
    assert pr_section(published, "Summary").strip().rstrip(".") == summary
    changes = pr_section(published, "What changed")
    assert "app.py" in changes and "café.py" in changes
    verification = pr_section(published, "Verification")
    assert verification.startswith("Review: clean")
    assert "CI: waiting." in verification
    assert published.index("Why:") > published.index("## Verification")
    assert published.index("Done when:") > published.index("## Verification")
    assert published.count("<details>") == 1
    assert "<summary>Forge run details</summary>" in published
    final = next(write["body"] for write in reversed(writes) if write["operation"] == "edit")
    assert "café.py" in pr_section(final, "What changed")
    assert all("--body-file" in call for call in [create, *env.gh_calls("pr", "edit")])
    assert "Review: clean" in pr_section(final, "Verification")
    assert "CI: passed." in pr_section(final, "Verification")
    assert "waiting for the owner (ongoing)" not in published
    assert "waiting for the owner (ongoing)" in final
    calls_before_refresh = len(env.review_calls())

    # GitHub's editor can return CRLF. Notes must stay on their own sides of the block.
    edited = "Check with Ana before merging.\n\n" + final + "Checked by hand on the staging shop.\n"
    env.open_pr(edited.replace("\n", "\r\n") if kind == "fix" else edited)
    env.commit(where, "app.py", "print('tidied')\n")
    assert env.close(item).returncode == 0
    # Before, only review changes updated the body. CI completion and the ongoing owner wait
    # now refresh How it went too; every refresh must preserve the user's text outside the block.
    edit = env.gh_calls("pr", "edit")[-1]
    assert "--title" not in edit
    begin, end = "<!-- forge:begin -->", "<!-- forge:end -->"
    refreshed = submitted_bodies(env)[-1]["body"]
    assert refreshed.split(begin)[0] == edited.split(begin)[0]
    assert refreshed.split(end)[1] == edited.split(end)[1]
    assert "Simpler (existing): the old loop" in refreshed and refreshed.count(begin) == 1
    assert refreshed.count("<details>") == 1
    assert "<summary>Forge run details</summary>" in refreshed
    assert "## How it went" in refreshed
    assert "CI: passed." in pr_section(refreshed, "Verification")
    assert "waiting for the owner (ongoing)" in refreshed
    assert len(env.review_calls()) == calls_before_refresh + 1
    # This old fixture has no worker-start or earlier review counters to establish ordinals.
    assert len(re.findall(r"^Round unknown:", body(edit), re.M)) == 2

    # Re-publishing the same head refreshes evidence without another model review.
    refresh = env.close(item)
    assert refresh.returncode == 0, refresh.stdout + refresh.stderr
    assert len(env.review_calls()) == calls_before_refresh + 1
