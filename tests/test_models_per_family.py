"""Every kind in forge.toml's [models] table may hold a codex and a claude entry; a single entry
counts for the family its model belongs to, and a worker of the other family gets Forge's
default.

The worker tests run forge work on task BOARD/PAGE, with Codex through the stub app-server and
Claude through the stub claude; the review test runs forge close with only Claude installed.
"""
from __future__ import annotations

from pathlib import Path
import shutil

from test_close import ROOT, env  # noqa: F401  (env is a fixture)
from test_codex_worker import BUILDER_CONFIG, _codex_repo, _lines, _sent, sdk_data  # noqa: F401  (sdk_data is a fixture)
from test_fix_reviews_always_run_on_codex_so_a_team_wi import _claude_only
from test_worker import calls as claude_calls, install_claude

STORY = "developers-use-claude-code-codex-or-both"
NOVA = 'model = "gpt-6-nova"\neffort = "high"\n'
OPUS = 'model = "opus"\neffort = "low"\n'


def _write(folder, workers: str, build: str) -> None:
    """The task's own forge.toml: these workers and this [models.build] section."""
    toml = folder / "forge.toml"
    head = toml.read_text("utf-8").split("\n[", 1)[0].rstrip("\n")
    toml.write_text(head.replace('workers = "codex"', f'workers = "{workers}"')
                    .replace('workers = "claude"', f'workers = "{workers}"') + "\n\n" + build,
                    encoding="utf-8")


def _work(repo, folder, workers: str, build: str, task: str = "BOARD/PAGE") -> None:
    _write(folder, workers, build)
    # Committed: a round that ends with changes uncommitted gets a second, commit-nudge turn.
    repo.git("commit", "-qam", "Choose the workers", "--allow-empty", cwd=folder)
    done = repo.forge("work", task)
    assert done.returncode == 0, done.stdout + done.stderr


def _plain_part(repo):
    """BOARD/HELP, which is not user-facing. A source repo with Claude workers builds a
    user-facing part on the design model, so the build kind's models show only on this part."""
    started = repo.forge("task", "start", "BOARD/HELP")
    assert started.returncode == 0, started.stdout + started.stderr
    return repo.path.parent / f"{repo.path.name}-BOARD-HELP"


def _merge_page(repo) -> None:
    # Both BOARD/PAGE and BOARD/HELP commit forge.toml, so merge PAGE before working HELP.
    repo.git("merge", "-q", "--no-ff", "-m", "Merge BOARD/PAGE", "task/BOARD-PAGE")
    repo.git("push", "-q", "origin", "main")


def test_1_a_per_family_table_gives_each_family_its_own_entry(repo, monkeypatch, sdk_data, claude_session):
    folder, calls = _codex_repo(repo, monkeypatch, sdk_data)
    claude = install_claude(repo)
    build = f"[models.build.codex]\n{NOVA}\n[models.build.claude]\n{OPUS}"

    _work(repo, folder, "codex", build)
    assert _sent(calls, "thread/start")[-1]["config"] == {**BUILDER_CONFIG, "features.multi_agent": True,
                                                          "model": "gpt-6-nova",
                                                          "model_reasoning_effort": "high"}
    _merge_page(repo)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    monkeypatch.delenv("CLAUDECODE")
    _work(repo, _plain_part(repo), "claude", build, "BOARD/HELP")
    assert (claude_calls(claude)[-1]["options"]["model"], claude_calls(claude)[-1]["options"]["effort"]) == ("opus", "low")


def test_2_a_single_entry_is_used_by_its_own_family(repo, monkeypatch, sdk_data, claude_session):
    folder, calls = _codex_repo(repo, monkeypatch, sdk_data)
    claude = install_claude(repo)

    _work(repo, folder, "codex", f"[models.build]\n{NOVA}")
    assert _sent(calls, "thread/start")[-1]["config"] == {**BUILDER_CONFIG, "features.multi_agent": True,
                                                          "model": "gpt-6-nova",
                                                          "model_reasoning_effort": "high"}
    _merge_page(repo)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    monkeypatch.delenv("CLAUDECODE")
    _work(repo, _plain_part(repo), "claude", f"[models.build]\n{OPUS}", "BOARD/HELP")
    assert (claude_calls(claude)[-1]["options"]["model"], claude_calls(claude)[-1]["options"]["effort"]) == ("opus", "low")


def test_3_a_single_entry_asked_for_by_the_other_family_gives_the_default_model(repo, monkeypatch, sdk_data, claude_session):
    folder, calls = _codex_repo(repo, monkeypatch, sdk_data)
    claude = install_claude(repo)

    # A Claude model never reaches Codex, and a gpt model never reaches Claude: each runs on
    # Forge's default for its tool instead (it once ran on the tool's own settings; forge work
    # now names the model it runs). Codex goes first, as the task's first build; any later Codex
    # round is a fix round, while a Claude worker always builds.
    _work(repo, folder, "codex", f"[models.build]\n{OPUS}")
    assert [line["kind"] for line in _lines(repo.path / ".git" / "forge" / "threads" / "task"
                                            / "BOARD" / "PAGE.log")] == ["Build", "Build"]
    assert _sent(calls, "thread/start")[-1]["config"] == {
        **BUILDER_CONFIG, "features.multi_agent": True, "model": "gpt-6.3-astra", "model_reasoning_effort": "medium"}
    _merge_page(repo)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    monkeypatch.delenv("CLAUDECODE")
    _work(repo, _plain_part(repo), "claude", f"[models.build]\n{NOVA}", "BOARD/HELP")
    options = claude_calls(claude)[-1]["options"]
    # Omitted Claude entries now default to Sonnet at low effort.
    assert (options["model"], options["effort"]) == ("claude-sonnet-5-5", "low")
    assert "gpt-6-nova" not in options.values()


def test_4_the_review_honours_the_selected_engines_model_entry(env, tmp_path, monkeypatch):
    toml = env.repo.path / "forge.toml"
    env.commit(env.repo.path, "forge.toml", toml.read_text("utf-8")
               + '\n[models.review.codex]\nmodel = "gpt-6-sol"\neffort = "xhigh"\n'
               + '\n[models.review.claude]\nmodel = "sonnet"\neffort = "medium"\n'
               + '\n[models.grill.claude]\nmodel = "opus"\neffort = "high"\n')
    env.repo.git("push", "-q", "origin", "main")
    _claude_only(tmp_path, monkeypatch, env.repo.bin,
                 (ROOT / "tests" / "stubs" / "autoreview").read_text("utf-8"))
    assert Path(shutil.which("gh")).parent == env.repo.bin
    item, _ = env.start_fix()
    env.open_pr("Readme greets new readers")

    closed = env.close(item)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    [call] = env.review_calls()
    options = dict(zip(call["args"][::2], call["args"][1::2]))
    assert options["--engine"] == "claude"
    assert options["--model"] == "claude=sonnet"
    assert options["--thinking"] == "claude=medium"
