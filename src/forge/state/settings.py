"""Forge settings, validation and provider declarations independent of transport."""
import re
import tomllib
from pathlib import Path
from typing import Any

from forge.state import Refused, refuse

PACKAGE = "symphonyforge"
LEGACY_PACKAGE = "symphony-forge"
REPO = "knacklabs/symphonyforge"
LEGACY_REPOS = ("vrknetha/symphony-forge", "knacklabs/symphony-forge")
PACKAGE_RENAMED_AT = (1, 2, 68)


def package_for_release(version_or_release: str) -> str:
    """Return the distribution name published for a Forge release string."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:[.-].*)?", version_or_release.strip())
    if not match:
        return PACKAGE
    return LEGACY_PACKAGE if tuple(map(int, match.groups())) < PACKAGE_RENAMED_AT else PACKAGE


REFUSALS = {
    "land_fetch_failed": ("git fetch failed: {problem}", "{land_command}"),
    "tool_missing": ("forge.toml's tools is {tool}, so this runs on {name}, which isn't installed. Forge won't use the other tool instead.", "forge doctor --fix"),
    "no_repo": ("This folder is not inside a git repository.", "cd <your repo>"),
    "missing_tool": ("{tool} is not installed or not on PATH.", "forge doctor"),
    "no_session": ("Forge runs this repo's work inside a Claude Code or Codex session, and none is "
                   "open here, so nothing ran.",
                   "open one in this repo and run forge {command} {item} there"),
    "no_github": ("GitHub did not answer. Rerun the command.", ""),
    "no_config": ("This repo has no forge.toml.", "forge init"),
    "bad_config": ("forge.toml is not usable: {problem}.", "forge doctor"),
    "added_work_min_gain": ("forge.toml is not usable: added_work_min_gain must be 3, 4 or 5.", "forge doctor"),
    "models": ("forge.toml's [models] table is not usable: {problem}.",
               "ask your agent to fix forge.toml's [models] table"),
    "slack": ("forge.toml's [slack] table is not usable: {problem}.",
              "ask your agent to fix forge.toml's [slack] table"),
    "bad_local": ("forge.local.toml is not usable: {problem}.", "ask your agent to fix forge.local.toml"),
    "local_key": ("forge.local.toml can't set {key}: it holds only tools, workers, reviews, boxes and [models] tables, "
                  "so settings the team shares stay in forge.toml.",
                  "move {key} to forge.toml in a fix, or take it out of forge.local.toml"),
    "pin": (
        "Forge {installed} is installed, but this repo pins {pinned}.",
        "uv tool install symphony-forge=={package_version}",
    ),
    "pin_elsewhere": ("{item} is checked out in {folder}, which pins Forge {installed}; "
                      "this folder pins {pinned}.", "cd {folder}, then forge {words} {item}"),
    "bad_roadmap": ("plans/roadmap.json is not usable: {problem}.", "git checkout -- plans/roadmap.json"),
    "bad_item": ("{item!r} is not a story key, a KEY/TASK task or a fix name.", "forge next"),
    "bad_state": ("{path} is not usable: {problem}.", "git checkout -- {path}"),
    "default_branch": (
        "Forge changes nothing on {branch}; work happens on a story, task or fix branch.",
        'forge fix start "<why>" --done "<done when>"',
    ),
}


# Each provider's name: the use it supports (forge.toml's boxes or runners) and its module.
PROVIDERS = {"ssh": ("boxes", "box_ssh"), "aws": ("runners", "aws")}

RETIRED_AWS_RUNNERS = (
    "forge.toml has aws_runners, which this Forge release no longer reads.",
    'in a settings fix, remove aws_runners; to use AWS, set runners = "aws" and put its account '
    'and region in aws_account = "<12-digit account>/<region>"',
)


def config_problem(use: str, name: Any) -> str:
    """forge.toml's problem with a boxes or runners value, or "" for off or a provider of that use."""
    if use == "aws_runners":
        refuse(RETIRED_AWS_RUNNERS)
    names = ["off", *(key for key, (supports, _) in PROVIDERS.items() if supports == use)]
    if isinstance(name, str) and name in PROVIDERS and name not in names:
        raise Refused(f'Provider "{name}" does not support {use}.',
                      f'in a settings fix, set {use} = "{names[1]}" or {use} = "off".')
    return "" if name in names else f"{use} must be one of {', '.join(names)}"


