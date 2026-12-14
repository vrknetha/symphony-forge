"""Mechanical docs-only and release-notes review checks without calling a model.

Test-audit answers:
1. These command-level tests protect mechanical docs-only and release-notes review eligibility,
   reviewer authorization without an installed reviewer, release-note cut-check refusal,
   required-test retention, trusted pr-check validation, and merge-time staleness rejection.
2. Regressions include launching a model reviewer on eligible docs or release-notes edits,
   bypassing model review on new/mixed/generated/known-issue/previously-blocked changes,
   skipping required tests, accepting a forged docs-only receipt on a mixed patch, or merging
   or publishing an updated receipt after a base move invalidates eligibility.
3. Closest existing test: tests/test_reviewchoice_skip.py (human --no-review skips) and
   tests/test_release_notes.py::test_1_the_release_tag_push_needs_notes_that_cover_the_shipped_files.
   Neither covers automatic mechanical docs-only / release-notes review across close, pr-check,
   and merge. This file owns that command contract using a single parametrized test.
4. All cases run Forge's real CLI commands (close, hook pr-check, merge) with existing stubs;
   no production test seam is needed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from test_close import CLEAN, GREEN, blocked, env, finding  # noqa: F401 -- pytest fixture import
from test_land import _agent

STORY = "FORGE-AGENTEFF-1"
pytestmark = pytest.mark.platform

V1_2_58_BASE = """\
# Forge v1.2.58

## What changes for client repos

