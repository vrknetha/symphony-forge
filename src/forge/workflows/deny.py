"""The deny hook, run before every shell command on both hosts. It blocks destructive commands,
skipped git hooks and merges. Exit code 2 blocks the command and shows the refusal to the agent.

The command is split into words the way the shell would, so every spelling of an option counts
(`rm -fr`, `rm -r -f`, `rm --recursive --force`) and quoted text such as a commit message doesn't.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from collections.abc import Iterator
from pathlib import Path

REFUSALS = {
    "antigravity": ("Agents cannot start Antigravity because it can submit an approval.",
                    "ask the owner to open Antigravity in their own terminal"),
    "payload": ("The hook input is not a JSON object, so Forge cannot check the command.",
                "forge doctor"),
    "destructive": ('Forge blocks "{found}" because it can destroy work that cannot be recovered.',
                    "ask the human to run it in their own terminal if it is really needed"),
    "no_verify": ('Forge blocks "{found}" because the git hooks must run on every commit and push.',
                  "run it again without skipping the hooks, and fix what they report"),
    "merge": ('Forge blocks "{found}" because only a human merges a pull request.',
              "forge close <item>, then ask the human to merge"),
    "approval": ("Only a person can approve, in their own terminal. Nothing changed.",
                 "show the plan and ask the owner to approve it in their terminal"),
}

OPERATORS = set(";&|()<>")
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "eval", "cmd", "powershell", "pwsh"}
ALONE_BREAKERS = OPERATORS | set("`'\\\n{}=")
COMMIT_VALUES = {"--message", "--file", "--author", "--date", "--template", "--reuse-message",
                 "--reedit-message", "--fixup", "--squash", "--trailer", "--cleanup",
                 "--pathspec-from-file"}
HEREDOC = re.compile(r"<<-?[ \t]*(?:'(\w+)'|\"(\w+)\"|\\(\w+)|(\w+))(?=[\s;&|<>)]|$)")
CONFIG_GETS ={"--get", "--get-all", "--get-regexp"}
CONFIG_SCOPES = {"--global", "--local", "--system", "--worktree"}


def hook(args: argparse.Namespace | None, *, antigravity: bool = False) -> None:
    try:
        payload = json.loads(sys.stdin.read())
    except ValueError:
        payload = None
    if antigravity or __name__ == "__main__" or isinstance(payload, dict) and "toolCall" in payload:
        reason = _antigravity_reason(payload.get("toolCall") if isinstance(payload, dict) else None)
        print(json.dumps({"decision": "deny", "reason": reason} if reason else {"decision": "allow"}))
        return
    from forge.workflows.repo_runtime import refuse
    if not isinstance(payload, dict):
        refuse(REFUSALS["payload"], code=2)
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if isinstance(command, list):  # ponytail: an argv-shaped command, should a host send one
        command = shlex.join(map(str, command))
    if blocked := _violation(str(command or "")):
        rule, found = blocked
        refuse(REFUSALS[rule], code=2, found=found)
    from forge.workflows.contextsize import warning
    from forge.stops import hook_line

    cwd = payload.get("cwd", ".")
    owner_line = None
    if isinstance(cwd, str) and not payload.get("agent_id"):
        owner_line = hook_line(Path(cwd), payload.get("session_id"), outcomes=bool(os.environ.get("CODEX_THREAD_ID")))
    lines = [warning(payload), owner_line]
    if line := "\n".join(text for text in lines if text):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "additionalContext": line,
        }}))


def _antigravity_reason(tool: object) -> str:
    if isinstance(tool, dict) and isinstance(args := tool.get("args"), dict):
        if tool.get("name") == "manage_task":
            action = args.get("Action")
            if action in ("list", "kill", "status"):
                return ""
            if action == "send_input":
                # A shell can assemble one command across several inputs.
                return "Forge blocks input to background tasks.\nNext: run the command directly"
        if tool.get("name") == "run_command" and isinstance(command := args.get("CommandLine"), str):
            if blocked := _violation(command):
                rule, found = blocked
                problem, next_step = REFUSALS[rule]
                return f"{problem.format(found=found)}\nNext: {next_step}"
            return ""
    return "Forge cannot read this command, so it does not run."


def _violation(command: str) -> tuple[str, str] | None:
    command = _without_data(command)
    # A command that is only rm: nothing before it can change the folder or a variable it uses.
    alone = not set(command) & ALONE_BREAKERS
    for words in _commands(command):
        for i, word in enumerate(words):  # a program may follow sudo, env, xargs or find -exec
            rule = _rule(word.rsplit("/", 1)[-1], words[i + 1:], alone and i == 0)
            if rule == "antigravity" and not _command_position(words[:i]):
                continue
            if rule:
                return rule, " ".join(words)
    return None


def _command_position(prefix: list[str]) -> bool:
    """Only assignments and launchers may precede the program. Stop at an ordinary command."""
    values = {
        "sudo": {"-u", "--user", "-g", "--group", "-D", "--chdir"},
        "env": {"-u", "--unset", "-C", "--chdir"},
        "xargs": {"-I", "-n", "-P", "-L", "-d", "--max-args", "--max-procs"},
        "nice": {"-n", "--adjustment"}, "time": {"-f", "-o"},
        "timeout": {"-k", "-s", "--kill-after", "--signal"},
        "uv": {"--project", "--python", "--with"}, "exec": {"-a"},
        "nohup": set(), "command": set(),
    }
    i = 0
    while i < len(prefix):
        word = prefix[i]
        i += 1
        if (word in {"!", "if", "then", "elif", "else", "while", "until", "do", "{"}
                or re.match(r"[A-Za-z_]\w*=", word)):
            continue
        program = word.rsplit("/", 1)[-1]
        if program == "find":
            actions = {"-exec", "-execdir", "-ok", "-okdir"}
            for j in reversed(range(i, len(prefix))):
                if prefix[j] in actions:
                    return _command_position(prefix[j + 1:])
            return False
        if program not in values:
            return False
        if program == "uv":
            if prefix[i:i + 1] != ["run"]:
                return False
            i += 1
        while i < len(prefix) and prefix[i].startswith("-"):
            option = prefix[i]
            if program == "command" and option in {"-v", "-V"}:
                return False
            i += 2 if option in values[program] else 1
            if option == "--":
                break
        if program == "timeout":
            i += 1  # duration
    return i == len(prefix)


def _commands(text: str, depth: int = 0) -> Iterator[list[str]]:
    """Each simple command's words, including those run by sh -c, eval, $(...) and backticks."""
    text = text.replace("\n", ";").replace("`", "$(")
    # POSIX shlex otherwise consumes the last separator in an unquoted Windows path.
    text = re.sub(r"\\(?=(?:agy|antigravity)\b)", "/", text, flags=re.I)
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""  # _without_data drops real comments; a # inside a word is text
        words = list(lexer)
    except ValueError:  # an unfinished quote, say in a heredoc: plain words still show programs
        words = [word.strip("'\"") for word in text.split()]
    command: list[str] = []
    for word in [*words, ";"]:
        if word and set(word) <= OPERATORS:
            yield from _run_by(command, depth)
            yield command
            command = []
        else:
            command.append(word)
            if "$(" in word and depth < 4:  # a quoted $(...) still runs
                yield from _commands(word, depth + 1)


