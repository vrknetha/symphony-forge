"""Reconcile remote branch work before close chooses its review head."""
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from forge import repo
from forge.workflows import merge_checks, slack_post
from forge.workflows.merge_checks import write as write

REFUSALS = {
    "publish": ("GitHub refused to update this pull request, so this command stopped.\n{problem}",
                "{action}, then retry this command"),
    "conflict": ("Merging {default} into {branch} conflicts in {files}.",
                 "forge work {item} to merge the default branch and continue this work, then forge close {item}"),
    "replay_conflict": ("Replaying this fix's own commits onto {default} conflicts in {files}.",
                        "forge work {item} to merge the default branch and continue this work, then forge close {item}"),
    "tests_failed": ("`{command}` failed on this machine; the "
                     "next worker round gets its output.", "forge work {item}"),
    "question": ("The worker is waiting for an answer:\n{question}",
                 'forge work {item} --note "<answer>"'),
    "empty_branch": ("The branch holds no work.{detail}", "forge work {item}"),
}


@contextmanager
def using_worktree(top: Path, item: str):
    """Keep cleanup out from checkout lookup through the last use."""
    from forge import codex
    from forge.workflows import pins

    repo.state_path(item)  # Validate before using the name in a lock path.
    key = repo.forge_dir(top) / ("worktree-" + item.replace("/", "-").casefold())
    with codex._one_at_a_time(key):
        lease = tempfile.NamedTemporaryFile(mode="ab", dir=key.parent,
                                            prefix=f"{key.name}.{os.getpid()}.", suffix=".use", delete=False)
        if not codex._try_lock(lease):
            lease.close()
            Path(lease.name).unlink()
            raise OSError(f"Could not protect worktree for {item}")

    def release() -> None:
        if lease.closed:
            return
        with codex._one_at_a_time(key):
            codex._unlock(lease)
            lease.close()
            Path(lease.name).unlink()

    pins._worktree_releases.add(release)
    try:
        yield
    finally:
        pins._worktree_releases.remove(release)
        release()


@contextmanager
def worktree_cleanup(top: Path, item: str, *, own_merge: bool = False):
    """Hold the guard from the check for active users through removal."""
    from forge import codex

    key = repo.forge_dir(top) / ("worktree-" + item.replace("/", "-").casefold())
    with codex._one_at_a_time(key):
        for path in key.parent.glob(f"{key.name}.*.use"):
            if own_merge and path.name.startswith(f"{key.name}.{os.getpid()}."):
                continue  # This land command is done with its checkout when merge finishes.
            if not codex._dropped_if_dead(path):
                yield False
                return
        yield True


def gh(top: Path, *args: str, item: str = "") -> str:

    action = args[:2]
    accepted_url = ""

    def observed():
        nonlocal accepted_url
        if action == ("pr", "create"):
            def option(name):
                return args[args.index(name) + 1]

            result = repo.run("gh", "pr", "list", "--head", option("--head"), "--base",
                              option("--base"), "--state", "open", "--json", "number,url", cwd=top)
            if result.returncode:
                return None
            rows = json.loads(result.stdout)
            if not isinstance(rows, list):
                return None
            if not rows:
                return False
            accepted_url = rows[0].get("url", "")
            return True if accepted_url else None
        field = "body" if action == ("pr", "edit") else "isDraft"
        result = repo.run("gh", "pr", "view", args[2], "--json", field, cwd=top)
        current = json.loads(result.stdout).get(field) if not result.returncode else None
        if field == "body":
            wanted = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
            return current.replace("\r\n", "\n") == wanted if isinstance(current, str) else None
        return current == ("--undo" in args) if isinstance(current, bool) else None

    done = (write(top, args, observed, item, "the pull request update")
            if item else repo.run("gh", *args, cwd=top))
    if done is None:
        return accepted_url
    if done.returncode:
        problem = (done.stderr or done.stdout or f"exit code {done.returncode}").strip()
        if item and re.search(r"HTTP\s+(401|403)|permission|not accessible by integration", problem, re.I):
            repo.refuse(REFUSALS["publish"], problem=problem,
                        action="sign in with a GitHub account that can update this pull request")
        if action == ("pr", "edit") and "--body-file" in args:
            action_text = ("wait for GitHub's rate limit to reset"
                           if re.search(r"rate[ -]?limit|HTTP\s+429", problem, re.I)
                           else "fix the GitHub problem")
            repo.refuse(close.REFUSALS["publish"], problem=problem, action=action_text)
        if done.stderr.strip() == repo.REFUSALS["no_github"][0]:
            repo.refuse(repo.REFUSALS["no_github"])
        raise subprocess.CalledProcessError(done.returncode, ["gh", *args], done.stdout, done.stderr)
    return done.stdout


def replay_file(top: Path, branch: str) -> Path:
    return repo.forge_dir(top) / f"pending-replay-{branch.replace('/', '-')}.json"


def save_replay(top: Path, branch: str, original: str, lease: str) -> None:
    """Keep the rollback head and lease until the reviewed replay is published."""
    path = replay_file(top, branch)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"original": original, "lease": lease}), encoding="utf-8")
    temporary.replace(path)


