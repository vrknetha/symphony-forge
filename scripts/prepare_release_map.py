"""Prepare Forge's test map before the release tag."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from forge.function_map import ARTIFACT, combine


def github(path):
    return json.loads(subprocess.check_output(["gh", "api", "repos/{owner}/{repo}/" + path]))


def prepare(commit, scratch):
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Use the full cut commit identifier.")
    scratch.mkdir(parents=True, exist_ok=True)
    output = scratch / ARTIFACT
    output.unlink(missing_ok=True)
    result = github(f"commits/{commit}/status")
    status = next((s for s in result["statuses"] if s["context"] == "forge-full-suite"), {})
    prefix = result["repository"]["html_url"] + "/actions/runs/"
    link = re.fullmatch(re.escape(prefix) + r"([0-9]+)", status.get("target_url") or "")
    if result["sha"] != commit or status.get("state") != "success" or not link:
        raise ValueError("The cut commit needs a successful forge-full-suite status with a run link.")
    run_id = link[1]
    run = github(f"actions/runs/{run_id}")
    if (str(run["id"]) != run_id or run["head_sha"] != commit or run["conclusion"] != "success"
            or run["path"] != ".github/workflows/forge.yml" or run["head_branch"] != "main"
            or run["event"] not in ("schedule", "workflow_dispatch")):
        raise ValueError("The linked run must pass the Linux full suite on main at the cut commit.")

    with TemporaryDirectory(dir=scratch) as folder:
        traces = Path(folder)
        download = subprocess.run(["gh", "run", "download", run_id, "--pattern",
                                   "forge-function-traces-*", "--dir", folder])
        if download.returncode:
            raise ValueError("GitHub did not supply the trace files for the linked Linux run.")
        for shard in traces.rglob("run.json"):
            if json.loads(shard.read_text("utf-8"))["run"] != run_id:
                raise ValueError("The trace files belong to another run.")
        combine(commit, 6, traces, traces / ARTIFACT)
        (traces / ARTIFACT).replace(output)
    print(f"Prepared {output} from {link[0]}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("commit")
    parser.add_argument("scratch", type=Path)
    args = parser.parse_args()
    try:
        prepare(args.commit, args.scratch)
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"Cannot prepare the release map. {error}\n"
                 "Do not tag. Check GitHub access and the full run for this commit, then try again.")
