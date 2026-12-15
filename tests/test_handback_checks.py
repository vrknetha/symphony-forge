import re
import sys

from conftest import ROOT, _install
from test_round_test_command import _python
from test_work_rounds_merge_default import (  # noqa: F401 -- pytest resolves these fixtures by name
    ITEM, _advance, _handout, client, env, rounds,
)

STORY = "FORGE-ROUNDTEST-1"


def test_5_starter_runs_only_the_package_lint_script(repo):
    # A starter wraps its tests in Node. The direct lint coverage in
    # test_testplace_selection cannot catch running that wrapper or losing pnpm.
    _python(repo)
    _install(repo.bin, "corepack", f"#!{sys.executable}\nimport sys\nprint('package:', *sys.argv[1:])\n")
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\ntest = "node scripts/test.mjs"\n'
               'fast_test = "node scripts/test.mjs {base}"\n')
    repo.write("package.json", (ROOT / "src/forge/templates/starter-python/package.json").read_text("utf-8"))
    dirty = repo.forge("test", "--handback")
    assert dirty.returncode != 0
    assert "Commit your changes, then rerun forge test --handback." in dirty.stderr
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Configure the Python starter")
    mixed = repo.forge("test", "--handback", "--full")
    assert mixed.returncode != 0
    assert "Run forge test --handback on its own." in mixed.stderr
    result = repo.forge("test", "--handback")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "package: pnpm run lint" in result.stdout
    repo.write("package.json", '{"packageManager":"pnpm@10.20.0","scripts":{"lint":"eslint . && vitest run"}}')
    repo.git("add", "package.json")
    repo.git("commit", "-qm", "Keep bundled tests on the regular path")
    bundled = repo.forge("test", "--handback")
    assert bundled.returncode == 0, bundled.stdout + bundled.stderr
    assert "package:" not in bundled.stdout

    # The pytest picker delegates to test. Record the actual launcher arguments
    # so skipping a lint step or starting the test runner is visible.
    for tool in ("ruff", "uv", "npx", "npm", "pnpm", "yarn", "bun"):
        _install(repo.bin, tool, f"#!{sys.executable}\nimport sys\nprint('ran {tool}', *sys.argv[1:])\n")
    lint = [
        "ruff check src",
        "uv run --frozen --python 3.11 ruff check",
        "uv --directory apps/api run ruff check .",
        "npx --no-install eslint .",
        "npm exec -- eslint web",
        "pnpm --filter web exec oxlint",
        "yarn --cwd web run eslint .",
        "bun run --silent oxlint",
    ]
    command = " && ".join([*lint, "uv run --frozen pytest tests"])
    repo.write("forge.toml", f'version = "{version}"\ntest = "{command}"\n'
               'fast_test = "forge test --pytest {base}"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Select tests through the pytest picker")
    picked = repo.forge("test", "--handback")
    assert picked.returncode == 0, picked.stdout + picked.stderr
    assert [line[4:] for line in picked.stdout.splitlines() if line.startswith("ran ")] == lint


def test_4_handback_reports_proof_ui_and_lint_failures_then_accepts_repairs(rounds):
    # Round selection alone cannot catch lost lint arguments or UI errors on unchanged files.
    environment, remote, where, host = rounds
    repo = environment.repo
    _python(repo)
    config = (repo.path / "forge.toml").read_text("utf-8")
    config += ('test = "cd app && python -m pytest tests -q"\n'
               'fast_test = "cd app && python scripts/lint.py --strict && python -m pytest tests -q"\n')
    repo.write("app/scripts/lint.py", (
        "import sys\nfrom pathlib import Path\n"
        "if 'PRICE=' in Path('shop.py').read_text():\n"
        "    print('missing spaces around assignment')\n"
        "    raise SystemExit(1)\n"
        "print(f'lint cwd={Path.cwd().name} args={\" \".join(sys.argv[1:])}')\n"
    ))
    repo.write("app/shop.py", "PRICE = 1\n")
    repo.write("apps/web/src/existing.tsx",
               '<main><h1>Earlier</h1><div className="p-[13px]">Earlier layout</div></main>\n')
    _advance(environment, remote, "forge.toml", config)

    number, brief = _handout(host)
    assert "forge test --handback" in brief

    proof_test = "app/tests/test_shop.py"
    proof_line = (f"Proof list:\n- Done when: `{proof_test}::test_price_is_positive` "
                  "(new; closest none; proves a positive price)\n")
    environment.commit(where, "apps/web/src/changed.tsx",
                       '<main><h1>Current</h1><div className="p-[13px]">Current layout</div></main>\n',
                       "Build the current screen\n\n" + proof_line)
    environment.commit(where, "app/shop.py", "PRICE=2\n", "Keep the current lint issue\n\n" + proof_line)

    failed = repo.forge("test", "--handback", cwd=where)
    output = failed.stdout + failed.stderr
    assert failed.returncode != 0, output
    assert f"{proof_test}::test_price_is_positive is not on this branch" in output
    assert "apps/web/src/changed.tsx:1 spacing-scale" in output
    assert "apps/web/src/existing.tsx" not in output
    assert "missing spaces around assignment" in output
    assert "Fix the reported problems, commit the repairs and rerun forge test --handback." in output
    assert "Lint failed: cd app && python scripts/lint.py --strict" in output

    environment.commit(where, proof_test, (
        "from shop import PRICE\n\n"
        "def test_price_is_positive():\n"
        "    assert PRICE > 0\n"
    ), "Add the named proof test\n\n" + proof_line)
    environment.commit(where, "apps/web/src/changed.tsx",
                       '<main><h1>Current</h1><div className="p-3">Current layout</div></main>\n',
                       "Use the spacing scale\n\n" + proof_line)
    environment.commit(where, "app/shop.py", "PRICE = 2\n", "Repair lint\n\n" + proof_line)
    passed = repo.forge("test", "--handback", cwd=where)
    output = passed.stdout + passed.stderr
    assert passed.returncode == 0, output
    assert "lint cwd=app args=--strict" in output
    assert "spacing-scale" not in output
    assert "not on this branch" not in output
    handed = host.forge("handback", ITEM, "--round", number, "--subagent", "w1",
                        input="Report: I repaired the proof, UI and lint failures, then reran the check.")
    assert handed.returncode == 0, handed.stdout + handed.stderr

    # A non-lint command that merely receives the word `lint` must not be selected as a lint step.
    config = (repo.path / "forge.toml").read_text("utf-8")
    config = re.sub(r'(?m)^fast_test\s*=.*$',
                    'fast_test = "cd app && python scripts/check.py lint"', config)
    repo.write("app/scripts/check.py", "print('INCIDENTAL LINT COMMAND RAN')\n")
    _advance(environment, remote, "forge.toml", config)
    next_number, continued = _handout(host)
    assert "forge test --handback" in continued
    ignored = repo.forge("test", "--handback", cwd=where)
    output = ignored.stdout + ignored.stderr
    assert ignored.returncode == 0, output
    assert "INCIDENTAL LINT COMMAND RAN" not in output
    handed = host.forge("handback", ITEM, "--round", next_number, "--subagent", "w1",
                        input="Report: The check found no standalone lint command.")
    assert handed.returncode == 0, handed.stdout + handed.stderr
