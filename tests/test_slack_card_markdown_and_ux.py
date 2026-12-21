"""Prove Slack card Markdown-to-mrkdwn conversion, section splitting, metadata separation, footer deduplication, and concise claim notices."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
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
        "Keep `**raw code**`, ``a`b **bold** c``, ``plain``, `` `quoted` ``, and <@U2> <!here> <https://example.com|existing>.\n"
        "```\n"
        "## not a heading\n"
        "- not a bullet\n"
        "**not bold**\n"
        "```\n"
        "```python\n"
        'if "```" not in text:\n'
        "    return text\n"
        "```\n"
        "## **Build** failed\n"
        "## Status: **OK**\n"
        "~~~md\n"
        "## Example\n"
        "- option\n"
        "**literal**\n"
        "~~~\n"
        "~~~~md\n"
        "```\n"
        "nested\n"
        "```\n"
        "~~~~\n"
        "- ```sh\n"
        "  echo '**literal**'\n"
        "  ```\n"
        "- **Next**\n"
        "Links: [API -> worker](https://example.com/build), "
        "[A & B <C>](https://example.com/x), "
        "[[UI] Fix login](https://example.com/pr), "
        "[ping <@U2> -> ops](https://example.com/ops), "
        "[<@U2>](https://example.com/direct), "
        "[see <!here> and <https://other.example|other>](https://example.com/ref), "
        "[run `a -> b`](https://example.com/cmd)."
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

    # Long single-line prose with NO earlier blank line so preferred space separators fall
    # directly inside BOTH the <url|label> link (around char 3000 of section 1) and the inline
    # code span (around char 3000 of section 2). The lead line splits off on its own newline.
    lead_mrkdwn = "*💬 Heads up*\n"
    boundary_link_md = "[API guide](https://example.com/Guide_(API))"
    boundary_link_slack = "<https://example.com/Guide_(API)|API guide>"
    boundary_code = "`inline code span with spaces`"
    prose_1_words = [f"p1w{i:03d}" for i in range(420)]
    prose_1 = " ".join(prose_1_words)
    pad_1 = 2959 - len(prose_1) - 1
    assert pad_1 > 0
    prose_1 = f"{prose_1} {'a' * pad_1}"
    # Link spans [2960, 3003) in section 1; its internal space is at 2996 < 3000.
    link_start = len(prose_1) + 1
    link_space = link_start + boundary_link_slack.index(" ")
    assert link_start < link_space < 3000 < link_start + len(boundary_link_slack)

    prose_2_words = [f"p2w{i:03d}" for i in range(415)]
    prose_2 = " ".join(prose_2_words)
    pad_2 = 2979 - len(boundary_link_slack) - 1 - len(prose_2) - 1
    assert pad_2 > 0
    prose_2 = f"{prose_2} {'b' * pad_2}"
    # Code span spans [2980, 3010) in section 2; its internal spaces cross 3000.
    code_start = len(boundary_link_slack) + 1 + len(prose_2) + 1
    code_space = code_start + boundary_code.index(" ")
    assert code_start < code_space < 3000 < code_start + len(boundary_code)

    long_tail = "final tail complete."
    long_body = f"{prose_1} {boundary_link_md} {prose_2} {boundary_code} {long_tail}"
    expected_long_mrkdwn = (
        f"{lead_mrkdwn}{prose_1} {boundary_link_slack} {prose_2} {boundary_code} {long_tail}"
    )
    assert len(long_body) > 5900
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

    # Long fenced block (2988 chars, starting a new section after the lead) immediately followed
    # on the next line by a documentation link crossing the 3000-char section boundary: trailing
    # newline stays outside the fence token so the link converts and splits cleanly without
    # slicing through the URL.
    ftl_doc_md = "[docs](https://example.com/docs)"
    ftl_doc_slack = "<https://example.com/docs|docs>"
    ftl_payload = "d" * 2980
    ftl_body = f"```\n{ftl_payload}\n```\n{ftl_doc_md}"
    expected_ftl_mrkdwn = f"{lead_mrkdwn}```\n{ftl_payload}\n```\n{ftl_doc_slack}"
    assert len(expected_ftl_mrkdwn) > 3000
    res_ftl = _run_slack(proj, env, "send", "--kind", "fyi", ftl_body)
    assert res_ftl.returncode == 0, res_ftl.stderr

    # Oversized inline code span > 3000 chars splits cleanly with balanced backticks on every
    # chunk and preserves all tokens in order.
    ov_tokens = [f"tok{i:03d}" for i in range(520)]
    ov_inner = " ".join(ov_tokens)
    ov_body = f"`{ov_inner}`"
    assert len(ov_body) > 3000
    res_ov = _run_slack(proj, env, "send", "--kind", "fyi", ov_body)
    assert res_ov.returncode == 0, res_ov.stderr

    # Long single-paragraph prose with a bold instruction crossing the 3000-char boundary keeps
    # the entire *review required* span intact so no section contains unmatched asterisks.
    bold_prose = " ".join(["word"] * 598)
    assert len(bold_prose) == 2989
    bold_phrase_md = "**review required**"
    bold_phrase_slack = "*review required*"
    bold_tail = "after emphasis complete."
    bold_long_body = f"{bold_prose} {bold_phrase_md} {bold_tail}"
    res_bold_long = _run_slack(proj, env, "send", "--kind", "fyi", bold_long_body)
    assert res_bold_long.returncode == 0, res_bold_long.stderr

    # Footer deduplication checks visible text: item keys present only in link destinations stay
    # in the footer, while keys visible in the link label are omitted.
    res_item_md_url = _run_slack(
        proj, env, "send", "--kind", "fyi", "--item", "UI-1",
        "Check [build results](https://example.com/builds?item=UI-1).",
    )
    assert res_item_md_url.returncode == 0, res_item_md_url.stderr

    res_item_slack_url = _run_slack(
        proj, env, "send", "--kind", "fyi", "--item", "UI-1",
        "Check <https://example.com/builds?item=UI-1|build results>.",
    )
    assert res_item_slack_url.returncode == 0, res_item_slack_url.stderr

    res_item_md_label = _run_slack(
        proj, env, "send", "--kind", "fyi", "--item", "UI-1",
        "Check [UI-1 results](https://example.com/builds?item=UI-1).",
    )
    assert res_item_md_label.returncode == 0, res_item_md_label.stderr

    posts = [json.loads(line) for line in posts_log.read_text(encoding="utf-8").splitlines()]
    assert len(posts) == 10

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
    assert "```a`b **bold** c```" in md_section
    assert "`plain`" in md_section
    assert "``` `quoted` ```" in md_section
    assert not re.search(r"(?<!`)``(?!`)", md_section)
    assert "<@U2> <!here> <https://example.com|existing>" in md_section
    assert "```\n## not a heading\n- not a bullet\n**not bold**\n```" in md_section
    assert (
        '```python\nif "`\u200b`\u200b`" not in text:\n    return text\n```'
        in md_section
    )
    assert 'if "```" not in text:' not in md_section
    assert "*Build failed*" in md_section
    assert "**Build* failed*" not in md_section
    assert "*Status: OK*" in md_section
    assert "*Status: *OK**" not in md_section
    assert "~~~" not in md_section
    assert "```\n## Example\n- option\n**literal**\n```" in md_section
    assert "```\n`\u200b`\u200b`\nnested\n`\u200b`\u200b`\n```" in md_section
    assert "• ```sh\n  echo '**literal**'\n  ```\n• *Next*" in md_section
    assert "<https://example.com/build|API -&gt; worker>" in md_section
    assert "<https://example.com/x|A &amp; B &lt;C&gt;>" in md_section
    assert "<https://example.com/pr|[UI] Fix login>" in md_section
    assert "<https://example.com/ops|ping -&gt; ops> <@U2>" in md_section
    assert "<https://example.com/direct> <@U2>" in md_section
    assert "<https://example.com/ref|see and> <!here> <https://other.example|other>" in md_section
    assert "<https://example.com/cmd|run> `a -> b`" in md_section
    links_line = next(line for line in md_section.splitlines() if line.startswith("Links: "))
    assert not re.search(r"<[^>\n]*<", links_line)

    md_footer = posts[0]["blocks"][-1]
    assert md_footer["block_id"] == "forge:U1:main"
    # Coordinator "Ravi" matches person "ravi" -> deduplicated; no auto-detected hostname.
    assert md_footer["elements"][0]["text"] == "⚒️ Ukti · Ravi (main) · UI-1"

    # Item already in body -> omitted from footer.
    item_footer = posts[1]["blocks"][-1]["elements"][0]["text"]
    assert item_footer == "⚒️ Ukti · Ravi (main)"

    # Split sections stay within Slack's 3000-char limit, keep every character in exact order,
    # preserve both boundary tokens intact, and keep block_id on footer.
    long_blocks = posts[2]["blocks"]
    section_blocks = [b for b in long_blocks if b["type"] == "section"]
    assert len(section_blocks) == 4
    assert all(len(b["text"]["text"]) <= 3000 for b in section_blocks)
    assert section_blocks[0]["text"]["text"] == lead_mrkdwn.rstrip("\n")
    assert section_blocks[1]["text"]["text"] == prose_1
    assert section_blocks[2]["text"]["text"].startswith(boundary_link_slack)
    assert section_blocks[3]["text"]["text"].startswith(boundary_code)
    reconstructed_long = f"{section_blocks[0]['text']['text']}\n" + " ".join(
        b["text"]["text"] for b in section_blocks[1:]
    )
    assert reconstructed_long == expected_long_mrkdwn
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

    # Fenced block immediately followed by a link crossing 3000 chars splits at the newline
    # between them, keeping both the fence and the Slack link intact.
    ftl_blocks = posts[4]["blocks"]
    ftl_sections = [b for b in ftl_blocks if b["type"] == "section"]
    assert len(ftl_sections) == 3
    assert all(len(b["text"]["text"]) <= 3000 for b in ftl_sections)
    assert ftl_sections[0]["text"]["text"] == lead_mrkdwn.rstrip("\n")
    assert ftl_sections[1]["text"]["text"].count("```") == 2
    assert ftl_sections[2]["text"]["text"] == ftl_doc_slack
    assert "\n".join(b["text"]["text"] for b in ftl_sections) == expected_ftl_mrkdwn

    # Oversized inline code span splits with balanced single backticks and full content preserved.
    ov_blocks = posts[5]["blocks"]
    ov_sections = [b for b in ov_blocks if b["type"] == "section"]
    assert len(ov_sections) >= 3
    assert all(len(b["text"]["text"]) <= 3000 for b in ov_sections)
    assert ov_sections[0]["text"]["text"] == lead_mrkdwn.rstrip("\n")
    extracted_ov: list[str] = []
    for sec in ov_sections[1:]:
        sec_text = sec["text"]["text"]
        assert sec_text.startswith("`") and sec_text.endswith("`")
        assert sec_text.count("`") == 2
        extracted_ov.append(sec_text[1:-1])
    assert " ".join(extracted_ov) == ov_inner

    # Bold phrase near the 3000-char boundary stays intact in one section with balanced asterisks.
    bold_blocks = posts[6]["blocks"]
    bold_sections = [b for b in bold_blocks if b["type"] == "section"]
    assert len(bold_sections) == 3
    assert all(len(b["text"]["text"]) <= 3000 for b in bold_sections)
    assert all(b["text"]["text"].count("*") % 2 == 0 for b in bold_sections)
    assert bold_sections[1]["text"]["text"] == bold_prose
    assert bold_sections[2]["text"]["text"] == f"{bold_phrase_slack} {bold_tail}"
    reconstructed_bold = f"{bold_sections[0]['text']['text']}\n" + " ".join(
        b["text"]["text"] for b in bold_sections[1:]
    )
    assert reconstructed_bold == f"{lead_mrkdwn}{bold_prose} {bold_phrase_slack} {bold_tail}"

    # Item key only in Markdown or Slack link URL stays in the footer; key in label is omitted.
    assert posts[7]["blocks"][-1]["elements"][0]["text"] == "⚒️ Ukti · Ravi (main) · UI-1"
    assert posts[8]["blocks"][-1]["elements"][0]["text"] == "⚒️ Ukti · Ravi (main) · UI-1"
    assert posts[9]["blocks"][-1]["elements"][0]["text"] == "⚒️ Ukti · Ravi (main)"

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
