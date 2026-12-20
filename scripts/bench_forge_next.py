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
if os.environ.get("BENCH_GH_OFFLINE") == "1":
    sys.exit(69)
key = hashlib.sha256(json.dumps(args).encode()).hexdigest()
folder = pathlib.Path(os.environ["BENCH_RESPONSES"])
file = folder / (key + ".json")

def fields(argv):
    for index, arg in enumerate(argv):
        if arg == "--json" and index + 1 < len(argv):
            return index, argv[index + 1].split(",")
        if arg.startswith("--json="):
            return index, arg.partition("=")[2].split(",")
    return None, None

def without_fields(argv):
    index, selected = fields(argv)
    if index is None:
        return argv
    return argv[:index] + argv[index + (2 if argv[index] == "--json" else 1):]

record = json.loads(file.read_text()) if file.exists() else None
projected = False
if record is None:
    requested_index, requested = fields(args)
    if args[:2] == ["pr", "list"] and requested_index is not None:
        matches = []
        for candidate in folder.glob("*.json"):
            saved = json.loads(candidate.read_text())
            saved_index, saved_fields = fields(saved.get("args", []))
            if (saved_index is not None and without_fields(saved["args"]) == without_fields(args)
                    and set(requested) <= set(saved_fields)):
                matches.append((len(set(saved_fields) - set(requested)), saved))
        if matches:
            matches.sort(key=lambda match: match[0])
            record = matches[0][1]
            projected = True
            if len(matches) > 1 and matches[0][0] == matches[1][0]:
                if matches[0][1] != matches[1][1]:
                    record = None
                    projected = False
if record is None:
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
if projected and record["status"] == 0:
    try:
        rows = json.loads(record["stdout"])
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("Expected a pull request row array")
        _, requested = fields(args)
        record["stdout"] = json.dumps([{field: row[field] for field in requested if field in row}
                                       for row in rows])
    except (KeyError, TypeError, ValueError):
        with open(os.environ["BENCH_MISSES"], "a") as log:
            log.write(json.dumps(args) + "\\n")
        sys.exit(78)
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


def snapshot_counts(top, env, inventory, rev=SNAPSHOT, verify_pinned=True):
    files = run("git", "ls-tree", "-r", "--name-only", rev, ".factory", cwd=top, env=env)[0].splitlines()
    history = run("git", "log", "--first-parent", "--format=%B%x00", rev, cwd=top, env=env)[0]
    counts = {
        "factory_files": len(files),
        "fix_files": sum(path.startswith(b".factory/fixes/") for path in files),
        "timing_commits": sum(b"<!-- forge:time-record " in body for body in history.split(b"\0")),
        "start_tags": sum(ref.startswith("refs/tags/forge-start/") for ref in inventory),
    }
    if verify_pinned and (counts["factory_files"], counts["fix_files"], counts["timing_commits"]) != (1659, 1056, 1036):
        raise SystemExit(f"Snapshot counts differ from the verified baseline: {counts}.")
    return counts


def growth_manifest(bundle):
    sidecar = Path(str(bundle) + ".json")
    try:
        data = json.loads(sidecar.read_text())
        refs = data["refs"]
        fix_paths = data["fix_paths"]
        plan_paths = data["plan_paths"]
        if (data["added_fixes"] != len(fix_paths) or data["added_plans"] != len(plan_paths)
                or data["added_fixes"] < 1056 or not plan_paths):
            raise ValueError("growth counts do not match the declared paths")
        if len(set(fix_paths)) != len(fix_paths) or len(set(plan_paths)) != len(plan_paths):
            raise ValueError("growth paths must be unique")
        return {**data, "sidecar": str(sidecar), "refs": refs}
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise SystemExit(f"Invalid grown bundle sidecar {sidecar}: {error}") from error


def board_items(board):
    rows = {}
    pending = list(board["items"])
    while pending:
        row = pending.pop()
        rows[row["id"]] = row
        pending.extend(row.get("children", []))
    return rows


