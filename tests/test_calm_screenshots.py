"""Close reviews only the current client's rendered screenshots with real Chrome."""
import json
import os
from pathlib import Path
import sys

import pytest

from test_app_constitution import _fixture_git
from test_antigravity_build import install_agy
from test_close import GREEN, env as close  # noqa: F401 (close is a fixture)
from test_sample_setup import _settings
from test_render_check import installed, prepare, run, site  # noqa: F401 (pytest fixtures)
from test_setup import _fresh_client

STORY = "FORGE-CALM-1"
PNG = b"\x89PNG\r\n\x1a\n"

# Test audit:
# 1. Protects the real render-check-to-close contract: a fresh client saves a screenshot after its
#    change commit, close copies that screenshot and its critique instructions into the reviewer,
#    and an older screenshot is excluded for both review engines.
# 2. Credible regressions: the helper saves no image, close includes stale images, a review copy
#    drops an untracked image, or either engine omits the screenshot or the critique instruction.
# 3. New; closest tests are test_render_check.py::test_1_a_closing_ui_change_lists_rendered_problems_or_says_none
#    and test_antigravity_review.py::test_3_antigravity_reads_and_reviews_safely_and_own_family_reviews_are_refused.
#    They cover the render and filtered-review boundaries separately, but no test proves screenshot
#    delivery through close or that Antigravity's second copy can read the binary image.
# 4. No production seam is needed; real Chrome and forge close exercise the public entry points.


def _review_stub(path: Path, log: Path) -> None:
    log_path = json.dumps(log.as_posix())
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "image = Path('forge-screens/clean-1440.png')\n"
        "signature = image.read_bytes()[:8]\n"
        "assert signature == b'\\x89PNG\\r\\n\\x1a\\n', 'review copy has no valid screenshot'\n"
        "assert not Path('forge-screens/old-1440.png').exists(), 'review copy includes an old screenshot'\n"
        "prompt = Path(args[args.index('--prompt-file') + 1]).read_text('utf-8')\n"
        "assert 'forge-screens/clean-1440.png' in prompt\n"
        "assert 'Report at most one decoration' in prompt and 'whether the next action is obvious' in prompt\n"
        f"Path({log_path}).write_text(json.dumps({{'cwd': str(Path.cwd()), 'signature': signature.hex(), 'prompt': prompt}}), encoding='utf-8')\n"
        "queue = Path(os.environ['AUTOREVIEW_STUB'])\n"
        "answer = json.loads(queue.read_text('utf-8'))[0]\n"
        "Path(args[args.index('--json-output') + 1]).write_text(json.dumps(answer['report']), encoding='utf-8')\n"
        "print('autoreview done')\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _antigravity_wrapper(path: Path, original: Path, log: Path) -> None:
    executable = original.with_suffix("") if os.name == "nt" else original
    python = json.dumps(Path(sys.executable).as_posix())
    executable_path = json.dumps(executable.as_posix())
    log_path = json.dumps(log.as_posix())
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, subprocess, sys\n"
        "from pathlib import Path\n"
        "if sys.argv[1:] != ['--version']:\n"
        "    image = Path('forge-screens/clean-1440.png')\n"
        "    signature = image.read_bytes()[:8]\n"
        "    assert signature == b'\\x89PNG\\r\\n\\x1a\\n', 'Antigravity copy has no valid screenshot'\n"
        "    assert not Path('forge-screens/old-1440.png').exists(), 'Antigravity copy includes an old screenshot'\n"
        f"    Path({log_path}).write_text(json.dumps({{'cwd': str(Path.cwd()), 'signature': signature.hex()}}), encoding='utf-8')\n"
        f"subprocess.run([{python}, {executable_path}, *sys.argv[1:]], check=True)\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    if os.name == "nt":
        path.with_suffix(".cmd").write_text(f'@"{os.sys.executable}" "%~dp0{path.name}" %*\n', encoding="utf-8")


