from guide_text import guide_with_references
STORY = "FORGE-PROTO-1"

TOPICS = (
    "Sign-off person", "Demo workflow", "Users and roles", "Existing systems",
    "Sign-in", "Phone view", "Personal data", "Production host", "Data import", "Email or SMS",
    "Domain", "Backups and uptime", "Log retention",
)


def test_4_sync_gives_both_agents_the_prototype_route_and_signoff_topics(repo):
    # Audit: client sync must deliver the prototype route and the full table to both hosts.
    # Stale or missing guide copies break this contract; other topic tests cover init
    # and cold-read prompts. Keep this command-boundary check without a production seam.
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "client"\n')
    repo.git("checkout", "-q", "-b", "fix/prototype-guidance")
    done = repo.forge("sync")
    assert done.returncode == 0, done.stderr
    copies = {guide_with_references(repo.path / host / "skills/forge/SKILL.md")
              for host in (".claude", ".codex")}
    assert len(copies) == 1
    [skill] = copies
    prototype = skill.split("\n## Prototype\n")[1].split("\n## ")[0]
    # The one-plan flow replaced the separate request for a smallest working build.
    assert "discovery" in prototype and "prototype plan" in prototype
    assert 'decision accept prototype-plan --by "<name>"' in prototype
    assert "demo the prototype" in prototype
    assert "review" in prototype and "sign-off" in prototype and "stories" in prototype
    assert "one" in prototype and "Ask the client" in prototype and "Decide later" in prototype
    _, table = skill.split("\n| Topic |", 1)
    table = "| Topic |" + table.split("\n\n", 1)[0]
    rows = [line.split("|")[1].strip() for line in table.splitlines()
            if line.startswith("| ") and line.split("|")[1].strip() in TOPICS]
    assert rows == list(TOPICS)
    prose = " ".join(prototype.split())
    assert "| Ask by |" in table
    assert "before sign-off" in table
    assert "before the demo" in table
    assert "when a story needs it" in table
    assert "conversation prompts, not gates" in prose
    assert "never blocks planning, review, ordinary close, merge or sign-off" in prose
    assert "| must |" not in table + prototype
    assert "| may wait |" not in table + prototype
    assert "- <Topic>: <answer> (<source>, <YYYY-MM-DD>)" in prototype


def test_5_init_gives_new_client_one_answers_page_with_all_line_formats(repo, gh, tmp_path):
    import subprocess

    client, remote = tmp_path / "client", tmp_path / "client.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(client)], check=True)
    repo.git("remote", "add", "origin", str(remote), cwd=client)
    gh.respond("api", stdout="{}")
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    made = repo.forge("init", "--actions", "yes", cwd=client)
    assert made.returncode == 0, made.stderr
    brief = (client / "docs/product/BRIEF.md").read_text(encoding="utf-8")
    answers = brief.split("\n## Answers\n")[1].split("\n## ")[0]
    for line in ("- <Topic>: <answer> (<source>, <YYYY-MM-DD>)",
                 "- <Topic>: ask the client (<who asked>, <date>)",
                 "- <Topic>: later, when <trigger>"):
        assert line in answers


def test_9_cold_read_instructs_reader_to_resolve_deferred_answers(repo, monkeypatch):
    # The real reader is an LLM; this guards the prompt delivered at the command boundary.
    import json

    from test_worker import calls, install_claude

    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    monkeypatch.delenv("CLAUDECODE", raising=False)
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n'
               'models.grill.claude = { model = "opus", effort = "high" }\n')
    repo.write("plans/roadmap.json", json.dumps({"items": [{"key": "DEMO"}]}))
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Set up cold read")
    repo.git("push", "-q", "origin", "main")
    made = repo.forge("story", "new", "DEMO", "Demo the product")
    assert made.returncode == 0, made.stderr
    log = install_claude(repo, worker=False)
    read = repo.forge("read", "DEMO")
    assert read.returncode == 0, read.stderr
    [call] = calls(log)
    prompt = " ".join(call["brief"].split())
    for instruction in ("docs/product/BRIEF.md", "later", "not known yet", "sensible default",
                        "open decision with its default and effect",
                        "Do not report the missing answer"):
        assert instruction in prompt
    assert "Decide first: <topic>" not in prompt
    assert "Decided: <topic>:" not in prompt
