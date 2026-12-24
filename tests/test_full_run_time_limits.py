"""Full runs omit the hardcoded timeout while pull request tests keep sixty minutes.

Test-audit gate:
1. Protect the generated Actions job limits through real init and sync commands.
2. Hardcoding a 60-minute timeout on full-suite cuts off long full test suites.
3. Extends the existing client init/sync full-run timeout owner; old contract
   required timeout-minutes: 60 on full-suite, new contract omits timeout-minutes
   on full-suite while keeping 60 minutes on pull request tests.
4. Reuse client fixtures and inspect the workflow GitHub consumes. No new seam.
"""
import pytest

from test_groups_pytest import _adopted_client, _new_client, _settings
from test_testplace_workflow import _jobs

STORY = "FIX-THE-GROUPED-FULL-RUN-USES-THE-PULL-REQUE"


@pytest.mark.parametrize("adopted", [False], ids=["new"])
def test_1_full_runs_have_no_sixty_minute_cap_and_pr_tests_keep_sixty(repo, gh, tmp_path, adopted):
    client = (_adopted_client(repo, tmp_path, "budget-client") if adopted else
              _new_client(repo, gh, tmp_path, "budget-client"))
    if not adopted:
        initial = _jobs((client / ".github/workflows/forge.yml").read_text(encoding="utf-8"))
        assert "timeout-minutes:" not in initial["full-suite"]
        assert "    timeout-minutes: 60\n" in initial["tests"]
        repo.git("checkout", "-qb", "fix/full-run-budget", cwd=client)
    _settings(client, test="python -m pytest tests -q", groups=2)
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    jobs = _jobs((client / ".github/workflows/forge.yml").read_text(encoding="utf-8"))
    assert "group: [1, 2]" in jobs["full-suite"]
    assert "timeout-minutes:" not in jobs["full-suite"]
    assert ("    timeout-minutes: ${{ (github.event_name == 'push' "
            "|| needs.docs-check.outputs.shared-inputs == 'true') && 360 || 60 }}\n") in jobs["tests"]