# ponytail: stop_default only loads settings from earlier releases; it no longer chooses a stop action.
KEYS = {"version": str, "repo": str, "stage": str, "workers": str, "reviews": str, "tools": str, "test": str, "fast_test": str,
        "review_backup": str, "signoff": str, "sample_data": bool, "runner": str, "test_runner": str, "codex_fast": str, "stop_default": str,
        "merge": str, "stack": str, "auto_more_round": bool, "test_place": str, "checks": list, "interfaces": list,
        "always_test": list, "groups": int, "models": dict, "full_suite_workflow": str, "test_select": str, "release_branch": str,
        "added_work_min_gain": int, "always_block": list, "cold_read_rounds": int, "task_review_rounds": int, "boxes": str, "runners": str, "aws_account": str, "aws_spend_stop": int, "slack": dict}
# A client repo without a stage counts as live: prototype rules never reach an app by default.
DEFAULTS = {"repo": "client", "stage": "live", "workers": "codex", "tools": "both", "test": "", "fast_test": "",
            "signoff": "", "runner": "ubuntu-24.04", "test_runner": "", "codex_fast": "off",
            "stop_default": "narrow", "merge": "human", "stack": "on", "checks": [], "interfaces": [], "always_test": [],
            "models": {}, "slack": {}, "cold_read_rounds": 2, "task_review_rounds": 2, "auto_more_round": False, "boxes": "off", "runners": "off", "aws_account": ""}
# ponytail: retain stop_default's old values so existing forge.toml files still load.
FAMILIES = ("codex", "claude", "antigravity")
CHOICES = {"repo": ("client", "forge-source"), "stage": ("live", "prototype"),
           "workers": (*FAMILIES, "split"), "reviews": FAMILIES, "review_backup": FAMILIES,
           "tools": ("both", "claude", "codex", "antigravity"), "merge": ("agent", "human"),
           "codex_fast": ("needed", "off", "always"), "stop_default": ("narrow", "off"), "stack": ("on", "off"),
           "test_place": ("ci", "local"), "test_select": ("related", "small")}
# signoff pins the client's sign-off record: a decision directly under docs/decisions whose slug
# ends in client-signoff, as `forge decision new` names it and the old Forge accepted it.
SIGNOFF = re.compile(r"docs/decisions/[0-9]{4,}-[a-z0-9-]*client-signoff\.md")
# A release, and nothing else: sync writes the pin into the hooks' shell launcher.
VERSION = re.compile(r"v?[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z.]+)?")
# The kinds of work in forge.toml's [models] table. Each has a model and an effort (a review's
# effort is optional); build, fix, lite and explore may add their subagents' model and effort,
# as a pair.
# The cold read and design work have one entry per family.
KINDS = ("build", "fix", "lite", "explore", "grill", "design", "review", "light_review", "ask")
SUBAGENTS = ("subagents", "subagent_effort")
# A worker's models when forge.toml has no entry for its family, so Forge always names them.
WORKER_DEFAULTS = {"claude": {"model": "claude-sonnet-5-6", "effort": "low"},
                   "codex": {"model": "gpt-6.3-astra", "effort": "medium"},
                   "antigravity": {"model": "gemini-helium", "effort": "low"}}
DESIGN_DEFAULTS = {"claude": {"model": "claude-sonnet-5-6", "effort": "high"},
                   "codex": {"model": "gpt-6.3-astra", "effort": "medium"},
                   "antigravity": {"model": "default", "effort": "high"}}