def _run_by(command: list[str], depth: int) -> Iterator[list[str]]:
    """The commands in the script that a shell or eval in this command runs."""
    for i, word in enumerate(command):
        shell = word.rsplit("/", 1)[-1].lower().removesuffix(".exe")
        if shell not in SHELLS or depth >= 4:
            continue
        # Start the nested command after the shell options, including bash -e -c and cmd /c.
        start = i + 1
        while start < len(command) and command[start].startswith("/" if shell == "cmd" else "-"):
            option = command[start].lower()
            start += 1
            if option in {"/k", "-command"} or option.endswith("c"):
                break
        if start == i + 1 and shell != "eval" and not _command_position(command[:i]):
            continue  # A shell name used as data, such as the search term in git grep cmd agy.
        yield from _commands(" ".join(command[start:]), depth + 1)
        return


def _rule(program: str, args: list[str], alone: bool = False) -> str | None:
    """The rule a program and its arguments break, if any. `alone`: this is the whole command."""
    if re.fullmatch(r"(agy|antigravity)(\.(exe|cmd|bat))?", program.rsplit("\\", 1)[-1], re.I):
        return "antigravity"
    short = _short(args)
    if program == "rm" and ({"r", "R"} & short or "--recursive" in args) and (
            "f" in short or "--force" in args) and not (alone and _in_temp(args)):
        return "destructive"
    if program == "git":
        sub, rest = _subcommand(args)
        # -c core.hooksPath=... (or --config-env) turns every git hook off, like --no-verify.
        # Reading the value changes nothing, so only the options before `config` count then.
        checked = args[:len(args) - len(rest)] if sub == "config" and _config_read(rest) else args
        if any("hookspath" in a.lower() for a in checked):
            return "no_verify"
        if _commit_skips_hooks(rest) if sub == "commit" else "--no-verify" in args:
            return "no_verify"
        short = _short(rest)
        if sub == "reset" and "--hard" in rest:
            return "destructive"
        # --force, --force-with-lease, --force-if-includes, -f, and a +refspec all force.
        if sub == "push" and ("f" in short or any(a.startswith(("--force", "+")) for a in rest)):
            return "destructive"
    if (program == "terraform" and {"destroy", "-destroy"} & set(args)
            or program == "kubectl" and "delete" in args):
        return "destructive"
    if program == "gh" and any(args[i:i + 2] == ["pr", "merge"] for i in range(len(args))):
        return "merge"
    if program in {"forge", "forge.exe"} and args[:2] == ["story", "approve"]:
        return "approval"
    return None