def replay_backup_ref(branch: str, original: str) -> str:
    return f"refs/forge/replayed/{branch}/{original}"


def replay_lease(top: Path, item: str, branch: str, original: str,
                 remote_refusal: tuple[str, str]) -> str:
    remote = repo.git("ls-remote", "--heads", "origin", f"refs/heads/{branch}", cwd=top)
    lease = remote.split()[0] if remote else ""
    if lease and repo.run("git", "merge-base", "--is-ancestor", lease, original, cwd=top).returncode:
        repo.refuse(remote_refusal, branch=branch, item=item)
    return lease


def fix_change_sources(top: Path, state: dict, default: str, is_record) -> dict[str, str]:
    """The last own commit for each product path, before any later merge resolution."""
    refs = [default]
    if base := state.get("base"):
        if repo.run("git", "merge-base", "--is-ancestor", base, "HEAD", cwd=top).returncode == 0:
            refs.append(base)
    own = repo.git("rev-list", "--first-parent", "--no-merges", "HEAD", "--not", *refs,
                   cwd=top).splitlines()
    sources: dict[str, str] = {}
    for commit in own:
        paths = repo.git("diff-tree", "--no-commit-id", "--name-only", "--no-renames",
                         "-r", "-z", commit, cwd=top)
        for path in paths.split("\0"):
            if path and not is_record(path):
                sources.setdefault(path, commit)
    return sources


def replay_baseline(top: Path, item: str, base: str, target: str, original: str) -> str:
    """A commit with the default branch's tree that counts as already holding what is not the
    part's own work: its start, the default branch, and every commit that a merge on the part's
    line took from its parent's unmerged branch. Such a commit descends from the start and
    lacks the part's own state file, which its first commit adds. Replay and merge skip all of them."""
    def has(old: str, new: str) -> bool:
        return repo.run("git", "merge-base", "--is-ancestor", old, new, cwd=top).returncode == 0

    merged = repo.git("log", "--first-parent", "--merges", "--format=%P", f"{base}..{original}", cwd=top)
    taken = [commit for line in merged.splitlines() for commit in line.split()[1:]
             if has(base, commit) and not has(commit, target)
             and repo.run("git", "cat-file", "-e", f"{commit}:{repo.state_path(item)}", cwd=top).returncode]
    parents = dict.fromkeys((base, target, *taken))
    return repo.git("-c", "user.name=Forge", "-c", "user.email=forge@localhost",
                    "commit-tree", f"{target}^{{tree}}", *(arg for parent in parents for arg in ("-p", parent)),
                    "-m", "Follow-up replay baseline", cwd=top)


def squash_replay(top: Path, baseline: str, original: str, target: str, tree: str) -> str:
    """Keep record snapshots before one product commit, with all worker messages.

    Review history reads first-parent snapshots. Fixes also need their start record
    before the product work, so a teammate can still recognise a completed build.
    """
    commits = repo.git("rev-list", "--reverse", "--first-parent", f"{baseline}..{original}",
                       cwd=top).splitlines()
    messages, parent = [], target
    with tempfile.TemporaryDirectory() as folder:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(folder) / "index")}
        repo.git("read-tree", target, cwd=top, env=env)
        for sha in commits:
            message = repo.git("show", "-s", "--format=%B", sha, cwd=top)
            messages.append(message)
            paths = repo.git("diff", "--name-only", "-z", f"{sha}^", sha, "--",
                             ".factory", "plans", cwd=top).rstrip("\0").split("\0")
            if not paths[0]:
                continue
            for path in paths:
                entry = repo.git("ls-tree", sha, "--", path, cwd=top)
                if entry:
                    updated = repo.run("git", "update-index", "--index-info", input=entry + "\n",
                                       cwd=top, env=env)
                    updated.check_returncode()
                else:
                    repo.git("update-index", "--force-remove", "--", path, cwd=top, env=env)
            snapshot = repo.git("write-tree", cwd=top, env=env)
            saved = repo.run("git", "commit-tree", snapshot, "-p", parent,
                             input=message, cwd=top)
            saved.check_returncode()
            parent = saved.stdout.strip()
    saved = repo.run("git", "commit-tree", tree, "-p", parent, cwd=top,
                     input="Replay the part's final changes\n\n" + "\n\n".join(reversed(messages)))
    saved.check_returncode()
    return saved.stdout.strip()


