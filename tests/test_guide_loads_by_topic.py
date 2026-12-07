"""New clients get a smaller coordinator guide with reachable topic guidance."""

from test_setup import _fresh_client

STORY = "FORGE-GUIDECUT-1"
PREVIOUS_GUIDE_SIZE = 243_740


def test_1_init_ships_a_smaller_guide_with_topic_references(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    for host in (".claude", ".codex"):
        folder = client / host / "skills/forge"
        guide = (folder / "SKILL.md").read_text(encoding="utf-8")
        guide_body = guide.split("\n## Known Forge issues\n", 1)[0].rstrip("\n") + "\n"
        assert len(guide_body) <= PREVIOUS_GUIDE_SIZE - 50_000
        actions = guide.split("| The human says | Run |\n", 1)[1].split("\n\n", 1)[0]

        for name, rule in (
            ("slow-ci-reference.md", "Upgrade to the record-commit rerun fix"),
            ("prototype-reference.md", "the plan's demo steps come from the newest"),
            ("adopt-reference.md", "A script that runs only the changed test files must not be"),
        ):
            assert f"]({name})" in actions, name
            assert rule in (folder / name).read_text(encoding="utf-8"), name

        for rule in (
            "| Topic | Question | Options (default first) | Ask by |",
            "Start with `forge next`",
            "use one chat to coordinate the repo",
            "Forge commands remove finished work folders",
            "### Keep CI fast",
            "`forge land <item> <item> ...`",
            "Forge checks each change against the current default branch before a direct merge.",
            "`forge land --all`",
            "Queued checks keep their place",
            "conflict",
            "claim",
            "`forge assign <KEY/TASK> <login>`",
        ):
            assert rule in guide
