"""Capture or replay the pre-prune queue baseline outside the checkout.

Capture needs authenticated gh. Replay uses the recorded responses without GitHub access.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

SNAPSHOT = "786b3d4839d77959915454d27f5b12a0522f0999"
CLOCK = "2026-12-07T17:00:00+00:00"
WORKTREE = "story/FORGE-PRUNE-1"
SAMPLES = 15
NORMALIZATION = [
    "disposable checkout and output roots",
    "board machine load and memory",
    "board agent and test lane sizes",
    "queue capacity counts in Free places and Builds running",
    "JSON object key order",
]
CLI = """from io import BytesIO
from forge import upgrade
from forge.cli import main

def published_version(url, *, timeout):
    if url != upgrade.PYPI:
        raise ValueError(f"Unexpected PyPI request: {url}")
    return BytesIO(b'{"info":{"version":"1.2.58","yanked":false}}')

upgrade.urlopen = published_version
raise SystemExit(main())
"""
PLAN = """import sys
from pathlib import Path
from forge.board_server import Snapshots
sys.stdout.write(Snapshots(Path.cwd()).plan(sys.argv[1]))
"""
# Each GitHub request has a separate response, including stderr and status.
# A replay miss fails the run even if Forge can fall back to Git history.
GH = """import hashlib, json, os, pathlib, subprocess, sys, tempfile
args = sys.argv[1:]
key = hashlib.sha256(json.dumps(args).encode()).hexdigest()
folder = pathlib.Path(os.environ["BENCH_RESPONSES"])
file = folder / (key + ".json")
if not file.exists():
    real = os.environ.get("BENCH_CAPTURE_GH")
    if not real:
        with open(os.environ["BENCH_MISSES"], "a") as log:
            log.write(json.dumps(args) + "\\n")
        sys.exit(78)
    env = {**os.environ, "HOME": os.environ["BENCH_GH_HOME"],
           "GH_REPO": "vrknetha/symphony-forge", "GH_PROMPT_DISABLED": "1",
           "GH_PAGER": "cat", "NO_COLOR": "1"}
    got = subprocess.run([real, *args], env=env, capture_output=True, text=True, timeout=90)
    record = dict(args=args, status=got.returncode, stdout=got.stdout, stderr=got.stderr)
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as out:
        json.dump(record, out)
    try:
        os.link(out.name, file)
    except FileExistsError:
        pass
    finally:
        os.unlink(out.name)
