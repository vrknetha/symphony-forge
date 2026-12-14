"""Exercise the package cut commands with GitHub as the only fake."""
import gzip
import json
import shlex
import subprocess
import sys

import pytest

from conftest import ROOT, _install

STORY = "FORGE-PRTESTS-1"


@pytest.mark.platform
def test_3_release_cut_publishes_the_exact_map(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    repo.write("src/forge/release-notes/v1.0.0.md", "Cut notes\n")
    repo.git("add", "src")
    repo.git("commit", "-qm", "Record cut notes")
    sha = repo.git("rev-parse", "HEAD")
    scratch = tmp_path / "cut"
    scratch.mkdir()
    guide = (ROOT / "docs/guide.md").read_text("utf-8")
    prepare = next(line.strip() for line in guide.splitlines() if "scripts/prepare_release_map.py" in line)
    publish = next(part for part in guide.split("`") if "gh release create vX.Y.Z" in part)

    def command(text):
        return [arg.replace("<scratch>", scratch.as_posix()).replace("vX.Y.Z", "v1.0.0")
                for arg in shlex.split(text.replace("<full cut SHA>", sha))]

    _install(repo.bin, "gh", f"#!{sys.executable}\n" + """
import json, shutil, sys
from pathlib import Path
root = Path(__file__).resolve().parent.parent
args = sys.argv[1:]
with (root / "calls").open("a") as log:
    print(json.dumps(args), file=log)
if args[0] == "api":
    print(json.dumps(json.loads((root / "api").read_text())[args[1]]))
elif args[:2] == ["run", "download"]:
    for path in (root / args[2]).glob(args[args.index("--pattern") + 1]):
        shutil.copytree(path, Path(args[args.index("--dir") + 1]) / path.name)
elif args[:2] == ["release", "create"]:
    for asset in args[3:args.index("--notes-file")]:
        shutil.copy(asset, root)
    (root / "notes").write_text(sys.stdin.read())
else:
    sys.exit(1)
""")
    url = "https://github.com/acme/forge"
    status = dict(context="forge-full-suite", state="success", target_url=url + "/actions/runs/42")
    run = dict(id=42, head_sha=sha, conclusion="success", head_branch="main",
               path=".github/workflows/forge.yml", event="schedule")
    nodes = []
    for group in range(1, 7):
        folder = tmp_path / "42" / f"forge-function-traces-{group}"
        folder.mkdir(parents=True)
        meta = dict(run="42", commit=sha, group=group, groups=6, python="3.11.9", sources={})
        (folder / "run.json").write_text(json.dumps(meta))
        (folder / "passed").write_text('["session.jsonl"]')
        node = f"tests/test_cut.py::test_{group}"
        nodes.append(node)
        result = dict(passed=[node], mandatory=[], children={}, unsafe=[],
                      functions=[["src/forge/cli.py", "main", 1, [node]]])
        rows = [("start", [True, None]), ("collection", [node]), ("finish", result)]
        (folder / "session.jsonl").write_text("".join(
            json.dumps(["42", sha, group, kind, row]) + "\n" for kind, row in rows))

    def cut(*, evidence=status, workflow=run):
        api = {"repos/{owner}/{repo}/commits/" + sha + "/status":
               dict(sha=sha, repository=dict(html_url=url), statuses=[evidence]),
               "repos/{owner}/{repo}/actions/runs/42": workflow}
        (tmp_path / "api").write_text(json.dumps(api))
        prepared = subprocess.run(command(prepare), cwd=ROOT, capture_output=True, text=True, timeout=60)
        if prepared.returncode:
            return prepared
        show, create = publish.split(" | ")
        notes = subprocess.check_output(command(show), cwd=repo.path, text=True, timeout=10)
        return subprocess.run(command(create), input=notes, cwd=repo.path,
                              capture_output=True, text=True, timeout=10)

    (scratch / "wheels").mkdir()
    (scratch / "wheels/SHA256SUMS").write_text("wheel checksums")
    asset = "forge-function-map.json.gz"
    for event in ("schedule", "workflow_dispatch"):
        uploaded = cut(workflow=dict(run, event=event))
        assert uploaded.returncode == 0, uploaded.stdout + uploaded.stderr
        with gzip.open(tmp_path / asset, "rt") as stream:
            data = json.load(stream)
        assert data["commit"] == sha and data["tests"] == nodes
        assert (tmp_path / "notes").read_text() == "Cut notes\n"
        assert (tmp_path / "SHA256SUMS").read_text() == "wheel checksums"
        (tmp_path / asset).unlink()

    def refused(reason, **changes):
        failed = cut(**changes)
        assert failed.returncode != 0 and reason in failed.stderr, failed.stderr
        assert not (scratch / asset).exists()
        assert not (tmp_path / asset).exists()

    refused("forge-full-suite", evidence=dict(status, state="failure"))
    refused("forge-full-suite", evidence=dict(status, context="other"))
    for change in (dict(head_sha="0" * 40), dict(conclusion="failure"), dict(head_branch="other"),
                   dict(path=".github/workflows/other.yml"), dict(event="pull_request")):
        refused("Linux", workflow=run | change)
    (folder / "run.json").write_text(json.dumps(dict(meta, run="99")))
    refused("another run")
    (folder / "run.json").unlink()
    refused("missing shards")
    calls = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
    assert not any(call[:2] == ["workflow", "run"] for call in calls)
    assert len([call for call in calls if call[:2] == ["release", "create"]]) == 2