def compare_dependencies(current, pinned, fix_ids, plan_ids):
    old = {row["id"]: row for row in pinned["dependency_maps"]}
    new = {row["id"]: row for row in current["dependency_maps"]}
    if not old.keys() <= new.keys() or new.keys() - old.keys() - plan_ids:
        raise SystemExit("Grown history added or removed an unexpected dependency map.")
    for key, row in old.items():
        updated = new[key]
        if key != "fixes":
            if updated != row:
                raise SystemExit(f"Grown history changed the existing {key} dependency map.")
            continue
        old_parts = {part["id"]: part for part in row["parts"]}
        new_parts = {part["id"]: part for part in updated["parts"]}
        if any(new_parts.get(part_id) != part for part_id, part in old_parts.items()):
            raise SystemExit("Grown history changed existing fix dependencies.")
        if set(new_parts) - set(old_parts) - fix_ids:
            raise SystemExit("Grown history added an undeclared fix dependency.")


def compare_growth(growth, plans, manifest, output, pinned_output):
    allowed = {"items", "releases", "team", "daily_start_to_merge", "dependency_maps"}
    for name in ("fresh-board.json", "fresh-board-trimmed.json"):
        current = json.loads((output / "normalized" / name).read_text())
        pinned = json.loads((pinned_output / "normalized" / name).read_text())
        changed = {key for key in current.keys() | pinned.keys()
                   if current.get(key) != pinned.get(key)}
        if changed - allowed:
            raise SystemExit(f"Grown history changed unrelated {name} fields: {sorted(changed - allowed)}")
        old_items, new_items = board_items(pinned), board_items(current)
        if any(new_items.get(key) != value for key, value in old_items.items()):
            raise SystemExit(f"Grown history changed or removed existing rows in {name}.")
        fix_ids = {Path(path).stem for path in growth["fix_paths"]}
        plan_ids = {Path(path).stem for path in growth["plan_paths"]}
        additions = set(new_items) - set(old_items)
        unexpected = {key for key in additions if key not in fix_ids and key not in plan_ids
                      and not any(key.startswith(story + "/") for story in plan_ids)}
        missing = (fix_ids | plan_ids) - additions if name == "fresh-board.json" else set()
        if missing or unexpected:
            raise SystemExit(f"Grown history rows do not match declared records in {name}: "
                             f"missing={sorted(missing)}, "
                             f"unexpected={sorted(unexpected)}")
        if name == "fresh-board.json":
            grown_tags = {ref.removeprefix("refs/tags/") for ref in growth["refs"]
                          if ref.startswith(f"refs/tags/{growth['base']}-bench.")}
            if (any(new_items[item].get("released_in") not in grown_tags
                    for item in fix_ids | plan_ids)
                    or not grown_tags <= set(row["tag"] for row in current["releases"])):
                raise SystemExit("Added records are missing from their declared older releases.")
        old_releases = {row["tag"]: row for row in pinned["releases"]}
        new_releases = {row["tag"]: row for row in current["releases"]}
        if any(new_releases.get(tag) != row for tag, row in old_releases.items()):
            raise SystemExit(f"Grown history changed an existing release in {name}.")
        compare_dependencies(current, pinned, fix_ids, plan_ids)
    for variant, keys in manifest["plans"].items():
        expected = [*keys, *(Path(path).stem for path in growth["plan_paths"])]
        if plans[variant] != expected:
            raise SystemExit(f"Grown history changed the selected {variant} plans.")
        for key in keys:
            name = f"{variant}-plan-{key}.md"
            if (output / "normalized" / name).read_bytes() != (pinned_output / "normalized" / name).read_bytes():
                raise SystemExit(f"Grown history changed the existing plan response {key}.")
    queue_files = ("fresh-next.txt", "upgraded-next.txt", "next-01.txt")
    for name in queue_files:
        current = (output / "normalized" / name).read_bytes()
        pinned = (pinned_output / "normalized" / name).read_bytes()
        current = re.sub(rb"^How the factory is doing: .+$",
                         b"How the factory is doing: <history metrics>", current, flags=re.MULTILINE)
        pinned = re.sub(rb"^How the factory is doing: .+$",
                        b"How the factory is doing: <history metrics>", pinned, flags=re.MULTILINE)
        if current != pinned:
            raise SystemExit(f"Grown history changed the active queue in {name}.")


