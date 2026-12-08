"""The story doc, its cold read, and promotion from a fix (spec criteria 1, 11, 12 and 22).

The helpers here set up stories; test_approval.py and test_next.py use them too.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.platform
# A newline-free asset has identical Git bytes on Windows before sync adds text attributes.
DESIGN_IMAGE = '<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="900"></svg>'
_blob = hashlib.sha1(f'blob {len(DESIGN_IMAGE)}\0'.encode() + DESIGN_IMAGE.encode()).digest()
_tree = b'100644 screen.svg\0' + _blob
DESIGN_TREE = hashlib.sha1(f'tree {len(_tree)}\0'.encode() + _tree).hexdigest()

DOC = """# Shoppers can save a basket

## What changes for you

Shoppers can save a basket and come back to it later.

Design: docs/design/baskets/ (<design tree>)

## Why

People lose their basket when they leave.

## Done when

1. A saved basket is still there after signing out and back in.
2. The basket page says when it was saved.

## Tasks

| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing |
|---|---|---|---|---|---|---|---|
| SAVE | Save baskets | Baskets are stored | 1 | `src/basket.py` | `tests/test_basket.py` | none | no |
| SHOW | Show the saved time | The page shows the time | 2 | `src/page.py` | `tests/test_page.py` | SAVE | yes |

New moving parts: none

## Risks

Risks: none

## Notes
""".replace("<design tree>", DESIGN_TREE)

# A stub reader: it records each call, answers with claude-says.md (or "No findings."), and writes the
# file named in claude-touch, to stand for a reader that changes a file.
READER = """#!{python}
import io, json, os, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
# Plugin maintenance and version queries do not start a cold read.
args = sys.argv[1:]
if args == ["--version"]:
    print("2.1.291 (Claude Code)")
    sys.exit(0)
if args[:1] == ["plugin"]:
    if args == ["plugin", "marketplace", "list", "--json"]:
        print(json.dumps([{{"name": "symphony-forge", "source": "github",
                            "repo": "vrknetha/symphony-forge"}}]))
    elif args == ["plugin", "list", "--json"]:
        print(json.dumps([{{"id": "symphony-forge@symphony-forge", "scope": "user", "enabled": True,
                           "version": "1.2.6"}}]))
    sys.exit(0)
prompt = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8").read()  # UTF-8 whatever the code page
if "--input-format" in sys.argv:
    input_events = [json.loads(line) for line in prompt.splitlines()]
    prompt = next(event["message"]["content"] for event in input_events if event["type"] == "user")
with open(here / "claude-calls.jsonl", "a", encoding="utf-8") as calls:
    calls.write(json.dumps({{"args": sys.argv[1:], "cwd": os.getcwd(), "prompt": prompt}}) + "\\n")
touch = here / "claude-touch"
if touch.exists():
    pathlib.Path(touch.read_text("utf-8")).write_text("changed by the reader\\n", encoding="utf-8")
said = here / "claude-says.md"
text = said.read_text("utf-8") if said.exists() else "No findings.\\n"
if "--output-format" in args:  # like claude: stream-json ends with a result event holding the answer
    text = json.dumps({{"type": "result", "result": text.rstrip("\\n")}}) + "\\n"
