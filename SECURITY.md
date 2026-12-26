# Security and Trust Model

SymphonyForge orchestrates coding agents (Claude Code, Codex, and Antigravity) against local Git repositories and GitHub pull requests. Read this page before enabling Forge on a repository or running unattended background workers.

## Trust model: cooperative agents, human approval

Forge treats coding agents as **cooperative developers**, not untrusted code inside a hardened VM sandbox:

- **Builders run with broad local tool access** so they can edit files, run compilers and test suites, commit in linked Git worktrees, and repair failing checks unattended.
  - Claude SDK workers currently run with `bypassPermissions` (moving to classifier-guarded `auto` mode by default, with explicit opt-in for full access).
  - Codex sessions run with host access where configured; review turns run read-only.
  - Antigravity build turns run headless over ACP; review and read turns run read-only.
- **The command guard prevents accidents, not determined evasion.** Forge's hook guard blocks common destructive mistakes (`rm -rf`, `--no-verify`, force-pushing the default branch, or merging outside `forge merge`). It is **not** a security boundary against a compromised or prompt-injected worker executing arbitrary code or scripts.
- **Human gates stay in control of shipping:** stories require human plan approval before building, scope/risk questions pause for an explicit owner choice, and default `merge = "human"` leaves merging to a person.

## Mitigations built into Forge

1. **Allowlisted worker environment:** Worker subprocesses (`forge work`, `forge ask`, `forge read`) do not inherit the full host shell environment. Cloud credentials (`AWS_*`, `GOOGLE_API_KEY`), publishing tokens (`UV_PUBLISH_*`), GitHub tokens (`GITHUB_TOKEN`, `GH_TOKEN`), Slack tokens (`FORGE_SLACK_*`), credential-bearing index URLs (`UV_DEFAULT_INDEX`, `UV_INDEX_URL`), and arbitrary secret variables are stripped. Provider API keys are scoped strictly to their own worker family (`ANTHROPIC_API_KEY` for Claude, `OPENAI_API_KEY` for Codex, `GEMINI_API_KEY` for Antigravity). If a build needs an extra non-secret variable, opt it in explicitly with `FORGE_WORKER_ENV_ALLOW`.
2. **Explicit Slack authorization:** `forge-slack listen` accepts wakes only from the configured owner (`user_id`), explicitly approved `[bots]` / `[slack.bots]` owners, and explicitly listed `[people]` / `[slack.people]` teammates. Unlisted channel members and Slack external guests (`is_restricted` / `is_ultra_restricted`) are ignored. Local inbox sockets and token files use owner-only permissions (`0600` on POSIX; owner-only NTFS ACLs on Windows).
3. **Loopback-only status board:** `forge board` binds exclusively to `127.0.0.1`, requires a per-run random token on every route, and serves a strict Content Security Policy.
4. **Trusted-base PR review check:** `.github/workflows/forge-review.yml` runs workflow code from the repository's default branch and treats pull-request diffs as untrusted input. Note that local review verdicts are stored in `.factory/` and verified by hash rather than cryptographic signature; on public repositories, enforce GitHub branch protection with required CI tests and maintainer review before merging external pull requests.
5. **Untrusted input boundaries:** PR comments and GitHub issue bodies are not automatically fed into unattended workers. CI test logs do reach workers during failure-repair rounds, so treat third-party test output with care when running unattended builds on untrusted dependencies.

## Recommendations for public and production repositories

- Keep `merge = "human"` (the default) on repositories that deploy to production or accept external contributions.
- Enable GitHub branch protection requiring both `tests` and `forge-pr-check` on your default branch.
- Do not run unattended background workers on a machine holding production cloud credentials or unscoped deploy keys unless isolated in a dedicated container or VM.
- Review any `[people]` and `[bots]` entries in `~/.config/forge/slack.toml` and `forge.toml` before running `forge-slack listen`.

## Reporting a vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Report security issues privately using GitHub Security Advisories:
<https://github.com/knacklabs/symphonyforge/security/advisories/new>

Include a clear description of the issue, reproduction steps, affected Forge version (`forge --version`), and impact. We will acknowledge reports promptly and coordinate a fix before public disclosure.
