"""The branch check accepts the case title printed by Vitest."""

import pytest

from test_close import GREEN, env, run  # noqa: F401
from test_done_when_tests import _ci_close, _proof, _start_fix_without_proof

STORY = "FIX-FORGE-REJECTS-VALID-DONE-WHEN-PROOF-FOR"


# The missing-proof test covers deleted files, so it cannot catch a valid title
# rejected by a source substring check. Use the real branch check with committed
# files and proof, without a production seam or a fake test result.
@pytest.mark.parametrize(("declaration", "title"), [
    ("test.each([[3, 2]])('%i > %i (greater than)', (a, b) => {\n"
     "  expect(a).toBeGreaterThan(b)\n})", "Greeting > 3 > 2 (greater than)"),
    ("it.each([{ name: 'Ada' }])('greets $name', ({ name }) => {\n"
     "  expect(greet(name)).toBe('Hello, Ada!')\n})", "Greeting > greets Ada"),
    ("it.each`\n  name\n  ${'Ada'}\n`('greets $name', ({ name }) => {\n"
     "  expect(greet(name)).toBe('Hello, Ada!')\n})", "greets Ada"),
], ids=["printf-title", "object-title", "tagged-table-title"])
def test_1_branch_check_accepts_printed_vitest_case_title(env, declaration, title):
    _ci_close(env)
    path = "tests/greeting.test.ts"
    source = (
        "import { describe, expect, it, test } from 'vitest'\n"
        "import { greet } from '../app'\n"
        "describe('Greeting', () => {\n" + declaration + "\n"
        "test('unrelated %s', () => expect(greet('Jo')).toBe('Hello, Jo!'))\n})\n"
    )
    item, where = _start_fix_without_proof(
        env, {"app.ts": "export const greet = (name: string) => 'Hello, ' + name + '!'\n",
              path: source},
        done_when="The printed Vitest title names a case on the branch",
    )
    repo = env.repo
    base = repo.git("rev-parse", "main")
    env.checks(GREEN + [run("build")])

    for case, status in [("unrelated Ada", 1), (title, 0)]:
        name = f"{path}::{case}"
        _proof(env, where, f"- Done when: `{name}` (reuse)")
        if status == 0:
            closed = env.close(item)
            assert closed.returncode == 0, closed.stdout + closed.stderr
        checked = repo.forge("hook", "pr-check", "--base", base, "--head",
                             repo.git("rev-parse", "HEAD", cwd=where), "--branch", "fix/tidy-readme")
        output = checked.stdout + checked.stderr
        assert checked.returncode == status, output
        if status:
            assert f"Done-when proof: {name} is not on this branch." in output
