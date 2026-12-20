STORY = "forge-stops-for-the-owner-even-when-the"

from textwrap import indent

import pytest

from test_land import COMMITS, ITEM, _fix, _land, _workers, env, land  # noqa: F401


@pytest.mark.parametrize("outcome", ["repaired", "still-conflicting", "product-decision"])
def test_1_land_gives_the_worker_one_conflict_repair(land, monkeypatch, outcome):
    checkout = _fix(land, "working", worked=True, changes={"README.md": "# Hello, shoppers\n"})
    land.commit(land.repo.path, "README.md", "# Welcome\n")
    land.repo.git("push", "-q", "origin", "main")
    module = land.repo.bin / "claude_agent_sdk" / "__init__.py"
    action = """    import subprocess
    subprocess.run(["git", "merge", "--no-edit", "origin/main"], stdin=subprocess.DEVNULL, timeout=60)
    Path("README.md").write_text("# Welcome, shoppers\\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], check=True, stdin=subprocess.DEVNULL, timeout=60)
    subprocess.run(["git", "commit", "-m", "Keep both greetings"], check=True,
                   stdin=subprocess.DEVNULL, timeout=60)
""" if outcome == "repaired" else "    pass\n"
    question = "Question: Which greeting should shoppers see?"
    if outcome == "product-decision":
        monkeypatch.setenv("STUB_CLAUDE_RESULT", question)
    module.write_text(module.read_text("utf-8").replace(
        indent(COMMITS, "    "), indent(COMMITS.splitlines()[0] + "\n" + action, "    ")), "utf-8")

    done = _land(land)
    [worker] = _workers(land)
    assert "Conflicting files: README.md" in worker["brief"]
    if outcome == "repaired":
        assert done.returncode == 0, done.stdout + done.stderr
        assert f"{ITEM} is ready; a human merges its pull request" in done.stdout
        assert (checkout / "README.md").read_text("utf-8") == "# Welcome, shoppers\n"
    else:
        for stopped in (done, _land(land)):
            assert stopped.returncode == 1, stopped.stdout + stopped.stderr
            assert f"Stopped: {ITEM} needs you." in stopped.stdout
            assert (question if outcome == "product-decision" else "conflicts in README.md") in stopped.stderr
        assert _workers(land) == [worker]
