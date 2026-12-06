"""Prove the shipped PR check runs suites that ordinary small selection skips.

Closest: test_1_small_runs_only_changed_proof_and_basic_tests checks which
pytest tests run. It cannot catch missing suites or lost groups when the full
and fast commands differ. This test uses the generated files and real CLI.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from test_setup import _fresh_client
from test_testplace_workflow import _jobs, _test_command

STORY = "FORGE-PRTEST-1"


@pytest.mark.platform
@pytest.mark.parametrize("shards", [0, 1, 3], ids=["fast-only", "single", "fixed-shards"])
def test_1_shared_inputs_run_the_configured_suites(repo, gh, tmp_path, shards):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.git("checkout", "-b", "fix/shared-suites", cwd=client)

    def commit(message):
        repo.git("add", "-A", cwd=client)
        repo.git("-c", f"core.hooksPath={(tmp_path / 'no-hooks').as_posix()}",
                 "commit", "-qm", message, cwd=client)
        return repo.git("rev-parse", "HEAD", cwd=client)

    python = json.dumps(Path(sys.executable).as_posix())
    receipt = tmp_path / "receipt"
    (client / "suite.py").write_text(
        "from pathlib import Path\nimport sys\n"
        f"with Path({json.dumps(receipt.as_posix())}).open('a', encoding='utf-8') as out:\n"
        "    print(*sys.argv[1:], file=out)\n", encoding="utf-8")
    full = f"{python} suite.py selected && {python} suite.py extra" if shards else ""
    if shards > 1:
        full += f" {{group}}/{shards}"
    config = client / "forge.toml"
    settings = re.sub(r"(?m)^(?:test|fast_test|test_select|groups)\s*=.*\n", "",
                      config.read_text(encoding="utf-8"))
    config.write_text(f"test = {json.dumps(full)}\n"
                      f"fast_test = {json.dumps(f'{python} suite.py selected')}\n"
                      'test_select = "small"\n' + settings, encoding="utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr

    jobs = _jobs((client / ".github/workflows/forge.yml").read_text(encoding="utf-8"))
    tests = jobs["tests"]
    command = _test_command(tests)
    selector = jobs.get("docs-check", tests)
    excludes = re.search(r"^          DOCS_ONLY_EXCLUDES: '(.*)'$", selector, re.M)[1]
    assert "python .forge/review-tests.py" in selector
    assert command == "forge test --change"

    shared_paths = ["site/templates/help.md", "package/vitest.config.ts", "package/.npmignore"]
    ordinary = ["apps/api/app/core/config.py", "src/config.ts", "src/lock.py", "config.test.ts"]
    for name in shared_paths + ordinary:
        path = client / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Before\n", encoding="utf-8")
    base = commit("Set up client suites")
    repo.git("update-ref", "refs/remotes/origin/main", base, cwd=client)
    repo.git("remote", "set-head", "origin", "main", cwd=client)

    for name in shared_paths + ordinary:
        repo.git("checkout", "--detach", base, cwd=client)
        path = client / name
        if name.endswith(".npmignore"):
            path.unlink()
        else:
            path.write_text("# After\n", encoding="utf-8")
        head = commit("Change " + name)
        output = tmp_path / "selector-output"
        output.unlink(missing_ok=True)
        receipt.unlink(missing_ok=True)
        env = os.environ | {
            "BASE_SHA": base, "HEAD_SHA": head, "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "pull_request", "GITHUB_RUN_ATTEMPT": "2",
            "GITHUB_OUTPUT": str(output), "DOCS_ONLY_EXCLUDES": excludes,
        }
        selected = subprocess.run([sys.executable, ".forge/review-tests.py"], cwd=client, env=env,
                                  capture_output=True, text=True, timeout=30)
        assert selected.returncode == 0, selected.stdout + selected.stderr
        outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
        shared = outputs.get("shared-inputs")
        assert shared == ("false" if name in ordinary else "true"), name
        assert outputs.get("docs-only") != "true", name
        if shards <= 1:
            assert "FORGE_PR_SHARED_INPUTS: ${{ steps.parent-tests.outputs.shared-inputs }}" in tests
            assert "FORGE_GROUP: '1'" in tests and "FORGE_GROUPS: '1'" in tests
            groups, total = [1], "1"
        else:
            assert "FORGE_PR_SHARED_INPUTS: ${{ needs.docs-check.outputs.shared-inputs }}" in tests
            matrix = re.search(
                r"fromJSON\(needs.docs-check.outputs.shared-inputs == 'true' && '(\[[^']+\])' \|\| "
                r"needs.docs-check.outputs.one-group == 'true' && '(\[[^']+\])' \|\| '(\[[^']+\])'\)", tests)
            counts = re.search(
                r"FORGE_GROUPS: \$\{\{ needs.docs-check.outputs.shared-inputs == 'true' && '(\d+)' \|\| "
                r"needs.docs-check.outputs.one-group == 'true' && '(\d+)' \|\| '(\d+)' \}\}", tests)
            assert matrix and counts, tests
            choice = 1 if shared == "true" else 2 if outputs["one-group"] == "true" else 3
            groups, total = json.loads(matrix[choice]), counts[choice]
        for group in groups:
            ran = subprocess.run(command, shell=True, cwd=client, env=env | {
                "FORGE_PR_SHARED_INPUTS": shared, "FORGE_GROUP": str(group),
                "FORGE_GROUPS": total,
            }, capture_output=True, text=True, timeout=60)
            assert ran.returncode == 0, ran.stdout + ran.stderr
        expected = ["selected"]
        if shards and name in shared_paths:
            expected = ["selected", "extra"] if shards == 1 else [
                line for group in range(1, shards + 1) for line in ("selected", f"extra {group}/{shards}")]
        assert receipt.read_text(encoding="utf-8").splitlines() == expected, name