- Use the configured Linux machine for reviews and for builds with Codex, Claude Code and Antigravity.
- Use the normal change test command in the Forge repo. Forge selects tests by the functions the change affects.
- Use the TypeScript starter's loading hook for loading state. It now passes lint.
"""

V1_2_58_ADDED_BULLETS = """\
- Stop a worker as usual. The worker's Git status checks no longer block Forge from recording the stop in Git.
- Run the normal change test command after a merge from the default branch. In CI test mode, Forge keeps Python tests that the merge adds or changes.
- Use Forge to generate TypeScript feature tests. The generated API and MCP tests now pass lint.
"""


def _pr_check(env, base: str, head: str, branch: str):
    return env.repo.forge("hook", "pr-check", "--base", base, "--head", head, "--branch", branch)


def _setup_release_notes(env) -> None:
    env.commit(env.repo.path, "pyproject.toml", "[tool.hatch.build.targets.wheel.force-include]\n")
    env.commit(env.repo.path, "src/forge/release_notes.py",
               'from pathlib import Path\nNOTES = Path(__file__).parent / "release-notes"\n'
               'def list_notes():\n    return list(NOTES.iterdir())\n')
    env.commit(env.repo.path, "tests/test_release_" + "version.py",
               'from pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n'
               'def check():\n    return list((ROOT / "src/forge/release-notes").glob("v*.md"))\n')
    env.commit(env.repo.path, "src/forge/release-notes/v1.2.58.md", V1_2_58_BASE)
    env.repo.git("push", "-q", "origin", "main")


@pytest.mark.parametrize("case", [
    "release_notes_replay",
    "release_notes_known_issue",
    "release_notes_code_consumer",
    "release_notes_failed_cut_check",
    "eligible_docs_no_reviewer",
    "directory_glob_consumer",
    "new_markdown",
    "mixed_code",
    "generated_markdown",
    "prior_block",
    "failed_required_test",
    "pr_check_mixed_forged",
    "unlabelled_mechanical_rejected",
    "stale_base_pr_check_and_merge",
])
def test_2_mechanical_docs_and_release_notes_review(env, monkeypatch, case):
    env.checks(GREEN)

    if case == "release_notes_replay":
        _setup_release_notes(env)
        item, where = env.start_fix(
            {"src/forge/release-notes/v1.2.58.md": V1_2_58_BASE + V1_2_58_ADDED_BULLETS},
            slug="the-v1-2-58-release-notes-miss-the-main",
        )
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert env.review_calls() == []
        state = json.loads((where / ".factory" / "fixes" / f"{item}.json").read_text("utf-8"))
        assert state["review"]["mechanical"] is True
        assert state["review"]["mechanical_reason"] == "docs-only"
        checked = _pr_check(env, env.repo.git("rev-parse", "origin/main"),
                            env.repo.git("rev-parse", "HEAD", cwd=where), f"fix/{item}")
        assert checked.returncode == 0, checked.stdout + checked.stderr
        return

    if case == "release_notes_known_issue":
        _setup_release_notes(env)
        known = (V1_2_58_BASE + "\n## Known issues\n\n"
                 "- **Example issue.** Symptom. Workaround: retry.\n")
        item, _ = env.start_fix({"src/forge/release-notes/v1.2.58.md": known})
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert len(env.review_calls()) == 1
        return

    if case == "release_notes_code_consumer":
        _setup_release_notes(env)
        env.commit(env.repo.path, "scripts/read_notes.py",
                   'from pathlib import Path\n'
                   'TEXT = Path("src/forge/release-notes/v1.2.58.md").read_text()\n')
        env.repo.git("push", "-q", "origin", "main")
        item, _ = env.start_fix(
            {"src/forge/release-notes/v1.2.58.md": V1_2_58_BASE + V1_2_58_ADDED_BULLETS},
        )
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert len(env.review_calls()) == 1
        return

    if case == "release_notes_failed_cut_check":
        _setup_release_notes(env)
        item, where = env.start_fix(
            {"src/forge/release-notes/v1.2.58.md": V1_2_58_BASE + V1_2_58_ADDED_BULLETS},
        )
        # Advance main with a shipped file change, then merge it so the cut check fails.
        env.commit(env.repo.path, "src/forge/app.py", "x = 1\n", "Change shipped Forge file")
        env.repo.git("push", "-q", "origin", "main")
        env.repo.git("fetch", "-q", "origin", cwd=where)
        env.repo.git("merge", "-q", "--no-edit", "origin/main", cwd=where)
        refused = env.close(item)
        assert refused.returncode != 0
        assert "Shipped Forge files changed after the notes of v1.2.58" in refused.stderr
        assert env.review_calls() == []
        return

    if case == "eligible_docs_no_reviewer":
        env.commit(env.repo.path, "docs/start.md", "# Start\n\nOld text.\n")
        env.commit(env.repo.path, "forge.toml",
                   (env.repo.path / "forge.toml").read_text("utf-8") + 'tools = "codex"\n')
        env.repo.git("push", "-q", "origin", "main")
        for name in ("codex", "codex.cmd", "claude", "claude.cmd"):
            (env.repo.bin / name).unlink(missing_ok=True)
        monkeypatch.setenv("CODEX_BIN", "codex-is-not-installed")
        item, where = env.start_fix({"docs/start.md": "# Start\n\nUpdated text.\n"})
        state_file = where / ".factory" / "fixes" / f"{item}.json"
        saved = json.loads(state_file.read_text("utf-8"))
        saved["worker"] = "claude"
        env.commit(where, f".factory/fixes/{item}.json", json.dumps(saved), "Record worker")
        # Explicit --reviewer matching the builder still refuses via reviewer authorization.
        forbidden = env.close(item, "--reviewer", "claude")
        assert forbidden.returncode != 0
        assert "Claude Code built" in forbidden.stderr
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert env.review_calls() == []
        state = json.loads(state_file.read_text("utf-8"))
        assert state["review"]["mechanical"] is True
        assert state["review"]["mechanical_reason"] == "docs-only"
        checked = _pr_check(env, env.repo.git("rev-parse", "origin/main"),
                            env.repo.git("rev-parse", "HEAD", cwd=where), f"fix/{item}")
        assert checked.returncode == 0, checked.stdout + checked.stderr
        return

    if case == "directory_glob_consumer":
        env.commit(env.repo.path, "docs/start.md", "# Start\n\nOld text.\n")
        env.commit(env.repo.path, "scripts/validate_docs.py",
                   'from pathlib import Path\n'
                   'PAGES = list(Path("docs").glob("*.md"))\n')
        env.repo.git("push", "-q", "origin", "main")
        item, _ = env.start_fix({"docs/start.md": "# Start\n\nUpdated text.\n"})
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert len(env.review_calls()) == 1
        return

    if case == "new_markdown":
        item, _ = env.start_fix({"docs/brand-new.md": "# New guide\n"})
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert len(env.review_calls()) == 1
        return

    if case == "mixed_code":
        env.commit(env.repo.path, "docs/start.md", "# Start\n\nOld text.\n")
        env.commit(env.repo.path, "app.py", "x = 0\n")
        env.repo.git("push", "-q", "origin", "main")
        item, _ = env.start_fix({"docs/start.md": "# Start\n\nUpdated.\n", "app.py": "x = 1\n"})
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert len(env.review_calls()) == 1
        return

    if case == "generated_markdown":
        env.commit(env.repo.path, ".gitattributes", "docs/generated.md linguist-generated\n")
        env.commit(env.repo.path, "docs/generated.md", "# Generated\n\nOld.\n")
        env.repo.git("push", "-q", "origin", "main")
        item, _ = env.start_fix({"docs/generated.md": "# Generated\n\nEdited by hand.\n"})
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert len(env.review_calls()) == 1
        return

    if case == "prior_block":
        env.use_local_tests()
        env.commit(env.repo.path, "docs/start.md", "# Start\n\nOld.\n")
        env.repo.git("push", "-q", "origin", "main")
        env.reviews(blocked(finding("P0", "Broken link", file="docs/start.md", line=1)), CLEAN)
        item, where = env.start_fix({"docs/start.md": "# Start\n\nNew.\n", "app.py": "x = 1\n"})
        first = env.close(item)
        assert first.returncode != 0
        assert len(env.review_calls()) == 1
        # Even after reverting app.py so only docs/start.md differs, prior block requires model review.
        env.repo.git("rm", "-q", "app.py", cwd=where)
        env.repo.git("commit", "-qm", "Keep only docs edit", cwd=where)
        second = env.close(item)
        assert second.returncode == 0, second.stdout + second.stderr
        assert len(env.review_calls()) == 2
        return

    if case == "failed_required_test":
        env.commit(env.repo.path, "docs/start.md", "# Start\n\nOld.\n")
        env.commit(env.repo.path, ".forge/always-tests.txt", "tests/test_required.py\n")
        fail_script = env.tmp / "fail_test.py"
        fail_script.write_text("import sys\nprint('required test failed')\nsys.exit(1)\n", encoding="utf-8")
        toml = (env.repo.path / "forge.toml").read_text("utf-8")
        cmd = f'"{Path(sys.executable).as_posix()}" "{fail_script.as_posix()}"'
        env.commit(env.repo.path, "forge.toml",
                   'test_place = "local"\ntest = ' + json.dumps(cmd) + "\n" + toml)
        env.repo.git("push", "-q", "origin", "main")
        item, _ = env.start_fix({"docs/start.md": "# Start\n\nUpdated.\n"})
        failed = env.close(item)
        assert failed.returncode != 0
        assert "failed on this machine" in failed.stderr
        assert env.review_calls() == []
        return

    if case == "pr_check_mixed_forged":
        env.commit(env.repo.path, "docs/start.md", "# Start\n\nOld.\n")
        env.commit(env.repo.path, "app.py", "x = 0\n")
        env.repo.git("push", "-q", "origin", "main")
        item, where = env.start_fix({"docs/start.md": "# Start\n\nUpdated.\n"})
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        state_file = where / ".factory" / "fixes" / f"{item}.json"
        original_review = json.loads(state_file.read_text("utf-8"))["review"]
        assert original_review["mechanical_reason"] == "docs-only"
        # Modify existing app.py in place so addition checks cannot mask the mixed-patch rule.
        env.commit(where, "app.py", "x = 1\n", "Modify code")
        closed2 = env.close(item)
        assert closed2.returncode == 0, closed2.stdout + closed2.stderr
        saved = json.loads(state_file.read_text("utf-8"))
        saved["review"]["mechanical"] = True
        saved["review"]["mechanical_reason"] = "docs-only"
        env.commit(where, f".factory/fixes/{item}.json", json.dumps(saved), "Forge docs-only receipt")
        refused = _pr_check(env, env.repo.git("rev-parse", "origin/main"),
                            env.repo.git("rev-parse", "HEAD", cwd=where), f"fix/{item}")
        assert refused.returncode != 0
        assert "marked docs-only" in refused.stderr
        return

    if case == "unlabelled_mechanical_rejected":
        _agent(env)
        env.commit(env.repo.path, "docs/start.md", "# Start\n\nOld.\n")
        env.repo.git("push", "-q", "origin", "main")
        item, where = env.start_fix({"docs/start.md": "# Start\n\nUpdated.\n"})
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert env.review_calls() == []
        # Strip BOTH mechanical and mechanical_reason while keeping the same fingerprint.
        state_file = where / ".factory" / "fixes" / f"{item}.json"
        saved = json.loads(state_file.read_text("utf-8"))
        saved["review"].pop("mechanical")
        saved["review"].pop("mechanical_reason")
        head = env.commit(where, f".factory/fixes/{item}.json", json.dumps(saved),
                          "Strip both mechanical markers")
        ready_path = env.repo.path / ".git" / "forge" / "ready" / f"{item}.json"
        receipt = json.loads(ready_path.read_text("utf-8"))
        receipt["commit"] = head
        ready_path.write_text(json.dumps(receipt) + "\n", encoding="utf-8")
        receipt_before = ready_path.read_text("utf-8")
        env.commit(env.repo.path, ".gitattributes", "docs/start.md linguist-generated\n")
        env.repo.git("push", "-q", "origin", "main")
        new_base = env.repo.git("rev-parse", "origin/main")
        pr_refused = _pr_check(env, new_base, head, f"fix/{item}")
        assert pr_refused.returncode != 0
        assert "no model review record or eligible mechanical exception" in pr_refused.stderr
        env.gh.respond("pr", "view", f"fix/{item}", stdout=json.dumps({
            "number": 7, "state": "OPEN", "baseRefName": "main",
            "headRefName": f"fix/{item}", "headRefOid": head,
            "title": "Fix docs", "isDraft": False, "body": "",
        }))
        env.gh.respond("api", "graphql", stdout=json.dumps({"data": {"repository": {"mergeQueue": None}}}))
        merged = env.repo.forge("merge", item)
        assert merged.returncode != 0
        assert "forge close" in merged.stderr
        assert ready_path.read_text("utf-8") == receipt_before
        assert env.gh_calls("pr", "merge") == []
        # Even spoofing family and blocking_level on the same mechanical receipt is rejected by history.
        spoofed = json.loads(state_file.read_text("utf-8"))
        spoofed["review"]["family"] = "codex"
        spoofed["review"]["blocking_level"] = "P1"
        spoof_head = env.commit(where, f".factory/fixes/{item}.json", json.dumps(spoofed),
                                "Spoof model fields on mechanical receipt")
        spoof_refused = _pr_check(env, new_base, spoof_head, f"fix/{item}")
        assert spoof_refused.returncode != 0
        assert "no model review record or eligible mechanical exception" in spoof_refused.stderr
        # close also refuses to reuse the unlabelled receipt and runs a real model review.
        reclosed = env.close(item)
        assert reclosed.returncode == 0, reclosed.stdout + reclosed.stderr
        assert len(env.review_calls()) == 1
        final_head = env.repo.git("rev-parse", "HEAD", cwd=where)
        final_check = _pr_check(env, new_base, final_head, f"fix/{item}")
        assert final_check.returncode == 0, final_check.stdout + final_check.stderr
        return

    if case == "stale_base_pr_check_and_merge":
        _agent(env)
        env.commit(env.repo.path, "docs/start.md", "# Start\n\nOld.\n")
        env.repo.git("push", "-q", "origin", "main")
        item, where = env.start_fix({"docs/start.md": "# Start\n\nUpdated.\n"})
        closed = env.close(item)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert env.review_calls() == []
        head = env.repo.git("rev-parse", "HEAD", cwd=where)
        ready_path = env.repo.path / ".git" / "forge" / "ready" / f"{item}.json"
        receipt_before = ready_path.read_text("utf-8")
        # Move origin/main so docs/start.md becomes generated.
        env.commit(env.repo.path, ".gitattributes", "docs/start.md linguist-generated\n")
        env.repo.git("push", "-q", "origin", "main")
        new_base = env.repo.git("rev-parse", "origin/main")
        pr_refused = _pr_check(env, new_base, head, f"fix/{item}")
        assert pr_refused.returncode != 0
        assert "generated files" in pr_refused.stderr
        env.gh.respond("pr", "view", f"fix/{item}", stdout=json.dumps({
            "number": 7, "state": "OPEN", "baseRefName": "main",
            "headRefName": f"fix/{item}", "headRefOid": head,
            "title": "Fix docs", "isDraft": False, "body": "",
        }))
        env.gh.respond("api", "graphql", stdout=json.dumps({"data": {"repository": {"mergeQueue": None}}}))
        merged = env.repo.forge("merge", item)
        assert merged.returncode != 0
        assert "forge close" in merged.stderr
        assert ready_path.read_text("utf-8") == receipt_before
        assert env.gh_calls("pr", "merge") == []
        return

    raise AssertionError(f"Unhandled case {case}")
