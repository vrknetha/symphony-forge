"""Forge Markdown guide templates select guide-referencing tests instead of shared-input full runs.

Test-audit:
1. Protects the end-to-end CI selector (.forge/review-tests.py), pytest picker (forge test --pytest),
   and merge check reuse (forge merge) contracts for Forge Markdown guide templates
   (src/forge/templates/*.md), starter templates, and client templates/ directories.
2. Credible regressions: treating src/forge/templates/*.md as shared inputs in review-tests.py or
   merge.py, failing to select tests referencing SKILL.md or *-reference.md (including via
   guide_with_references/client_guide) in fasttest.py, or exempting starter/client templates/.
3. Closest: tests/test_pr_shared_inputs.py::test_1_shared_inputs_run_the_configured_suites.
   New test proves the guide-template exemption and targeted guide-test selection that existing
   client shared-input tests do not cover.
4. No production seam is needed; runs the real forge init/sync, .forge/review-tests.py,
   forge test --pytest, and forge merge commands.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT, _install, machine_runners
from test_close import GREEN, env, run  # noqa: F401 -- pytest fixture import
from test_merge_refreshes_behind_base import _client, _github_moves_default
from test_setup import _fresh_client
from test_testplace_workflow import _jobs

STORY = "FIX-GUIDE-TEMPLATE-CI-SELECTION"


def _commit(repo, cwd, message, hooks_dir):
    repo.git("add", "-A", cwd=cwd)
    repo.git("-c", f"core.hooksPath={hooks_dir.as_posix()}", "commit", "-qm", message, cwd=cwd)
    return repo.git("rev-parse", "HEAD", cwd=cwd)


def _check_lines(rows):
    return "".join(json.dumps(row) + "\n" for row in rows)


@pytest.mark.platform
def test_1_forge_guide_templates_select_guide_tests_without_forcing_shared_inputs(
        repo, gh, tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.delenv("FORGE_GROUPS", raising=False)
    monkeypatch.delenv("FORGE_GROUP", raising=False)
    machine_runners(repo)

    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    assert (client / ".forge/review-tests.py").read_text(encoding="utf-8") == (
        ROOT / ".forge/review-tests.py"
    ).read_text(encoding="utf-8")
    jobs = _jobs((client / ".github/workflows/forge.yml").read_text(encoding="utf-8"))
    selector = jobs.get("docs-check", jobs["tests"])
    excludes = re.search(r"^          DOCS_ONLY_EXCLUDES: '(.*)'$", selector, re.M)[1]

    repo.git("checkout", "-b", "fix/guide-selection", cwd=client)
    no_hooks = tmp_path / "no-hooks"

    receipt = tmp_path / "pytest-ran"
    python = json.dumps(Path(sys.executable).as_posix())
    test_cmd = f"{python} -m pytest tests -q"
    config = client / "forge.toml"
    settings = re.sub(r"(?m)^(?:test|fast_test|test_select)\s*=.*\n", "",
                      config.read_text(encoding="utf-8"))
    config.write_text(
        f"test = {json.dumps(test_cmd)}\n"
        'fast_test = "forge test --pytest {base}"\n'
        'test_select = "small"\n' + settings,
        encoding="utf-8",
    )

    (client / "tests").mkdir(exist_ok=True)
    (client / "tests/conftest.py").write_text(
        "from pathlib import Path\nimport sys\nimport pytest\n\n"
        "sys.path.insert(0, str(Path(__file__).parent))\n"
        "from test_skill_host import unrelated_util\n\n"
        "@pytest.fixture(autouse=True)\n"
        "def record_test(request):\n"
        "    assert unrelated_util()\n"
        f"    with Path({json.dumps(receipt.as_posix())}).open('a', encoding='utf-8') as log:\n"
        "        log.write(request.node.nodeid + '\\n')\n",
        encoding="utf-8",
    )
    fixtures = {
        "src/forge/templates/skill.md": "# Skill before\n",
        "src/forge/templates/run-reference.md": "# Run reference before\n",
        "src/forge/templates/brief.md": "# Brief before\n",
        "src/forge/templates/review-tests.py": "# selector before\n",
        "src/forge/templates/starter/README.md": "# Starter before\n",
        "site/templates/help.md": "# Client template before\n",
        "src/forge/sync.py": (
            'GUIDES = ("src/forge/templates/skill.md", "src/forge/templates/run-reference.md", '
            '"src/forge/templates/brief.md")\n'
        ),
        "tests/skill_helper.py": (
            'def read_installed_skill():\n    return ".claude/skills/forge/SKILL.md"\n'
        ),
        "tests/test_uses_skill_helper.py": (
            "from skill_helper import read_installed_skill\n\n"
            "def test_uses_skill_helper():\n    assert read_installed_skill()\n"
        ),
        "tests/test_skill_host.py": (
            'def read_host_skill():\n    return ".claude/skills/forge/SKILL.md"\n\n'
            'def unrelated_util():\n    return "ok"\n\n'
            "def test_skill_host():\n    assert read_host_skill()\n"
        ),
        "tests/test_imports_skill_from_test.py": (
            "from test_skill_host import read_host_skill\n\n"
            "def test_imports_skill_from_test():\n    assert read_host_skill()\n"
        ),
        "tests/test_imports_unrelated_from_skill_test.py": (
            "from test_skill_host import unrelated_util\n\n"
            "def test_imports_unrelated_from_skill_test():\n    assert unrelated_util()\n"
        ),
        "tests/test_skill_template.py": (
            'def test_skill_template():\n    path = "src/forge/templates/skill.md"\n    assert path\n'
        ),
        "tests/test_guide_helper.py": (
            'def test_guide_helper():\n    helper = "guide_with_references"\n    assert helper\n'
        ),
        "tests/test_run_reference.py": (
            'def test_run_reference():\n    path = ".codex/skills/forge/run-reference.md"\n    assert path\n'
        ),
        "tests/test_brief_guide.py": (
            'def test_brief_guide():\n    path = "src/forge/templates/brief.md"\n    assert path\n'
        ),
        "tests/test_unrelated.py": "def test_unrelated():\n    assert True\n",
    }
    for rel, content in fixtures.items():
        target = client / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    base = _commit(repo, client, "Set up guide templates and tests", no_hooks)
    repo.git("update-ref", "refs/remotes/origin/main", base, cwd=client)
    repo.git("remote", "set-head", "origin", "main", cwd=client)

    expected_shared = {
        "src/forge/templates/skill.md": "false",
        "src/forge/templates/run-reference.md": "false",
        "src/forge/templates/brief.md": "false",
        "src/forge/templates/review-tests.py": "true",
        "src/forge/templates/starter/README.md": "true",
        "site/templates/help.md": "true",
    }
    expected_selected = {
        "src/forge/templates/skill.md": [
            "tests/test_guide_helper.py::test_guide_helper",
            "tests/test_imports_skill_from_test.py::test_imports_skill_from_test",
            "tests/test_skill_host.py::test_skill_host",
            "tests/test_skill_template.py::test_skill_template",
            "tests/test_uses_skill_helper.py::test_uses_skill_helper",
        ],
        "src/forge/templates/run-reference.md": [
            "tests/test_guide_helper.py::test_guide_helper",
            "tests/test_run_reference.py::test_run_reference",
        ],
        "src/forge/templates/brief.md": [
            "tests/test_brief_guide.py::test_brief_guide",
        ],
    }

    for rel, shared_flag in expected_shared.items():
        repo.git("checkout", "--detach", base, cwd=client)
        (client / rel).write_text("# Updated\n", encoding="utf-8")
        head = _commit(repo, client, f"Edit {rel}", no_hooks)
        output = tmp_path / "selector-output"
        output.unlink(missing_ok=True)
        checked = subprocess.run(
            [sys.executable, ".forge/review-tests.py"],
            cwd=client,
            env=os.environ | {
                "BASE_SHA": base,
                "HEAD_SHA": head,
                "GITHUB_ACTIONS": "true",
                "GITHUB_EVENT_NAME": "pull_request",
                "GITHUB_RUN_ATTEMPT": "2",
                "GITHUB_OUTPUT": str(output),
                "DOCS_ONLY_EXCLUDES": excludes,
            },
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert checked.returncode == 0, checked.stdout + checked.stderr
        outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
        assert outputs.get("shared-inputs") == shared_flag, rel
        assert outputs.get("docs-only") != "true", rel

        if rel in expected_selected:
            for select_mode in ("small", "default"):
                if select_mode == "default":
                    config.write_text(
                        re.sub(r'(?m)^test_select = "small"\n', "", config.read_text(encoding="utf-8")),
                        encoding="utf-8",
                    )
                receipt.unlink(missing_ok=True)
                picked = repo.forge("test", "--pytest", base, cwd=client)
                assert picked.returncode == 0, picked.stdout + picked.stderr
                assert sorted(receipt.read_text(encoding="utf-8").splitlines()) == expected_selected[rel], (
                    rel, select_mode,
                )
            config.write_text(
                f"test = {json.dumps(test_cmd)}\n"
                'fast_test = "forge test --pytest {base}"\n'
                'test_select = "small"\n' + settings,
                encoding="utf-8",
            )


@pytest.mark.parametrize(
    "incoming_path,should_reuse",
    [
        ("src/forge/templates/brief.md", True),
        ("src/forge/templates/starter/README.md", False),
        ("site/templates/help.md", False),
    ],
    ids=["forge-guide", "starter-template", "client-template"],
)
def test_2_merge_reuses_checks_for_incoming_forge_guide_templates_but_not_starter_or_client_templates(
        env, tmp_path, incoming_path, should_reuse):
    log = _client(env, tmp_path, False)
    remote = env.repo.git("remote", "get-url", "origin")
    other = tmp_path / "incoming"
    env.repo.git("clone", "-q", remote, str(other))
    env.commit(other, "app.py", "KEEP = 0\n")
    env.repo.git("push", "-q", "origin", "main", cwd=other)
    env.repo.git("fetch", "-q", "origin", "main")
    env.repo.git("merge", "-q", "--ff-only", "origin/main")

    item, where = env.start_fix({"app.py": "KEEP = 1\n"})
    env.open_pr("")
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    original = env.repo.git("rev-parse", "HEAD", cwd=where)

    env.commit(other, incoming_path, "# Incoming template change\n")
    env.repo.git("push", "-q", "origin", "main", cwd=other)
    advanced = env.repo.git("rev-parse", "HEAD", cwd=other)

    _github_moves_default(env, False, "CLEAN")
    code = (env.repo.bin / "gh").read_text("utf-8")
    code = code.replace(
        '    subprocess.run(["git", "merge-base", "--is-ancestor", marker.read_text(), "FETCH_HEAD"],\n'
        '                   cwd=checkout, check=True)\n',
        "",
    )
    _install(env.repo.bin, "gh", code)
    (env.repo.bin / "default-moved").write_text(advanced, encoding="utf-8")
    env.gh.respond("api", "repos/{owner}/{repo}/rules/branches/main", stdout=json.dumps([
        {"type": "required_status_checks",
         "parameters": {"strict_required_status_checks_policy": False}}
    ]))
    old_checks = f"repos/{{owner}}/{{repo}}/commits/{original}/check-runs?per_page=100"
    env.checks([run("forge-pr-check")])
    env.gh.respond("api", "--paginate", "--jq", ".check_runs[]", "--include", old_checks,
                   stdout=_check_lines(GREEN))

    merged = env.repo.forge("merge", item)
    assert not log.exists()
    if should_reuse:
        assert merged.returncode == 0, merged.stdout + merged.stderr
        attempt, = env.gh_calls("pr", "merge")
        assert attempt[attempt.index("--match-head-commit") + 1] == original
    else:
        assert merged.returncode != 0, merged.stdout + merged.stderr
        assert "Pull request CI runs the combined change's tests." in merged.stdout
        assert not env.gh_calls("pr", "merge")
