"""Forge's own fast command selects changed tests and qualified module references."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.platform

STORY = "FIX-FORGE-S-FAST-TEST-COMMAND-SELECTS-ANY-TE"
ROOT = Path(__file__).resolve().parents[1]


def run_fast_test(repo, *, collect_only=False, source_path="src/forge/review.py"):
    # Forward slashes keep Windows' executable path out of POSIX single quotes,
    # which cmd.exe treats as literal filename characters.
    command = shlex.join([Path(sys.executable).as_posix(), "-m", "pytest", "tests", "-q"]
                         + (["--collect-only"] if collect_only else []))
    repo.write("forge.toml", "test = " + json.dumps(command) + "\n")
    review = ((ROOT / "src/forge/review.py").read_text("utf-8")
              if collect_only else "# Before\n")
    repo.write(source_path, review)
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Set up tests")
    base = repo.git("rev-parse", "HEAD").strip()
    repo.write(source_path, review + "\n# After\n")
    if not collect_only:
        repo.write("tests/test_changed.py", "def test_changed():\n    assert 2 + 2 == 4\n")
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Change review module")
    return subprocess.run([sys.executable, str(repo.bin / "forge"), "test", "--pytest", base], cwd=repo.path,
                          # Close's own results hook must not reach this repo's pytest, whose path it replaces.
                          env={**{k: v for k, v in os.environ.items() if k != "PYTEST_PLUGINS"},
                               "PYTHONPATH": str(ROOT / "src")},
                          capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize("source_path,module_path,dotted,shim_path", [
    ("src/forge/review.py", "forge/review.py", "forge.review", None),
    ("src/forge/workflows/review.py", "forge/workflows/review.py", "forge.workflows.review", None),
    ("src/forge/workflows/review.py", "forge/review.py", "forge.review", "src/forge/review.py"),
])
def test_1_review_change_runs_only_changed_tests_and_explicit_references(
        repo, source_path, module_path, dotted, shim_path):
    # Bare words and unqualified imports used to select unrelated tests. These
    # negative controls fail if run, so real pytest proves the selection boundary.
    for name, mention in {
        "review_filename": "",
        "path_reference": module_path,
        "dotted_reference": dotted,
        "changed": "",
        "bare_word": "review",
        "unqualified_import": "from review import something",
        "unrelated": "",
    }.items():
        # A matching filename alone no longer selects a test.
        selected = name in {"path_reference", "dotted_reference", "changed"}
        repo.write(f"tests/test_{name}.py",
                   f"# {mention}\ndef test_{name}():\n    assert {selected!r}\n")

    # An empty untracked-file list must not select an unchanged file-relative input.
    # The empty string below is a content assertion, not a reference to a changed path.
    # This negative control extends the command boundary without a production seam.
    repo.write("tests/other.md", "Unchanged document\n")
    repo.write("tests/test_file_relative.py", "from pathlib import Path\n"
               "INPUT = Path(__file__).with_name('other.md')\n"
               "def test_file_relative():\n    assert INPUT.read_text() == ''\n")

    expected = ["tests/test_changed.py", "tests/test_dotted_reference.py", "tests/test_path_reference.py"]
    if shim_path:
        # Editing a moved module must also select tests using its compatibility shim,
        # even when another test already references the canonical path.
        repo.write(shim_path,
                   '"""Compatibility path for forge.workflows.review."""\n'
                   "import sys\n\nfrom .workflows import review\n\nsys.modules[__name__] = review\n")
        repo.write("tests/test_canonical_reference.py",
                   "# forge.workflows.review\ndef test_canonical_reference():\n    assert True\n")
        expected.insert(0, "tests/test_canonical_reference.py")

    result = run_fast_test(repo, source_path=source_path)

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{len(expected)} passed" in result.stdout
    assert result.stdout.splitlines()[0] == "Related tests: " + ", ".join(expected)


def test_2_review_change_selects_fewer_than_a_third_of_forges_test_files(repo):
    shutil.copytree(ROOT / "tests", repo.path / "tests")
    shutil.copytree(ROOT / "src", repo.path / "src")

    result = run_fast_test(repo, collect_only=True)

    assert result.returncode == 0, result.stdout + result.stderr
    selected = result.stdout.splitlines()[0].removeprefix("Related tests: ").split(", ")
    # forge.reviews is a harness method, not a reference to the forge.review module.
    assert "tests/test_close.py" not in selected
    assert "tests/test_reviews_remove_their_temp_folders.py" not in selected  # Filename alone.
    assert "tests/test_doctor.py" not in selected
    assert 0 < len(selected) < len(list((ROOT / "tests").rglob("test_*.py"))) / 3
