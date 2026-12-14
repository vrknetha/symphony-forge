"""Every always-tests entry has valid recorded timings in .test_durations."""
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

STORY = "FIX-ALWAYS-TESTS-DURATIONS"
ROOT = Path(__file__).resolve().parents[1]


def test_1_always_tests_are_covered_by_test_durations(repo):
    cfg_text = (ROOT / "forge.toml").read_text(encoding="utf-8")
    cfg = tomllib.loads(cfg_text)
    always_text = (ROOT / ".forge" / "always-tests.txt").read_text(encoding="utf-8")
    durations_text = (ROOT / ".test_durations").read_text(encoding="utf-8")

    entries = list(dict.fromkeys(
        cfg.get("always_test", [])
        + [line.strip() for line in always_text.splitlines() if line.strip()]
    ))
    assert entries, "Expected at least one entry in .forge/always-tests.txt"

    durations = json.loads(durations_text)
    assert isinstance(durations, dict), ".test_durations must be a JSON object"

    selected = {name: (name + "::", name + "[") for name in entries}
    covered: set[str] = set()
    invalid: list[str] = []
    for node, seconds in durations.items():
        matches = {name for name, prefixes in selected.items()
                   if node == name or node.startswith(prefixes)}
        if not matches:
            continue
        if type(seconds) not in (int, float) or seconds < 0:
            invalid.append(f"{node}={seconds!r}")
            continue
        covered.update(matches)

    uncovered = sorted(selected.keys() - covered)
    assert not invalid, f"Invalid .test_durations entries for always-tests: {invalid}"
    assert not uncovered, (
        "Refresh .test_durations: these always-tests entries have no recorded duration "
        f"(so short_pytest_selection returns False): {uncovered}"
    )

    # Exercise short_pytest_selection and .forge/review-tests.py directly against
    # this repository's real forge.toml, .forge/always-tests.txt, and .test_durations.
    repo.write("forge.toml", cfg_text)
    repo.write(".forge/always-tests.txt", always_text)
    repo.write(".test_durations", durations_text)
    repo.write(".forge/review-tests.py", (ROOT / ".forge" / "review-tests.py").read_text(encoding="utf-8"))
    repo.write("notes.txt", "before\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Set up repository timing inputs")
    base = repo.git("rev-parse", "HEAD")
    repo.write("notes.txt", "after\n")
    repo.git("add", "notes.txt")
    repo.git("commit", "-qm", "Small non-code change")
    head = repo.git("rev-parse", "HEAD")

    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith("GITHUB_") and key not in {"GH_TOKEN", "PR_REUSE", "PR_PARENT_CONCLUSION"}
    }
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT / "src"), env.get("PYTHONPATH", "")])
    )
    direct = subprocess.run(
        [
            sys.executable, "-c",
            "import pathlib, sys, tomllib; "
            "from forge.fasttest import short_pytest_selection; "
            "cfg = tomllib.loads(pathlib.Path('forge.toml').read_text('utf-8')); "
            "print('true' if short_pytest_selection(sys.argv[1], cfg) else 'false')",
            base,
        ],
        cwd=repo.path, env=env, capture_output=True, text=True, timeout=30,
    )
    assert direct.returncode == 0, direct.stdout + direct.stderr
    assert direct.stdout.strip() == "true", (
        "short_pytest_selection returned False for a small pull request with this "
        "repository's always-tests and .test_durations"
    )

    workflow = (ROOT / ".github" / "workflows" / "forge.yml").read_text(encoding="utf-8")
    excludes = re.search(r"^          DOCS_ONLY_EXCLUDES: '(.*)'$", workflow, re.M)
    assert excludes, "Expected DOCS_ONLY_EXCLUDES in .github/workflows/forge.yml"
    output = repo.path / "workflow-output"
    env.update({
        "GITHUB_EVENT_NAME": "pull_request",
        "PR_REUSE": "false",
        "BASE_SHA": base,
        "HEAD_SHA": head,
        "DOCS_ONLY_EXCLUDES": excludes[1],
        "GITHUB_OUTPUT": str(output),
    })
    classified = subprocess.run(
        [sys.executable, ".forge/review-tests.py"],
        cwd=repo.path, env=env, capture_output=True, text=True, timeout=30,
    )
    assert classified.returncode == 0, classified.stdout + classified.stderr
    decisions = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
    assert decisions.get("one-group") == "true", (
        f".forge/review-tests.py did not select one group for a small pull request: {decisions}"
    )
