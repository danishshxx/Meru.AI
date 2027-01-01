# Setup Guide

This guide installs the repository on Windows 10/11 (PowerShell) or macOS
(Terminal) and verifies that both the original Meru.ai application and the local
coding-agent orchestrator are available.

## What is in this repository

| Path | Responsibility |
|---|---|
| `app/` | Original Meru.ai application: services, billing, SQLite, Discord bot, AI router |
| `meru/` | Local-first coding-agent orchestrator and its CLI |
| `tests/` | Tests for both systems. Orchestrator tests live in `tests/orchestrator/` |
| `docs/` | Architecture, security, setup, testing, and POC documentation |
| `legacy/` | Historical code kept for reference; not part of the supported runtime |

The `meru/` package uses only the Python standard library. The install also
pulls the original application's runtime dependencies (`discord.py`,
`python-dotenv`, `httpx`) so the existing test suite can run. The legacy
`aiogram`/`google-generativeai` code under `legacy/` is intentionally not
installed.

> `requirements.txt` is a historical, fully pinned environment that still lists
> legacy packages. Use `python -m pip install -e ".[dev]"` as the supported
> installation path; do not use `requirements.txt` for the supported setup.

## Requirements

- Python **3.10 or newer**. Local validation used **3.11.15**; CI covers 3.11
  and 3.12.
- Git (required for isolated worktrees and for `git clone`).
- A supported coding-agent CLI only if you want to run `meru build`:
  OpenCode or GitHub Copilot CLI. `meru doctor`, `init`, `scan`, `plan`, and
  `report` work without a provider.
- No Docker, cloud account, database server, or API key is required for the
  orchestrator itself.

## Windows 10/11 (PowerShell)

```powershell
git clone <repository-url>
cd <repository-folder>

py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

python -m pytest -q
meru doctor
python -m meru --help
```

If PowerShell blocks the activation script, allow it for the current process
only:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

Do not change the machine-wide execution policy just to run this project.

You can also avoid activation entirely:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\meru.exe doctor
```

## macOS (Terminal)

```bash
git clone <repository-url>
cd <repository-folder>

python3.11 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

python -m pytest -q
meru doctor
python -m meru --help
```

If `python3.11` is not available, install Python 3.11 or 3.12 from
<https://www.python.org/downloads/> or with Homebrew, then use that interpreter.
Git is available through the macOS developer tools; if `git --version` fails,
install the Xcode Command Line Tools.

Both `meru` and `python -m meru` must work after installation. They invoke the
same CLI.

The `meru` console script is created by `python -m pip install -e ".[dev]"`. If
an already-activated terminal still reports `meru: command not found` (PowerShell
`CommandNotFoundException`), the install did not run in that environment: run the
install command above from the repository root, then open a new terminal. The
`python -m meru` form works from the repository root even before the script is
on `PATH`.

## Run the test suite

```bash
python -m pytest -q
```

`pytest` is limited to `tests/` by `pyproject.toml`. Tests that need an external
coding-agent CLI use fake adapters; an absent provider does not fail the suite.
The real provider integration check is the disposable-repository workflow in
`docs/FRIEND_TEST_GUIDE.md`.

## Diagnostic command

```bash
meru doctor
meru doctor --json
```

`doctor` inspects the Python version and executable, OS, Git state, detected
manifests/tests, verification commands, and installed agent CLIs. It does not
read secrets or call a provider. It exits successfully even when no agent is
installed.

## Provider prerequisites

Meru only orchestrates CLIs that are already installed and authenticated on the
machine. It does not bundle a model, provide credentials, or proxy an account.

### When no provider is installed

`meru doctor` reports `No coding-agent CLI detected` or lists installed CLIs that
have no verified adapter. `init`, `scan`, `plan`, and `report` still work.
`meru build` fails with a clear error because no compatible agent can be
selected.

### OpenCode

- Install and authenticate OpenCode using its official documentation:
  <https://opencode.ai/docs/>
- Verify outside Meru that `opencode --version` works.
- Check Meru's view with `meru doctor`; it shows the detected executable,
  version, and auth status.
- Meru has a verified adapter for the OpenCode version noted in
  `docs/POC_RESULTS.md`. Other versions are detected but not guaranteed.

### GitHub Copilot CLI

- Install and authenticate GitHub Copilot CLI using GitHub's official
  documentation: <https://docs.github.com/en/copilot>
- A GitHub Copilot subscription may be required; use your own account.
- Verify outside Meru that `copilot --version` works.
- `meru doctor` reports the executable and version. Copilot does not expose a
  safe auth-status command, so Meru reports `auth=unknown`; authentication is
  confirmed only by an actual run.

Do not share API keys, passwords, or tokens with the project maintainer. Each
tester must use their own provider account.

### Which commands need a provider

| Command | Provider required |
|---|---|
| `meru doctor` | No |
| `meru init` | No |
| `meru scan` | No |
| `meru plan` | No (planning is deterministic and local) |
| `meru build` | Yes |
| `meru report` | No (shows the last report) |

If authentication is missing, the provider CLI normally fails the run. Meru
records the real exit code/output and does not claim success.

## Troubleshooting

| Symptom | Check |
|---|---|
| `meru: command not found` / `CommandNotFoundException` | The console script only exists after an editable install. Activate `.venv`, run `python -m pip install -e ".[dev]"` from the repository root, then reopen the terminal. `python -m meru ...` also works from the repository root without the script. |
| `python` not found on macOS | Use `python3` / `python3.11`, or activate the venv first |
| PowerShell activation blocked | Use the per-process execution policy command above |
| `module not found` for `discord`/`dotenv` | Re-run `python -m pip install -e ".[dev]"` |
| Git worktree errors | Ensure `git --version` works and the target directory is a Git repository |
| No agent detected | Install/authenticate a provider, reopen the terminal, then re-run `meru doctor` |
| Build refuses a dirty checkout | Commit/stash changes, or use an isolated worktree (default) |

## Related documentation

- `docs/FRIEND_TEST_GUIDE.md` — shortest tester workflow
- `docs/CROSS_PLATFORM_VALIDATION.md` — what has actually been validated
- `docs/ARCHITECTURE.md` — orchestrator design
- `docs/SECURITY.md` — security controls and limitations
- `docs/POC_RESULTS.md` — verified adapter behavior and E2E results
