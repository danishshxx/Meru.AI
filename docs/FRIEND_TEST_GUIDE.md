# Friend Testing Guide

> **New canonical guide:** [`FRIEND_TESTING.md`](FRIEND_TESTING.md) is the short,
> up-to-date 11-step tester workflow. This longer document is kept for extra
> background.

This guide is for someone who has never worked on Meru.ai. Follow it top to
bottom. The first workflow should take a few minutes and only touches a
disposable Git repository.

## 1. What Meru is

Meru.ai has two parts in this repository:

1. **The original Meru.ai application** (`app/`) — a Discord-based AI assistant
   with credits, billing, SQLite persistence, and predicted application tests.
   It is preserved for existing work and is not the focus of this test.
2. **The local coding-agent orchestrator** (`meru/`) — a CLI that coordinates a
   coding-agent CLI already installed on your machine. It plans a task, asks for
   approval, runs the agent in an isolated Git worktree by default, verifies the
   result from real command exit codes, and writes a report.

You will test the orchestrator (`meru/`), not the Discord product.

## 2. What is implemented and what is experimental

Implemented and locally tested on Windows:

- `doctor`, `init`, `scan`, `plan`, `build`, `report`
- Verified adapters for OpenCode and GitHub Copilot CLI
- Isolated Git worktree execution, approval prompt, retries, verification, reports
- Workspace boundaries, secret-file exclusion, filtered environment, timeouts

Experimental / limited:

- macOS runtime behavior is configured in CI but must be confirmed by a real
  macOS CI run; see `docs/CROSS_PLATFORM_VALIDATION.md`.
- Planning is deterministic, not a separate AI planner.
- There is no operating-system sandbox.
- Only the two providers above have adapters. Other CLIs are detected but not
  supported.
- Reports and redaction are best-effort; review before sharing.

Not implemented: web dashboard, desktop GUI, cloud execution, multi-agent
collaboration, billing integration for the orchestrator, or new providers.

## 3. Requirements

- Windows 10/11 or macOS
- Python 3.10+ (3.11 or 3.12 recommended)
- Git
- Optional: OpenCode or GitHub Copilot CLI for the `build` step
- Your own provider account. Never share tokens with the maintainer.

## 4. Windows setup

```powershell
git clone <repository-url>
cd <repository-folder>

py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

python -m pytest -q
meru doctor
```

If activation is blocked, use this once for the current terminal only:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## 5. macOS setup

```bash
git clone <repository-url>
cd <repository-folder>

python3.11 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

python -m pytest -q
meru doctor
```

If `python3.11` is missing, install Python 3.11/3.12 from python.org or Homebrew
and use that interpreter name.

## 6. Run the test suite

```bash
python -m pytest -q
```

Expected: all collected tests pass. The suite uses fake adapters, so it passes
even when no coding-agent CLI is installed. A skip is acceptable only for the
console-script test if you run tests before installing; after an editable
install, both CLI entry points should work.

## 7. Run the diagnostic command

```bash
meru doctor
```

Useful checks in the output:

- `Python` and executable
- `OS`
- `Git: repo` and branch
- detected languages, manifests, and tests
- detected verification command
- each installed agent, its version, auth status, and whether a verified adapter
  exists

If no provider is installed, `doctor` still works and reports
`No coding-agent CLI detected`. That is not a test failure.

Add `--json` for machine-readable output:

```bash
meru doctor --json
```

## 8. Prepare a disposable test repository

Do this in a temporary directory, **not** in a project containing secrets.

Windows PowerShell:

```powershell
$testRepo = Join-Path $env:TEMP "meru-friend-test"
New-Item -ItemType Directory -Force -Path $testRepo | Out-Null
Set-Location $testRepo
git init
git config user.email "tester@example.invalid"
git config user.name "Meru Tester"
"# Meru friend test" | Out-File -Encoding utf8 README.md
git add .
git commit -m "initial"
```

macOS Terminal:

```bash
testRepo="$(mktemp -d)/meru-friend-test"
mkdir -p "$testRepo"
cd "$testRepo"
git init
git config user.email "tester@example.invalid"
git config user.name "Meru Tester"
printf '# Meru friend test\n' > README.md
git add .
git commit -m "initial"
```

Then initialize Meru in that repository:

```bash
meru --root . init
meru --root . scan
meru --root . doctor
```

`init` creates `.meru/config.json`; `scan` writes `.meru/REPO_MAP.md`; neither
changes your project source.

## 9. Run a basic orchestrator workflow

First generate and review a plan. This does not modify source files:

```bash
meru --root . plan "Create a file hello.py that prints hello from Meru. Keep it minimal."
```

Then run it with an installed provider. Replace `opencode` with `copilot` if that
is what `meru doctor` reports as usable:

```bash
meru --root . build "Create a file hello.py that prints hello from Meru. Keep it minimal." --agent opencode
```

`build` prints the agent, workspace, isolated worktree, tasks, verification
commands, and warnings, then asks you to type `yes`. Read it before approving.