sys.stdout.write(text)
"""


# Claude's cold-read models, as a top-level line, so keys added after it stay top-level.
GRILL = 'models.grill.claude = { model = "opus", effort = "high" }\n'


def approved_constitution(repo, where=None):
    """Seed the complete, accepted constitution that ordinary client tests need."""
    top = Path(where) if where is not None else repo.path
    decisions = top / "docs/decisions"
    decisions.mkdir(parents=True, exist_ok=True)
    used = {int(match.group(1)) for path in decisions.glob("[0-9][0-9][0-9][0-9]-*.md")
            if (match := re.match(r"(\d{4})-", path.name))}
    choice_number = 1
    while choice_number in used:
        choice_number += 1
    constitution_number = choice_number + 1
    while constitution_number in used:
        constitution_number += 1
    choice = f"{choice_number:04d}-postgres-storage.md"
    constitution = top / "docs/product/CONSTITUTION.md"
    constitution.parent.mkdir(parents=True, exist_ok=True)
    constitution.write_text(
        "# App constitution\n\n## Defaults\nUse the secure defaults listed in the guide.\n\n"
        "## Architecture choices\n"
        f"- Store app data in Postgres: docs/decisions/{choice}.\n",
        encoding="utf-8")
    (decisions / choice).write_text(
        '---\nstatus: accepted\nconfirmed_by: "Ravi"\n---\n\n'
        "# Store app data in Postgres\n",
        encoding="utf-8")
    (decisions / f"{constitution_number:04d}-app-constitution.md").write_text(
        '---\nstatus: accepted\nconfirmed_by: "Ravi"\n---\n\n'
        "# App constitution\n",
        encoding="utf-8")
    repo.git("add", "docs/product/CONSTITUTION.md", f"docs/decisions/{choice}",
             f"docs/decisions/{constitution_number:04d}-app-constitution.md", cwd=top)
    if repo.git("branch", "--show-current", cwd=top) == "main":
        no_hooks = top.parent / "fixture-no-hooks"
        no_hooks.mkdir(exist_ok=True)
        repo.git("-c", f"core.hooksPath={no_hooks}", "commit", "-q", "-m",
                 "Approve a complete app constitution", cwd=top)
        repo.git("-c", f"core.hooksPath={no_hooks}", "push", "-q", "origin", "main", cwd=top)
    else:
        repo.git("commit", "-q", "-m", "Approve a complete app constitution", cwd=top)


def setup(repo, kind="forge-source", keys=("SHOP",)):
    """forge.toml pinned to this Forge with the grill kind's models, a roadmap with these keys, and
    a stub claude reader."""
    repo.enable_claude_sdk()
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "{kind}"\n{GRILL}')
    repo.write("plans/roadmap.json", json.dumps({"items": [{"key": key} for key in keys]}))
    if kind == "client":
        approved_constitution(repo)
    # These user-facing plans need screens under the new design-first contract.
    repo.write("DESIGN.md", "# App look\n\nUse a clear, quiet design for the basket shop.\n")
    repo.write("docs/design/baskets/screen.svg", DESIGN_IMAGE)
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Set up Forge")
    repo.git("push", "-q", "origin", "main")
    path = repo.bin / "claude"
    path.write_text(READER.format(python=sys.executable), encoding="utf-8")
    path.chmod(0o755)
    if os.name == "nt":
        (repo.bin / "claude.cmd").write_text(f'@"{sys.executable}" "%~dp0claude" %*\n', encoding="utf-8")


def worktree(repo, branch):
    """The folder a branch is checked out in, from git."""
    listing = repo.git("worktree", "list", "--porcelain")
    return Path(re.search(rf"^worktree (.+)\n[^\n]*\nbranch refs/heads/{re.escape(branch)}$",
                          listing, re.M)[1])


def new_story(repo, key, title="Shoppers can save a basket"):
    made = repo.forge("story", "new", key, title)
    assert made.returncode == 0, made.stderr
    path = worktree(repo, f"story/{key}")
    # New reads require the app's look; older approvals keep their original contract.
    if not (path / "DESIGN.md").exists():
        (path / "DESIGN.md").write_text("# App look\n\nUse a clear, quiet design for the basket shop.\n", encoding="utf-8")
        repo.git("add", "DESIGN.md", cwd=path)
        repo.git("commit", "-qm", "Save the app look for new story reads", cwd=path)
    image = path / "docs/design/baskets/screen.svg"
    if not image.exists():
        image.parent.mkdir(parents=True, exist_ok=True)
        image.write_text(DESIGN_IMAGE, encoding="utf-8")
    return path


def prototype_design(repo):
    """Routing tests start after the design approval, now required for prototype UI fixes."""
    repo.write("docs/design/prototype/screen.svg", DESIGN_IMAGE)
    repo.write("PRODUCT.md", "# Basket shop\n\nPeople save baskets and return to them.\n")
    repo.git("add", "docs/design/prototype", "PRODUCT.md")
    tree = repo.git("write-tree")
    digest = repo.git("rev-parse", f"{tree}:docs/design/prototype")
    repo.write("docs/decisions/0001-prototype-design.md",
               f"---\nstatus: accepted\ndesign_tree: {digest}\n---\n# Approved prototype screens\n")


def ready(repo, key, doc=DOC):
    """A story with its doc written and read, with nothing to answer: ready for approval."""
    path = new_story(repo, key)
    (path / "plans" / f"{key}.md").write_text(doc, encoding="utf-8")
    read = repo.forge("read", key)
    assert read.returncode == 0, read.stderr
    return path


def hook(repo, payload):
    return repo.forge("hook", "approval", input=json.dumps(payload))


def claude_plan(claude_payload, text, cwd=None):
    """A successful ExitPlanMode showing this text as the plan."""
    return claude_payload("PostToolUse", "ExitPlanMode", {"plan": text},
                          {"plan": text, "isAgent": False, "filePath": "/plans/plan.md"}, cwd=cwd)


def codex_question(codex_payload, digest, answer="Approve plan", cwd=None):
    """A completed Codex approval question, as the approval contract asks it."""
    qid = f"approve_plan_{digest}"
    options = [{"label": label} for label in ("Approve plan", "Request changes", "Stop")]
    return codex_payload("PostToolUse", "request_user_input",
                         {"questions": [{"id": qid, "header": "Approve plan",
                                         "question": "Approve this plan?", "options": options}]},
                         {"answers": {qid: {"answers": [answer]}}}, cwd=cwd)


def test_1_what_changes_first(repo):
    setup(repo)
    shop = new_story(repo, "SHOP")
    template = (shop / "plans" / "SHOP.md").read_text(encoding="utf-8")
    assert template.startswith("# Shoppers can save a basket\n")
    assert re.findall(r"^## (.+)$", template, re.M)[0] == "What changes for you"

    # forge-pr-check fails a pull request carrying a story doc that breaks the rule.
    if "not built yet" in repo.forge("hook", "pr-check").stderr:
        pytest.skip("forge hook pr-check comes with CLOSE; its story-doc half runs once it lands")
    (shop / "plans" / "SHOP.md").write_text(DOC, encoding="utf-8")
    assert repo.forge("read", "SHOP").returncode == 0  # a passing round commits the doc and notes
    base = repo.git("rev-parse", "main")
    # ponytail: a task state stand-in so CLOSE's pr-check sees a branch Forge started.
    repo.git("checkout", "-q", "-B", "task-base", "story/SHOP")
    repo.write(".factory/stories/SHOP/tasks/SAVE.json",
               '{"branch": "task/SHOP-SAVE", "status": "working", "steps": []}\n')
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Start task SAVE")
    repo.git("checkout", "-q", "main")
    cases = {
        "SHOP.md": (DOC.replace("## What changes for you", "## Summary"),
                    'must start with "What changes for you"'),
        "SHOP.read.md": ("---\nreader: claude (opus)\nread_hash: 0\n---\n1. Too big\n",
                         "Finding 1 in plans/SHOP.read.md has no disposition"),
        "SHOP.md ": (DOC.replace("2. The basket page", "2. The shop page"),
                     "doesn't match its \"What changes for you\" and \"Done when\""),
    }
    for name, (text, problem) in cases.items():
        repo.git("checkout", "-q", "-B", "task/SHOP-SAVE", "task-base")
        repo.write(f"plans/{name.strip()}", text)
        repo.git("commit", "-q", "-am", "A pull request")
        checked = repo.forge("hook", "pr-check", "--base", base, "--head", "HEAD",
                             "--branch", "task/SHOP-SAVE")
        assert checked.returncode != 0 and problem in checked.stdout + checked.stderr
        repo.git("checkout", "-q", "main")


def test_11_story_doc_shape(repo):
    setup(repo)
    # Story creation now adds missing roadmap entries; document validation stays the same.

    shop = new_story(repo, "SHOP")
    malformed = {
        "the ID is used twice": ("| SHOW | Show the saved time", "| SAVE | Show the saved time",
                                 "Tasks row SAVE: the ID is used twice"),
        "an unknown After": ("| SAVE | yes |", "| MISSING | yes |",
                             "Tasks row SHOW: After MISSING is not a task in this table"),
        "a cycle": ("`tests/test_basket.py` | none |", "`tests/test_basket.py` | SHOW |",
                    "Tasks row SAVE: its After list makes a cycle (SAVE -> SHOW -> SAVE)"),
        "a Covers number": ("| 2 | `src/page.py`", "| 7 | `src/page.py`",
                            "Tasks row SHOW: Covers 7 is not a Done-when item"),
        "an empty Scope": ("`src/page.py`", "", "Tasks row SHOW: Scope is empty"),
        "no Risks": ("## Risks\n\nRisks: none\n", "", 'it has no "Risks" section'),
    }
    for old, new, problem in malformed.values():
        assert old in DOC
        (shop / "plans" / "SHOP.md").write_text(DOC.replace(old, new), encoding="utf-8")
        read = repo.forge("read", "SHOP")
        assert read.returncode == 1
        assert read.stderr == (f"plans/SHOP.md is malformed: {problem}.\n"
                               "Next: edit plans/SHOP.md, then run forge next\n")
    assert not (repo.bin / "claude-calls.jsonl").exists(), "a malformed doc was read"


def test_12_cold_read(repo, claude_payload, monkeypatch):
    monkeypatch.setenv("FORGE_NOW", "2026-09-25T10:00:00+00:00")
    setup(repo)
    shop = new_story(repo, "SHOP")
    doc, notes = shop / "plans" / "SHOP.md", shop / "plans" / "SHOP.read.md"
    doc.write_text(DOC, encoding="utf-8")

    def approve(text):
        return hook(repo, claude_plan(claude_payload, text))

    refused = approve(DOC)
    assert refused.returncode == 1
    assert refused.stderr == "plans/SHOP.md has no cold read.\nNext: forge read SHOP\n"

    # A read during which any file changed is discarded.
    (repo.bin / "claude-touch").write_text("scratch.txt", encoding="utf-8")
    discarded = repo.forge("read", "SHOP")
    assert discarded.returncode == 1
    assert discarded.stderr == ("A file changed during the cold read of plans/SHOP.md, so the read "
                                "was discarded.\nNext: git status, then forge read SHOP\n")
    # Discarded findings remain unaccepted, while the chat binding survives the retry.
    assert "read_hash:\n" in notes.read_text("utf-8")
    assert "## Round " not in notes.read_text("utf-8")
    (repo.bin / "claude-touch").unlink()
    (shop / "scratch.txt").unlink()

    # The read runs read-only in the story's worktree and records who, when and the doc's hash.
    (repo.bin / "claude-says.md").write_text("1. Saving needs sign-in first.\n   Cut or defer: the "
                                             "saved time.\n", encoding="utf-8")
    assert repo.forge("read", "SHOP").returncode == 0
    call = json.loads((repo.bin / "claude-calls.jsonl").read_text("utf-8").splitlines()[-1])
    assert call["options"]["permission_mode"] == "plan"
    assert Path(call["cwd"]).resolve() == shop.resolve()
    assert "Shoppers can save a basket and come back" in call["prompt"]
    read_hash = repo.git("hash-object", "plans/SHOP.md", cwd=shop)
    written = notes.read_text("utf-8")
    for fact in ("reader: claude (opus)", "read_at: 2026-09-25T10:00:00+00:00",
                 f"read_hash: {read_hash}", "1. Saving needs sign-in first."):
        assert fact in written
    # The old contract allowed one read. FORGE-READLOOP-1 reads again in rounds, but only once
    # every finding has a disposition.
    again = repo.forge("read", "SHOP")
    assert again.returncode == 1
    assert again.stderr == ("Finding 1 in plans/SHOP.read.md has no disposition: cut, defer, or "
                            "keep with a reason.\nNext: edit plans/SHOP.read.md, then forge next\n")

    # A finding with no disposition blocks approval.
    refused = approve(DOC)
    assert refused.stderr == ("Finding 1 in plans/SHOP.read.md has no disposition: cut, defer, or "
                              "keep with a reason.\nNext: edit plans/SHOP.read.md, then forge next\n")
    notes.write_text(written + "   Disposition: keep because shoppers asked for it\n", encoding="utf-8")

    # The old contract recorded one amendment with --amended and approved on it. FORGE-READLOOP-1
    # removes that: a round with findings blocks approval, and so does a doc changed after the
    # round that passed.
    refused = approve(DOC)
    assert refused.stderr == ("Round 1 of the cold read of plans/SHOP.md hasn't passed, so it needs "
                              "another round.\nNext: forge read SHOP\n")
    amended = DOC.replace("People lose", "Shoppers lose")
    doc.write_text(amended, encoding="utf-8")
    (repo.bin / "claude-says.md").unlink()  # the next round finds nothing
    assert repo.forge("read", "SHOP").returncode == 0
    doc.write_text(amended + "More notes.\n", encoding="utf-8")
    refused = approve(amended)
    assert refused.stderr == ("plans/SHOP.md changed after its last round of cold read.\n"
                              "Next: forge read SHOP\n")
    doc.write_text(amended, encoding="utf-8")
    recorded = approve(amended)
    assert recorded.returncode == 0, recorded.stderr

    # A spec gets the same read, never on the default branch.
    repo.write("docs/specs/saved-baskets.md", "# Saved baskets\n\n## Why\n\nBaskets get lost.\n")
    refused = repo.forge("read", "saved-baskets")
    assert refused.returncode == 1 and refused.stderr.startswith("Forge changes nothing on main")
    (shop / "docs" / "specs").mkdir(parents=True)
    (shop / "docs" / "specs" / "saved-baskets.md").write_text("# Saved baskets\n", encoding="utf-8")
    assert repo.forge("read", "saved-baskets", cwd=shop).returncode == 0
    assert "read_hash: " in (shop / "docs" / "specs" / "saved-baskets.read.md").read_text("utf-8")


def test_22_promote(repo, claude_payload):
    # The narrowed goal flow is for new stories; promotion keeps an existing roadmap entry.
    setup(repo, keys=("SHOP", "BASKET"))
    started = repo.forge("fix", "start", "Shoppers lose their basket when they leave",
                         "--done", "A basket survives signing out", "--slug", "keep-baskets")
    assert started.returncode == 0, started.stdout + started.stderr
    fix = worktree(repo, "fix/keep-baskets")
    question = claude_payload("PostToolUse", "AskUserQuestion", {"questions": [{"question": "Keep it?"}]},
                              {"answers": {"Keep it?": "Yes"}}, cwd=fix)
    assert hook(repo, question).returncode == 0
    (fix / "basket.py").write_text("SAVED = True\n", encoding="utf-8")
    repo.git("add", "-A", cwd=fix)
    repo.git("commit", "-q", "-m", "Keep baskets", cwd=fix)
    fixed = repo.git("rev-parse", "HEAD", cwd=fix)

    missing = repo.forge("story", "new", "BASKET", "--from-fix", "no-such-fix")
    assert missing.returncode == 1
    assert missing.stderr == "There is no fix named no-such-fix in a worktree here.\nNext: forge next\n"

    promoted = repo.forge("story", "new", "BASKET", "--from-fix", "keep-baskets")
    assert promoted.returncode == 0, promoted.stderr
    assert subprocess.run(["git", "merge-base", "--is-ancestor", fixed, "task/BASKET-SPEC"],
                          cwd=repo.path).returncode == 0
    assert repo.git("branch", "--list", "fix/keep-baskets") == ""
    # A replay after promotion still belongs to the same item history.
    assert hook(repo, question).returncode == 0
    state = fix / ".factory/stories/BASKET/tasks/SPEC.json"
    assert json.loads(state.read_text("utf-8"))["human_touches"] == 1
    assert json.loads(repo.git("show", "story/BASKET:.factory/stories/BASKET/story.json"))["human_touches"] == 0
    doc = repo.git("show", "story/BASKET:plans/BASKET.md")
    assert "## Why\n\nShoppers lose their basket when they leave\n" in doc
    row = next(line for line in doc.splitlines() if line.startswith("| SPEC |"))
    assert "`basket.py`" in row and ".factory" not in row  # its Scope is what the fix changed
    roadmap = json.loads(repo.git("show", "story/BASKET:plans/roadmap.json"))
    assert [item["key"] for item in roadmap["items"]] == ["SHOP", "BASKET"]
    read = repo.forge("read", "BASKET")  # the promoted story's doc is well formed
    assert read.returncode == 0, read.stderr