EXPLORE_DEFAULTS = {"claude": {"model": "claude-haiku-5-5", "effort": "high"},
                    "codex": {"model": "gpt-6.1-terra", "effort": "medium"},
                    "antigravity": {"model": "gemini-4-neon", "effort": "low"}}
CLAUDE_GRILL_DEFAULT = {"model": "claude-sonnet-5-6", "effort": "high"}
GRILL_DEFAULTS = {"claude": CLAUDE_GRILL_DEFAULT,
                  "codex": {"model": "gpt-6.3-astra", "effort": "high"}}
CLAUDE_REVIEW_DEFAULT = {"model": "claude-sonnet-5-6", "effort": "high"}
SUBAGENT_DEFAULT = {"model": "claude-haiku-5-5", "effort": "high"}


def config(top: Path) -> dict[str, Any]:
    """Read and check forge.toml at the top of the checkout; missing keys get their defaults."""
    path = top / "forge.toml"
    if not path.is_file():
        refuse(REFUSALS["no_config"])
    try:
        return _config_text(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        refuse(REFUSALS["bad_config"], problem=exc)


def test_place(cfg: dict[str, Any]) -> str:
    """Use CI by default only when a required check can run app tests."""
    return cfg.get("test_place", "ci" if any(
        check != "forge-pr-check" for check in cfg.get("checks", [])) else "local")


LOCAL = "forge.local.toml"


def _with_local(cfg: dict[str, Any], path: Path) -> dict[str, Any]:
    """forge.toml's settings with this clone's forge.local.toml laid over them. The file sits in the
    main checkout, so every worktree of the clone shares it, and sets only tools, workers, reviews, boxes and
    [models] kinds. "local" holds what it set; "shared" is forge.toml alone, for committed files."""
    if not path.is_file():
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        refuse(REFUSALS["bad_local"], problem=exc)
    for key in data:
        if key not in ("tools", "workers", "reviews", "boxes", "models"):
            refuse(REFUSALS["local_key"], key=key)
    problem = (_config_problem({"version": cfg["version"], **{k: v for k, v in data.items() if k != "models"}})
               or _models_problem(data.get("models", {})))
    if problem:
        refuse(REFUSALS["bad_local"], problem=problem)
    return {**cfg, **data, "models": {**cfg["models"], **data.get("models", {})}, "local": data, "shared": cfg}


def _config_text(text: str) -> dict[str, Any]:
    """Read and validate the shared settings."""
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        refuse(REFUSALS["bad_config"], problem=exc)
    if "added_work_min_gain" in data and (type(data["added_work_min_gain"]) is not int
                                         or data["added_work_min_gain"] not in (3, 4, 5)):
        refuse(REFUSALS["added_work_min_gain"])
    problem = _config_problem(data)
    if problem:
        refuse(REFUSALS["bad_config"], problem=problem)
    problem = _models_problem(data.get("models", {}))
    if problem:
        refuse(REFUSALS["models"], problem=problem)
    if "slack" in data:
        problem = _slack_problem(data["slack"])
        if problem:
            refuse(REFUSALS["slack"], problem=problem)
    config = {**DEFAULTS, **data}
    config["test_place"] = test_place(config)
    # Native Codex loads the reader role from shared settings. Give sync the same default as forge read.
    configured = config["models"]
    config["models"] = {**configured, "grill": {"codex": GRILL_DEFAULTS["codex"], **configured.get("grill", {})}}
    return config


def _model_entry(chosen: dict[str, Any], family: str) -> dict[str, str]:
    if "model" not in chosen:
        return chosen.get(family) or {}
    model = chosen["model"]
    owner = "codex" if model.startswith("gpt") else "antigravity" if model.startswith("gemini") else "claude"
    return chosen if owner == family else {}


def models(cfg: dict[str, Any], kind: str, family: str) -> dict[str, str]:
    """The configured model entry for this kind and family, or its built-in default."""
    table = cfg.get("models", {})
    entry = _model_entry(table.get(kind) or {}, family)
    if family == "claude" and not entry.get("model"):
        # A light review falls back to the normal review's model if the repo named one.
        if kind == "review" or (kind == "light_review"
                                and not _model_entry(table.get("review") or {}, family).get("model")):
            return CLAUDE_REVIEW_DEFAULT
    if kind == "explore":
        return entry or EXPLORE_DEFAULTS[family]
    if kind == "grill":
        return entry or GRILL_DEFAULTS.get(family, {})
    return entry


def user_facing(cfg: dict[str, Any], row: dict[str, str]) -> bool:
    """A User-facing row is design work in clients, with one tool, or when workers use Claude."""
    return (cfg["repo"] == "client" or cfg["tools"] != "both"
            or cfg["workers"] in ("split", "claude")) and row.get("User-facing", "").lower() in ("yes", "true")


def worker_models(cfg: dict[str, Any], kind: str, family: str) -> dict[str, str]:
    """A worker's models for this kind: forge.toml's entry for the family, else Forge's default."""
    return models(cfg, kind, family) or WORKER_DEFAULTS[family]


def subagent_budget(cfg: dict[str, Any], kind: str) -> dict[str, str]:
    """A Claude worker kind's helper pair, or the default when that kind has no pair."""
    entry = models(cfg, kind, "claude")
    return ({"model": entry["subagents"], "effort": entry["subagent_effort"]}
            if "subagents" in entry else SUBAGENT_DEFAULT)


def worker(cfg: dict[str, Any], kind: str, design: bool,
           tool: str | None = None) -> tuple[str, dict[str, str], str]:
    """One tool overrides workers; both keeps workers' tool or split's design routing, unless the
    owner chose a tool for this item. An explicit Claude choice uses the round's model for design
    work. Other design work uses the family's design model. forge work and forge next both ask this."""
    family = tool or worker_family(cfg, design)
    if design and tool == "claude":
        source = model_source(cfg, kind, family)
        entry = cfg.get("models", {}).get(kind, {})
        table = f"models.{kind}" + (f".{family}" if family in entry else "")
        origin = f"{source} [{table}]" if source != "built-in default" else "Forge's built-in default"
        return family, worker_models(cfg, kind, family), (
            f"Claude is the selected builder family; model from {origin}")
    chosen = design_models(cfg, family) if design else worker_models(cfg, kind, family)
    why = ("the owner chose it for this item" if tool else f"tools = {family}"
           + (", with the design model as it is user-facing" if design else "")
           if cfg["tools"] == family else
           ("it is user-facing" if design else "it isn't user-facing") + " (workers = split)"
           if cfg["workers"] == "split" else f"workers = {family}"
           + (", with the design model as it is user-facing" if design else ""))
    return family, chosen, why + (f"; {sources}" if (sources := setting_sources(cfg, kind, design, family)) else "")


def worker_family(cfg: dict[str, Any], design: bool) -> str:
    """Which tool runs work: one tool overrides workers; split sends design work to Claude."""
    if cfg["workers"] == "antigravity":
        return "antigravity"
    return (cfg["tools"] if cfg["tools"] != "both" else
            cfg["workers"] if cfg["workers"] != "split" else "claude" if design else "codex")


def setting_sources(cfg: dict[str, Any], kind: str, design: bool, family: str | None = None) -> str:
    """With a forge.local.toml, which file set tools, workers and this work's models, such as
    "forge.local.toml: tools = both; forge.toml: workers = codex, models.build"; else ""."""
    local = cfg.get("local")
    if local is None:
        return ""  # ponytail: no local file means forge.toml set them all, so output stays as it was
    kind = "design" if design else kind
    files: dict[str, list[str]] = {LOCAL: [], "forge.toml": [], "built-in default": []}
    for key in ("tools", "workers"):
        files[LOCAL if key in local else "forge.toml"].append(f"{key} = {cfg[key]}")
    files[model_source(cfg, kind, family or worker_family(cfg, design))].append(f"models.{kind}")
    return "; ".join(f"{name}: {', '.join(keys)}" for name, keys in files.items() if keys)


def model_source(cfg: dict[str, Any], kind: str, family: str) -> str:
    """Where a worker's models for this kind come from. A local [models.<kind>] replaces the whole
    kind, so without an entry for this worker Forge's built-in default applies, as forge work does."""
    entry = models(cfg, kind, family)
    if not entry or (kind == "explore" and entry is EXPLORE_DEFAULTS[family]):
        return "built-in default"
    return LOCAL if kind in cfg.get("local", {}).get("models", {}) else "forge.toml"


def design_models(cfg: dict[str, Any], family: str) -> dict[str, str]:
    """The design model for a family, including the default in older repos."""
    return cfg.get("models", {}).get("design", {}).get(family, DESIGN_DEFAULTS[family])


def _models_problem(table: Any) -> str:
    if not isinstance(table, dict):
        return "models must be a table"
    for kind, chosen in table.items():
        if kind not in KINDS:
            return f"{kind} is not a kind of work; the kinds are {', '.join(KINDS[:-1])} and {KINDS[-1]}"
        if not isinstance(chosen, dict):
            return f"models.{kind} must be a table"
        per_family = kind in ("grill", "design") or any(family in chosen for family in FAMILIES)
        wrong = [key for key in chosen if key not in FAMILIES] if per_family else []
        if wrong:
            return (f"models.{kind} has one entry per family, codex, claude and antigravity, "
                    f"so it can't set {wrong[0]}")
        entries = ({f"{kind}.{family}": entry for family, entry in chosen.items()}
                   if per_family else {kind: chosen})
        for name, entry in entries.items():
            if not isinstance(entry, dict):
                return f"models.{name} must be a table"
            for key, value in entry.items():
                helpers = SUBAGENTS if kind in ("build", "fix", "lite", "explore") and not name.endswith(".antigravity") else ()
                if key not in ("model", "effort", *helpers):
                    return f"models.{name} can't set {key}"
                if not isinstance(value, str):
                    return f"models.{name}.{key} must be a string"
            required = ("model",) if kind in ("review", "light_review") else ("model", "effort")
            if name in ("review.antigravity", "light_review.antigravity") and "effort" in entry:
                required = ()
            for key in required:
                if key not in entry:
                    return f"models.{name} has no {key}"
            if (SUBAGENTS[0] in entry) != (SUBAGENTS[1] in entry):
                return f"models.{name} sets only one of subagents and subagent_effort; set both or neither"
    return ""


_SLACK_FORBIDDEN = frozenset({"app_token", "bot_token"})
_SLACK_KEYS = frozenset({"channel", "alias", "name", "deliver", "bots", "people"})
_SLACK_USER_ID = re.compile(r"^[UW][A-Za-z0-9]+$")
_SLACK_CHANNEL_ID = re.compile(r"^[CG][A-Za-z0-9]+$")


def _find_slack_secret_key(obj: Any, prefix: str = "") -> str | None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if key in _SLACK_FORBIDDEN:
                return path
            found = _find_slack_secret_key(value, path)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            found = _find_slack_secret_key(item, f"{prefix}[{idx}]")
            if found is not None:
                return found
    return None


def _slack_problem(table: Any) -> str:
    if not isinstance(table, dict):
        return "slack must be a table"
    if secret_path := _find_slack_secret_key(table, "slack"):
        return (f"{secret_path} is a Slack secret and must not be placed in forge.toml; "
                "keep Slack tokens in private 0600 ~/.config/forge/slack.toml")
    for key in table:
        if key not in _SLACK_KEYS:
            return f"slack can't set {key}; allowed keys are channel, alias, name, deliver, bots and people"
    if "channel" in table:
        channel = table["channel"]
        if not isinstance(channel, str) or not _SLACK_CHANNEL_ID.fullmatch(channel):
            return "slack.channel must be a Slack channel ID (C... or G...)"
    if "alias" in table:
        alias = table["alias"]
        if not isinstance(alias, str) or not alias or alias.split() != [alias] or ":" in alias:
            return "slack.alias must be a single word without ':'"
    if "name" in table:
        name = table["name"]
        if not isinstance(name, str) or not name.strip() or "\n" in name or "\r" in name:
            return "slack.name must be a non-empty single-line string"
    if "deliver" in table:
        deliver = table["deliver"]
        if not isinstance(deliver, str) or deliver not in ("addressed", "all"):
            return 'slack.deliver must be "addressed" or "all"'
    if "bots" in table:
        bots = table["bots"]
        if not isinstance(bots, dict):
            return "slack.bots must be a table mapping bot IDs to Slack user IDs"
        for bot_id, owner in bots.items():
            if (not isinstance(bot_id, str) or not bot_id
                    or not isinstance(owner, str) or not _SLACK_USER_ID.fullmatch(owner)):
                return "slack.bots must map bot IDs to Slack user IDs (U... or W...)"
    if "people" in table:
        people = table["people"]
        if not isinstance(people, dict):
            return "slack.people must be a table mapping names to Slack user IDs"
        seen_people: set[str] = set()
        for person_name, uid in people.items():
            if (not isinstance(person_name, str) or not person_name
                    or person_name.split() != [person_name] or ":" in person_name
                    or person_name.startswith("@") or person_name.lower() == "forge-all"
                    or person_name.lower() in seen_people
                    or not isinstance(uid, str) or not _SLACK_USER_ID.fullmatch(uid)):
                return ("slack.people must map unique single-word names (without ':' or whitespace) "
                        "to Slack user IDs (U... or W...)")
            seen_people.add(person_name.lower())
    return ""


def _config_problem(data: dict[str, Any]) -> str:
    if secret_path := _find_slack_secret_key(data):
        return (f"{secret_path} is a Slack secret and must not be placed in forge.toml; "
                "keep Slack tokens in private 0600 ~/.config/forge/slack.toml")
    if "version" not in data:
        return "it has no version"
    for key, value in data.items():
        if key in ("boxes", "runners", "aws_runners"):
            if issue := config_problem(key, value):
                return issue
        kind = KEYS.get(key)
        if kind is None:
            return f"{key!r} is not a forge.toml key"
        if key == "added_work_min_gain" and (type(value) is not int or value not in (3, 4, 5)):
            return "added_work_min_gain must be 3, 4 or 5"
        if kind is str and not isinstance(value, str):
            return f"{key} must be a string"
        if kind is bool and type(value) is not bool:
            return f"{key} must be true or false"
        if key in ("cold_read_rounds", "task_review_rounds") and (type(value) is not int or value not in (1, 2)):
            return f"{key} must be 1 or 2"
        if kind is int and not (type(value) is int and value >= 1):
            return f"{key} must be a whole number of 1 or more"
        if kind is list and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            return f"{key} must be a list of strings"
        if key in CHOICES and value not in CHOICES[key]:
            return f"{key} must be one of {', '.join(CHOICES[key])}"
        if key == "version" and not VERSION.fullmatch(value):
            return "version must be a Forge release, such as v1.2.1"
        flag = next((entry for entry in value if entry.startswith("-")), None) if key == "always_test" else None
        if flag:
            return (f"always_test lists {flag}, which is not a test path or node ID; "
                    "list only tests, such as tests/test_rules.py")
        if key == "runner" and not value.strip():
            return "runner must name a GitHub Actions runner label"
        if key == "signoff" and value and not SIGNOFF.fullmatch(value):
            return ("signoff must name the client's sign-off record, "
                    "docs/decisions/NNNN-client-signoff.md")
    return ""
