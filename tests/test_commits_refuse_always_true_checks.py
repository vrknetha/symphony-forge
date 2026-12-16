"""Git checks the test changes that are about to be committed."""
import subprocess

import pytest

from test_githooks import hooked, start_fix

pytestmark = pytest.mark.platform
STORY = "FORGE-TESTQUAL-1"


def _stage(folder, path, source):
    file = folder / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(source, encoding="utf-8")
    subprocess.run(["git", "add", "--", path], cwd=folder, check=True)
    return file


def _commit(folder):
    return subprocess.run(["git", "commit", "-qm", "Add test coverage"], cwd=folder,
                          capture_output=True, text=True, encoding="utf-8")


@pytest.mark.parametrize("path, source, line", [
    ("tests/test_check.py", "def test_result():\n    assert True\n", 2),
    ("tests/check [new]/test_check.py", "def test_result(total):\n    assert total == total\n", 2),
    ("tests/test_check.py", "def test_result(self, x):\n    self.assertEqual(x, x)\n", 2),
    ("a.test.ts", "expect(total).toBe(total);\n", 1),
    ("a.spec.ts", "test('page', () => { expect(page).toBe(page); });\n", 1),
    ("apps/api/test/env.e2e-spec.ts", "expect(env).toBe(env);\n", 1),
    ("a.test.mjs", "expect('a (b)').toStrictEqual('a (b)');\n", 1),
    ("tests/test_check.py", """
def test_result(make, service, row):
    assert make() == make()
    assert service.client is service.client
    assert row[0] == row[0]
    assert False
""", None),
    ("a.spec.ts", """
expect(user.name).toBe(user.name);
expect(make()).toEqual(make());
expect(values[0]).toBe(values[0]);
expect('message: assert(true)').toContain('message');
// expect(total).toBe(total);
/*
expect(total).toBe(total);
*/
""", None),
    ("tests/test_old.py", "def test_old():\n    assert True\n    assert result == expected\n", None),
])
def test_3_a_commit_with_an_always_true_check_is_refused(repo, path, source, line):
    if path == "tests/test_old.py":
        repo.write(path, "def test_old():\n    assert True\n")
        repo.git("add", path)
        repo.git("commit", "-qm", "Keep an earlier test")
        repo.git("push", "-q", "origin", "main")
    hooked(repo)
    _, folder = start_fix(repo, "Check the outcome")
    staged = _stage(folder, path, source)
    if line is not None:
        staged.write_text("// unstaged edit\n", encoding="utf-8")
    committed = _commit(folder)
    if line is None:
        assert committed.returncode == 0, committed.stderr
    else:
        assert committed.returncode != 0
        assert (f"{path}:{line}: this check is always true, so the test proves nothing."
                in committed.stderr)
        assert "Assert the outcome the test is for, then commit again." in committed.stderr


def test_4_a_test_with_no_assertion_gets_a_warning(repo):
    hooked(repo)
    _, folder = start_fix(repo, "Check the result")
    path = "tests/test_result.py"
    _stage(folder, path, """\
def test_helper():
    check_result()

def test_raises():
    with pytest.raises(ValueError):
        check_result()

def test_warns():
    with pytest.warns(UserWarning):
        check_result()

def test_mock(mock):
    mock.assert_called_once()
""")
    committed = _commit(folder)
    assert committed.returncode == 0, committed.stderr
    assert [line for line in committed.stderr.splitlines() if "has no assertion" in line] == [
        f"Warning: {path}:1 test_helper has no assertion. Add one, or say in the test "
        "which helper checks the result.",
    ]
