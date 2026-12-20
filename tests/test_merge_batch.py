"""A real push must test both changes before its commit can authorize a merge.

The split gate test cannot catch a producer accepting a different run or a
missing group. Exercise the producer in a subprocess with only GitHub replaced.
Run the synced command on the remote tree, with no production test hooks.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import ROOT, _install
from workflow_expression import expression

STORY = "FORGE-MERGEBATCH-1/CI"


def _github():
    args = sys.argv[1:]
    root = Path(os.environ["BATCH_FIXTURE"])
    if args[:2] == ["run", "view"]:
        assert args[2] == "42"
        print((root / "jobs.json").read_text("utf-8"))
        return
    assert args[:2] == ["run", "list"]
    assert args[args.index("--workflow") + 1] == "forge.yml"
    assert args[args.index("--event") + 1] == "push"
    branch = args[args.index("--branch") + 1]
    commit = args[args.index("--commit") + 1]
    remote = subprocess.check_output(["git", "remote", "get-url", "origin"], text=True).strip()
    checkout = root / branch
    subprocess.run(["git", "clone", "-q", "--branch", branch, remote, str(checkout)], check=True)
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip() == commit
    workflow = yaml.load((checkout / ".github/workflows/forge.yml").read_text("utf-8"),
                         Loader=yaml.BaseLoader)
    assert workflow["on"]["push"]["branches"] == ["forge-batch/**"]
    job = workflow["jobs"]["tests"]
    event = {"event_name": "push", "event.deleted": False, "sha": commit}

    def evaluate(value):
        return expression(value.replace("needs.docs-check.outputs.one-group", "''"), **event)

    def active(step):
        guard = step.get("if", "always()").replace("steps.parent-tests.outputs.reuse", "''")
        return evaluate("${{ " + guard + " }}")

    assert active(job)
    if "docs-check" in workflow["jobs"]:
        assert not active(workflow["jobs"]["docs-check"])
    steps = [step for step in job["steps"] if (
        step.get("id") == "parent-tests" or step.get("uses", "").startswith("actions/checkout@")
        or step.get("run", "").startswith(("forge test ", "git remote set-head"))) and active(step)]
    checkout_step = next(s for s in steps if s.get("uses", "").startswith("actions/checkout@"))
    ref = evaluate(checkout_step["with"]["ref"])
    assert ref == commit
    # Checking out the event SHA, as Actions does, leaves HEAD detached.
    subprocess.run(["git", "checkout", "-q", "--detach", ref], cwd=checkout, check=True)
    assert not any(s.get("id") == "parent-tests" for s in steps)
    [command] = [s["run"] for s in steps if "forge test " in s.get("run", "")]
    assert command == "forge test --full"
    [resolve] = [s for s in steps if "git remote set-head" in s.get("run", "")]
    assert resolve["env"]["DEFAULT_BRANCH"] == "${{ github.event.repository.default_branch }}"
    subprocess.run(["git", "remote", "set-head", "origin", "-d"], cwd=checkout, check=True)
    subprocess.run(resolve["run"].replace('"$DEFAULT_BRANCH"', "main").split(), cwd=checkout, check=True)
    groups = [1]
    count = job["env"]["FORGE_GROUPS"]
    if "strategy" in job:
        groups = evaluate(job["strategy"]["matrix"]["group"])
        count = evaluate(count)
    jobs = []
    for group in groups:
        env = os.environ | dict(GITHUB_EVENT_NAME="push", GITHUB_RUN_ID="42",
                                GITHUB_REF="refs/heads/" + branch, GITHUB_SHA=commit,
                                FORGE_GROUP=str(group), FORGE_GROUPS=count)
        ran = subprocess.run([sys.executable, str(Path(sys.argv[0]).with_name("forge")),
                              *command.split()[1:]], env=env, cwd=checkout,
                             capture_output=True, text=True, timeout=60)
        with (root / "output").open("a", encoding="utf-8") as log:
            log.write(ran.stdout + ran.stderr)
        name = re.sub(r"\$\{\{.+?\}\}", lambda m: str(evaluate(
            m[0].replace("matrix.group", str(group)))), job["name"])
        jobs.append(dict(name=name, status="completed", conclusion="failure" if ran.returncode else "success"))
    if "tests-passed" in workflow["jobs"]:
        gate = workflow["jobs"]["tests-passed"]
        assert active(gate)
        jobs.append(dict(name=evaluate(gate["name"]), status="completed", conclusion="success"))
    # Even a green summary cannot stand in for a failed or missing group.
    mode = os.environ["CASE"]
    if mode == "missing":
        jobs.pop(0)
    (root / "jobs.json").write_text(json.dumps({"jobs": jobs}), "utf-8")
    print(json.dumps([dict(databaseId=42, headBranch=branch, headSha="0"*40 if mode == "stale" else commit,
                           status="completed", conclusion="success")]))


@pytest.mark.parametrize("split,mode", [
    ("{group}/2", "pass"), ("--splits 2 --group {group}", "fail"),
    ("{group}/2", "missing"), ("", "pass"), ("", "stale"),
])
def test_2_only_a_complete_combined_run_passes(repo, tmp_path, monkeypatch, split, mode):
    repo.git("switch", "-qc", "fix/combined")
    command = "python suite.py " + split
    settings = (ROOT / "forge.toml").read_text("utf-8")
    settings = re.sub(r"^(test|fast_test|groups) = .*\n", "", settings, flags=re.M)
    repo.write("forge.toml", f'test = "{command}"\nfast_test = "python fast.py"\ngroups = 3\n'
               'full_suite_workflow = "custom.yml"\n' + settings)
    repo.write("suite.py", """import os, sys
