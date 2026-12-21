"""Publish an exact tested default commit to the opt-in production branch."""
import argparse
import json
import os
import tomllib
from pathlib import Path

from forge.workflows import repo_runtime as repo
from forge.workflows import plan_records as story

PINNED_REFS = "FORGE_RELEASE_REFS"
SET_BRANCH = "set release_branch in the default branch's forge.toml to a different branch on origin"
CHECK_REMOTE = "check access to origin, then try again"
TRY_AGAIN = "check both branches and the tag on origin, then run forge release again"


def setting(top: Path) -> str | None:
    """Read only the fetched default, including repos that have yet to adopt Forge."""
    default = repo.default_branch(top)
    text = story.show(top, f"origin/{default}", "forge.toml")
    try:
        value = tomllib.loads(text or "").get("release_branch")
    except tomllib.TOMLDecodeError as exc:
        raise repo.Refused("Forge cannot read forge.toml on the default branch.",
                           "correct forge.toml on the default branch") from exc
    if value is not None and not isinstance(value, str):
        raise repo.Refused(f"release_branch = {value!r} must be a branch name in quotes.", SET_BRANCH)
    if value == default:
        raise repo.Refused(f"release_branch = {value!r} must name a branch other than {default}.", SET_BRANCH)
    return value


def _person() -> None:
    if "FORGE_WORKER" in os.environ or "FORGE_RUNNER" in os.environ:
        raise repo.Refused("Only the owner or their coordinator can release.",
                           "ask the owner to run forge release or give an explicit release instruction")


def _branch_ref(top: Path, branch: str, default: str) -> str:
    ref = f"refs/heads/{branch}"
    if ref.startswith(repo.WORK_BRANCH_REFS):
        raise repo.Refused(f"release_branch = {branch!r} uses a name reserved for Forge work.", SET_BRANCH)
    if branch in (default, "", "HEAD") or branch.startswith("-") or repo.run(
            "git", "check-ref-format", ref, cwd=top).returncode:
        raise repo.Refused(f"release_branch = {branch!r} must name a valid branch other than {default}.",
                           SET_BRANCH)
    return ref


def _origin(top: Path) -> str:
    result = repo.run("git", "remote", "get-url", "--push", "--all", "origin", cwd=top)
    urls = result.stdout.splitlines()
    if result.returncode or len(urls) != 1:
        raise repo.Refused("Forge needs one push destination for origin.", CHECK_REMOTE)
    return urls[0]


def _refs(top: Path, remote: str, *names: str) -> dict[str, str]:
    result = repo.run("git", "ls-remote", "--", remote, *names, cwd=top)
    if result.returncode:
        raise repo.Refused("Forge cannot read the branches and tags on origin.", CHECK_REMOTE)
    return {name: sha for sha, name in (line.split() for line in result.stdout.splitlines())
            if name in names}


def _production(refs: dict[str, str], ref: str) -> str:
    if ref not in refs:
        raise repo.Refused(f"release_branch = {ref.removeprefix('refs/heads/')!r} does not exist on origin.",
                           SET_BRANCH)
    return refs[ref]


def _advance(top: Path, branch: str, old: str, cut: str, default_tip: str) -> None:
    if cut != default_tip:
        raise repo.Refused(f"{branch} must move to the latest commit on {repo.default_branch(top)}.",
                           "fetch origin and release the latest tested default commit")
    if repo.run("git", "merge-base", "--is-ancestor", old, cut, cwd=top).returncode:
        raise repo.Refused(f"{branch} cannot move forward to the default branch without rewriting history.",
                           "fetch origin and bring the release branch's changes into the default branch")


def _proof(top: Path, cut: str, tag: str | None = None) -> None:
    from forge import fullrun

    if reason := fullrun.green(top, exact=cut):
        raise repo.Refused(reason, fullrun.next_step(top, reason))
    if tag and repo.default_config(top, at=f"origin/{repo.default_branch(top)}")["repo"] == "forge-source":
        from forge.workflows import release_notes

        if reason := release_notes.check(top, tag, cut):
            raise repo.Refused(reason, "fix the notes in a fix, merge it, then release its merge commit")


def check_push(top: Path, branch: str, updates: dict[str, tuple[str, str]],
               remote: list[str]) -> None:
    """Check a manual or command push using the complete Git ref list."""
    from forge.workflows import releases

    default = repo.default_branch(top)
    head = _branch_ref(top, branch, default)
    tags = {ref: pair for ref, pair in updates.items()
            if ref.startswith("refs/tags/") and releases.VERSION.fullmatch(ref.removeprefix("refs/tags/"))}
    pinned = json.loads(os.environ.get(PINNED_REFS, "null"))
    if not (pinned or head in updates or tags):
        return
    _person()
    origin = _origin(top)
    if remote and remote[0] != "origin" and remote[-1] != origin:
        raise repo.Refused("Release pushes must go to origin.", "push the release to origin")
    default_ref = f"refs/heads/{default}"
    names = (default_ref, head) if (pinned or head in updates) else (head,)
    snapshot = _refs(top, origin, *names)
    production = _production(snapshot, head)
    default_tip = snapshot.get(default_ref, "")
    if pinned:
        expected = {ref: (new, old) for ref, (new, old) in pinned["updates"].items()}
        advertised = {ref: (new, "" if set(old) == {"0"} else old)
                      for ref, (new, old) in updates.items()}
        if (expected != advertised or pinned["default"] != default_tip
                or pinned["production"] != production):
            raise repo.Refused("A branch or tag changed before Forge could publish the release.", TRY_AGAIN)
    cut = production
    if head in updates:
        cut, old = updates[head]
        if set(cut) == {"0"} or set(old) == {"0"}:
            raise repo.Refused(f"Forge cannot delete or create the release branch {branch} in a push.",
                               "keep the existing release branch on origin")
        if old != production:
            raise repo.Refused(f"{branch} moved while Git was preparing the push.", TRY_AGAIN)
        _advance(top, branch, old, cut, default_tip)
    for ref, (sha, old) in tags.items():
        tag = ref.removeprefix("refs/tags/")
        if set(sha) == {"0"} or set(old) != {"0"}:
            raise repo.Refused(f"Forge cannot delete or replace release tag {tag}.",
                               "choose a new release tag")
        tagged = repo.run("git", "rev-parse", "--verify", f"{sha}^{{commit}}", cwd=top)
        if tagged.returncode or tagged.stdout.strip() != cut:
            raise repo.Refused(f"Release tag {tag} must point to the commit published on {branch}.",
                               "tag the published release commit or use forge release")
        _proof(top, cut, tag)
    if head in updates and not tags:
        _proof(top, cut)
    if _refs(top, origin, *names) != snapshot:
        raise repo.Refused("A branch changed while Forge was checking the release.", TRY_AGAIN)