def measure(args, source, output, scratch):
    inputs = output / "inputs" if args.capture else args.replay.resolve()
    growth = growth_manifest(args.grown_bundle.resolve()) if args.grown_bundle else None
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
        inventory = growth["refs"] if growth else manifest["refs"]

    remote, top = scratch / "origin.git", scratch / "checkout"
    bundle = args.grown_bundle.resolve() if growth else inputs / "snapshot.bundle"
    run("git", "clone", "--bare", "-b", "main", str(bundle), str(remote), cwd=scratch, env=env)
    if refs(remote, env) != inventory or (not growth and inventory.get("refs/heads/main") != SNAPSHOT):
        raise SystemExit("Bundle refs differ from the declared inventory.")
    run("git", "clone", "--no-local", "-b", "main", str(remote), str(top), cwd=scratch, env=env)
    if growth:
        base_ref = f"refs/tags/{growth['base']}"
        growth_tags = [ref for ref in inventory if ref.startswith(base_ref + "-bench.")]
        if base_ref not in inventory or len(growth_tags) < 2:
            raise SystemExit("The grown fixture needs its base release and two older benchmark releases.")
        run("git", "merge-base", "--is-ancestor", growth["base"], "refs/tags/v1.2.58", cwd=top, env=env)
        for tag in growth_tags:
            run("git", "merge-base", "--is-ancestor", tag.removeprefix("refs/tags/"),
                "refs/tags/v1.2.58", cwd=top, env=env)
        tracked = set(run("git", "ls-tree", "-r", "--name-only", "main", cwd=top, env=env)[0]
                      .decode().splitlines())
        added_paths = set(growth["fix_paths"]) | set(growth["plan_paths"])
        missing = sorted(added_paths - tracked)
        if missing:
            raise SystemExit(f"The grown bundle is missing declared added paths: {missing[:5]}.")
        merge_log = run("git", "log", "--first-parent", "--merges", "--diff-merges=first-parent",
                        "--diff-filter=A", "--no-renames", "--format=%x00%H%x00", "--name-only",
                        f"{growth['base']}..main", "--", ".factory/fixes", "plans", cwd=top, env=env)[0]
        groups = merge_log.decode().split("\0")[1:]
        added_by_merge = {path for commit_paths in zip(groups[::2], groups[1::2])
                          for path in commit_paths[1].splitlines()}
        if added_paths - added_by_merge:
            raise SystemExit("Some declared grown records were not added by real first-parent merges.")
        release_ancestors = set()
        for tag in growth_tags:
            release_ancestors.update(run("git", "rev-list", "--first-parent",
                                         tag.removeprefix("refs/tags/"), cwd=top, env=env)[0]
                                     .decode().splitlines())
        merge_commits = {commit for commit, paths in zip(groups[::2], groups[1::2])
                         if added_paths.intersection(paths.splitlines())}
        if not merge_commits <= release_ancestors:
            raise SystemExit("Grown records were not included in the older release tags.")
    env["PYTHONPATH"] = str(top / "src")
    if args.candidate_source:
        candidate_source = args.candidate_source.resolve()
        if not (candidate_source / "src" / "forge" / "__init__.py").is_file():
            raise SystemExit(f"Candidate source is not a Forge checkout: {candidate_source}")
        env["PYTHONPATH"] = str(candidate_source / "src")
    versions = {
        "python": platform.python_version(),
        "git": run("git", "--version", cwd=top, env=env)[0].decode().strip(),
        "forge": run(sys.executable, "-c", "import forge; print(forge.__version__)", cwd=top, env=env)[0].decode().strip(),
    }
    pinned_versions = versions if args.capture else manifest["versions"]
    if versions != pinned_versions:
        raise SystemExit(f"Runtime differs from the captured baseline: {versions} != {pinned_versions}.")

    counts = snapshot_counts(top, env, inventory, rev="main" if growth else SNAPSHOT,
                             verify_pinned=not growth)
    if growth and counts["fix_files"] < 2 * 1056:
        raise SystemExit(f"The grown fixture has fewer than twice the pinned fixes: {counts}.")

    def cold(*command, save=None, code=CLI, upgraded=False, command_env=None):
        cache = top / ".git" / "forge"
        if cache.exists():
            shutil.rmtree(cache)
        if upgraded:
            cache.mkdir()
            shutil.copyfile(inputs / "past-people.json", cache / "past-people.json")
        before = time.perf_counter()
        stdout, stderr = run(sys.executable, "-c", code, *command, cwd=top, env=command_env or env)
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
    growth_plan_ids = [Path(path).stem for path in growth["plan_paths"]] if growth else []
    for variant, branch in worktrees.items():
        if branch:
            run("git", "worktree", "add", "-b", branch, str(scratch / "linked"),
                f"origin/{branch}", cwd=top, env=env)
        full = output / f"{variant}-board.json"
        upgraded = variant == "upgraded"
        cold("board", "--out", str(full), save=f"{variant}-board-export.txt", upgraded=upgraded)
        if variant == "fresh":
            offline_full = output / "fresh-board-offline.json"
            cold("board", "--out", str(offline_full), save="fresh-board-offline-export.txt",
                 command_env={**env, "BENCH_GH_OFFLINE": "1"})
        cold("board", "--json", save=f"{variant}-board-trimmed.json", upgraded=upgraded)
        board = json.loads(full.read_bytes())
        items = board["items"]
        if growth:
            plans[variant] = [*manifest["plans"][variant], *growth_plan_ids]
        else:
            released = next(row["id"] for row in reversed(items)
                            if row["kind"] == "story" and row.get("released_in"))
            unreleased = next(row["id"] for row in items if row["kind"] == "story" and
                              row.get("stage") == "done" and not row.get("released_in"))
            plans[variant] = [released, unreleased, WORKTREE.split("/")[1], "FORGE-NO-SUCH-PLAN-1"]
        release_by_id = {row["id"]: row.get("released_in") for row in items if row["kind"] == "story"}
        for key in plans[variant]:
            cold(key, code=PLAN, save=f"{variant}-plan-{key}.md", upgraded=upgraded)
            tag = release_by_id.get(key)
            if tag:
                approved = run("git", "show", f"{tag}:plans/{key}.md", cwd=top, env=env)[0]
                if (output / f"{variant}-plan-{key}.md").read_bytes() != approved:
                    raise SystemExit(f"Plan response {key} differs from its approved release plan.")
        if branch is None:
            cold("next", save=f"{variant}-next.txt", upgraded=upgraded)

    times = []
    for index in range(1 if args.verify else args.samples):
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
    if growth:
        report["growth"] = {key: growth[key] for key in
                            ("base", "added_fixes", "added_plans", "fix_paths", "plan_paths")}
    write_json(output / "times.json", {
        "samples_seconds": times, "min": min(times), "median": statistics.median(times),
        "p95_nearest_rank": sorted(times)[math.ceil(.95 * len(times)) - 1], "max": max(times),
        "sample_count": len(times),
    })
    write_json(output / "report.json", report)
    if args.capture:
        write_json(inputs / "manifest.json", report)
    elif not growth:
        changed = sorted(name for name in checksums.keys() | manifest["checksums"].keys()
                         if checksums.get(name) != manifest["checksums"].get(name))
        if changed:
            raise SystemExit(f"Replay differs in {changed}. Raw outputs and timing are in {output}.")
    if growth:
        compare_growth(growth, plans, manifest, output, args.pinned_baseline.resolve())
    if args.compare_baseline:
        baseline = args.compare_baseline.resolve()
        baseline_report = json.loads((baseline / "report.json").read_text())
        baseline_times = json.loads((baseline / "times.json").read_text())
        if report["host"] != baseline_report["host"] or versions != baseline_report["versions"]:
            raise SystemExit("Baseline and candidate timings must use the same host and runtime.")
        if growth and report.get("growth") != baseline_report.get("growth"):
            raise SystemExit("Baseline and candidate must use the same grown fixture.")
        if checksums != baseline_report["checksums"]:
            raise SystemExit("Candidate outputs differ from the matching baseline outputs.")
        baseline_samples = baseline_times["samples_seconds"]
        if not args.verify and len(times) != len(baseline_samples):
            raise SystemExit("Baseline and candidate must use the same matched sample count.")
        limit = baseline_times["max"]
        comparison = {
            "baseline": str(baseline),
            "baseline_max_seconds": limit,
            "baseline_samples_seconds": baseline_samples,
            "matched_samples_seconds": list(zip(baseline_samples, times)),
            "candidate_median_seconds": statistics.median(times),
            "candidate_p95_seconds": sorted(times)[math.ceil(.95 * len(times)) - 1],
            "candidate_samples_seconds": times,
            "verified_only": args.verify,
            "passed": (args.verify or (statistics.median(times) <= limit
                       and sorted(times)[math.ceil(.95 * len(times)) - 1] <= limit)),
        }
        write_json(output / "comparison.json", comparison)
        if not comparison["passed"]:
            raise SystemExit(f"Candidate median or p95 exceeded the baseline maximum: {comparison}.")
    print((output / "times.json").read_text(), end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", action="store_true")
    mode.add_argument("--replay", type=Path, metavar="INPUTS")
    parser.add_argument("--verify", action="store_true", help="replay outputs once without repeating the benchmark")
    parser.add_argument("--samples", type=int, default=SAMPLES,
                        help=f"matched timing samples for baseline and candidate (default: {SAMPLES})")
    parser.add_argument("--upgrade-evidence", type=Path, help="saved past-people.json from a Forge upgrade")
    parser.add_argument("--candidate-source", type=Path,
                        help="use this checkout's Forge source against the pinned repository history")
    parser.add_argument("--grown-bundle", type=Path,
                        help="use a real-merge grown fixture bundle with its .json ref manifest")
    parser.add_argument("--pinned-baseline", type=Path,
                        help="captured pinned outputs for stable queue and plan checks on a grown fixture")
    parser.add_argument("--compare-baseline", type=Path,
                        help="require exact output parity and compare timings with this baseline run")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.capture != (args.upgrade_evidence is not None):
        parser.error("Supply --upgrade-evidence only with --capture.")
    if args.capture and args.verify:
        parser.error("Use --verify only with --replay.")
    if args.samples < 1:
        parser.error("Use at least one timing sample.")
    if args.capture and args.candidate_source:
        parser.error("Capture the pinned baseline without a candidate source.")
    if args.capture and args.grown_bundle:
        parser.error("Capture the pinned baseline before using a grown replay bundle.")
    if bool(args.grown_bundle) != bool(args.pinned_baseline):
        parser.error("Use --grown-bundle with --pinned-baseline.")
    if args.compare_baseline and not args.candidate_source:
        parser.error("Use --compare-baseline with --candidate-source.")
    source = Path(__file__).resolve().parents[1]
    output = args.output.resolve()
    if output.is_relative_to(source):
        parser.error("Use a new output directory outside the checkout.")
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="forge-next-") as folder:
        measure(args, source, output, Path(folder).resolve())


if __name__ == "__main__":
    main()
