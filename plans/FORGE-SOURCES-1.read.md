---
reader: antigravity (gemini-4-neon)
read_at: 2026-12-07T02:04:09.675904+00:00
seconds: 37.532
read_hash: 8f8df2231aa7f5b5c0a1e4224400a62b58d310fc
round: 2
passed: yes
doc_seen: 8f8df2231aa7f5b5c0a1e4224400a62b58d310fc
spec_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
notes_seen: ea6b0a39b057b9fdade933c9e7436d67ad30e4ae
answers_seen: e69de29bb2d1d6434b8b29ae775ad8c2e48c5391
conversation:
session:
loop_choice:
loop_reason:
read_bar: narrow
---
# Cold read notes

Written by `forge read`. Under every blocking finding, write one disposition line, amend the
doc, then run `forge read <doc>` again until a round has no blocking notes. Notes marked
`Advisory:` are recorded without requiring a disposition or another round:

- `Disposition: cut` when the edit only removes or narrows plan text;
- `Disposition: defer` when the item moved to the spec's Out of scope;
- `Disposition: keep <one-line reason>` otherwise.

If a repair would add a table, column, flow, sign-in or question, defer it or ask the owner.

A finding inside What counts is cut or deferred. Keep one only when it falls outside that boundary
or is factually wrong or not worth the change, and give as the reason the Leave out line, the
missing Raise line, the cited fact that disproves it, why it is not worth the change, or the
human's `Decided:` line.

Only a genuine trade-off goes to the human, as a question with options.

## Round 1

1. Blocking: `VERSION` documents and tests `python3 scripts/refresh-release-pins.py`, which breaks on Windows and can fail on macOS system Python 3.9 instead of matching the repo's `uv run --frozen --python 3.11 python` command.
   Raise: Functional
   Case: normal use - running the platform-marked release test on Windows or running the documented release command on macOS with `/usr/bin/python3` (3.9)
   Done-when details 2 tells maintainers to run `python3 scripts/refresh-release-pins.py` and tells `tests/test_release_version.py` to run the documented preparation commands. `tests/test_release_version.py:18-19` is marked `@pytest.mark.platform` (enforced by `tests/test_platform_sensitive_selection.py:12-45`) and runs on Windows, where `python3` is typically absent or hits the Microsoft Store stub (`tests/test_release_version.py:76` uses `sys.executable`). On macOS, `/usr/bin/python3` is Python 3.9, below `pyproject.toml:10` (`>=3.11`) and lacking stdlib `tomllib`. The existing release instructions already standardize on `uv run --frozen --python 3.11 python` (`docs/guide.md:908` and `docs/guide.md:938-939`, which explicitly warns against bare Python). Change the documented command to `uv run --frozen --python 3.11 python scripts/refresh-release-pins.py` and run that command (or `sys.executable`) in `tests/test_release_version.py`.
   Gain 4, Work 1, Harm 3
   Disposition: keep the release preparation step and use the repo's Python 3.11 command in the instructions and release test so they work with the supported interpreter.

2. Blocking: `VERSION` requires running `tests/test_sales_install.py::test_2_one_install_script_per_laptop_checks_and_installs` on both macOS and Windows, which neither a single builder nor this repo's Linux-only pull-request CI can execute.
   Raise: Test
   Case: normal use - building and closing `VERSION` from a macOS or Linux checkout against Forge's pull-request CI
   `tests/test_sales_install.py:321-331` branches on `if os.name == "nt":` (PowerShell on `scripts/install-windows.ps1`) vs `else:` (`/bin/bash` on `scripts/install-mac.sh`), so one machine exercises only one platform. Every job in `.github/workflows/forge.yml:23,62,117,135,222` runs on `ubuntu-24.04` (enforced by `tests/test_ci_limits_pull_requests_to_linux.py:52`), `.github/workflows/codex-smoke.yml:19` runs on `ubuntu-24.04`, and the only macOS/Windows matrix job in `.github/workflows/forge-next.yml:61-93` runs only `tests/test_desktop_pane_finds_installed_forge.py` (line 93). Because close reviews every Done-when detail against proof (`tests/test_reviews_receive_done_when_proof.py:14`), requiring both OS runs inside `VERSION` without a Windows runner leaves the task unclosable on macOS/Linux. Scope `VERSION`'s builder check to running `test_sales_install.py` on the current host while verifying the generated `scripts/install-windows.ps1` pin in `tests/test_release_version.py`, or explicitly mark the other OS run as a separate human/Windows-host check outside the builder round.
   Gain 4, Work 1, Harm 4
   Disposition: cut the two-platform run requirement to the test host's installer branch because pull request checks run on Linux. The release test still verifies the generated pins in both installer files.

3. Advisory: `VERSION` updates two leftover `v1.2.1` release-bump tests that duplicate `tests/test_release_version.py` instead of deleting them.
   Raise: Not needed
   `tests/test_fix_clients_pin_forge_v1_0_2_but_main_has_28.py:11-13` and `tests/test_fix_clients_pin_forge_v1_1_0_but_main_has_th.py:11-13` each run only two assertions (`repo.forge("--version")` and `forge.toml["version"]`), both of which are already asserted identically in `tests/test_release_version.py:20,23`. Deleting those two duplicate files removes two redundant test files rather than wiring a shared version helper into them.
   Gain 2, Work 1, Harm 1

## Round 2

No findings.
