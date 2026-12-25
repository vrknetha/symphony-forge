"""Local forge close surfaces Done-when proof reasons instead of hiding them behind Failed tests."""
from __future__ import annotations

from test_close import env  # noqa: F401 -- pytest fixture

STORY = "fix-close-shows-done-when-proof"


def test_1_local_close_shows_done_when_proof_reason_without_misleading_no_test_names(env):
    # Audit: protects #778 and #779 on the real local `forge close` CLI boundary: when the repo's
    # `test` command exits 0 without running the test named in the newest commit's Proof list,
    # close prints the exact `Done-when proof:` lines (including that only the newest commit's
    # Proof list is read) at the end of its output and omits the misleading
    # "Test names are not available from this test command." line. Closest existing test:
    # tests/test_pr_check_explains_missing_proof.py tests only `forge hook pr-check` (CI mode),
    # never local `forge close` terminal output when the test command passes but proof fails.
    repo = env.repo
    cfg = (repo.path / "forge.toml").read_text("utf-8")
    repo.write("forge.toml", cfg + '\ntest_place = "local"\ntest = "python -c \\"print(\'typecheck ok\')\\""\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-q", "-m", "Run a passing local check without unit tests")
    repo.git("push", "-q", "origin", "main")

    item, where = env.start_fix({
        "src/app.py": "def greet():\n    return 'hello'\n",
        "tests/test_app.py": "def test_greets():\n    assert True\n",
    })
    repo.git("commit", "-q", "--allow-empty", "-m",
             "Record proof\n\nProof list:\n- Done when: `tests/test_app.py::test_greets` (new; closest none)",
             cwd=where)

    closed = repo.forge("close", item, cwd=where)
    output = closed.stdout + closed.stderr
    assert closed.returncode == 1, output
    assert "Done-when proof: tests/test_app.py::test_greets did not run in this test run." in output
    assert "Forge reads only the newest commit's Proof list; repeat the full list there." in output
    assert "Test names are not available from this test command." not in output
    # The Done-when proof explanation must also appear after the review block at the bottom of close.
    after_review = output.split("Review: clean.", 1)[-1]
    assert "Done-when proof: tests/test_app.py::test_greets did not run in this test run." in after_review