def push_replay(top: Path, branch: str, tags: list[str]) -> bool:
    path = replay_file(top, branch)
    if not path.exists():
        return False
    pending = json.loads(path.read_text(encoding="utf-8"))
    original = pending["original"]
    # Earlier review rounds cite commits that the replay drops. This tag lets another machine
    # read them. It is made here, since a fetch that prunes tags would remove an unpushed one.
    kept = f"refs/tags/forge-replayed/{branch}/{original}"
    repo.git("update-ref", kept, original, cwd=top)
    from forge import runner_claim
    if claim := runner_claim.active_for(branch):
        runner_claim.push_branch(top, claim, tags, replay_kept=kept, replay_lease=pending["lease"])
        repo.git("update-ref", "-d", replay_backup_ref(branch, original), cwd=top)
        path.unlink(missing_ok=True)
        return True
    published = repo.run("git", "push", "--no-progress", "--porcelain", "--atomic", "-u",
                         f"--force-with-lease=refs/heads/{branch}:{pending['lease']}",
                         "origin", branch, *tags, kept, cwd=top)
    if published.returncode:
        repo.git("reset", "--keep", original, cwd=top)
    repo.git("update-ref", "-d", replay_backup_ref(branch, original), cwd=top)
    path.unlink()
    if published.returncode:
        item = (review.branch_item(branch, top) or (branch, {}))[0]
        repo.refuse(("Git refused the replayed push, so Forge restored the original commits in this checkout.",
                     "check the remote branch and reconcile {branch}, then forge close {item}"),
                    branch=branch, item=item)
    slack_post.announce_if_created(top, branch, published.stdout)
    return True


def reconcile(top: Path, branch: str, *, check_required=None) -> None:
    from forge import runner_claim
    if claim := runner_claim.active_for(branch):
        runner_claim.verify_remote_head(top, claim)
        return
    if replay_file(top, branch).exists():
        return  # Its captured lease protects the old remote history until the final push.
    target = f"refs/remotes/origin/{branch}"
    found = repo.run("git", "ls-remote", "--exit-code", "origin", f"refs/heads/{branch}", cwd=top)
    if found.returncode == 2:  # This branch has not been published yet.
        return
    if found.returncode:
        raise subprocess.CalledProcessError(found.returncode, found.args, found.stdout, found.stderr)
    repo.git("fetch", "-q", "origin", f"+refs/heads/{branch}:{target}", cwd=top)
    if not repo.run("git", "merge-base", "--is-ancestor", target, "HEAD", cwd=top).returncode:
        return
    same = repo.git("rev-parse", "HEAD^{tree}", cwd=top) == repo.git(
        "rev-parse", f"{target}^{{tree}}", cwd=top)
    print("The local and remote branches diverged, as after an amended or rebased commit. "
          + ("Their trees are the same." if same else "Their trees differ."), flush=True)
    merged = repo.run("git", "merge", "--no-edit", target, cwd=top)
    if merged.returncode:
        files = repo.git("diff", "--name-only", "--diff-filter=U", cwd=top).splitlines()
        if files:
            item = (review.branch_item(branch, top) or (branch, {}))[0]
            repo.refuse(("The merge of the remote branch conflicts in {files}.",
                         "in {path}, resolve the conflicts and commit the merge, then forge close {item}"),
                        files=", ".join(files), path=top, item=item)
        repo.refuse(("The merge of the remote branch failed: {problem}",
                     "in {path}, finish or abort the merge, then retry this command"),
                    problem=merged.stderr.strip(), path=top)
    if check_required is not None:
        check_required(top, repo.default_branch(top))


def blocked_in_ci(top: Path, state: dict) -> bool:
    return (state.get("review") or {}).get("status") == "blocked" and repo.config(top)["test_place"] == "ci"


def push_ready(top: Path, branch: str, *, reviewed: bool = False, wait: bool = True,
               for_screens: bool = False, on_reconciled=None, check_required=None) -> bool:
    """Merge rejected remote history; retry other push failures after 1, 2 and 4 seconds."""
    # Close also flushes committed records on early exits, including review refusals.
    from forge.git.item_records import branch_item

    item, state = branch_item(branch, top) or (branch, {})
    from forge import runner_claim
    claim = runner_claim.active_for(branch)
    owner_stop = bool(state.get("stop") and not state["stop"].get("choice"))
    if not for_screens and blocked_in_ci(top, state) and not (claim and owner_stop):
        return False
    tags = repo.git("for-each-ref", "--format=%(refname)", "--merged", branch,
                    "refs/tags/forge-start/", cwd=top).splitlines()
    # Replay and copied plans can detach ownership history from the work branch.
    retained = repo.git("for-each-ref", "--format=%(refname)",
                        f"refs/tags/forge-start/{branch}", f"refs/tags/forge-plan/{branch}",
                        cwd=top).splitlines()
    tags = list(dict.fromkeys(tags + retained))
    if push_replay(top, branch, tags):
        return True
    from forge import runner_claim
    if claim := runner_claim.active_for(branch):
        return runner_claim.push_branch(top, claim, tags)
    pushed = ""
    for delay in (1, 2, 4, None):
        try:
            pushed = repo.git("push", "--no-progress", "--porcelain", "--atomic", "-u",
                              "origin", branch, *tags, cwd=top)
            break
        except subprocess.CalledProcessError as error:
            output = f"{error.stdout or ''}\n{error.stderr or ''}"
            if re.search(r"\[rejected\].*\((non-fast-forward|fetch first)\)", output):
                if reviewed:
                    repo.refuse(("Remote work arrived after the review.", "forge close {item}"), item=item)
                reconcile(top, branch, check_required=check_required)
                if on_reconciled is not None:
                    return on_reconciled(top, branch, wait=wait)
                return False
            if delay is None:
                raise
            time.sleep(delay)
    slack_post.announce_if_created(top, branch, pushed)
    return True