from pathlib import Path
assert Path('one.md').is_file() and Path('two.md').is_file()
group = os.environ['FORGE_GROUP']
with (Path(os.environ['BATCH_FIXTURE']) / 'ran').open('a') as out:
    print(group, os.environ['FORGE_GROUPS'], *sys.argv[1:], file=out)
sys.exit(int(os.environ['CASE'] == 'fail' and group == '2'))
""")
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    repo.git("add", "-A")
    target = repo.git("commit-tree", repo.git("write-tree"), "-p", "HEAD", "-m", "CI setup")
    repo.git("push", "origin", f"{target}:refs/heads/forge-batch/other")
    repo.git("update-ref", "refs/heads/main", target, cwd=repo.git("remote", "get-url", "origin"))
    repo.git("fetch", "origin")
    heads = []
    for name in ("one.md", "two.md"):
        repo.git("read-tree", target)
        repo.write(name, name)
        repo.git("add", name)
        heads.append(repo.git("commit-tree", repo.git("write-tree"), "-p", target, "-m", name))
    monkeypatch.setenv("BATCH_FIXTURE", str(tmp_path))
    monkeypatch.setenv("CASE", mode)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(
        [str(ROOT / "tests"), str(ROOT / "src"), os.environ["PYTHONPATH"]]))
    _install(repo.bin, "gh", f"#!{sys.executable}\nfrom test_merge_batch import _github\n_github()\n")
    checked = subprocess.run([sys.executable, "-c", "from forge.merge_batch import check; "
        "from pathlib import Path; import sys; print(check(Path.cwd(), sys.argv[1], sys.argv[2:]))",
        target, *heads], cwd=repo.path, capture_output=True, text=True, timeout=150)
    assert checked.returncode == 0, checked.stderr
    assert repo.git("ls-remote", "origin", "refs/heads/forge-batch/*").split() == [
        target, "refs/heads/forge-batch/other"]
    [checkout] = (tmp_path / "forge-batch").iterdir()
    sha = repo.git("rev-parse", "HEAD", cwd=checkout)
    assert [repo.git("rev-parse", sha + suffix) for suffix in ("^1^1", "^1^2", "^2")] == [target, *heads]
    output = (tmp_path / "output").read_text("utf-8")
    expected = [f"{n} 2 " + split.replace("{group}", str(n)) for n in (1, 2)] if split else ["1 1"]
    assert (tmp_path / "ran").is_file(), output
    assert (tmp_path / "ran").read_text().splitlines() == expected, output
    assert checked.stdout.strip() == (sha if mode == "pass" else ""), output
    if not split and mode == "pass":
        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
        monkeypatch.setenv("GITHUB_REF", "refs/heads/forge-batch/" + checkout.name)
        monkeypatch.setenv("GITHUB_RUN_ID", "42")
        monkeypatch.setenv("FORGE_GROUP", "1")
        monkeypatch.setenv("GITHUB_SHA", target)
        refused = repo.forge("test", "--full", cwd=checkout)
        assert refused.returncode and "does not match the pushed commit" in refused.stdout + refused.stderr
