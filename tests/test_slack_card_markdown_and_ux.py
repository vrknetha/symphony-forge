"""Prove Slack card Markdown-to-mrkdwn conversion, section splitting, metadata separation, footer deduplication, and concise claim notices."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from test_slack_ux2 import FAKE_SETUP_WEB_CLIENT, _init_git_repo
from test_slack_wake import SOURCE

STORY = "improve-slack-card-ux-and-formatting"


def _slack_env(
    home: Path,
    xdg: Path,
    fake_modules: Path,
    posts_log: Path,
) -> dict[str, str]:
    env = {
        **os.environ,
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "XDG_CONFIG_HOME": str(xdg),
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{SOURCE}",
        "FORGE_TEST_POSTS": str(posts_log),
    }
    for key in (
        "FORGE_SLACK_APP_TOKEN",
        "FORGE_SLACK_BOT_TOKEN",
        "CLAUDECODE",
        "CODEX_THREAD_ID",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_APP_DATA_DIR",
        "T3_ACP_MCP_NODE",
    ):
        env.pop(key, None)
    return env


def _write_private_toml(xdg: Path, content: str) -> Path:
    forge_dir = xdg / "forge"
    forge_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = forge_dir / "slack.toml"
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)
    return path


def _run_slack(cwd: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "forge.slack", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )


@pytest.mark.platform
def test_1_slack_cards_convert_markdown_dedup_footer_and_split_sections(tmp_path):
    """End-to-end forge-slack send converts Markdown to Slack mrkdwn, preserves code/tokens, splits >3000-char sections, separates metadata context, deduplicates footers, and emits concise claim notices."""
    if os.name != "posix":
        pytest.skip("forge-slack CLI config permissions require POSIX")

    proj = _init_git_repo(tmp_path / "ukti-repo")
    subprocess.run(
        [
            "git", "-C", str(proj),
            "-c", "user.name=Ravi", "-c", "user.email=ravi@example.invalid",
            "commit", "--allow-empty", "-qm", "init",
        ],
        check=True,
    )
    home = tmp_path / "home"
    home.mkdir()
    xdg = tmp_path / "config"
    posts_log = tmp_path / "posts.jsonl"
    fake_modules = tmp_path / "fake"
    fake_modules.mkdir()
    (fake_modules / "sitecustomize.py").write_text(FAKE_SETUP_WEB_CLIENT, encoding="utf-8")
    env = _slack_env(home, xdg, fake_modules, posts_log)

    # No machine configured -> noisy auto-detected hostname omitted.
    # Overlapping app/coordinator/person/session names -> deduplicated.
    _write_private_toml(
        xdg,
        'app_token = "xapp-test-1"\n'
        'bot_token = "xoxb-test-1"\n'
        'team_id = "T1"\n'
        'user_id = "U1"\n'
        'coordinator_name = "Ravi"\n\n'
        '[bots]\n'
        'B1 = "U1"\n\n'
        '[people]\n'
        'ravi = "U1"\n\n'
        f'[projects.{json.dumps(str(proj.resolve()))}]\n'
        'name = "Ukti"\n'
        'channel = "C100"\n'
        'sessions = ["main"]\n',
    )

    md_body = (
        "## Summary\n"
        "Please check **login flow**, [the spec](https://example.com/spec), "
        "and ([guide](https://example.com/Guide_(API))).\n"
        "- first item\n"
        "* second item\n"
        "Keep `**raw code**`, ``a`b **bold** c``, and <@U2> <!here> <https://example.com|existing>.\n"
        "```\n"
        "## not a heading\n"
        "- not a bullet\n"
        "**not bold**\n"
        "```\n"
        "## **Build** failed\n"
        "## Status: **OK**\n"
        "~~~md\n"
        "## Example\n"
        "- option\n"
        "**literal**\n"
        "~~~"
    )
    res_md = _run_slack(
        proj, env, "send", "--kind", "handoff", "--item", "UI-1", md_body,
    )
    assert res_md.returncode == 0, res_md.stderr

    # When --item already appears in the body, omit it from the footer.
    res_item_in_body = _run_slack(
        proj, env, "send", "--kind", "fyi", "--item", "UI-1",
        "Finished UI-1 review.",
    )
    assert res_item_in_body.returncode == 0, res_item_in_body.stderr

    # Long body > 3000 chars with a multiword link and inline code span crossing the boundary
    # splits cleanly into section blocks <= 3000 chars, keeping every paragraph in order and
    # every token intact.
    lead_len = len("*💬 Heads up*\n")
    paragraphs = [f"Paragraph {i}: " + ("word " * 116).strip() for i in range(4)]
    prose_prefix = "\n\n".join(paragraphs)
    boundary_link_md = "[API guide](https://example.com/Guide_(API))"
    boundary_link_slack = "<https://example.com/Guide_(API)|API guide>"
    boundary_code = "`inline code span with spaces`"
    pad_len = 2990 - lead_len - len(prose_prefix) - 2
    assert pad_len > 0
    long_body = (
        f"{prose_prefix}\n\n"
        f"{'x' * pad_len} {boundary_link_md} and {boundary_code}\n\n"
        "Paragraph 4: complete."
    )
    assert len(long_body) > 3000
    res_long = _run_slack(proj, env, "send", "--kind", "fyi", long_body)
    assert res_long.returncode == 0, res_long.stderr

    # Long fenced code block > 3000 chars closes and reopens its fence cleanly across sections
    # without dropping, duplicating, or converting diagnostic lines.
    diag_lines = [
        f"diag {i:03d}: " + ("## not a heading - not a bullet **not bold**" if i in (0, 80) else "ok " * 12)
        for i in range(110)
    ]
    long_fence_body = (
        "## Diagnostics\n"
        "```python\n"
        + "\n".join(diag_lines)
        + "\n```\n"
        "After fence: complete."
    )
    assert len(long_fence_body) > 3000
    res_fence = _run_slack(proj, env, "send", "--kind", "fyi", long_fence_body)
    assert res_fence.returncode == 0, res_fence.stderr

    posts = [json.loads(line) for line in posts_log.read_text(encoding="utf-8").splitlines()]
    assert len(posts) == 4

    md_section = posts[0]["blocks"][0]["text"]["text"]
    assert md_section.startswith("*🤝 Handoff*\n")
    assert "*Summary*" in md_section
    assert "*login flow*" in md_section
    assert "**login flow**" not in md_section
    assert "<https://example.com/spec|the spec>" in md_section
    assert "(<https://example.com/Guide_(API)|guide>)" in md_section
    assert "<https://example.com/Guide_(API|guide>)" not in md_section
    assert "• first item" in md_section
    assert "• second item" in md_section
    assert "`**raw code**`" in md_section
    assert "``a`b **bold** c``" in md_section
    assert "<@U2> <!here> <https://example.com|existing>" in md_section
    assert "```\n## not a heading\n- not a bullet\n**not bold**\n```" in md_section
    assert "*Build failed*" in md_section
    assert "**Build* failed*" not in md_section
    assert "*Status: OK*" in md_section
    assert "*Status: *OK**" not in md_section
    assert "~~~md\n## Example\n- option\n**literal**\n~~~" in md_section

    md_footer = posts[0]["blocks"][-1]
    assert md_footer["block_id"] == "forge:U1:main"
    # Coordinator "Ravi" matches person "ravi" -> deduplicated; no auto-detected hostname.
    assert md_footer["elements"][0]["text"] == "⚒️ Ukti · Ravi (main) · UI-1"

    # Item already in body -> omitted from footer.
    item_footer = posts[1]["blocks"][-1]["elements"][0]["text"]
    assert item_footer == "⚒️ Ukti · Ravi (main)"

    # Split sections stay within Slack's 3000-char limit, keep content in order,
    # preserve tokens intact across boundaries, and keep block_id on footer.
    long_blocks = posts[2]["blocks"]
    section_blocks = [b for b in long_blocks if b["type"] == "section"]
    assert len(section_blocks) >= 2
    assert all(len(b["text"]["text"]) <= 3000 for b in section_blocks)
    joined_long = "\n\n".join(b["text"]["text"] for b in section_blocks)
    para_positions = [joined_long.index(f"Paragraph {i}:") for i in range(5)]
    assert para_positions == sorted(para_positions)
    assert all(joined_long.count(f"Paragraph {i}:") == 1 for i in range(5))
    assert any(boundary_link_slack in b["text"]["text"] for b in section_blocks)
    assert any(boundary_code in b["text"]["text"] for b in section_blocks)
    assert long_blocks[-1]["type"] == "context"
    assert long_blocks[-1]["block_id"] == "forge:U1:main"

    # Split fenced code block closes and reopens cleanly with every line preserved in order.
    fence_blocks = posts[3]["blocks"]
    fence_sections = [b for b in fence_blocks if b["type"] == "section"]
    assert len(fence_sections) >= 2
    assert all(len(b["text"]["text"]) <= 3000 for b in fence_sections)
    extracted_diag: list[str] = []
    for sec in fence_sections:
        sec_text = sec["text"]["text"]
        assert sec_text.count("```") == 2
        start_idx = sec_text.index("```python\n") + len("```python\n")
        end_idx = sec_text.index("\n```", start_idx)
        extracted_diag.extend(sec_text[start_idx:end_idx].splitlines())
    assert extracted_diag == diag_lines
    assert fence_sections[0]["text"]["text"].startswith("*💬 Heads up*\n*Diagnostics*\n```python\n")
    assert fence_sections[-1]["text"]["text"].endswith("\n```\nAfter fence: complete.")
    assert fence_blocks[-1]["type"] == "context"
    assert fence_blocks[-1]["block_id"] == "forge:U1:main"

    # Overlapping app/coordinator/person/session names via real CLI send with configured machine.
    _write_private_toml(
        xdg,
        'app_token = "xapp-test-1"\n'
        'bot_token = "xoxb-test-1"\n'
        'team_id = "T1"\n'
        'user_id = "U1"\n'
        'machine = "dev-box"\n'
        'coordinator_name = "ukti"\n\n'
        '[bots]\n'
        'B1 = "U1"\n\n'
        '[people]\n'
        'Ukti = "U1"\n\n'
        f'[projects.{json.dumps(str(proj.resolve()))}]\n'
        'name = "Ukti"\n'
        'channel = "C100"\n'
        'sessions = ["ukti"]\n',
    )
    res_dedup = _run_slack(proj, env, "send", "--session", "ukti", "--kind", "fyi", "All names overlap.")
    assert res_dedup.returncode == 0, res_dedup.stderr
    dedup_post = [json.loads(line) for line in posts_log.read_text(encoding="utf-8").splitlines()][-1]
    assert dedup_post["blocks"][-1]["elements"][0]["text"] == "⚒️ Ukti · dev-box"

    # Coordinator guides mention clean scannable cards without manual coordinator headers.
    repo_root = SOURCE.parent
    skill_text = (repo_root / "src/forge/templates/skill.md").read_text(encoding="utf-8")
    ref_text = (repo_root / "src/forge/templates/run-reference.md").read_text(encoding="utf-8")
    assert "no manual coordinator headers" in skill_text
    assert "never add manual coordinator headers" in ref_text
    assert "3,000-character limit" in ref_text
    assert "dibs locked in Git" not in ref_text