@pytest.mark.platform
@pytest.mark.parametrize("engine", ["codex", "antigravity"])
def test_6_close_shows_only_current_screenshots_to_each_review_engine(
        close, repo, gh, monkeypatch, tmp_path, installed, site, engine):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.path = client
    # Laptop renders belong to local-test clients. CI clients now use only the tested head's uploads.
    _settings(client / "forge.toml", reviews=engine, checks=["tests", "forge-pr-check"],
              test_place="local", test="git --version", fast_test="git --version")
    repo.git("add", "forge.toml")
    _fixture_git(repo, tmp_path, "commit", "-q", "-m", f"Use {engine} for review")
    _fixture_git(repo, tmp_path, "push", "-q", "origin", "main")
    if engine == "antigravity":
        install_agy(repo, monkeypatch)
        original = Path(os.environ["AGY_BIN"])
        monkeypatch.setenv("AUTOREVIEW", str(
            Path(__file__).parent / "fixtures/autoreview-cde3fcb2/scripts/autoreview"))
        observation = tmp_path / "antigravity-screenshot.json"
        wrapper = repo.bin / "agy-screenshot-check"
        _antigravity_wrapper(wrapper, original, observation)
        monkeypatch.setenv("AGY_BIN", str(wrapper.with_suffix(".cmd") if os.name == "nt" else wrapper))
        monkeypatch.setenv("STUB_AGY_REVIEW", json.dumps({
            "review_completion": "complete", "overall_correctness": "patch is correct",
            "overall_explanation": "The screen is clear.", "overall_confidence": 1, "findings": [],
        }))
    item, where = close.start_fix({
        "apps/web/src/main.tsx": "import { StrictMode } from 'react';\n"
        "import { createRoot } from 'react-dom/client';\n"
        "createRoot(document.getElementById('root')!).render(\n"
        "  <StrictMode><main><h1>Orders</h1><p>Review the changed screen.</p></main></StrictMode>,\n"
        ");\n"
    }, fix_kind="ui")
    head_time = int(repo.git("log", "-1", "--format=%ct", cwd=where))
    screenshots = where / ".forge/screens"
    screenshots.mkdir(parents=True, exist_ok=True)
    old = screenshots / "old-1440.png"
    old.write_bytes(PNG + b"old")
    os.utime(old, (head_time - 60, head_time - 60))

    command = prepare(installed, where / ".forge/design", [{"name": "clean", "path": "/clean.html"}])
    spec = installed / "apps/web/e2e/screens.spec.ts"
    source = spec.read_text("utf-8")
    helper = Path(os.path.relpath(where / ".forge/design/render-check.mjs", spec.parent)).as_posix()
    spec.write_text(source.replace("'../../../.forge/design/render-check.mjs'", json.dumps(helper)), encoding="utf-8")
    rendered = run(command)
    assert rendered.returncode == 0, rendered.stdout + rendered.stderr
    clean = screenshots / "clean-1440.png"
    assert clean.is_file() and clean.read_bytes().startswith(PNG), rendered.stdout + rendered.stderr
    assert clean.stat().st_mtime > head_time, "rendered screenshot must be newer than its commit"
    assert ".forge/screens/" in (client / ".gitignore").read_text("utf-8")
    assert repo.git("check-ignore", ".forge/screens/clean-1440.png", cwd=where)

    if engine == "codex":
        observation = tmp_path / "codex-screenshot.json"
        helper = Path(os.environ["AUTOREVIEW"])
        _review_stub(helper, observation)
    close.checks(GREEN)
    closed = close.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr

    opened = json.loads(observation.read_text("utf-8"))
    assert opened["signature"] == PNG.hex()
    if engine == "codex":
        prompt = opened["prompt"]
    else:
        calls = [json.loads(line) for line in (repo.bin / "agy-calls.jsonl").read_text("utf-8").splitlines()]
        prompt = next(row["params"]["prompt"][0]["text"] for row in calls
                      if row.get("method") == "session/prompt"
                      and "forge-screens/clean-1440.png" in row["params"]["prompt"][0]["text"])
    assert "forge-screens/clean-1440.png" in prompt
    assert "forge-screens/old-1440.png" not in prompt
    assert "Report at most one decoration" in prompt
    assert "whether the next action is obvious" in prompt