For a non-interactive run after you have reviewed a similar plan:

```bash
meru --root . build "Create a file hello.py that prints hello from Meru. Keep it minimal." --agent opencode --yes
```

Because execution defaults to an isolated Git worktree, the original checkout is
not modified. The approval summary and report show the worktree path and branch.

## 10. Inspect the report

```bash
meru --root . report
```

Reports are written to:

- `.meru/last_report.md` — latest run, human-readable
- `.meru/runs/<run-id>/report.md` — per-run Markdown
- `.meru/runs/<run-id>/report.json` — per-run structured result

Show one run explicitly:

```bash
meru --root . report --run <run-id>
meru --root . report --run <run-id> --json
```

Check the report for:

- `status` (`success`, `success_unverified`, `failed`, `aborted`, or `blocked`)
- changed files
- verification command and real exit code
- retries used
- worktree path and branch
- errors and warnings

`success_unverified` means the agent produced changes but no verification command
was available. It is not the same as a verified success.

To inspect the worktree, use the path and branch printed after `build` or in the
report:

```bash
git -C <worktree-path> status --short
git -C <worktree-path> diff
```

Untracked files do not appear in `git diff`; open them directly or stage them in
the worktree before reviewing (`git -C <worktree-path> add <file>` then
`git -C <worktree-path> diff --cached`).

## 11. Review, integrate, and clean up the worktree

### Where the changes live

With the default `use_worktree=true`, Meru creates a real Git worktree:

- Location:
  `<system-temp>/meru-worktrees/<repository-name>-<short-hash>/<run-id>`
  - On Windows this is usually under `%TEMP%`.
  - On macOS this is usually under `$TMPDIR`.
- Branch: `meru/run-<run-id>`, created from the original repository's `HEAD`.
- Changes: stored **only in that worktree and not committed**. The worktree
  branch still points at the original commit until you commit.
- Original checkout: not modified.

The report shows the worktree path and branch under `Repository detected` and in
`Remaining manual work`, and the JSON report has a `worktree` object. Meru never
merges or deletes a worktree automatically.

Because the path is under the system temp directory, copy or commit anything you
want to keep before rebooting or clearing temp files.

### Review the generated changes

```bash
git -C <worktree-path> status
git -C <worktree-path> diff
```

Open any untracked files (for example `hello.py`) and confirm the contents and
that no unexpected files, secrets, or generated caches are present.

### Integrate option A: commit in the worktree, then merge

Stage only the files you reviewed. Avoid `git add -A` in a throwaway repository
that has no `.gitignore`, because it can add caches such as `__pycache__/`.

```bash
cd <worktree-path>
git add hello.py tests/test_hello.py
git status --short
git commit -m "meru: add hello.py"

cd <original-repository>
git status --short          # commit or stash your own changes first
git merge --no-ff meru/run-<run-id>
```

Alternatively, cherry-pick the commit you just created:

```bash
cd <original-repository>
git cherry-pick <commit-sha-from-worktree>
```

### Integrate option B: copy the reviewed files

If you only want a subset of the changes, copy those files from the worktree into
the original checkout with your normal file manager or shell commands, then
review `git diff` in the original repository. Do not copy `.meru/`, caches, or
generated artifacts.

### Clean up after integration

Only clean up once you have merged, copied, or deliberately discarded the
changes.

```bash
cd <original-repository>
git worktree list
git worktree remove <worktree-path>
git branch -d meru/run-<run-id>
```

Safety notes:

- `git worktree remove` refuses to remove a worktree with uncommitted changes in
  normal use. Do not add `--force` unless you intend to discard those changes.
- `git branch -d` refuses to delete a branch that is not merged. `-D` discards it
  deliberately; use it only after confirming you no longer need the work.
- If a worktree directory was already deleted manually, run
  `git worktree prune` from the original repository.
- Meru does not run any of these cleanup commands for you.

## 12. Known limitations and safety warnings

- **No OS sandbox.** The agent process keeps your user's filesystem, process, and
  network authority. Adapter permission rules reduce risk but do not contain a
  malicious binary.
- **Prompt injection is possible.** Repository content may influence the model.
- **Network is not blocked at the OS level.**
- **Secret detection is filename-based** and redaction is best-effort.
- **OpenCode search tools are intentionally disabled**, which limits exploration.
- **Copilot auth cannot be checked safely in advance**; a real run confirms it.
- **Verification commands are trusted input** and run with your authority.
- **Worktrees persist**; clean them up yourself.
- Use a disposable repository. Never test against a project containing secrets.
- Review every report, diff, and worktree before merging.

## 13. How to report a bug

Open an issue or send the maintainer a sanitized report. Use this template:

```text
OS and version:
Python version (python --version):
Meru version or Git commit (meru --version; git rev-parse --short HEAD):
Provider and provider version (meru doctor output):
Command executed:
Expected behavior:
Actual behavior:
Sanitized error/log excerpt:
```

Remove API keys, tokens, passwords, private repository names, and personal paths
before sharing logs. Do not send `.env` files or credential stores.