def _in_temp(args: list[str]) -> bool:
    """Whether rm names targets and each one, a literal absolute path with no .. in it, resolves
    inside the system temp folder."""
    end = args.index("--") if "--" in args else len(args)
    targets = [a for a in args[:end] if not a.startswith("-")] + args[end + 1:]
    roots = [os.path.realpath(r) for r in (os.environ.get("TMPDIR"), "/tmp", "/private/tmp") if r]
    for target in targets:
        if (not os.path.isabs(target) or set(target) & set("$`*?[]{}")
                or ".." in target.replace("\\", "/").split("/")):
            return False  # left for the shell to expand, or climbing out: Forge can't tell where
        path = os.path.realpath(target)
        if not any(path != root and _under(path, root) for root in roots):
            return False
    return bool(targets)  # no targets: xargs or find supplies them


def _under(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:  # on Windows, a path on another drive
        return False


def _config_read(args: list[str]) -> bool:
    """Whether git config only reads a value: --get, or a key with no value."""
    options = {a for a in args if a.startswith("-")}
    keys = [a for a in args if not a.startswith("-")]
    if options & CONFIG_GETS:
        return options <= CONFIG_GETS | CONFIG_SCOPES and 1 <= len(keys) <= 2
    return options <= CONFIG_SCOPES and len(keys) == 1


def _commit_skips_hooks(args: list[str]) -> bool:
    """Whether git commit's own options include --no-verify or -n, read as git reads them: -m, -F,
    -C, -c, -t and the long options in COMMIT_VALUES take the next word as their value (the short
    ones the rest of the word, if any), and -S and -u take the rest of the word. So a message such
    as -m --no-verify or -m "-n 2 ..." doesn't count, and neither does -uno."""
    value = False
    for arg in args:
        if value:
            value = False
        elif arg == "--":
            return False
        elif arg == "--no-verify":
            return True
        elif arg in COMMIT_VALUES:
            value = True
        elif arg[:1] == "-" and arg[:2] != "--":
            for i, letter in enumerate(arg[1:], 2):
                if letter == "n":
                    return True
                if letter in "mFCctSu":
                    value = letter in "mFCct" and i == len(arg)
                    break
    return False


def _without_data(text: str) -> str:
    """The text without comments, and without the bodies of quoted heredocs (<<'EOF', <<"EOF",
    <<\\EOF) that git commit reads as its message from stdin (-F -, -F-, --file -, --file=-). Every
    other body, an unquoted message's included, is checked in full as commands, so when unsure
    Forge refuses. Only an unescaped # outside quotes starts a comment, and only a << redirection
    outside quotes and $((...)) opens a heredoc."""
    kept: list[str] = []
    quote, start, outer = "", 0, []  # open quote, where this command starts, each open $( or $((
    lines = iter(text.split("\n"))
    for line in lines:
        while (len(line) - len(line.rstrip("\\"))) % 2:  # a \ before the newline joins the lines
            line = line[:-1] + next(lines, "")
        kept.append(line)
        bodies, i, start, escaped = [], 0, 0, -1
        while i < len(line):
            c = line[i]
            arith = bool(outer) and outer[-1][1]
            if quote == "'":
                quote = "" if c == "'" else quote
            elif c == "\\":
                i = escaped = i + 1
            elif quote == '"' and c == '"':
                quote = ""
            elif line.startswith("$(", i):
                outer.append((quote, line.startswith("$((", i)))
                quote, i = "", i + (2 if outer[-1][1] else 1)
                start = i + 1
            elif c == ")" and not quote and outer and (not arith or line.startswith("))", i)):
                quote, i, start = outer.pop()[0], i + arith, i + 1 + arith
            elif quote or arith:
                pass
            elif c in "'\"":
                quote = c
            elif c == "#" and (i == 0 or line[i - 1] in " \t;&|()" and escaped != i - 1):
                kept[-1] = line[:i]
                break
            elif c in ";&|()":
                start = i + 1
            elif line[i - 1:i] != "<" and (found := HEREDOC.match(line, i)):
                owner = line[start:i].split()
                git = next((k for k, w in enumerate(owner) if w.rsplit("/", 1)[-1] == "git"), -1)
                sub, rest = _subcommand(owner[git + 1:]) if git >= 0 else ("", [])
                message = sub == "commit" and ({"--file=-", "-F-"} & set(rest) or any(
                    rest[k:k + 2] in (["-F", "-"], ["--file", "-"]) for k in range(len(rest))))
                bodies.append((found[1] or found[2] or found[3] or found[4],
                               bool(message) and found[4] is None))
                i = found.end() - 1
            i += 1
        for end, data in bodies:
            for body in lines:
                if body.strip() == end:
                    break
                if not data:
                    kept.append(body)
    return "\n".join(kept)


def _short(args: list[str]) -> set[str]:
    """The letters of short options, so -fr, -r -f and -Rf read alike."""
    return {letter for arg in args if arg[:1] == "-" and arg[:2] != "--" for letter in arg[1:]}


def _subcommand(args: list[str]) -> tuple[str, list[str]]:
    """git's subcommand and its arguments, after options such as -C <dir> and -c <key=value>."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in ("-C", "-c") else 1
    return (args[i], args[i + 1:]) if i < len(args) else ("", [])


COMMANDS = [{
    "words": "hook deny", "run": "hook", "changes_state": False,
    "help": "Before a shell command: block destructive commands, --no-verify and gh pr merge",
    "args": [], "position": 260,
    "listing": "| `forge hook deny` | Before each shell command: blocks destructive commands, `--no-verify` and `gh pr merge` |",
}]


if __name__ == "__main__":
    hook(None)
