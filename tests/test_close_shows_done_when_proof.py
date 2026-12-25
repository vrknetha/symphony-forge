"""Local forge close surfaces Done-when proof and rendered-check reasons before Failed tests."""
from __future__ import annotations

from test_close import env  # noqa: F401 -- pytest fixture

STORY = "fix-close-shows-done-when-proof"


def test_1_local_close_shows_done_when_proof_and_rendered_reasons_before_failed_tests(env, monkeypatch):
    # Audit: protects #778 and #779 on the real local `forge close` CLI boundary:
    # 1. When the test command exits 0 without running the named proof test, close prints the
    #    exact `Done-when proof:` lines (including that only the newest commit's Proof list is
    #    read) BEFORE `Failed tests:` and `Full test log:`, omitting the misleading
    #    "Test names are not available from this test command." line.
    # 2. When the test command exits non-zero with a `Rendered problem:` line, close prints the
    #    rendered-check diagnostic BEFORE `Failed tests:` at the end of its output.
    # Closest existing test: tests/test_pr_check_explains_missing_proof.py tests only CI
    # `forge hook pr-check`, never local `forge close` terminal output ordering or rendered-check
    # surfacing before `Failed tests:`.
    repo = env.repo
    repo.write(
        "check.py",
        "import os, sys\n"
        "if os.environ.get('CHECK_MODE') == 'rendered':\n"
        "    print('Rendered problem: nav overlaps hero')\n"
        "    sys.exit(1)\n"
        "print('typecheck ok')\n",
    )
    cfg = (repo.path / "forge.toml").read_text("utf-8")
    repo.write("forge.toml", cfg + '\ntest_place = "local"\ntest = "python check.py"\n')
    repo.git("add", "check.py", "forge.toml")
    repo.git("commit", "-q", "-m", "Add local check script")
    repo.git("push", "-q", "origin", "main")

    item, where = env.start_fix({
        "src/app.py": "def greet():\n    return 'hello'\n",
        "tests/test_app.py": "def test_greets():\n    assert True\n",
    })
    repo.git("commit", "-q", "--allow-empty", "-m",
             "Record proof\n\nProof list:\n- Done when: `tests/test_app.py::test_greets` (new; closest none)",
             cwd=where)

    with monkeypatch.context() as ctx:
        ctx.setenv("CHECK_MODE", "proof")
        closed = repo.forge("close", item, cwd=where)
    output = closed.stdout + closed.stderr
    assert closed.returncode == 1, output
    assert "Review: clean." in output, output
    after_review = output.split("Review: clean.", 1)[1]
    proof_line = "Done-when proof: tests/test_app.py::test_greets did not run in this test run."
    assert proof_line in after_review, after_review
    assert "Forge reads only the newest commit's Proof list; repeat the full list there." in after_review
    assert "Failed tests:\nFull test log:" in after_review, after_review
    assert after_review.index(proof_line) < after_review.index("Failed tests:"), after_review
    assert "Test names are not available from this test command." not in output

    # Also verify a rendered-check failure appears before Failed tests at the end of local close.
    with monkeypatch.context() as ctx:
        ctx.setenv("CHECK_MODE", "rendered")
        rendered = repo.forge("close", item, cwd=where)
    rendered_out = rendered.stdout + rendered.stderr
    assert rendered.returncode == 1, rendered_out
    assert "Review: clean." in rendered_out, rendered_out
    rendered_after = rendered_out.split("Review: clean.", 1)[1]
    rendered_line = "Rendered problem: nav overlaps hero"
    assert rendered_line in rendered_after, rendered_after
    assert "Failed tests:" in rendered_after, rendered_after
    assert rendered_after.index(rendered_line) < rendered_after.index("Failed tests:"), rendered_after
