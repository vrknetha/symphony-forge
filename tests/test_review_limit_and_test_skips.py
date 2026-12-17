"""Keep unproved changes from passing close or the commit hook."""
import pytest

from test_close import CLEAN, STORY_DOC, blocked, env  # noqa: F401  # pytest discovers env here
from test_commits_refuse_always_true_checks import _commit, _stage
from test_githooks import hooked, start_fix
from test_two_round_limit import client, note

STORY = "forge-turns-open-p1-test-findings-into-f"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("upgraded", [False, True], ids=["new", "upgraded"])
def test_1_open_p1_test_findings_need_an_owner_at_the_review_limit(env, upgraded):
    client(env, upgraded)
    finding = note("P1", "Test: The save test passes when saving fails")
    env.reviews(blocked(finding))
    if upgraded:
        item, where = env.start_approved_task(STORY_DOC)
        first = env.close(item)
        assert first.returncode == 1 and finding["title"] in first.stderr
        assert "One more round, split or accept?" not in first.stderr
        env.commit(where, "app.py", "print('save still needs proof')\n")
        env.reviews(blocked(finding))
    else:
        # A standalone fix gets a repair before the owner is asked. A successful repair closes it.
        item, where = env.start_fix()
        first = env.close(item)
        assert first.returncode == 1 and f"Next: forge work {item}" in first.stderr
        env.commit(where, "app.py", "print('save has proof')\n")
        env.reviews(CLEAN)
        repaired = env.close(item)
        assert repaired.returncode == 0 and "Ready:" in repaired.stdout
        return

    stopped = env.close(item)
    assert stopped.returncode == 1, stopped.stdout + stopped.stderr
    assert "One more round, split or accept?" in stopped.stderr
    assert finding["title"] in stopped.stdout and "Ready:" not in stopped.stdout
    accepted = env.close(item, "--resolve", "accept", "--reason", "The owner accepts the missing test")
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr


@pytest.mark.parametrize("path, skipped, documented", [
    ("tests/test_feature.py", "pytest.skip()", 'pytest.skip("Needs the live service")'),
    ("tests/test_feature.py", "pytest.mark.skip()", 'pytest.mark.skip(reason="Service is offline")'),
    ("tests/test_feature.py", 'pytest.mark.skipif(not os.getenv("LIVE"))',
     'pytest.mark.skipif(not os.getenv("LIVE"), reason="Needs the live service")'),
    ("tests/test_feature.py", 'unittest.skipIf(not os.getenv("LIVE"), "")',
     'unittest.skipIf(not os.getenv("LIVE"), "Needs the live service")'),
    ("tests/test_feature.py", "pytest.mark.xfail(reason=' ')", 'pytest.mark.xfail(reason="Known service error")'),
    ("tests/test_feature.py", 'if not os.getenv("LIVE"):\n        return',
     'if not os.getenv("LIVE"):  # reason: needs the live service\n        return'),
    ("feature.spec.ts", "test.skip('saves the basket', () => {});",
     "// reason: needs the live service\ntest.skip('saves the basket', () => {});"),
    ("feature.spec.ts", "test.skipIf(!process.env.LIVE)('saves the basket', () => {});",
     "// reason: needs the live service\ntest.skipIf(!process.env.LIVE)('saves the basket', () => {});"),
    ("feature.spec.ts", "test.skip(\n  !process.env.LIVE\n);",
     "test.skip(\n  !process.env.LIVE,\n  'Needs the live service'\n);"),
    ("feature.spec.ts", "test('saves the basket', () => {\n  if (!process.env.LIVE) return;\n});",
     "test('saves the basket', () => {\n  // reason: needs the live service\n  if (!process.env.LIVE) return;\n});"),
])
def test_2_pre_commit_requires_a_reason_for_new_test_skips(repo, path, skipped, documented):
    hooked(repo)
    _, folder = start_fix(repo, "Check test skip reasons")

    def source(statement):
        if path.endswith(".py"):
            if statement.startswith(("pytest.mark.", "unittest.")):
                return f"@{statement}\ndef test_save():\n    assert save() == 'saved'\n"
            return f"def test_save():\n    {statement}\n    assert save() == 'saved'\n"
        return statement + "\n"

    file = _stage(folder, path, source(skipped))
    file.write_text(source(documented), encoding="utf-8")
    refused = _commit(folder)
    assert refused.returncode != 0, refused.stdout + refused.stderr
    assert path in refused.stderr and "This test skip needs a reason" in refused.stderr

    _stage(folder, path, source(documented))
    committed = _commit(folder)
    assert committed.returncode == 0, committed.stdout + committed.stderr