def run(args: argparse.Namespace) -> None:
    _person()
    from forge import fullrun
    from forge.workflows import releases

    tag = args.tag
    if not releases.VERSION.fullmatch(tag):
        raise repo.Refused(f"{tag!r} is not a version tag.", "use a version such as forge release v1.4.0")
    top = repo.root()
    origin = _origin(top)
    target = fullrun.latest(top)
    from forge.workflows import pins

    pins.check_pin(cwd=top, words="release")
    cfg = repo.default_config(top, at=target)
    default = repo.default_branch(top)
    branch = cfg.get("release_branch")
    if branch is None:
        raise repo.Refused("This repo uses one branch for work and releases.",
                           f"tag the latest tested commit on {default} and run git push origin {tag}")
    head = _branch_ref(top, branch, default)
    default_ref = f"refs/heads/{default}"
    tag_ref = f"refs/tags/{tag}"
    peeled = tag_ref + "^{}"
    names = (default_ref, head, tag_ref, peeled)
    before = _refs(top, origin, *names)
    production = _production(before, head)
    if before.get(default_ref) != target:
        raise repo.Refused(f"{default} changed before Forge could check the release.", TRY_AGAIN)
    if tag_ref in before:
        if before.get(peeled, before[tag_ref]) == target and (
                production == target or repo.run("git", "merge-base", "--is-ancestor",
                                                 target, production, cwd=top).returncode == 0):
            print(f"{tag} is already released on {branch}.")
            return
        raise repo.Refused(f"Tag {tag} already exists on origin.", "choose a new release tag")
    _advance(top, branch, production, target, target)
    _proof(top, target, tag)
    # Git can leave an up-to-date ref out of the push, even with a lease.
    hook = repo.git("rev-parse", "--path-format=absolute", "--git-path", "hooks/pre-push", cwd=top)
    if not Path(hook).is_file() or not os.access(hook, os.X_OK):
        raise repo.Refused("Forge needs its pre-push hook to check both release refs.",
                           "run forge sync, then try again")
    made = repo.run("git", "tag", "-a", "-m", f"Release {tag}", "--", tag, target, cwd=top)
    if made.returncode:
        raise repo.Refused(f"Forge could not create local tag {tag}.", "check the local tag and Git settings")
    tag_object = repo.git("rev-parse", "--verify", tag_ref, cwd=top)
    published = False
    uncertain = False
    try:
        if _refs(top, origin, *names) != before:
            raise repo.Refused("A branch or tag changed before Forge could publish the release.", TRY_AGAIN)
        updates = {tag_ref: (tag_object, "")}
        if production != target:
            updates[head] = (target, production)
        pin = {"updates": updates, "default": target, "production": production}
        branch_push = [f"{target}:{head}"] if head in updates else []
        uncertain = True
        try:
            pushed = repo.run("git", "push", "--atomic", "--no-follow-tags",
                              f"--force-with-lease={head}:{production}", f"--force-with-lease={tag_ref}:",
                              "origin", *branch_push, f"{tag_object}:{tag_ref}", cwd=top,
                              env={**os.environ, PINNED_REFS: json.dumps(pin)})
        except KeyboardInterrupt:
            pushed = None
        published = pushed is not None and pushed.returncode == 0
        if not published:
            try:
                after = _refs(top, origin, *names)
            except repo.Refused:
                # Keep the local tag when its publication could not be verified.
                raise repo.Refused("Forge could not tell whether the release was published.", TRY_AGAIN) from None
            published = after.get(tag_ref) == tag_object and after.get(head) == target
            uncertain = after.get(tag_ref) == tag_object and not published
            if not published:
                reason = pushed.stderr.strip() if pushed else "The push was interrupted."
                raise repo.Refused("Git did not publish both release refs.\n" + reason, TRY_AGAIN)
    finally:
        if not published and not uncertain:
            repo.run("git", "update-ref", "-d", tag_ref, tag_object, cwd=top)
    print(f"Released {tag} on {branch}.")


COMMANDS = [
    {"words": "release", "run": "run", "changes_state": True,
     "help": "Publish the latest tested default commit to the release branch",
     "args": [(("tag",), {})], "position": 165,
     "listing": "| `forge release <tag>` | On the owner's instruction, atomically advances the release branch to the latest tested default commit and pushes the version tag |"},
]
