# Meru.ai Friend Testing Guide

A short, practical path for 1–2 external testers. Meru is a local orchestrator:
it runs a coding-agent CLI that you install and authenticate yourself. Meru does
not ask for your API keys, tokens, or provider account.

> **Do not test on a repository containing real credentials.** Secret protection
> is best-effort, and there is no OS sandbox.

---

## 1. Installation

### Windows PowerShell

```powershell
cd path\to\your\repo
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

### macOS Terminal

```bash
cd path/to/your/repo
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

If `meru` is not found, run `python -m meru ...` or open a new terminal.

---

## 2. Prerequisites

- Python 3.10+ and Git.
- A disposable Git repository with at least one commit.
- One supported agent CLI on `PATH`:
  - OpenCode (`opencode`)
  - GitHub Copilot CLI (`copilot`)

---

## 3. Provider / agent authentication

Authenticate the agent using its own official instructions. Examples:

```bash
# OpenCode — follow the provider's login/auth flow
opencode auth login

# GitHub Copilot CLI — follow GitHub's login flow
copilot
```

Meru never inspects credential stores and never asks you to share tokens.

---

## 4. Diagnostics

```bash
meru doctor
```

Confirm:

- Python and OS are detected.
- Git repository is detected.
- Your agent appears as `usable` or at least `installed`.
- Verification commands are detected (or you will add them later).

If the agent auth shows `unknown`, that is expected until a real run.

---

## 5. Initialize a project

Run from the repository you want Meru to work on:

```bash
meru init
```

This creates `.meru/config.json` and a repository map. It does not modify your
source code.

Add verification commands if none were detected. Example `.meru/config.json`:

```json
{
  "verification_commands": [["python", "-m", "pytest", "-q"]]
}
```

Verification commands must be argument arrays, never shell strings.

---

## 6. Scan the repository

```bash
meru scan
```

Review `.meru/REPO_MAP.md`. Confirm that `.env`, keys, credentials, binaries,
and ignored paths are excluded.

---

## 7. Create a plan

```bash
meru plan "Add a small health-check command"
```

This writes a deterministic plan and does **not** change source code. Read the
task list, risk levels, relevant files, and verification criteria.

---

## 8. Review and approve a plan

```bash
meru build "Add a small health-check command"
```

Meru prints the plan, selected agent, workspace/worktree, and verification
commands, then waits for you to type `yes`. Anything else aborts.

To execute a plan you already reviewed:

```bash
meru build --plan-file .meru/plan.json
```

---

## 9. Execute a build

```bash
meru build "Add a small health-check command" --verbose
```

`--verbose` shows streamed agent output. Default mode shows compact progress and
a final summary.

Use `--yes` only after reviewing the plan. Use `--no-worktree` only if you
intentionally want to run in the current checkout.

---

## 10. Review generated changes

- Meru does not commit, merge, or delete worktrees.
- If a worktree was used, review the branch/path shown in the summary.
- Run your own tests and inspect the diff before merging.
- `success_unverified` means the agent finished but Meru could not verify the
  result; it is not a verified success.

```bash
meru report
```

---

## 11. Report bugs

Open an issue on the project repository with:

- OS and Python version (`meru doctor`).
- The command you ran and the exit code.
- The relevant summary/report snippet.
- Whether the agent was `opencode` or `copilot`.

**Never include API keys, tokens, `.env` contents, full credential files, or raw
agent output that may contain secrets.** Redact paths if they are sensitive.

Useful diagnostics:

```bash
meru doctor --json
meru report --json
```

---

## Quick command reference

| Goal | Windows PowerShell | macOS Terminal |
|---|---|---|
| Activate env | `.\.venv\Scripts\Activate.ps1` | `source .venv/bin/activate` |
| Diagnostics | `meru doctor` | `meru doctor` |
| Initialize | `meru init` | `meru init` |
| Scan | `meru scan` | `meru scan` |
| Plan | `meru plan "task"` | `meru plan "task"` |
| Build | `meru build "task"` | `meru build "task"` |
| Report | `meru report` | `meru report` |