record = json.loads(file.read_text())
sys.stdout.write(record["stdout"])
sys.stderr.write(record["stderr"])
sys.exit(record["status"])
"""


def run(*args, cwd, env, input=None):
    got = subprocess.run(args, cwd=cwd, env=env, input=input, capture_output=True, timeout=240)
    if got.returncode:
        raise SystemExit(f"{shlex.join(map(str, args))} failed ({got.returncode}):\n"
                         f"{got.stderr.decode(errors='replace')}")
    return got.stdout, got.stderr


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def normalize_queue(data):
    data = re.sub(rb"^Free places: \d+ for builders, \d+ for tests\.$",
                  b"Free places: <capacity> for builders, <capacity> for tests.", data, flags=re.MULTILINE)
    return re.sub(rb"^(Builds running: \d+ of )\d+$", rb"\g<1><capacity>", data, flags=re.MULTILINE)


def normalize(path, scratch, output):
    data = path.read_bytes().replace(str(scratch).encode(), b"<benchmark>")
    data = data.replace(str(output).encode(), b"<output>")
    if path.suffix == ".json":
        board = json.loads(data)
        board["machine"].pop("load")
        board["machine"].pop("memory")
        for lane in ("agents", "tests"):
            board["lanes"][lane].pop("size")
        data = (json.dumps(board, sort_keys=True, ensure_ascii=False) + "\n").encode()
    elif path.name.endswith("-next.txt") or path.name == "next-01.txt":
        data = normalize_queue(data)
    return data


def refs(path, env):
    output, _ = run("git", "for-each-ref", "--format=%(refname) %(objectname)", cwd=path, env=env)
    return dict(line.split() for line in output.decode().splitlines())


def capture_refs(source, inputs, scratch, env):
    selected = {"refs/heads/main": SNAPSHOT}
    for ref, oid in refs(source, env).items():
        branch = ref.removeprefix("refs/remotes/origin/")
        if branch != ref and branch.startswith(("fix/", "story/", "task/", "forge/")):
            selected[f"refs/heads/{branch}"] = oid
        if ref.startswith("refs/tags/"):
            selected[ref] = oid
    mirror = scratch / "mirror.git"
    run("git", "clone", "--mirror", "--no-local", str(source), str(mirror), cwd=scratch, env=env)
    changes = [f"delete {ref}" for ref in refs(mirror, env).keys() - selected.keys()]
    changes += [f"update {ref} {oid}" for ref, oid in selected.items()]
    run("git", "update-ref", "--stdin", cwd=mirror, env=env, input=("\n".join(changes) + "\n").encode())
    run("git", "symbolic-ref", "HEAD", "refs/heads/main", cwd=mirror, env=env)
    run("git", "bundle", "create", str(inputs / "snapshot.bundle"), "--branches", "--tags",
        cwd=mirror, env=env)
    return selected


def snapshot_counts(top, env, inventory):
    files = run("git", "ls-tree", "-r", "--name-only", SNAPSHOT, ".factory", cwd=top, env=env)[0].splitlines()
    history = run("git", "log", "--first-parent", "--format=%B%x00", SNAPSHOT, cwd=top, env=env)[0]
    counts = {
        "factory_files": len(files),
        "fix_files": sum(path.startswith(b".factory/fixes/") for path in files),
        "timing_commits": sum(b"<!-- forge:time-record " in body for body in history.split(b"\0")),
        "start_tags": sum(ref.startswith("refs/tags/forge-start/") for ref in inventory),
    }
    if (counts["factory_files"], counts["fix_files"], counts["timing_commits"]) != (1659, 1056, 1036):
        raise SystemExit(f"Snapshot counts differ from the verified baseline: {counts}.")
    return counts


def measure(args, source, output, scratch):
    inputs = output / "inputs" if args.capture else args.replay.resolve()
    if args.capture:
        (inputs / "github").mkdir(parents=True)
        shutil.copyfile(args.upgrade_evidence, inputs / "past-people.json")
    for name in ("home", "config", "tmp", "bin"):
        (scratch / name).mkdir()
    env = {
        "PATH": f"{scratch / 'bin'}{os.pathsep}{os.defpath}",
        "HOME": str(scratch / "home"),
        "XDG_CONFIG_HOME": str(scratch / "config"),
        "TMPDIR": str(scratch / "tmp"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "FORGE_NOW": CLOCK,
        "FORGE_NO_RUNNER": "1",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LC_ALL": "C",
        "TZ": "UTC",
        "BENCH_RESPONSES": str(inputs / "github"),
        "BENCH_MISSES": str(scratch / "missing-github.jsonl"),
    }
    (scratch / "bin" / "git").symlink_to(shutil.which("git") or sys.exit("The benchmark needs Git."))
    gh_fixture = scratch / "bin" / "gh"
    gh_fixture.write_text(f"#!{sys.executable}\n{GH}", encoding="utf-8")
    gh_fixture.chmod(0o700)
    if args.capture:
        env["BENCH_CAPTURE_GH"] = shutil.which("gh") or sys.exit("Capture needs authenticated gh.")
        env["BENCH_GH_HOME"] = str(Path.home())
        env["GH_CONFIG_DIR"] = os.environ.get("GH_CONFIG_DIR",
                                              str(Path.home() / ".config" / "gh"))
        inventory = capture_refs(source, inputs, scratch, env)
    else:
        manifest = json.loads((inputs / "manifest.json").read_text())
        inventory = manifest["refs"]

    remote, top = scratch / "origin.git", scratch / "checkout"
    run("git", "clone", "--bare", "-b", "main", str(inputs / "snapshot.bundle"), str(remote), cwd=scratch, env=env)
    if refs(remote, env) != inventory or inventory.get("refs/heads/main") != SNAPSHOT:
        raise SystemExit("Bundle refs differ from the pinned inventory.")
    run("git", "clone", "--no-local", "-b", "main", str(remote), str(top), cwd=scratch, env=env)
    env["PYTHONPATH"] = str(top / "src")
    versions = {
        "python": platform.python_version(),
        "git": run("git", "--version", cwd=top, env=env)[0].decode().strip(),
        "forge": run(sys.executable, "-c", "import forge; print(forge.__version__)", cwd=top, env=env)[0].decode().strip(),
    }
    if versions != {"python": "3.11.11", "git": "git version 2.47.1", "forge": "1.2.58"}:
        raise SystemExit(f"Use the pinned runtime versions, got {versions}.")

    counts = snapshot_counts(top, env, inventory)

    def cold(*command, save=None, code=CLI, upgraded=False):
        cache = top / ".git" / "forge"
        if cache.exists():
            shutil.rmtree(cache)
        if upgraded:
            cache.mkdir()
            shutil.copyfile(inputs / "past-people.json", cache / "past-people.json")
        before = time.perf_counter()
        stdout, stderr = run(sys.executable, "-c", code, *command, cwd=top, env=env)
        elapsed = time.perf_counter() - before
        misses = Path(env["BENCH_MISSES"])
        if misses.exists():
            raise SystemExit(f"Replay missed GitHub requests:\n{misses.read_text()}")
        if save:
            (output / save).write_bytes(stdout)
            (output / (save + ".stderr")).write_bytes(stderr)
        return elapsed, stdout, stderr

    # The upgraded board starts from the identity history an earlier upgrade saved.
    # The timed linked case starts with an empty cache, like the fresh case.
    worktrees = {"fresh": None, "upgraded": None, "linked": WORKTREE}
    plans = {}
    for variant, branch in worktrees.items():
        if branch:
            run("git", "worktree", "add", "-b", branch, str(scratch / "linked"),
                f"origin/{branch}", cwd=top, env=env)
        full = output / f"{variant}-board.json"
        upgraded = variant == "upgraded"
        cold("board", "--out", str(full), save=f"{variant}-board-export.txt", upgraded=upgraded)
        cold("board", "--json", save=f"{variant}-board-trimmed.json", upgraded=upgraded)
        items = json.loads(full.read_bytes())["items"]
        released = next(row["id"] for row in reversed(items) if row["kind"] == "story" and row.get("released_in"))
        unreleased = next(row["id"] for row in items if row["kind"] == "story" and
                          row.get("stage") == "done" and not row.get("released_in"))
        plans[variant] = [released, unreleased, WORKTREE.split("/")[1], "FORGE-NO-SUCH-PLAN-1"]
        for key in plans[variant]:
            cold(key, code=PLAN, save=f"{variant}-plan-{key}.md", upgraded=upgraded)
        if branch is None:
            cold("next", save=f"{variant}-next.txt", upgraded=upgraded)

    times = []
    for index in range(1 if args.verify else SAMPLES):
        # Prepare the disk cache with the same untimed command each time.
        cold("next")
        elapsed, stdout, stderr = cold("next", save=f"next-{index + 1:02d}.txt")
        sample = normalize_queue(stdout), stderr
        if index == 0:
            queue = sample
        elif sample != queue:
            raise SystemExit(f"Linked queue output changed at sample {index + 1}.")
        times.append(elapsed)
    queues = {name: (output / f"{name}-next.txt").read_bytes() for name in ("fresh", "upgraded")}
    for variant, data in {**queues, "linked": queue[0]}.items():
        numbers = re.findall(rb"^How the factory is doing: .+$", data, re.MULTILINE)
        if len(numbers) != 1:
            raise SystemExit(f"Expected one numbers line in the {variant} queue.")
        (output / f"{variant}-numbers.txt").write_bytes(numbers[0] + b"\n")

    normalized = output / "normalized"
    normalized.mkdir()
    checksums = {}
    for path in sorted(output.iterdir()):
        if not path.is_file() or path.name.startswith("next-") and not path.name.startswith("next-01."):
            continue
        data = normalize(path, scratch, output)
        (normalized / path.name).write_bytes(data)
        checksums[path.name] = hashlib.sha256(data).hexdigest()
    report = {
        "snapshot": SNAPSHOT, "clock": CLOCK, "github_repo": "vrknetha/symphony-forge",
        "versions": versions, "host": platform.platform(), "counts": counts,
        "refs": inventory, "worktrees": worktrees, "plans": plans, "checksums": checksums,
        "pypi_release": "1.2.58",
        "upgrade_evidence": hashlib.sha256((inputs / "past-people.json").read_bytes()).hexdigest(),
        "disk_cache": "One untimed cold-Forge next immediately before each timed sample",
        "normalization": NORMALIZATION,
    }
    write_json(output / "times.json", {
        "samples_seconds": times, "min": min(times), "median": statistics.median(times),
        "p95_nearest_rank": sorted(times)[math.ceil(.95 * len(times)) - 1], "max": max(times),
    })
    write_json(output / "report.json", report)
    if args.capture:
        write_json(inputs / "manifest.json", report)
    else:
        changed = sorted(name for name in checksums.keys() | manifest["checksums"].keys()
                         if checksums.get(name) != manifest["checksums"].get(name))
        if changed:
            raise SystemExit(f"Replay differs in {changed}. Raw outputs and timing are in {output}.")
    print((output / "times.json").read_text(), end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", action="store_true")
    mode.add_argument("--replay", type=Path, metavar="INPUTS")
    parser.add_argument("--verify", action="store_true", help="replay outputs once without repeating the benchmark")
    parser.add_argument("--upgrade-evidence", type=Path, help="saved past-people.json from a Forge upgrade")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.capture != (args.upgrade_evidence is not None):
        parser.error("Supply --upgrade-evidence only with --capture.")
    if args.capture and args.verify:
        parser.error("Use --verify only with --replay.")
    source = Path(__file__).resolve().parents[1]
    output = args.output.resolve()
    if output.is_relative_to(source):
        parser.error("Use a new output directory outside the checkout.")
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="forge-next-") as folder:
        measure(args, source, output, Path(folder).resolve())


if __name__ == "__main__":
    main()
