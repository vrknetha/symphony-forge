"""Close and the pull request check agree on documentation proof."""

from test_close import GREEN, env, run  # noqa: F401
from test_done_when_tests import _ci_close, _proof, _start_fix_without_proof

STORY = "FIX-DOCS-ONLY-PROOF"


def test_1_docs_only_fix_proof_matches_at_close_and_pr_check(env):
    # The CI skip coverage checks PR guidance without exercising close when proof is missing.
    # Use the same commit history at both command boundaries, including an empty check result.
    _ci_close(env)
    item, where = _start_fix_without_proof(env, {"README.md": "Hello, readers.\n"})
    env.checks(GREEN + [run("build")])
    base = env.repo.git("rev-parse", "origin/main")
    for detail in (None, "", "I read the README and found the corrected spelling."):
        if detail is not None:
            _proof(env, where, f"- Done when: check: {detail}")
        closed = env.close(item)
        checked = env.repo.forge("hook", "pr-check", "--base", base,
                                 "--head", env.repo.git("rev-parse", "HEAD", cwd=where),
                                 "--branch", "fix/tidy-readme")
        for result in (closed, checked):
            output = result.stdout + result.stderr
            assert result.returncode == (0 if detail else 1), output
            if not detail:
                assert "- Done when: check: <what you checked and found>" in output
